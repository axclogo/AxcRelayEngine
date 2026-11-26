import unittest
from datetime import timedelta
from typing import Literal

from axc_relay_engine import (
	Completion, Contract, Decision, EmptyConfig, InputContractError, NeedModel, Outcome, Plugin, PluginContractError,
	Rejection, Request, Task, TaskSpec, Target, TimerAction, TimerCommand, WorkItem,
)
from axc_relay_engine.testing import NOW, act, create, ctx, definition, loaded, spec
from tests.test_scheduling import HostCompletion, HostGroup

class ModelTasks(Plugin):
	name = 'edge_model_tasks'
	slot = 'stage_tasks'
	config_schema = EmptyConfig

	@property
	def uses_model(self):
		return True

	def queues(self):
		return ('nurture_pool',)

	def decide(self, call):
		return NeedModel(request_id='x', model='m', prompt='p', response_schema={})

class EmptyTasks(Plugin):
	name = 'edge_empty_tasks'
	slot = 'stage_tasks'
	config_schema = EmptyConfig

	def queues(self):
		return ('nurture_pool',)

	def decide(self, call):
		return Decision(value=())

class BadQueueTasks(EmptyTasks):
	name = 'edge_bad_queue_tasks'

	def decide(self, call):
		return Decision(value=(TaskSpec(queue='missing'),))

class RejectAssign(Plugin):
	name = 'edge_reject_assign'
	slot = 'assign'
	config_schema = EmptyConfig

	def decide(self, call):
		return Decision(value=Rejection(plugin=self.name, code='assign.reject', reason='no'))

class ModelForm(Plugin):
	name = 'edge_model_form'
	slot = 'form'
	config_schema = EmptyConfig

	@property
	def uses_model(self):
		return True

	def decide(self, call):
		return NeedModel(request_id='x', model='m', prompt='p', response_schema={})

class BadCompletion(Plugin):
	name = 'edge_bad_completion'
	slot = 'completion'
	config_schema = EmptyConfig

	def decide(self, call):
		return Decision(value=Completion(complete=True, result_key=None))

class StayOutcome(Plugin):
	name = 'edge_stay_outcome'
	slot = 'outcome'
	config_schema = EmptyConfig

	def decide(self, call):
		return Decision(value=Outcome(primitive='stay'))

class ReleaseOutcome(StayOutcome):
	name = 'edge_release_outcome'

	def decide(self, call):
		return Decision(value=Outcome(primitive='release'))

class BadOutcome(StayOutcome):
	name = 'edge_bad_outcome'

	def decide(self, call):
		return Decision(value=Outcome(primitive='close', outcome='missing'))

class BadTargetOutcome(StayOutcome):
	name = 'edge_bad_target_outcome'

	def decide(self, call):
		return Decision(value=Outcome(primitive='move', target=Target(stage='sales')))

class TimerBlock(Plugin):
	name = 'edge_timer_block'
	slot = 'guard'
	config_schema = EmptyConfig

	def decide(self, call):
		if call.action.primitive == 'timer_fire':
			return Decision(value=Rejection(plugin=self.name, code='timer.block', reason='blocked'))
		return Decision(value=True)

class ModeConfig(Contract):
	mode: Literal['undeclared', 'cancel', 'task', 'target', 'outcome']

class BadTimer(Plugin):
	name = 'edge_bad_timer'
	slot = 'timer'
	config_schema = ModeConfig

	def timer_keys(self):
		return () if self.config.mode == 'undeclared' else ('edge_bad',)

	def decide(self, call):
		if call.action.primitive != 'claim':
			return Decision(value=())
		due_at = call.ctx.now + timedelta(hours=1)
		mode = self.config.mode
		if mode == 'cancel':
			command = TimerCommand(operation='cancel', timer_key='edge_bad')
		elif mode == 'task':
			command = TimerCommand(operation='set', timer_key='edge_bad', due_at=due_at,
				action=TimerAction(primitive='release'))
		elif mode == 'target':
			command = TimerCommand(operation='set', timer_key='edge_bad', due_at=due_at,
				action=TimerAction(primitive='move', target=Target(stage='sales')))
		elif mode == 'outcome':
			command = TimerCommand(operation='set', timer_key='edge_bad', due_at=due_at,
				action=TimerAction(primitive='close', outcome='missing'))
		else:
			command = TimerCommand(operation='set', timer_key='edge_bad', due_at=due_at,
				action=TimerAction(primitive='release'))
		return Decision(value=(command,))

def single_config():
	config = definition()
	config['queues'] = config['queues'][:2]
	config['timers'] = []
	return config

def multi_config(completion, outcome):
	config = single_config()
	config['stages'][0]['tasks'] = spec('host_group', queue='nurture_pool', count=2)
	config['stages'][0]['completion'] = completion
	config['stages'][0]['form'] = spec('schema_form', fields=[], results=['继续'])
	config['stages'][0]['outcome'] = outcome
	return config

class ExecutionEdgeTests(unittest.TestCase):
	def test_stage_task_contract_errors(self):
		config = single_config()
		config['stages'][0]['tasks'] = spec('edge_model_tasks')
		flows = loaded(ModelTasks, config=config)
		result = flows.act(None, Request(action='create', item_id='pending', flow_key='lead_a'), ctx())
		self.assertEqual(result.decision, 'pending')
		config = single_config()
		config['stages'][0]['tasks'] = spec('edge_empty_tasks')
		flows = loaded(EmptyTasks, config=config)
		with self.assertRaises(PluginContractError):
			create(flows)
		config = single_config()
		config['stages'][0]['tasks'] = spec('edge_bad_queue_tasks')
		flows = loaded(BadQueueTasks, config=config)
		with self.assertRaises(PluginContractError):
			create(flows)

	def test_stay_pending_when_new_task_group_needs_model(self):
		config = single_config()
		config['stages'][0]['tasks'] = spec('edge_model_tasks')
		config['stages'][0]['form'] = spec('schema_form', fields=[], results=['继续'])
		config['stages'][0]['outcome'] = {'plugin': 'result_map', 'config': {'继续': 'stay'}}
		flows = loaded(ModelTasks, config=config)
		item = WorkItem(item_id='stay', flow_key='lead_a', stage_key='nurture', status='open',
			tasks=(Task(task_key='t', queue_key='nurture_pool', status='owned', owner='alice', enqueued_at=NOW),))
		result = flows.act(item, Request(action='submit', task_key='t', result_key='继续'),
			ctx('alice', tags=frozenset({'培育'})))
		self.assertEqual(result.decision, 'pending')

	def test_assign_rejection_form_pending_and_close_outcome(self):
		config = definition()
		config['queues'][0]['assign'] = spec('edge_reject_assign')
		flows = loaded(RejectAssign, config=config)
		item = create(flows).patch.item
		self.assertEqual(act(flows, item, 'assign').rejection.code, 'assign.reject')
		config = definition()
		config['stages'][0]['form'] = spec('edge_model_form')
		flows = loaded(ModelForm, config=config)
		item = act(flows, create(flows).patch.item, 'claim', ctx(tags=frozenset({'培育'}))).patch.item
		result = act(flows, item, 'submit', ctx(tags=frozenset({'培育'})), result_key='继续')
		self.assertEqual(result.decision, 'pending')
		flows = loaded()
		item = create(flows).patch.item
		with self.assertRaises(InputContractError):
			flows.act(item, Request(action='close', outcome='missing'), ctx())

	def test_multitask_completion_and_outcome_errors(self):
		config = multi_config(spec('edge_bad_completion'), {'plugin': 'result_map', 'config': {'继续': 'stay'}})
		flows = loaded(HostGroup, BadCompletion, config=config)
		item = act(flows, create(flows).patch.item, 'claim', ctx('alice')).patch.item
		with self.assertRaises(PluginContractError):
			act(flows, item, 'submit', ctx('alice'), result_key='继续')
		config = multi_config(spec('host_completion'), {'plugin': 'edge_stay_outcome'})
		flows = loaded(HostGroup, HostCompletion, StayOutcome, config=config)
		item = create(flows).patch.item
		second_key = item.tasks[1].task_key
		item = act(flows, item, 'claim', ctx('alice')).patch.item
		item = act(flows, item, 'submit', ctx('alice'), result_key='继续').patch.item
		item = act(flows, item, 'claim', ctx('bob'), task_key=second_key).patch.item
		self.assertEqual(act(flows, item, 'submit', ctx('bob'), task_key=second_key, result_key='继续').decision, 'accepted')
		config = multi_config(spec('host_completion'), {'plugin': 'edge_release_outcome'})
		flows = loaded(HostGroup, HostCompletion, ReleaseOutcome, config=config)
		item = create(flows).patch.item
		second_key = item.tasks[1].task_key
		item = act(flows, item, 'claim', ctx('alice')).patch.item
		item = act(flows, item, 'submit', ctx('alice'), result_key='继续').patch.item
		item = act(flows, item, 'claim', ctx('bob'), task_key=second_key).patch.item
		with self.assertRaises(PluginContractError):
			act(flows, item, 'submit', ctx('bob'), task_key=second_key, result_key='继续')

	def test_outcome_validation_errors(self):
		config = single_config()
		config['stages'][0]['outcome'] = {'plugin': 'edge_bad_outcome'}
		flows = loaded(BadOutcome, config=config)
		item = act(flows, create(flows).patch.item, 'claim', ctx(tags=frozenset({'培育'}))).patch.item
		with self.assertRaises(PluginContractError):
			act(flows, item, 'submit', ctx(tags=frozenset({'培育'})), result_key='继续')
		config = single_config()
		config['stages'][0]['outcome'] = {'plugin': 'edge_bad_target_outcome'}
		flows = loaded(BadTargetOutcome, config=config)
		item = act(flows, create(flows).patch.item, 'claim', ctx(tags=frozenset({'培育'}))).patch.item
		with self.assertRaises(PluginContractError):
			act(flows, item, 'submit', ctx(tags=frozenset({'培育'})), result_key='继续')

	def test_timer_fire_guard_and_timer_contract_errors(self):
		config = definition()
		config['guards'].append(spec('edge_timer_block'))
		flows = loaded(TimerBlock, config=config)
		item = act(flows, create(flows).patch.item, 'claim', ctx(tags=frozenset({'培育'}))).patch.item
		timer = item.tasks[0].timers[0]
		result = flows.act(item, Request(action='timer_fire', task_key=item.tasks[0].task_key,
			timer_key=timer.timer_key, due_at=timer.due_at), ctx(tags=frozenset({'培育'}), now=timer.due_at))
		self.assertEqual(result.rejection.code, 'timer.block')
		for mode in ('undeclared', 'cancel', 'task', 'target', 'outcome'):
			with self.subTest(mode=mode):
				config = definition()
				config['timers'].append(spec('edge_bad_timer', mode=mode))
				flows = loaded(BadTimer, config=config)
				item = create(flows).patch.item
				with self.assertRaises(PluginContractError):
					act(flows, item, 'claim', ctx(tags=frozenset({'培育'})))
