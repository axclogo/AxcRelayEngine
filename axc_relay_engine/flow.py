from typing import get_args

from pydantic import ValidationError

from axc_relay_engine.contracts import (
	Action, ActionResult, Candidate, EngineContext, EntryMatch, IntakePlan, PickCandidate,
	PluginCall, Primitive, Request, WorkItem,
)
from axc_relay_engine.errors import FlowConfigError, InputContractError, PluginContractError
from axc_relay_engine.execution import Execution
from axc_relay_engine.preconditions import check_action, rejected
from axc_relay_engine.runtime import Calls
from axc_relay_engine.state import check_item, find_task, find_timer

class FlowSet:
	__slots__ = ('_flows',)

	def __init__(self, flows):
		object.__setattr__(self, '_flows', flows)

	def __setattr__(self, name, value):
		raise AttributeError('FlowSet is immutable; reload the complete collection')

	@property
	def definitions(self):
		return tuple(flow.definition.model_copy(deep=True) for flow in self._flows.values())

	def target(self, flow, target):
		key = target.flow if target.flow is not None else flow.definition.flow_key
		if key not in self._flows or target.stage not in self._flows[key].stages:
			raise InputContractError(f'Unknown target: {key}/{target.stage}')
		return self._flows[key], self._flows[key].stages[target.stage]

	def act(self, item, request, ctx):
		item, request, ctx = self.inputs(item, request, ctx)
		flow = self._flows[item.flow_key if item else request.flow_key]
		action = self.action(flow, request)
		self.check_request(request, action)
		return Execution(self, ctx, request, item).run(action)

	def inputs(self, item, request, ctx):
		try:
			request = Request.model_validate(request, strict=True)
			ctx = EngineContext.model_validate(ctx, strict=True)
			item = WorkItem.model_validate(item, strict=True) if item is not None else None
		except ValidationError as error:
			raise InputContractError(str(error)) from error
		if item:
			check_item(item, self._flows)
		elif request.flow_key not in self._flows:
			raise InputContractError('A new item requires an existing flow_key')
		return item, request, ctx

	@staticmethod
	def action(flow, request):
		definition = flow.definition.actions.get(request.action, request.action)
		primitive = definition if isinstance(definition, str) else definition.primitive
		if primitive not in get_args(Primitive):
			raise InputContractError(f'Unknown action: {request.action}')
		outcome = request.outcome
		if not isinstance(definition, str) and definition.outcome is not None:
			if outcome is not None and outcome != definition.outcome:
				raise InputContractError('Request contradicts the configured action outcome')
			outcome = definition.outcome
		return Action(primitive=primitive, display_action=request.action, task_key=request.task_key,
			target=request.target, outcome=outcome, result_key=request.result_key, form_values=request.form_values)

	@staticmethod
	def check_request(request, action, rescue=False):
		primitive = action.primitive
		if primitive == 'create' and (not request.item_id or not request.flow_key):
			raise InputContractError('create requires item_id and flow_key')
		if primitive != 'create' and (request.item_id is not None or request.flow_key is not None or request.attributes):
			raise InputContractError('Only create may supply item_id, flow_key and attributes')
		if (primitive == 'move' or (primitive == 'reopen' and not rescue)) != (action.target is not None):
			raise InputContractError('Only move and explicit reopen require a target')
		if (primitive == 'close') != (action.outcome is not None):
			raise InputContractError('Only close requires an outcome')
		if primitive in ('claim', 'assign', 'release', 'submit') and action.task_key is None:
			raise InputContractError(f'{primitive} requires task_key')
		if primitive not in ('claim', 'assign', 'release', 'submit', 'timer_fire') and action.task_key is not None:
			raise InputContractError('Only task actions may supply task_key')
		if primitive == 'submit' and action.result_key is None:
			raise InputContractError('submit requires result_key')
		if primitive != 'submit' and (action.result_key is not None or action.form_values):
			raise InputContractError('Only submit may supply result_key and form_values')
		if primitive == 'timer_fire' and (not request.timer_key or request.due_at is None):
			raise InputContractError('timer_fire requires timer_key and due_at')
		if primitive != 'timer_fire' and (request.timer_key is not None or request.due_at is not None):
			raise InputContractError('Only timer_fire may supply timer_key and due_at')

	def route_entry(self, flow_keys, input, ctx):
		ctx = self.parse(EngineContext, ctx)
		calls = Calls()
		for key in flow_keys:
			if key not in self._flows:
				raise InputContractError(f'Unknown flow: {key}')
			stage = calls.invoke(self._flows[key].one('', 'entry'), PluginCall(data=input, ctx=ctx))
			if stage is not None:
				self.check_entry(self._flows[key], stage)
				return EntryMatch(flow_key=key, stage_key=stage)
		return None

	@staticmethod
	def check_entry(flow, stage):
		key = flow.definition.flow_key
		declared = {target.stage for target in flow.one('', 'entry').targets() if target.flow in (None, key)}
		if stage not in declared or stage not in flow.stages:
			raise PluginContractError('entry returned an undeclared stage')

	def project(self, item, ctx=None):
		item = self.parse(WorkItem, item)
		ctx = self.parse(EngineContext, ctx) if ctx is not None else None
		check_item(item, self._flows)
		return self._project(item, ctx, Calls())

	def _project(self, item, ctx, calls):
		flow = self._flows[item.flow_key]
		candidates = []
		if item.status == 'open':
			for task in item.tasks:
				if task.status == 'waiting':
					call = PluginCall(item=item, task=task, ctx=ctx)
					candidates.append(self._candidate(flow, flow.queues[task.queue_key], call, calls))
		else:
			for queue in flow.queues.values():
				if queue.kind != 'reopen':
					continue
				plugin = flow.one(queue.key, 'reopen')
				target = calls.invoke(plugin, PluginCall(item=item, ctx=ctx))
				if target is not None:
					self.check_reopen_target(plugin, target)
					candidates.append(self._candidate(flow, queue, PluginCall(item=item, ctx=ctx), calls))
		return tuple(candidates)

	@staticmethod
	def _candidate(flow, queue, call, calls):
		item, task = call.item, call.task
		tags = calls.invoke(flow.one(queue.key, 'eligibility'), call)
		rank = calls.invoke(flow.one(queue.key, 'order'), call)
		return Candidate(kind=queue.kind, item_id=item.item_id,
			task_key=task.task_key if task else None, queue_key=queue.key, rank=rank, eligibility_tags=tags)

	def pick_next(self, candidates, ctx):
		ctx = self.parse(EngineContext, ctx)
		for entry in candidates:
			try:
				entry = PickCandidate.model_validate(entry, strict=True)
			except ValidationError as error:
				raise InputContractError(str(error)) from error
			candidate, item = entry.candidate, entry.item
			check_item(item, self._flows)
			if candidate.item_id != item.item_id:
				raise InputContractError('Candidate does not identify its item')
			flow = self._flows[item.flow_key]
			if candidate.queue_key not in flow.queues:
				raise InputContractError('Unknown candidate queue')
			queue = flow.queues[candidate.queue_key]
			if queue.claim != 'pick_next' or queue.kind != candidate.kind:
				continue
			if candidate.kind == 'reopen':
				result = self.pick_reopen(entry, ctx)
			else:
				task = find_task(item, candidate.task_key)
				if task is None or task.queue_key != candidate.queue_key:
					continue
				request = Request(action='claim', task_key=task.task_key)
				action = Action(primitive='claim', display_action='claim', task_key=task.task_key)
				result = Execution(self, ctx, request, item).run(action, pickup=True)
			if result.decision == 'accepted':
				return result
		return ActionResult(decision='rejected', rejection=rejected('queue.exhausted', '本批候选均不可领取'))

	def pick_reopen(self, entry, ctx):
		item, candidate = entry.item, entry.candidate
		request = Request(action='reopen')
		execution = Execution(self, ctx, request, item)
		if item.status != 'closed':
			return ActionResult(decision='rejected', rejection=rejected('item.open', '工作项尚未关闭'))
		flow = self._flows[item.flow_key]
		plugin = flow.one(candidate.queue_key, 'reopen')
		target = execution.calls.invoke(plugin, PluginCall(item=item, ctx=ctx))
		if target is None:
			return ActionResult(decision='rejected', rejection=rejected('reopen.unmatched', '不属于挽回池'))
		self.check_reopen_target(plugin, target)
		action = self.derived_action(flow, 'reopen', target=target)
		tags = execution.calls.invoke(flow.one(candidate.queue_key, 'eligibility'), PluginCall(item=item, ctx=ctx))
		if not tags.issubset(ctx.actor.tags):
			return ActionResult(decision='rejected', rejection=rejected('queue.eligibility', '不具备挽回资格'))
		execution.guard_queue = candidate.queue_key
		execution.execute(action)
		if not execution.rejection:
			task = execution.item.tasks[0]
			execution.execute(self.derived_action(execution.flow, 'claim', task_key=task.task_key), pickup='rescue')
		return execution.finish()

	@staticmethod
	def derived_action(flow, primitive, **fields):
		for name, definition in flow.definition.actions.items():
			kind = definition if isinstance(definition, str) else definition.primitive
			outcome = None if isinstance(definition, str) else definition.outcome
			if kind == primitive and outcome == fields.get('outcome'):
				return Action(primitive=primitive, display_action=name, trigger='derived', **fields)
		return Action(primitive=primitive, display_action=primitive, trigger='derived', **fields)

	@staticmethod
	def check_reopen_target(plugin, target):
		if target not in plugin.targets():
			raise PluginContractError('reopen returned an undeclared target')

	def available_actions(self, item, ctx, requests=None):
		item = self.parse(WorkItem, item)
		ctx = self.parse(EngineContext, ctx)
		check_item(item, self._flows)
		flow = self._flows[item.flow_key]
		precise = requests is not None
		requests = requests if precise else self.action_requests(flow, item)
		available = []
		for request in requests:
			request = self.parse(Request, request)
			action = self.action(flow, request)
			if precise:
				self.check_request(request, action)
			if check_action(item, action, ctx, flow):
				continue
			execution = Execution(self, ctx, request, item)
			if precise or action.primitive == 'assign':
				action = execution.prepare(action)
			if not execution.rejection:
				partial = not precise and action.primitive in ('submit', 'move', 'reopen')
				execution.guards(action, partial=partial)
				if not execution.rejection:
					available.append(request)
		return tuple(available)

	@staticmethod
	def action_requests(flow, item):
		requests = []
		for name, definition in flow.definition.actions.items():
			primitive = definition if isinstance(definition, str) else definition.primitive
			if primitive in ('create', 'timer_fire'):
				continue
			tasks = item.tasks if primitive in ('claim', 'assign', 'release', 'submit') else (None,)
			requests.extend(Request(action=name, task_key=task.task_key if task else None) for task in tasks)
		return requests

	def required_host_data(self, item_or_candidate, request):
		request = self.parse(Request, request)
		item = item_or_candidate
		candidate = item if isinstance(item, Candidate) else None
		if isinstance(item, PickCandidate):
			entry = self.parse(PickCandidate, item)
			item, candidate = entry.item, entry.candidate
		if isinstance(item, Candidate):
			item = self.parse(Candidate, item)
			pending = self.candidate_scopes(item)
			key = pending[0][0]
		else:
			if item is not None:
				item = self.parse(WorkItem, item)
				check_item(item, self._flows)
			key = item.flow_key if item else request.flow_key
			pending = [(key, item.stage_key if item else '')]
		if key not in self._flows:
			raise InputContractError(f'Unknown flow: {key}')
		flow = self._flows[key]
		action = self.action(flow, request)
		rescue = candidate is not None and candidate.kind == 'reopen' and action.primitive == 'reopen'
		self.check_request(request, action, rescue=rescue)
		if action.primitive == 'timer_fire':
			if not isinstance(item, WorkItem):
				raise InputContractError('Timer preflight requires a work item snapshot')
			timer = find_timer(item, action.task_key, request.timer_key)
			if timer is None or timer.due_at is None or timer.due_at != request.due_at:
				return ()
			action = timer.action
		requirements = {}
		for key, stage in pending:
			for plugin in self.request_plugins(self._flows[key], stage, action, candidate):
				self.add_requirements(requirements, plugin)
		return tuple(requirements.values())

	def request_plugins(self, flow, stage, action, candidate):
		plugins = list(self.scope_plugins(flow, stage))
		if action.primitive in ('close', 'submit'):
			for queue in flow.queues.values():
				if queue.kind == 'reopen':
					plugins.extend(flow.one(queue.key, slot) for slot in ('reopen', 'eligibility', 'order'))
		if action.primitive == 'reopen' and candidate is not None and candidate.kind == 'reopen':
			queue = flow.queues.get(candidate.queue_key)
			if queue is None or queue.kind != 'reopen':
				raise InputContractError('Unknown reopen candidate queue')
			plugins.extend(plugin for (scope, slot), group in flow.plugins.items()
				if scope == queue.key for plugin in group)
		for target in self.request_targets(flow, stage, action, candidate):
			destination, target_stage = self.target(flow, target)
			plugins.extend(self.scope_plugins(destination, target_stage.key))
		return tuple(plugins)

	@staticmethod
	def request_targets(flow, stage, action, candidate):
		if action.target is not None:
			return (action.target,)
		if action.primitive == 'create':
			return flow.one('', 'entry').targets()
		if action.primitive == 'submit':
			return flow.one(stage, 'outcome').targets()
		if action.primitive == 'reopen' and candidate is not None and candidate.kind == 'reopen':
			return flow.one(candidate.queue_key, 'reopen').targets()
		return ()

	def candidate_scopes(self, candidate):
		flows = [flow for flow in self._flows.values() if candidate.queue_key in flow.queues]
		if len(flows) != 1:
			raise InputContractError('An ambiguous queue requires PickCandidate with its item snapshot')
		flow = flows[0]
		stages = [stage for stage in flow.stages
			if candidate.kind == 'reopen' or candidate.queue_key in flow.one(stage, 'stage_tasks').queues()]
		return [(flow.definition.flow_key, stage) for stage in stages] or [(flow.definition.flow_key, '')]

	@staticmethod
	def scope_plugins(flow, stage):
		scopes = {'', stage}
		if stage:
			scopes.update(flow.one(stage, 'stage_tasks').queues())
		return tuple(plugin for (scope, slot), plugins in flow.plugins.items() if scope in scopes for plugin in plugins)

	@staticmethod
	def add_requirements(requirements, plugin):
		for requirement in plugin.host_data_schema:
			key = (requirement.subject, requirement.key)
			if key in requirements and requirements[key] != requirement:
				raise FlowConfigError(f'Conflicting host_data schema: {requirement.key}')
			requirements[key] = requirement

	@staticmethod
	def parse(model, value):
		try:
			return model.model_validate(value, strict=True)
		except ValidationError as error:
			raise InputContractError(str(error)) from error

	def plan_intake(self, source_key, raw_input, ctx):
		ctx = self.parse(EngineContext, ctx)
		plugins = [flow.one(source_key, 'intake') for flow in self._flows.values()
			if source_key in flow.definition.sources]
		if len(plugins) != 1:
			raise InputContractError('source_key must identify exactly one configured intake')
		calls = Calls()
		plans = calls.invoke(plugins[0], PluginCall(data=raw_input, ctx=ctx))
		return plans

	def resolve_intake(self, plan, matches, ctx):
		plan = self.parse(IntakePlan, plan)
		ctx = self.parse(EngineContext, ctx)
		if plan.flow_key not in self._flows:
			raise InputContractError(f'Unknown intake flow: {plan.flow_key}')
		flow = self._flows[plan.flow_key]
		request = Request(action='create', item_id=plan.item_id, flow_key=plan.flow_key, attributes=plan.attributes)
		execution = Execution(self, ctx, request, None)
		if flow.definition.merge != 'none':
			calls = execution.calls
			decision = calls.invoke(flow.one('', 'merge'), PluginCall(data=(plan, matches), ctx=ctx))
			if decision.decision != 'create':
				return decision
		action = Action(primitive='create', display_action='create')
		self.check_request(request, action)
		return execution.run(action)
