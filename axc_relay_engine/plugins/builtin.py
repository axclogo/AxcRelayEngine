from datetime import timedelta
from json import dumps
from math import isfinite
from typing import Any, ClassVar, Literal

from pydantic import Field, RootModel, ConfigDict, model_validator

from axc_relay_engine.contracts import (
	Contract, Decision, Effect, FormDecision, HostData, NeedModel, Outcome, Primitive, Rejection, Target, TaskSpec,
	TimerAction, TimerCommand,
)
from axc_relay_engine.errors import FlowConfigError, InputContractError, PluginContractError
from axc_relay_engine.plugins.base import EmptyConfig, Plugin

class TagsConfig(Contract):
	tags: list[str]

class TagEligibility(Plugin):
	name = 'tag_eligibility'
	slot = 'eligibility'
	config_schema = TagsConfig

	def decide(self, call):
		return Decision(value=frozenset(self.config.tags))

class LimitConfig(Contract):
	max_owned: int = Field(ge=1)

class HoldingLimit(Plugin):
	name = 'holding_limit'
	slot = 'guard'
	config_schema = LimitConfig
	host_data_schema = (HostData(key='owned_count', subject='actor',
		schema={'type': 'object', 'additionalProperties': {'type': 'integer', 'minimum': 0}}),)

	def decide(self, call):
		if call.action.primitive not in ('claim', 'assign'):
			return Decision(value=True)
		counts = call.ctx.host_data['owned_count']
		recipient = call.action.recipient or call.ctx.actor.key
		if not isinstance(counts, dict) or recipient not in counts:
			raise InputContractError('owned_count must map recipient keys to counts')
		count = counts[recipient]
		if type(count) is not int or count < 0:
			raise InputContractError('owned_count values must be nonnegative integers')
		if call.task and call.task.owner == recipient:
			return Decision(value=True)
		if count >= self.config.max_owned:
			return Decision(value=Rejection(plugin=self.name, code='holding.limit', reason='持有量已达上限'))
		return Decision(value=True)

class CooldownConfig(Contract):
	hours: int = Field(ge=0)

class ReleaseCooldown(Plugin):
	name = 'release_cooldown'
	slot = 'guard'
	config_schema = CooldownConfig

	def decide(self, call):
		if call.action.primitive != 'claim' or call.task.last_released_by != call.ctx.actor.key:
			return Decision(value=True)
		if call.ctx.now < call.task.last_released_at + timedelta(hours=self.config.hours):
			return Decision(value=Rejection(plugin=self.name, code='release.cooldown', reason='释放后的冷却期未结束'))
		return Decision(value=True)

class FieldDefinition(Contract):
	key: str
	kind: Literal['single', 'multi', 'text', 'number']
	required: bool
	options: list[str] = Field(default_factory=list)

class FormConfig(Contract):
	fields: list[FieldDefinition]
	results: list[str]

	@model_validator(mode='after')
	def unique_fields(self):
		if len({field.key for field in self.fields}) != len(self.fields):
			raise ValueError('Duplicate form field')
		if not self.results or len(set(self.results)) != len(self.results):
			raise ValueError('Results must be nonempty and unique')
		return self

class SchemaForm(Plugin):
	name = 'schema_form'
	slot = 'form'
	config_schema = FormConfig

	def results(self):
		return tuple(self.config.results)

	def decide(self, call):
		values = call.action.form_values
		if call.action.result_key not in self.config.results:
			return self.reject('Unknown result')
		if set(values) - {field.key for field in self.config.fields}:
			return self.reject('Unknown form field')
		for field in self.config.fields:
			if field.key not in values:
				if field.required:
					return self.reject(f'Missing field: {field.key}')
			elif not self.valid(field, values[field.key]):
				return self.reject(f'Invalid field: {field.key}')
		return Decision(value=FormDecision(result_key=call.action.result_key, form_values=values))

	@staticmethod
	def valid(field, value):
		if field.kind == 'text':
			return isinstance(value, str)
		if field.kind == 'number':
			return type(value) is int or (type(value) is float and isfinite(value))
		if field.kind == 'single':
			return isinstance(value, str) and value in field.options
		return isinstance(value, list) and all(isinstance(v, str) and v in field.options for v in value)

	def reject(self, reason):
		return Decision(value=Rejection(plugin=self.name, code='form.invalid', reason=reason))

class Destination(Contract):
	move: Target | None = None
	close: str | None = None

	@model_validator(mode='after')
	def one_destination(self):
		if (self.move is None) == (self.close is None):
			raise ValueError('Exactly one destination is required')
		return self

FollowUp = Literal['stay', 'release'] | Destination

class ResultConfig(RootModel[dict[str, FollowUp]]):
	model_config = ConfigDict(strict=True, frozen=True)

def to_outcome(destination):
	if isinstance(destination, str):
		return Outcome(primitive=destination)
	if destination.move:
		return Outcome(primitive='move', target=destination.move)
	return Outcome(primitive='close', outcome=destination.close)

class ResultMap(Plugin):
	name = 'result_map'
	slot = 'outcome'
	config_schema = ResultConfig

	def results(self):
		return tuple(self.config.root)

	def targets(self):
		return tuple(value.move for value in self.config.root.values() if isinstance(value, Destination) and value.move)

	def outcomes(self):
		return tuple(value.close for value in self.config.root.values()
			if isinstance(value, Destination) and value.close)

	def followups(self):
		return tuple(value for value in self.config.root.values() if isinstance(value, str))

	def decide(self, call):
		return Decision(value=to_outcome(self.config.root[call.action.result_key]), rule_ref=call.action.result_key)

class SingleConfig(Contract):
	queue: str

class SingleTask(Plugin):
	name = 'single_task'
	slot = 'stage_tasks'
	config_schema = SingleConfig

	def queues(self):
		return (self.config.queue,)

	def decide(self, call):
		return Decision(value=(TaskSpec(queue=self.config.queue),))

class DeadlineConfig(Contract):
	first_follow_hours: int = Field(gt=0)
	interval_hours: int = Field(gt=0)

class FollowDeadline(Plugin):
	name = 'follow_deadline'
	slot = 'timer'
	config_schema = DeadlineConfig

	def timer_keys(self):
		return ('follow_deadline',)

	def decide(self, call):
		commands = []
		for task in call.item.tasks:
			if task.status != 'owned':
				continue
			if call.action.primitive in ('claim', 'assign') and task.task_key == call.action.task_key:
				hours = self.config.first_follow_hours
			elif call.action.primitive == 'submit' and task.owner == call.ctx.actor.key:
				hours = self.config.interval_hours
			else:
				continue
			commands.append(TimerCommand(
				operation='set', timer_key='follow_deadline', task_key=task.task_key,
				due_at=call.ctx.now + timedelta(hours=hours), action=TimerAction(primitive='release'),
			))
		return Decision(value=tuple(commands))

class FIFO(Plugin):
	name = 'fifo'
	slot = 'order'
	config_schema = EmptyConfig

	def decide(self, call):
		return Decision(value=call.task.enqueued_at if call.task else call.item.closed_at)

class AgingConfig(Contract):
	minutes_per_level: int = Field(gt=0)

class PriorityAging(Plugin):
	name = 'priority_aging'
	slot = 'order'
	config_schema = AgingConfig

	def decide(self, call):
		if call.task is None:
			return Decision(value=call.item.closed_at)
		age = timedelta(minutes=call.task.priority * self.config.minutes_per_level)
		return Decision(value=call.task.enqueued_at - age)

class EventsConfig(Contract):
	actions: list[str]

class EmitEvents(Plugin):
	name = 'emit_events'
	slot = 'effect'
	config_schema = EventsConfig

	def decide(self, call):
		if call.action.display_action not in self.config.actions:
			return Decision(value=())
		return Decision(value=(Effect(kind=call.action.display_action, payload={'item_id': call.item.item_id}),))

MAPPING_ROOTS = frozenset({'attributes', 'counters', 'form'})

def load_axc_eval():
	"""导入真实 AxcEval；缺失由依赖检查报错。 / Import real AxcEval; the dependency check fails."""
	import axc_eval
	return axc_eval

class ConditionConfig(Contract):
	"""条件树或 AI 判断方案与模型白名单。 / Condition tree or AI decision plan with model allowlist."""
	catalog: dict[str, Any]
	fields: dict[str, str]
	rule: dict[str, Any] | None = None
	decision: dict[str, Any] | None = None
	models: list[str] = Field(default_factory=list)
	locale: Literal['en', 'zh-CN'] = 'en'

	@model_validator(mode='after')
	def check_mode(self):
		if (self.rule is None) == (self.decision is None):
			raise ValueError('Exactly one of rule and decision is required')
		if self.decision is None and self.models:
			raise ValueError('models is only allowed with a decision')
		if self.decision is not None and not self.models:
			raise ValueError('A decision requires a models allowlist')
		if len(set(self.models)) != len(self.models):
			raise ValueError('models must be unique')
		return self

class ConditionPlugin(Plugin):
	"""共享 AxcEval 接线：加载校验与记录展平。 / Shared AxcEval load validation and record flattening."""
	dependencies = ('axc_eval',)
	allowed_roots: ClassVar[frozenset[str]] = frozenset()

	def __init__(self, config):
		super().__init__(config)
		self._axc_eval = load_axc_eval()
		self.catalog = self.load_catalog()
		self.check_fields()
		self.check_condition()

	@property
	def uses_model(self):
		return getattr(self.config, 'decision', None) is not None

	def load_catalog(self):
		try:
			return self._axc_eval.validate_catalog(self.config.catalog)
		except ValueError as error:
			raise FlowConfigError(f'{self.name}: {error}') from error

	def check_fields(self):
		names = {field['name'] for field in self.catalog['fields']}
		if set(self.config.fields) != names:
			raise FlowConfigError(f'{self.name}: field sources must match the catalog; '
				f'missing={sorted(names - set(self.config.fields))} extra={sorted(set(self.config.fields) - names)}')
		for source in self.config.fields.values():
			root, _, key = source.partition('.')
			if root not in self.allowed_roots or (root in MAPPING_ROOTS) != bool(key):
				raise FlowConfigError(f'{self.name}: invalid field source {source!r}')

	def check_condition(self):
		if self.config.rule is not None:
			self.validate_rule(self.config.rule)
		else:
			self.validate_decision(self.config.decision)

	def validate_rule(self, rule):
		try:
			issues = self._axc_eval.validate_condition(rule, self.catalog)
		except ValueError as error:
			raise FlowConfigError(f'{self.name}: {error}') from error
		self.report(issues)

	def validate_decision(self, decision):
		try:
			issues = self._axc_eval.validate_decision(decision, self.catalog, self.config.models)
		except ValueError as error:
			raise FlowConfigError(f'{self.name}: {error}') from error
		self.report(issues)

	def report(self, issues):
		if issues:
			raise FlowConfigError(f'{self.name}: {dumps(issues, ensure_ascii=False)}')

	def decide_condition(self, call, values):
		record = {name: self.resolve(source, values) for name, source in self.config.fields.items()}
		if self.config.rule is not None:
			return self._axc_eval.matches(self.config.rule, self.catalog, record), {}
		return self.model_condition(call, record)

	def model_condition(self, call, record):
		first = self.evaluate_model(record, None)
		if first['status'] == 'skipped':
			return False, {}
		if first['status'] != 'needModel':
			raise PluginContractError('evaluate_decision must request a model before an answer is supplied')
		request_id = first['request_id']
		answer = call.ctx.ai_answers.get(request_id)
		if answer is None:
			return NeedModel(request_id=request_id, model=first['model'], prompt=first['prompt'],
				response_schema=first['response_schema']), {}
		second = self.evaluate_model(record, answer)
		if second['status'] == 'skipped':
			return False, {}
		if second['status'] != 'decided' or second['request_id'] != request_id:
			raise PluginContractError('evaluate_decision must decide with the supplied answer')
		return second['matched'], {request_id: answer}

	def evaluate_model(self, record, answer):
		return self._axc_eval.evaluate_decision(self.config.decision, self.catalog, self.config.models, record, answer,
			self.config.locale)

	@staticmethod
	def resolve(source, values):
		root, _, key = source.partition('.')
		if root not in MAPPING_ROOTS:
			return values[root]
		mapping = values[root]
		if key not in mapping:
			raise InputContractError(f'Condition field source is missing: {source}')
		return mapping[key]

class ConditionEntryConfig(ConditionConfig):
	stage: str

class ConditionEntry(ConditionPlugin):
	name = 'condition_entry'
	slot = 'entry'
	config_schema = ConditionEntryConfig
	allowed_roots = frozenset({'attributes'})

	def targets(self):
		return (Target(stage=self.config.stage),)

	def decide(self, call):
		matched, answers = self.decide_condition(call, self.values(call))
		if isinstance(matched, NeedModel):
			return matched
		return Decision(value=self.config.stage if matched else None, ai_answers=answers)

	@staticmethod
	def values(call):
		if not isinstance(call.data, dict):
			raise InputContractError('condition_entry requires an attribute mapping')
		return {'attributes': call.data}

class ConditionOutcomeConfig(ConditionConfig):
	matched: FollowUp
	unmatched: FollowUp

class ConditionOutcome(ConditionPlugin):
	name = 'condition_outcome'
	slot = 'outcome'
	config_schema = ConditionOutcomeConfig
	allowed_roots = frozenset({'attributes', 'counters', 'form', 'result_key', 'stage_key', 'status', 'flow_key',
		'item_id'})

	def targets(self):
		return tuple(value.move for value in (self.config.matched, self.config.unmatched)
			if isinstance(value, Destination) and value.move)

	def outcomes(self):
		return tuple(value.close for value in (self.config.matched, self.config.unmatched)
			if isinstance(value, Destination) and value.close)

	def followups(self):
		return tuple(value for value in (self.config.matched, self.config.unmatched) if isinstance(value, str))

	def decide(self, call):
		matched, answers = self.decide_condition(call, self.values(call))
		if isinstance(matched, NeedModel):
			return matched
		destination = self.config.matched if matched else self.config.unmatched
		return Decision(value=to_outcome(destination), rule_ref='matched' if matched else 'unmatched',
			ai_answers=answers)

	@staticmethod
	def values(call):
		item, action = call.item, call.action
		return {'attributes': item.attributes, 'counters': item.counters, 'form': action.form_values,
			'result_key': action.result_key, 'stage_key': item.stage_key, 'status': item.status,
			'flow_key': item.flow_key, 'item_id': item.item_id}

class ConditionReopenConfig(ConditionConfig):
	target: Target

class ConditionReopen(ConditionPlugin):
	name = 'condition_reopen'
	slot = 'reopen'
	config_schema = ConditionReopenConfig
	allowed_roots = frozenset({'attributes', 'counters', 'outcome', 'stage_key', 'status', 'flow_key', 'item_id'})

	def targets(self):
		return (self.config.target,)

	def decide(self, call):
		matched, answers = self.decide_condition(call, self.values(call))
		if isinstance(matched, NeedModel):
			return matched
		return Decision(value=self.config.target if matched else None, ai_answers=answers)

	@staticmethod
	def values(call):
		item = call.item
		return {'attributes': item.attributes, 'counters': item.counters, 'outcome': item.outcome,
			'stage_key': item.stage_key, 'status': item.status, 'flow_key': item.flow_key, 'item_id': item.item_id}

class ActorConditionConfig(Contract):
	catalog: dict[str, Any]
	fields: dict[str, str]
	rule: dict[str, Any]
	actions: list[Primitive]
	triggers: list[Literal['user', 'timer', 'derived']]

	@model_validator(mode='after')
	def check_scope(self):
		if not self.actions or not self.triggers:
			raise ValueError('actions and triggers must be nonempty')
		if len(set(self.actions)) != len(self.actions) or len(set(self.triggers)) != len(self.triggers):
			raise ValueError('actions and triggers must be unique')
		return self

class ActorCondition(ConditionPlugin):
	name = 'actor_condition'
	slot = 'guard'
	config_schema = ActorConditionConfig
	allowed_roots = frozenset({'key', 'tags', 'attributes'})
	accepts_partial = True

	@property
	def uses_model(self):
		return False

	def check_condition(self):
		self.validate_rule(self.config.rule)

	def decide(self, call):
		if call.action.primitive not in self.config.actions or call.action.trigger not in self.config.triggers:
			return Decision(value=True)
		matched, answers = self.decide_condition(call, self.values(call))
		if matched:
			return Decision(value=True, ai_answers=answers)
		return Decision(value=Rejection(plugin=self.name, code='actor.condition', reason='操作人不满足动作条件'),
			ai_answers=answers)

	@staticmethod
	def values(call):
		actor = call.ctx.actor
		return {'key': actor.key, 'tags': sorted(actor.tags), 'attributes': actor.attributes}

PRESET_PLUGINS = (
	TagEligibility, HoldingLimit, ReleaseCooldown, SchemaForm, ResultMap, SingleTask,
	FollowDeadline, FIFO, PriorityAging, EmitEvents,
	ConditionEntry, ConditionOutcome, ConditionReopen, ActorCondition,
)
