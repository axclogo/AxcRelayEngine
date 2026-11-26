import unittest

from axc_relay_engine import (
	Decision, EmptyConfig, FlowConfigError, InputContractError, NeedModel, PickCandidate, Plugin, Request, TaskSpec,
)
from axc_relay_engine.testing import act, create, ctx, definition, engine, spec
from tests.test_condition_presets import WORKER, flow as condition_flow, load as load_condition
from tests.test_scheduling import HostCompletion

def condition_create(flows, attributes, item_id='item'):
	return flows.act(None, Request(action='create', item_id=item_id, flow_key='condition',
		attributes=attributes), WORKER)

class ConditionSourceRegressionTests(unittest.TestCase):
	def test_missing_mapped_source_raises(self):
		config = condition_flow()
		config['entry']['config']['fields'] = {'source': 'attributes.soucre'}
		flows = load_condition(config)
		with self.assertRaises(InputContractError):
			condition_create(flows, {'source': 'blocked'}, item_id='typo')

	def test_explicit_none_is_empty_for_axc_eval(self):
		config = condition_flow()
		config['entry']['config']['rule'] = {'combinator': 'and', 'not': False,
			'rules': [{'field': 'source', 'operator': '!=', 'value': 'blocked'}]}
		flows = load_condition(config)
		self.assertEqual(condition_create(flows, {'source': None}, item_id='empty').patch.item.stage_key, 'inbox')
		blocked = condition_create(flows, {'source': 'blocked'}, item_id='blocked')
		self.assertEqual(blocked.rejection.code, 'entry.unmatched')

	def test_missing_counter_raises(self):
		flows = load_condition()
		item = act(flows, condition_create(flows, {'source': 'lead'}, item_id='counter').patch.item,
			'claim', WORKER).patch.item
		with self.assertRaises(InputContractError):
			act(flows, item, 'submit', WORKER, result_key='继续')

class CrossFlowTimerRegressionTests(unittest.TestCase):
	def test_cross_flow_move_with_same_timer_key(self):
		first, second = definition(), definition()
		second['flow_key'] = 'other'
		first['stages'][0]['outcome']['config']['需销售跟进']['move'] = {'flow': 'other', 'stage': 'sales'}
		flows = engine().load_flows([first, second])
		item = act(flows, create(flows).patch.item, 'claim').patch.item
		moved = act(flows, item, 'submit', result_key='需销售跟进').patch.item
		self.assertEqual((moved.flow_key, moved.stage_key), ('other', 'sales'))

	def test_cross_flow_reopen_with_same_timer_key(self):
		first, second = definition(), definition()
		second['flow_key'] = 'other'
		first['queues'][2]['reopen']['config']['target'] = {'flow': 'other', 'stage': 'sales'}
		flows = engine().load_flows([first, second])
		item = flows.act(None, Request(action='create', item_id='rescue', flow_key='lead_a'), ctx()).patch.item
		closed = flows.act(item, Request(action='close', outcome='disposed'), ctx()).patch.item
		candidate = flows.project(closed)[0]
		result = flows.pick_next([PickCandidate(candidate=candidate, item=closed)],
			ctx('rescuer', tags=frozenset({'挽回'})))
		self.assertEqual(result.decision, 'accepted')
		self.assertEqual((result.patch.item.flow_key, result.patch.item.stage_key), ('other', 'sales'))
		self.assertEqual(result.patch.item.tasks[0].owner, 'rescuer')

	def test_same_chain_timer_key_overlap_is_rejected(self):
		config = definition()
		config['stages'][0]['timers'] = [spec('follow_deadline', first_follow_hours=1, interval_hours=2)]
		with self.assertRaises(FlowConfigError):
			engine().load_flows([config])

class DualTasks(Plugin):
	name = 'regression_dual_tasks'
	slot = 'stage_tasks'
	config_schema = EmptyConfig
	multiple_tasks = True

	def queues(self):
		return ('A', 'B')

	def decide(self, call):
		return Decision(value=(TaskSpec(queue='A'), TaskSpec(queue='B')))

class ModelOrder(Plugin):
	name = 'regression_model_order'
	slot = 'order'
	config_schema = EmptyConfig

	@property
	def uses_model(self):
		return True

	def decide(self, call):
		return NeedModel(request_id='order', model='m', prompt='p', response_schema={})

class ModelOutcome(Plugin):
	name = 'regression_model_outcome'
	slot = 'outcome'
	config_schema = EmptyConfig

	@property
	def uses_model(self):
		return True

	def decide(self, call):
		return NeedModel(request_id='outcome', model='m', prompt='p', response_schema={})

class ModelEligibility(Plugin):
	name = 'regression_model_eligibility'
	slot = 'eligibility'
	config_schema = EmptyConfig

	@property
	def uses_model(self):
		return True

	def decide(self, call):
		return NeedModel(request_id='eligibility', model='m', prompt='p', response_schema={})

class RouteTasks(Plugin):
	name = 'regression_route_tasks'
	slot = 'stage_tasks'
	config_schema = EmptyConfig

	def queues(self):
		return ('A', 'B')

	def decide(self, call):
		return Decision(value=(TaskSpec(queue=call.item.attributes['route']),))

def single_flow(eligibility=None, order=None):
	return {
		'flow_key': 'single', 'name': 'Single', 'merge': 'none', 'outcomes': ['done'],
		'actions': {'领取': 'claim', '继续': 'submit'},
		'entry': spec('host_entry', stage='inbox'),
		'queues': [
			{'key': 'A', 'claim': 'pick_next',
				'eligibility': spec('tag_eligibility', tags=['worker']), 'order': spec('fifo')},
			{'key': 'B', 'claim': 'pick_any',
				'eligibility': eligibility or spec('tag_eligibility', tags=['worker']),
				'order': order or spec('fifo')},
		],
		'stages': [{'key': 'inbox', 'name': 'Inbox', 'tasks': spec('regression_route_tasks'),
			'form': spec('schema_form', fields=[], results=['继续']),
			'outcome': {'plugin': 'result_map', 'config': {'继续': 'stay'}}}],
	}

def dual_flow(order, outcome, eligibility=None):
	return {
		'flow_key': 'dual', 'name': 'Dual', 'merge': 'none', 'outcomes': ['done'],
		'actions': {'领取': 'claim', '继续': 'submit'},
		'entry': spec('host_entry', stage='inbox'),
		'queues': [
			{'key': 'A', 'claim': 'pick_next',
				'eligibility': spec('tag_eligibility', tags=['worker']), 'order': spec('fifo')},
			{'key': 'B', 'claim': 'pick_any',
				'eligibility': eligibility or spec('tag_eligibility', tags=['worker']), 'order': order},
		],
		'stages': [{'key': 'inbox', 'name': 'Inbox', 'tasks': spec('regression_dual_tasks'),
			'completion': spec('host_completion'),
			'form': spec('schema_form', fields=[], results=['继续']),
			'outcome': outcome}],
	}

class PickNextProjectionRegressionTests(unittest.TestCase):
	def test_model_order_in_other_queue_of_pick_next_stage_is_rejected(self):
		config = dual_flow(spec('regression_model_order'), {'plugin': 'result_map', 'config': {'继续': 'stay'}})
		with self.assertRaises(FlowConfigError):
			engine(DualTasks, HostCompletion, ModelOrder).load_flows([config])

	def test_model_outcome_outside_pick_next_path_is_allowed(self):
		config = dual_flow(spec('fifo'), spec('regression_model_outcome'))
		flows = engine(DualTasks, HostCompletion, ModelOutcome).load_flows([config])
		self.assertEqual(len(flows.definitions), 1)

	def test_model_eligibility_in_other_queue_of_pick_next_stage_is_rejected(self):
		config = dual_flow(spec('fifo'), {'plugin': 'result_map', 'config': {'继续': 'stay'}},
			eligibility=spec('regression_model_eligibility'))
		with self.assertRaises(FlowConfigError):
			engine(DualTasks, HostCompletion, ModelEligibility).load_flows([config])

class SingleTaskProjectionRegressionTests(unittest.TestCase):
	def pick_a(self, flows):
		context = ctx(tags=frozenset({'worker'}))
		created = flows.act(None, Request(action='create', item_id='single', flow_key='single',
			attributes={'route': 'A'}), context)
		self.assertEqual(created.decision, 'accepted')
		candidate = flows.project(created.patch.item)[0]
		result = flows.pick_next([PickCandidate(candidate=candidate, item=created.patch.item)], context)
		self.assertEqual(result.decision, 'accepted')
		self.assertEqual(result.patch.item.tasks[0].status, 'owned')
		self.assertEqual(result.candidates, ())

	def test_model_order_in_alternative_queue_is_allowed(self):
		flows = engine(RouteTasks, ModelOrder).load_flows([single_flow(order=spec('regression_model_order'))])
		self.pick_a(flows)

	def test_model_eligibility_in_alternative_queue_is_allowed(self):
		flows = engine(RouteTasks, ModelEligibility).load_flows([
			single_flow(eligibility=spec('regression_model_eligibility'))])
		self.pick_a(flows)
