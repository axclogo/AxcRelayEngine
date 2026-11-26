from axc_relay_engine.contracts import ActionResult, ItemPatch, PluginCall, Rejection, Target, WorkItem
from axc_relay_engine.errors import FlowConfigError, InputContractError, PluginContractError
from axc_relay_engine.preconditions import check_action, check_owner, rejected
from axc_relay_engine.runtime import Calls
from axc_relay_engine.state import changed, check_item, find_task, make_tasks, record, replace_task
from axc_relay_engine.timing import apply_commands, cancellations

class Execution:
	def __init__(self, flow_set, ctx, request, item):
		self.flow_set, self.ctx, self.request, self.item = flow_set, ctx, request, item
		self.original = item
		self.calls = Calls()
		self.records, self.facts = [], []
		self.rejection = None
		self.steps = 0
		self.guard_queue = None
		self.rescue_claim = False

	@property
	def flow(self):
		return self.flow_set._flows[self.item.flow_key if self.item else self.request.flow_key]

	def call(self, action=None, before=None, data=None):
		return PluginCall(item=self.item, before=before, task=find_task(self.item, action.task_key) if action else None,
			action=action, ctx=self.ctx, data=data, records=tuple(self.records))

	def run(self, action, pickup=False):
		self.execute(action, pickup)
		return self.finish()

	def execute(self, action, pickup=False):
		self.steps += 1
		if self.steps > 2:
			raise FlowConfigError('Derived primitive chain exceeds 2')
		self.rejection = check_action(self.item, action, self.ctx, self.flow, pickup)
		if self.rejection:
			return
		if action.primitive == 'timer_fire':
			self.fire(action)
			return
		action = self.prepare(action)
		if self.rejection or self.calls.requests:
			return
		self.rescue_claim = pickup == 'rescue'
		queue = self.guard_queue
		self.guards(action, queue)
		self.guard_queue = None
		if self.rejection:
			return
		before, source = self.item, self.flow
		self.mutate(action)
		if self.calls.requests:
			return
		if action.primitive == 'submit':
			self.after_submit(action)
		self.facts.append((source, before, self.item, action, queue))

	def prepare(self, action):
		primitive, flow = action.primitive, self.flow
		if primitive == 'create':
			stage = self.calls.invoke(flow.one('', 'entry'), self.call(action, data=self.request.attributes))
			if self.calls.requests:
				return action
			if stage is None:
				self.rejection = rejected('entry.unmatched', '入口条件未命中')
				return action
			self.flow_set.check_entry(flow, stage)
			action = changed(action, target=Target(stage=stage))
		elif primitive == 'assign':
			task = find_task(self.item, action.task_key)
			value = self.calls.invoke(flow.one(task.queue_key, 'assign'), self.call(action))
			if isinstance(value, Rejection):
				self.rejection = value
			else:
				action = changed(action, recipient=value)
				self.rejection = check_owner(self.item, task.task_key, value)
		elif primitive == 'submit':
			value = self.calls.invoke(flow.one(self.item.stage_key, 'form'), self.call(action))
			if isinstance(value, Rejection):
				self.rejection = value
			elif value:
				action = changed(action, result_key=value.result_key, form_values=value.form_values)
		if action.target:
			self.flow_set.target(flow, action.target)
		if primitive == 'close' and action.outcome not in flow.definition.outcomes:
			raise InputContractError('close requires a declared outcome')
		return action

	def guards(self, action, queue=None, partial=False):
		task = find_task(self.item, action.task_key)
		queue = queue or (task.queue_key if task else None)
		stage = self.item.stage_key if self.item else (action.target.stage if action.target else None)
		if action.primitive == 'claim' and not self.rescue_claim:
			tags = self.calls.invoke(self.flow.one(queue, 'eligibility'), self.call(action))
			if tags is not None and not tags.issubset(self.ctx.actor.tags):
				self.rejection = rejected('queue.eligibility', '操作人不具备队列资格标签')
		for plugin in self.flow.chain('guard', stage, queue):
			if partial and not plugin.accepts_partial:
				continue
			if self.rejection:
				return
			value = self.calls.invoke(plugin, self.call(action))
			if isinstance(value, Rejection):
				self.rejection = value
			elif value is False:
				raise PluginContractError('A rejecting guard must supply a Rejection')

	def mutate(self, action):
		before = self.item
		primitive = action.primitive
		if primitive == 'create':
			self.item = WorkItem(item_id=self.request.item_id, flow_key=self.request.flow_key,
				stage_key=action.target.stage, status='open', attributes=self.request.attributes)
			self.enter(action.target)
		elif primitive in ('move', 'reopen'):
			self.cancel_group(action)
			counters = dict(self.item.counters)
			if primitive == 'reopen':
				counters['reopen'] = counters.get('reopen', 0) + 1
			self.item = changed(self.item, status='open', outcome=None, closed_at=None, counters=counters)
			self.enter(action.target)
		elif primitive == 'close':
			self.cancel_group(action)
			self.item = changed(self.item, status='closed', outcome=action.outcome, closed_at=self.ctx.now, timers=())
		else:
			self.mutate_task(action)
		self.records.append(record(before, self.item, action, self.ctx, self.calls.evidence))
		if primitive in ('create', 'move', 'reopen') and not self.calls.requests:
			for task in self.item.tasks:
				self.records.append(record(before, self.item, changed(action, task_key=task.task_key),
					self.ctx, self.calls.evidence))

	def enter(self, target):
		flow, stage = self.flow_set.target(self.flow, target)
		self.item = changed(self.item, flow_key=flow.definition.flow_key, stage_key=stage.key)
		plugin = flow.one(stage.key, 'stage_tasks')
		specs = self.calls.invoke(plugin, self.call())
		if specs is None:
			return
		if not specs or (not plugin.multiple_tasks and len(specs) != 1):
			raise PluginContractError('stage_tasks returned an invalid task count')
		if any(spec.queue not in plugin.queues() for spec in specs):
			raise PluginContractError('stage_tasks returned an undeclared queue')
		self.item = changed(self.item, tasks=make_tasks(self.item, specs, self.ctx.now))

	def cancel_group(self, action):
		for task in self.item.tasks:
			before = self.item
			status = 'cancelled' if task.status in ('waiting', 'owned') else task.status
			updated = changed(task, timers=(), status=status, owner=None if status == 'cancelled' else task.owner)
			self.item = replace_task(self.item, updated)
			if updated.status != task.status:
				self.records.append(record(before, self.item, changed(action, task_key=task.task_key),
					self.ctx, self.calls.evidence))

	def mutate_task(self, action):
		task = find_task(self.item, action.task_key)
		if action.primitive in ('claim', 'assign'):
			task = changed(task, status='owned', owner=action.recipient or self.ctx.actor.key)
		elif action.primitive == 'release':
			counters = dict(self.item.counters)
			counters['release'] = counters.get('release', 0) + 1
			self.item = changed(self.item, counters=counters)
			task = changed(task, status='waiting', owner=None, timers=(), enqueued_at=self.ctx.now,
				last_released_by=task.owner, last_released_at=self.ctx.now)
		elif action.primitive == 'submit':
			task = changed(task, status='done', result_key=action.result_key, form_values=action.form_values, timers=())
		self.item = replace_task(self.item, task)

	def after_submit(self, action):
		flow, stage = self.flow, self.item.stage_key
		if flow.multiple(stage):
			completion = self.calls.invoke(flow.one(stage, 'completion'), self.call(action))
			if completion is None or not completion.complete:
				return
			if completion.result_key is None:
				raise PluginContractError('Completed task groups require a result key')
			action = changed(action, result_key=completion.result_key)
		plugin = flow.one(stage, 'outcome')
		outcome = self.calls.invoke(plugin, self.call(action))
		if outcome is None:
			return
		if outcome.primitive == 'stay':
			if not flow.multiple(stage):
				self.stay(action)
			return
		if flow.multiple(stage) and outcome.primitive == 'release':
			raise PluginContractError('Multi-task outcomes cannot release')
		if outcome.outcome and outcome.outcome not in flow.definition.outcomes:
			raise PluginContractError('outcome returned an undeclared outcome')
		if outcome.target and outcome.target not in plugin.targets():
			raise PluginContractError('outcome returned an undeclared target')
		self.execute(self.flow_set.derived_action(flow, outcome.primitive, target=outcome.target,
			outcome=outcome.outcome, task_key=action.task_key, result_key=action.result_key,
			form_values=action.form_values))

	def stay(self, action):
		before = self.item
		owner = find_task(self.item, action.task_key).owner
		self.enter(Target(stage=self.item.stage_key))
		if self.calls.requests:
			return
		task = changed(self.item.tasks[0], status='owned', owner=owner)
		self.item = replace_task(self.item, task)
		self.records.append(record(before, self.item, changed(action, task_key=task.task_key),
			self.ctx, self.calls.evidence))

	def fire(self, action):
		action = changed(action, trigger='timer')
		target = find_task(self.item, action.task_key) if action.task_key else self.item
		timers = target.timers if target else ()
		timer = next((timer for timer in timers if timer.timer_key == self.request.timer_key), None)
		if timer is None or timer.due_at is None or timer.due_at != self.request.due_at or timer.due_at > self.ctx.now:
			self.rejection = rejected('timer.stale', '计时回调已失效或尚未到期')
			return
		self.guards(action)
		if self.rejection:
			return
		before = self.item
		target = changed(target, timers=tuple(value for value in target.timers if value.timer_key != timer.timer_key))
		self.item = replace_task(self.item, target) if action.task_key else target
		self.records.append(record(before, self.item, action, self.ctx, self.calls.evidence))
		derived = self.flow_set.derived_action(self.flow, timer.action.primitive, target=timer.action.target,
			outcome=timer.action.outcome, task_key=action.task_key, result_key=timer.action.result_key,
			form_values=timer.action.form_values)
		source = self.flow
		self.execute(changed(derived, trigger='timer'))
		self.facts.append((source, before, self.item, action, None))

	def finish(self):
		if self.rejection:
			return ActionResult(decision='rejected', rejection=self.rejection)
		if self.calls.requests:
			return ActionResult(decision='pending', model_requests=tuple(self.calls.requests.values()))
		commands = self.run_chains('timer')
		if not self.calls.requests:
			self.item = apply_commands(self.item, commands, self.ctx.now)
		projection = self.flow_set._project(self.item, self.ctx, self.calls)
		self.records = [changed(value, decided_by=tuple(self.calls.evidence)) for value in self.records]
		effects = self.run_chains('effect')
		if self.calls.requests:
			return ActionResult(decision='pending', model_requests=tuple(self.calls.requests.values()))
		check_item(self.item, self.flow_set._flows, PluginContractError)
		records = tuple(changed(value, decided_by=tuple(self.calls.evidence)) for value in self.records)
		return ActionResult(decision='accepted', patch=ItemPatch(item=self.item), records=records,
			timers=self.timer_output(commands), effects=tuple(effects), candidates=projection)

	def timer_output(self, commands):
		replaced = {command.timer_key for command in commands}
		cancelled = tuple(command for command in cancellations(self.original, self.item)
			if command.timer_key not in replaced)
		return cancelled + tuple(commands)

	def fact_plugins(self, fact, slot):
		flow, before, after, action, queue = fact
		task = find_task(before, action.task_key) or find_task(after, action.task_key)
		stage = before.stage_key if before else after.stage_key
		plugins = list(flow.chain(slot, stage, queue or (task.queue_key if task else None)))
		if before and (before.flow_key, before.stage_key) != (after.flow_key, after.stage_key):
			destination = self.flow_set._flows[after.flow_key]
			plugins.extend(destination.chain(slot, after.stage_key))
		return tuple(dict.fromkeys(plugins))

	def run_chains(self, slot):
		values = []
		for fact in self.facts:
			flow, before, after, action, queue = fact
			for plugin in self.fact_plugins(fact, slot):
				value = self.calls.invoke(plugin, self.call(action, before))
				if value is not None:
					if slot == 'timer':
						self.check_timer_decision(plugin, value)
					values.extend(value)
		return values

	def check_timer_decision(self, plugin, commands):
		for command in commands:
			if command.timer_key not in plugin.timer_keys():
				raise PluginContractError('Timer plugin returned an undeclared timer key')
			if command.action is None:
				continue
			if command.action.primitive in ('claim', 'assign', 'release', 'submit') and command.task_key is None:
				raise PluginContractError('Task-action timers require a task')
			if command.action.target and command.action.target not in plugin.targets():
				raise PluginContractError('Timer returned an undeclared target')
			if command.action.outcome and command.action.outcome not in self.flow.definition.outcomes:
				raise PluginContractError('Timer returned an undeclared outcome')
