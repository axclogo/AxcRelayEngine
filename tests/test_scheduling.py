import unittest

from axc_relay_engine import (
	Completion, Contract, Decision, EmptyConfig, FlowConfigError, Outcome, Plugin, Request, Target, TaskSpec,
	TimerAction,
)
from axc_relay_engine.state import changed
from axc_relay_engine.testing import act, create, ctx, definition, engine, loaded, spec

class GroupConfig(Contract):
	queue: str
	count: int

class HostGroup(Plugin):
	name = 'host_group'
	slot = 'stage_tasks'
	config_schema = GroupConfig
	multiple_tasks = True

	def queues(self):
		return (self.config.queue,)

	def decide(self, call):
		return Decision(value=tuple(TaskSpec(queue=self.config.queue) for _ in range(self.config.count)))

class HostCompletion(Plugin):
	name = 'host_completion'
	slot = 'completion'
	config_schema = EmptyConfig

	def decide(self, call):
		votes = [task for task in call.item.tasks if task.status == 'done']
		return Decision(value=Completion(complete=len(votes) >= 2, result_key='approved' if len(votes) >= 2 else None))

class HostOutcome(Plugin):
	name = 'host_outcome'
	slot = 'outcome'
	config_schema = EmptyConfig

	def targets(self):
		return (Target(stage='sales'),)

	def decide(self, call):
		assert call.action.result_key == 'approved'
		assert len([task for task in call.item.tasks if task.status == 'done']) == 2
		return Decision(value=Outcome(primitive='move', target=Target(stage='sales')))

class GroupTests(unittest.TestCase):
	def config(self):
		config = definition()
		config['queues'] = config['queues'][:2]
		config['timers'] = []
		stage = config['stages'][0]
		stage['tasks'] = spec('host_group', queue='nurture_pool', count=3)
		stage['completion'] = spec('host_completion')
		stage['outcome'] = spec('host_outcome')
		return config

	def test_group_completion_before_one_outcome(self):
		flows = loaded(HostGroup, HostCompletion, HostOutcome, config=self.config())
		item = create(flows).patch.item
		first, second = item.tasks[:2]
		item = act(flows, item, 'claim', task_key=first.task_key).patch.item
		denied = act(flows, item, 'claim', task_key=second.task_key)
		self.assertEqual(denied.rejection.code, 'task.duplicate_owner')
		result = act(flows, item, 'submit', task_key=first.task_key, result_key='继续')
		self.assertEqual(result.patch.item.stage_key, 'nurture')
		self.assertEqual(result.patch.item.tasks[0].status, 'done')
		self.assertNotIn('host_outcome', [e.plugin for e in result.records[0].decided_by])
		item = result.patch.item
		self.assertEqual(act(flows, item, 'claim', task_key=second.task_key).rejection.code, 'task.duplicate_owner')
		item = act(flows, item, 'claim', ctx('bob'), task_key=second.task_key).patch.item
		result = act(flows, item, 'submit', ctx('bob'), task_key=second.task_key, result_key='继续')
		self.assertEqual(result.patch.item.stage_key, 'sales')
		self.assertEqual(sum(e.plugin == 'host_outcome' for e in result.records[0].decided_by), 1)
		self.assertTrue(any(r.to_task_status == 'cancelled' for r in result.records))

	def test_multitask_release_and_missing_completion_rejected(self):
		config = self.config()
		config['stages'][0]['outcome'] = {'plugin': 'result_map', 'config': {'approved': 'release'}}
		with self.assertRaises(FlowConfigError):
			engine(HostGroup, HostCompletion).load_flows([config])
		config = self.config()
		del config['stages'][0]['completion']
		with self.assertRaises(FlowConfigError):
			engine(HostGroup, HostOutcome).load_flows([config])

	def test_chain_limit(self):
		flows = loaded()
		item = act(flows, create(flows).patch.item, 'claim').patch.item
		task = item.tasks[0]
		timer = changed(task.timers[0], action=TimerAction(primitive='submit', result_key='废弃'))
		item = changed(item, tasks=(changed(task, timers=(timer,)),))
		request = Request(action='timer_fire', task_key=task.task_key,
			timer_key=timer.timer_key, due_at=timer.due_at)
		with self.assertRaises(FlowConfigError):
			flows.act(item, request, ctx(now=timer.due_at))
