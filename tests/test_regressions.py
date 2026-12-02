import unittest

from axc_relay_engine import FlowConfigError, InputContractError, PickCandidate, Request
from axc_relay_engine.testing import act, create, ctx, definition, engine, spec
from tests.test_condition_presets import WORKER, flow as condition_flow, load as load_condition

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
		config = condition_flow()
		config['stages'][0]['outcome']['config']['fields']['release_count'] = 'counters.missing'
		flows = load_condition(config)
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
		item = act(flows, item, 'release').patch.item
		item = act(flows, item, 'claim', ctx('bob')).patch.item
		moved = act(flows, item, 'submit', ctx('bob'), result_key='需销售跟进').patch.item
		self.assertEqual((moved.flow_key, moved.stage_key), ('other', 'sales'))
		self.assertEqual(moved.counters, {'release': 1, 'reopen': 0})

	def test_cross_flow_reopen_with_same_timer_key(self):
		first, second = definition(), definition()
		second['flow_key'] = 'other'
		first['queues'][2]['reopen']['config']['target'] = {'flow': 'other', 'stage': 'sales'}
		flows = engine().load_flows([first, second])
		item = flows.act(None, Request(action='create', item_id='rescue', flow_key='lead_a'), ctx()).patch.item
		item = act(flows, act(flows, item, 'claim').patch.item, 'release').patch.item
		closed = flows.act(item, Request(action='close', outcome='disposed'), ctx()).patch.item
		candidate = flows.project(closed)[0]
		result = flows.pick_next([PickCandidate(candidate=candidate, item=closed)],
			ctx('rescuer', tags=frozenset({'挽回'})))
		self.assertEqual(result.decision, 'accepted')
		self.assertEqual((result.patch.item.flow_key, result.patch.item.stage_key), ('other', 'sales'))
		self.assertEqual(result.patch.item.tasks[0].owner, 'rescuer')
		self.assertEqual(result.patch.item.counters, {'release': 1, 'reopen': 1})

	def test_same_chain_timer_key_overlap_is_rejected(self):
		config = definition()
		config['stages'][0]['timers'] = [spec('follow_deadline', first_follow_hours=1, interval_hours=2)]
		with self.assertRaises(FlowConfigError):
			engine().load_flows([config])
