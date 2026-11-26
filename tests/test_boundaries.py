import unittest

from axc_relay_engine import (
	Decision, EmptyConfig, FlowConfigError, InputContractError, NeedModel, PickCandidate, Plugin,
	PluginContractError, Rejection, Request,
)
from axc_relay_engine.state import changed
from axc_relay_engine.testing import FixedEntry, act, create, ctx, definition, engine, loaded, spec

class RejectClose(Plugin):
	name = 'reject_close'
	slot = 'guard'
	config_schema = EmptyConfig

	def decide(self, call):
		if call.action.primitive == 'close':
			return Decision(value=Rejection(plugin=self.name, code='close.denied', reason='关闭不被允许'))
		return Decision(value=True)

class WrongGuard(RejectClose):
	name = 'wrong_guard'

	def decide(self, call):
		return Decision(value='allow')

class ExplodingGuard(RejectClose):
	name = 'exploding_guard'

	def decide(self, call):
		raise ArithmeticError('host failure')

class UnmatchedEntry(FixedEntry):
	name = 'unmatched_entry'

	def decide(self, call):
		return Decision(value=None)

class UndeclaredEntry(FixedEntry):
	name = 'undeclared_entry'

	def decide(self, call):
		return Decision(value='sales')

class IsolatedGuard(RejectClose):
	name = 'isolated_guard'

	def decide(self, call):
		assert not call.ctx.host_data
		if call.item:
			call.item.attributes['changed_by_plugin'] = True
		return Decision(value=True)

class UndeclaredModel(FixedEntry):
	name = 'undeclared_model'

	def decide(self, call):
		return NeedModel(request_id='undeclared', model='m', prompt='?', response_schema={})

class BoundaryTests(unittest.TestCase):
	def test_derived_rejection_rolls_back_submit(self):
		config = definition()
		config['guards'].append(spec('reject_close'))
		flows = loaded(RejectClose, config=config)
		owned = act(flows, create(flows).patch.item, 'claim').patch.item
		result = act(flows, owned, 'submit', result_key='废弃')
		self.assertEqual(result.rejection.code, 'close.denied')
		self.assertIsNone(result.patch)
		self.assertEqual((result.records, result.timers, result.effects, result.candidates), ((), (), (), ()))
		self.assertEqual(owned.tasks[0].status, 'owned')

	def test_plugin_errors_are_not_rejections(self):
		for plugin, error in ((WrongGuard, PluginContractError), (ExplodingGuard, ArithmeticError)):
			with self.subTest(plugin=plugin.name):
				config = definition()
				config['guards'].append(spec(plugin.name))
				flows = loaded(plugin, config=config)
				with self.assertRaises(error):
					create(flows)

	def test_plugin_input_is_detached_and_host_data_scoped(self):
		config = definition()
		config['guards'].append(spec('isolated_guard'))
		flows = loaded(IsolatedGuard, config=config)
		item = create(flows).patch.item
		result = act(flows, item, 'claim')
		self.assertNotIn('changed_by_plugin', item.attributes)
		self.assertNotIn('changed_by_plugin', result.patch.item.attributes)
		with self.assertRaises(InputContractError):
			act(flows, item, 'claim', ctx(host_data={}))

	def test_unmatched_entry_and_undeclared_model(self):
		config = definition()
		config['entry']['plugin'] = 'unmatched_entry'
		flows = loaded(UnmatchedEntry, config=config)
		self.assertIsNone(flows.route_entry(['lead_a'], {}, ctx()))
		self.assertEqual(create(flows).rejection.code, 'entry.unmatched')
		config['entry']['plugin'] = 'undeclared_model'
		with self.assertRaises(PluginContractError):
			create(loaded(UndeclaredModel, config=config))

	def test_entry_must_declare_reachable_stage(self):
		config = definition()
		config['entry']['plugin'] = 'undeclared_entry'
		flows = loaded(UndeclaredEntry, config=config)
		with self.assertRaises(PluginContractError):
			create(flows)
		with self.assertRaises(PluginContractError):
			flows.route_entry(['lead_a'], {}, ctx())

	def test_closed_callback_stale_and_timer_output_unique(self):
		flows = loaded()
		owned = act(flows, create(flows).patch.item, 'claim').patch.item
		timer = owned.tasks[0].timers[0]
		closed = act(flows, owned, 'close', outcome='disposed').patch.item
		result = flows.act(closed, Request(action='timer_fire', task_key=owned.tasks[0].task_key,
			timer_key=timer.timer_key, due_at=timer.due_at), ctx(now=timer.due_at))
		self.assertEqual(result.rejection.code, 'timer.stale')
		result = act(flows, owned, 'submit', result_key='继续')
		keys = [command.timer_key for command in result.timers]
		self.assertEqual(len(keys), len(set(keys)))

	def test_candidate_is_revalidated_and_has_no_target(self):
		flows = loaded(config=definition('pick_next'))
		item = create(flows).patch.item
		candidate = changed(flows.project(item)[0], eligibility_tags=frozenset())
		result = flows.pick_next([PickCandidate(candidate=candidate, item=item)], ctx(tags=frozenset()))
		self.assertEqual(result.decision, 'rejected')
		entry = {'candidate': candidate, 'item': item, 'target': {'stage': 'sales'}}
		with self.assertRaises(InputContractError):
			flows.pick_next([entry], ctx())
		self.assertTrue(flows.required_host_data(candidate, Request(action='claim', task_key=candidate.task_key)))

	def test_load_rejects_missing_decisions_unknown_fields_and_duplicates(self):
		mutations = [
			lambda config: config['stages'][0].pop('outcome'),
			lambda config: config.update(unexpected=1),
			lambda config: config['timers'].append(config['timers'][0]),
			lambda config: config['stages'][0]['outcome']['config'].pop('继续'),
			lambda config: config['actions'].update(错误={'primitive': 'move', 'outcome': 'disposed'}),
			lambda config: config['entry'].update(plugin='not_registered'),
		]
		for mutation in mutations:
			with self.subTest(mutation=mutation):
				config = definition()
				mutation(config)
				with self.assertRaises(FlowConfigError):
					engine().load_flows([config])

	def test_rescue_cross_flow_checks_target_timer_models(self):
		from tests.test_pending import HostModelTimer
		first, second = definition('pick_next'), definition('pick_any')
		second['flow_key'] = 'second'
		second['queues'] = second['queues'][:2]
		second['timers'] = [spec('host_model_timer')]
		first['queues'][2]['reopen']['config']['target']['flow'] = 'second'
		with self.assertRaises(FlowConfigError):
			engine(HostModelTimer).load_flows([first, second])
