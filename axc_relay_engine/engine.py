from copy import deepcopy
from types import MappingProxyType

from pydantic import ValidationError

from axc_relay_engine.definitions import FlowDefinition
from axc_relay_engine.errors import FlowConfigError

class LoadedFlow:
	def __init__(self, definition, registry):
		self.definition = definition
		self.stages = {stage.key: stage for stage in definition.stages}
		self.queues = {queue.key: queue for queue in definition.queues}
		self.plugins = {}
		self.bind_scope('', definition, registry)
		self.bind_one('', 'entry', definition.entry, registry)
		if definition.merge != 'none':
			self.bind_one('', 'merge', definition.merge, registry)
		for key, spec in definition.sources.items():
			self.bind_one(key, 'intake', spec, registry)
		for stage in definition.stages:
			self.bind_scope(stage.key, stage, registry)
			for slot, spec in (('stage_tasks', stage.tasks), ('form', stage.form), ('outcome', stage.outcome)):
				self.bind_one(stage.key, slot, spec, registry)
			if stage.completion:
				self.bind_one(stage.key, 'completion', stage.completion, registry)
		for queue in definition.queues:
			self.bind_scope(queue.key, queue, registry)
			for slot in ('eligibility', 'order', 'assign', 'reopen'):
				spec = getattr(queue, slot)
				if spec:
					self.bind_one(queue.key, slot, spec, registry)

	def bind_one(self, scope, slot, spec, registry):
		self.plugins[scope, slot] = (registry.bind(spec, slot),)

	def bind_scope(self, scope, definition, registry):
		for slot, specs in (('guard', definition.guards), ('timer', definition.timers), ('effect', definition.effects)):
			self.plugins[scope, slot] = tuple(registry.bind(spec, slot) for spec in specs)

	def one(self, scope, slot):
		return self.plugins[scope, slot][0]

	def chain(self, slot, stage=None, queue=None):
		return tuple(plugin for scope in ('', stage, queue) if scope is not None
			for plugin in self.plugins.get((scope, slot), ()))

	def multiple(self, stage):
		return self.one(stage, 'stage_tasks').multiple_tasks

	def timer_keys(self):
		return tuple(key for (scope, slot), plugins in self.plugins.items() if slot == 'timer'
			for plugin in plugins for key in plugin.timer_keys())

class Engine:
	def __init__(self, plugin_registry):
		self.plugin_registry = plugin_registry

	def load_flows(self, definitions):
		from axc_relay_engine.flow import FlowSet
		try:
			parsed = [FlowDefinition.model_validate(deepcopy(value), strict=True) for value in definitions]
		except ValidationError as error:
			raise FlowConfigError(str(error)) from error
		if len({flow.flow_key for flow in parsed}) != len(parsed):
			raise FlowConfigError('Duplicate flow_key')
		sources = [key for flow in parsed for key in flow.sources]
		if len(sources) != len(set(sources)):
			raise FlowConfigError('source keys must be unique across flows')
		for flow in parsed:
			self.validate_keys(flow)
		flows = {flow.flow_key: LoadedFlow(flow, self.plugin_registry) for flow in parsed}
		for flow in flows.values():
			self.validate_flow(flow, flows)
		return FlowSet(MappingProxyType(flows))

	def validate_flows(self, definitions):
		try:
			self.load_flows(definitions)
		except FlowConfigError as error:
			return (str(error),)
		return ()

	@staticmethod
	def validate_keys(flow):
		keys = [stage.key for stage in flow.stages] + [queue.key for queue in flow.queues] + list(flow.sources)
		if not flow.stages or any(not key for key in keys) or len(keys) != len(set(keys)):
			raise FlowConfigError('Stage, queue and source keys must be nonempty and distinct within a flow')
		if len(flow.outcomes) != len(set(flow.outcomes)):
			raise FlowConfigError('Duplicate outcomes')

	def validate_flow(self, flow, flows):
		keys = flow.timer_keys()
		if len(keys) != len(set(keys)):
			raise FlowConfigError('Timer keys must be unique within a flow')
		for (scope, slot), plugins in flow.plugins.items():
			for plugin in plugins:
				for target in plugin.targets():
					self.validate_target(flow, flows, target)
					if slot in ('outcome', 'reopen', 'timer') and target.flow and target.flow != flow.definition.flow_key:
						if set(keys) & set(flows[target.flow].timer_keys()):
							raise FlowConfigError('Timer keys must be unique across cross-flow targets')
				if set(plugin.outcomes()) - set(flow.definition.outcomes):
					raise FlowConfigError(f'{plugin.name} references undeclared outcomes')
				if slot == 'reopen':
					self.validate_rescue(flow, flows, plugin, scope)
		for stage in flow.stages.values():
			self.validate_stage(flow, stage)
		for queue in flow.queues.values():
			if (queue.kind == 'reopen') != (queue.reopen is not None):
				raise FlowConfigError('Only reopen queues require a reopen plugin')
			if queue.claim == 'assign_only' and queue.assign is None:
				raise FlowConfigError('assign_only requires an assign plugin')
		for action in flow.definition.actions.values():
			if isinstance(action, str):
				continue
			if action.outcome is not None and action.primitive != 'close':
				raise FlowConfigError('Only close actions may declare an outcome')
			if action.outcome is not None and action.outcome not in flow.definition.outcomes:
				raise FlowConfigError('Action references undeclared outcome')

	@staticmethod
	def validate_target(flow, flows, target):
		key = target.flow or flow.definition.flow_key
		if key not in flows or target.stage not in flows[key].stages:
			raise FlowConfigError(f'Unknown target: {key}/{target.stage}')

	def validate_stage(self, flow, stage):
		tasks = flow.one(stage.key, 'stage_tasks')
		form = flow.one(stage.key, 'form')
		outcome = flow.one(stage.key, 'outcome')
		if not tasks.multiple_tasks and outcome.results() and set(form.results()) - set(outcome.results()):
			raise FlowConfigError('Outcome mapping is missing form results')
		if tasks.multiple_tasks != (stage.completion is not None):
			raise FlowConfigError('Exactly multi-task stages require completion')
		if tasks.multiple_tasks and 'release' in flow.one(stage.key, 'outcome').followups():
			raise FlowConfigError('Multi-task outcome cannot release')
		for key in tasks.queues():
			if key not in flow.queues or flow.queues[key].kind != 'task':
				raise FlowConfigError(f'Invalid task queue: {key}')
			plugins = flow.chain('timer', stage.key, key)
			keys = [timer for plugin in plugins for timer in plugin.timer_keys()]
			if len(keys) != len(set(keys)):
				raise FlowConfigError('Overlapping timer producers')
			if flow.queues[key].claim == 'pick_next':
				self.check_sync((tasks,) + self.claim_plugins(flow, stage.key, key))

	@staticmethod
	def claim_plugins(flow, stage, queue):
		plugins = flow.chain('timer', stage, queue) + flow.chain('effect', stage, queue)
		return plugins + (flow.one(queue, 'eligibility'), flow.one(queue, 'order'))

	def validate_rescue(self, flow, flows, plugin, scope):
		queue = flow.queues[scope]
		if queue.claim == 'pick_next':
			self.check_sync((plugin,))
		for target in plugin.targets():
			destination = flows[target.flow or flow.definition.flow_key]
			tasks = destination.one(target.stage, 'stage_tasks')
			if tasks.multiple_tasks:
				raise FlowConfigError('Reopen queues require a single-task target')
			if queue.claim == 'pick_next':
				self.check_sync((plugin, tasks) + self.claim_plugins(flow, target.stage, scope))
				for key in tasks.queues():
					self.check_sync(self.claim_plugins(destination, target.stage, key))

	@staticmethod
	def check_sync(plugins):
		if any(plugin.uses_model for plugin in plugins):
			raise FlowConfigError('pick_next path cannot use models')
