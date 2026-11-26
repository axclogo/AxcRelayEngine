import unittest
from datetime import timedelta

from axc_relay_engine import (
	Decision, EmptyConfig, FlowConfigError, IntakePlan, MergeDecision, Plugin, PluginContractError, Request,
	Target, TimerAction, TimerCommand,
)
from axc_relay_engine.state import changed
from axc_relay_engine.testing import act, create, ctx, definition, engine, loaded, spec

class HostIntake(Plugin):
	name = 'host_intake'
	slot = 'intake'
	config_schema = EmptyConfig

	def decide(self, call):
		return Decision(value=(IntakePlan(item_id=call.data['key'], flow_key='lead_a',
			attributes=call.data['attributes'], identity_keys=(call.data['key'],)),))

class HostMerge(Plugin):
	name = 'host_merge'
	slot = 'merge'
	config_schema = EmptyConfig

	def decide(self, call):
		plan, matches = call.data
		return Decision(value=MergeDecision(decision='attach', item_id=matches[0]) if matches
			else MergeDecision(decision='create'))

class StageTimer(Plugin):
	name = 'stage_timer'
	slot = 'timer'
	config_schema = EmptyConfig

	def timer_keys(self):
		return ('stage_deadline',)

	def decide(self, call):
		if call.action.primitive != 'move':
			return Decision(value=())
		return Decision(value=(TimerCommand(operation='set', timer_key='stage_deadline',
			due_at=call.ctx.now + timedelta(hours=1), action=TimerAction(primitive='close', outcome='disposed')),))

class BadCloseTimer(StageTimer):
	name = 'bad_close_timer'

	def decide(self, call):
		return Decision(value=(TimerCommand(operation='set', timer_key='stage_deadline',
			due_at=call.ctx.now, action=TimerAction(primitive='close', outcome='disposed')),))

class ApiTests(unittest.TestCase):
	def test_intake_create_and_merge_attach(self):
		config = definition()
		config['sources'] = {'leads': spec('host_intake')}
		flows = loaded(HostIntake, HostMerge, config=config)
		plans = flows.plan_intake('leads', {'key': 'lead', 'attributes': {'source': 'test'}}, ctx())
		result = flows.resolve_intake(plans[0], ['existing'], ctx())
		self.assertEqual(result.patch.item.attributes, {'source': 'test'})
		config['merge'] = spec('host_merge')
		flows = loaded(HostIntake, HostMerge, config=config)
		self.assertEqual(flows.resolve_intake(plans[0], ['existing'], ctx()).item_id, 'existing')
		self.assertEqual(flows.resolve_intake(plans[0], [], ctx()).decision, 'accepted')

	def test_available_actions_display_and_exact_submission(self):
		flows = loaded()
		item = create(flows).patch.item
		self.assertIn('领取', [request.action for request in flows.available_actions(item, ctx())])
		self.assertNotIn('跟进', [request.action for request in flows.available_actions(item, ctx())])
		owned = act(flows, item, 'claim').patch.item
		self.assertIn('跟进', [request.action for request in flows.available_actions(owned, ctx())])
		self.assertNotIn('跟进', [request.action for request in flows.available_actions(owned, ctx('bob'))])
		good = Request(action='跟进', task_key=owned.tasks[0].task_key, result_key='继续')
		bad = changed(good, result_key='不存在')
		self.assertEqual(flows.available_actions(owned, ctx(), requests=[good, bad]), (good,))

	def test_required_host_data_and_schema_discovery(self):
		flows = loaded()
		item = create(flows).patch.item
		requirements = flows.required_host_data(item, Request(action='claim', task_key=item.tasks[0].task_key))
		self.assertEqual({value.key for value in requirements}, {'owned_count', 'recipient'})
		self.assertIn('result_map', engine().plugin_registry.list_plugin_config_schemas())

	def test_target_stage_timer_and_effect_after_derived_close(self):
		config = definition()
		config['stages'][1]['timers'] = [spec('stage_timer')]
		flows = loaded(StageTimer, config=config)
		item = create(flows).patch.item
		moved = act(flows, item, 'move', target=Target(stage='sales'))
		self.assertEqual(moved.patch.item.timers[0].timer_key, 'stage_deadline')
		owned = act(flows, moved.patch.item, 'claim').patch.item
		closed = act(flows, owned, 'submit', result_key='无效')
		self.assertIn('处置', [effect.kind for effect in closed.effects])
		self.assertFalse(closed.patch.item.timers)

	def test_timer_keys_must_be_unique_across_stages_and_flows(self):
		config = definition()
		config['timers'] = []
		config['stages'][0]['timers'] = [spec('stage_timer')]
		config['stages'][1]['timers'] = [spec('stage_timer')]
		with self.assertRaises(FlowConfigError):
			engine(StageTimer).load_flows([config])
		first, second = definition(), definition()
		first['timers'], second['timers'] = [], []
		first['stages'][1]['timers'] = [spec('stage_timer')]
		second['stages'][1]['timers'] = [spec('stage_timer')]
		second['flow_key'] = 'other'
		first['stages'][0]['outcome']['config']['需销售跟进']['move'] = {'flow': 'other', 'stage': 'sales'}
		with self.assertRaises(FlowConfigError):
			engine(StageTimer).load_flows([first, second])

	def test_plugin_set_after_close_is_contract_error(self):
		config = definition()
		config['timers'] = [spec('bad_close_timer')]
		flows = loaded(BadCloseTimer, config=config)
		item = create(flows).patch.item
		with self.assertRaises(PluginContractError):
			act(flows, item, 'close', outcome='disposed')

	def test_cross_flow_move_and_reload(self):
		first, second = definition(), definition()
		second['flow_key'] = 'other'
		second['timers'] = []
		second['queues'] = second['queues'][:2]
		first['stages'][0]['outcome']['config']['需销售跟进']['move'] = {'flow': 'other', 'stage': 'sales'}
		flows = engine().load_flows([first, second])
		item = act(flows, create(flows).patch.item, 'claim').patch.item
		item = act(flows, item, 'submit', result_key='需销售跟进').patch.item
		self.assertEqual((item.flow_key, item.stage_key), ('other', 'sales'))
		with self.assertRaises(FlowConfigError):
			engine().load_flows([first])
