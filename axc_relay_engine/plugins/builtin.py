from datetime import timedelta
from math import isfinite
from typing import Literal

from pydantic import Field, RootModel, ConfigDict, model_validator

from axc_relay_engine.contracts import (
	Contract, Decision, Effect, FormDecision, HostData, Outcome, Rejection, Target, TaskSpec, TimerAction, TimerCommand,
)
from axc_relay_engine.errors import InputContractError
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

class ResultConfig(RootModel[dict[str, Literal['stay', 'release'] | Destination]]):
	model_config = ConfigDict(strict=True, frozen=True)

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
		value = self.config.root[call.action.result_key]
		if isinstance(value, str):
			result = Outcome(primitive=value)
		elif value.move:
			result = Outcome(primitive='move', target=value.move)
		else:
			result = Outcome(primitive='close', outcome=value.close)
		return Decision(value=result, rule_ref=call.action.result_key)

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

PRESET_PLUGINS = (
	TagEligibility, HoldingLimit, ReleaseCooldown, SchemaForm, ResultMap, SingleTask,
	FollowDeadline, FIFO, PriorityAging, EmitEvents,
)
