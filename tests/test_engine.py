import unittest
from datetime import timedelta

from pydantic import ValidationError

from axc_relay_engine import (
	Actor, EngineContext, FlowConfigError, InputContractError, PickCandidate, Request, Target,
)
from axc_relay_engine.state import changed
from axc_relay_engine.testing import NOW, act, create, ctx, definition, engine, loaded, spec

class CoreTests(unittest.TestCase):
	def setUp(self):
		self.flows = loaded()
		self.item = create(self.flows).patch.item

	def test_create_initializes_builtin_counters(self):
		self.assertEqual(self.item.counters, {'release': 0, 'reopen': 0})

	def test_counter_updates_do_not_fill_missing_keys(self):
		owned = act(self.flows, self.item, 'claim').patch.item
		closed = act(self.flows, self.item, 'close', outcome='disposed').patch.item
		for primitive, item, counters, kwargs in (
			('release', owned, {'reopen': 0}, {}),
			('reopen', closed, {'release': 0}, {'target': Target(stage='nurture')}),
		):
			with self.subTest(primitive=primitive):
				incomplete = changed(item, counters=counters)
				with self.assertRaises(KeyError):
					act(self.flows, incomplete, primitive, **kwargs)
				self.assertEqual(incomplete.counters, counters)

	def test_counters_accumulate_without_resetting_other_values(self):
		item = self.item
		for count in (1, 2):
			context = ctx(now=NOW + timedelta(days=count))
			owned = act(self.flows, item, 'claim', context).patch.item
			released = act(self.flows, owned, 'release', context).patch.item
			self.assertEqual(released.counters, {'release': count, 'reopen': count - 1})
			self.assertEqual(owned.counters, {'release': count - 1, 'reopen': count - 1})
			closed = act(self.flows, released, 'close', context, outcome='disposed').patch.item
			item = act(self.flows, closed, 'reopen', context, target=Target(stage='nurture')).patch.item
			self.assertEqual(item.counters, {'release': count, 'reopen': count})
			self.assertEqual(closed.counters, released.counters)

	def test_create_and_strict_input(self):
		self.assertEqual(self.item.status, 'open')
		self.assertEqual(self.item.tasks[0].status, 'waiting')
		with self.assertRaises(InputContractError):
			self.flows.act(None, {'action': 'create', 'flow_key': 'lead_a', 'item_id': 1}, ctx())
		with self.assertRaises(InputContractError):
			self.flows.act(None, {'action': 'create', 'flow_key': 'lead_a', 'item_id': 'a', 'extra': 1}, ctx())
		with self.assertRaises(InputContractError):
			self.flows.act(self.item, Request(action='close', outcome='disposed',
				task_key=self.item.tasks[0].task_key), ctx())
		with self.assertRaises(InputContractError):
			self.flows.act(None, Request(action='create', item_id='x', flow_key='lead_a', task_key='t'), ctx())
		moved = act(self.flows, act(self.flows, self.item, 'claim').patch.item, 'move', target=Target(stage='sales'))
		cancelled = [record for record in moved.records if record.to_task_status == 'cancelled']
		self.assertEqual((cancelled[0].from_owner, cancelled[0].to_owner), ('alice', None))
		with self.assertRaises(ValidationError):
			EngineContext(actor=Actor(key='a'), now=NOW.replace(tzinfo=None))
		self.assertEqual(act(self.flows, self.item, 'create', item_id='x', flow_key='lead_a').decision, 'rejected')

	def test_claim_release_and_cooldown(self):
		owned = act(self.flows, self.item, 'claim').patch.item
		self.assertEqual(owned.tasks[0].owner, 'alice')
		self.assertEqual(act(self.flows, owned, 'claim').decision, 'rejected')
		released = act(self.flows, owned, 'release').patch.item
		self.assertEqual(released.counters['release'], 1)
		self.assertEqual(released.tasks[0].last_released_by, 'alice')
		self.assertEqual(released.tasks[0].last_released_at, NOW)
		self.assertEqual(act(self.flows, released, 'claim').rejection.code, 'release.cooldown')
		self.assertEqual(act(self.flows, released, 'claim', ctx(now=NOW + timedelta(hours=24))).decision, 'accepted')
		self.assertEqual(act(self.flows, self.item, 'release').decision, 'rejected')

	def test_submit_owner_and_stay_next_round(self):
		owned = act(self.flows, self.item, 'claim').patch.item
		self.assertEqual(act(self.flows, owned, 'submit', ctx('bob'), result_key='继续').decision, 'rejected')
		result = act(self.flows, owned, 'submit', result_key='继续')
		self.assertEqual(result.decision, 'accepted')
		self.assertEqual(len(result.patch.item.tasks), 1)
		self.assertNotEqual(result.patch.item.tasks[0].task_key, owned.tasks[0].task_key)
		self.assertEqual(result.patch.item.tasks[0].owner, 'alice')
		self.assertEqual(result.patch.item.tasks[0].timers[0].due_at, NOW + timedelta(hours=72))
		self.assertEqual(owned.tasks[0].status, 'owned')
		self.assertEqual(act(self.flows, self.item, 'submit', result_key='继续').decision, 'rejected')

	def test_move_close_reopen_and_preserve_attributes(self):
		original = changed(self.item, attributes={'origin': 'test'}, counters={'release': 3, 'reopen': 2, 'custom': 7})
		moved = act(self.flows, original, 'move', target=Target(stage='sales')).patch.item
		self.assertEqual(moved.stage_key, 'sales')
		self.assertNotEqual(moved.tasks[0].task_key, original.tasks[0].task_key)
		closed = act(self.flows, moved, 'close', outcome='disposed')
		self.assertEqual(closed.patch.item.status, 'closed')
		self.assertTrue(all(candidate.kind == 'reopen' for candidate in closed.candidates))
		self.assertFalse(closed.patch.item.timers)
		denied = act(self.flows, closed.patch.item, 'move', target=Target(stage='nurture'))
		self.assertEqual(denied.decision, 'rejected')
		self.assertEqual(act(self.flows, closed.patch.item, 'close', outcome='disposed').decision, 'rejected')
		reopened = act(self.flows, closed.patch.item, 'reopen', target=Target(stage='nurture')).patch.item
		self.assertEqual(reopened.attributes, original.attributes)
		self.assertEqual(reopened.counters, {'release': 3, 'reopen': 3, 'custom': 7})
		self.assertEqual(act(self.flows, reopened, 'reopen', target=Target(stage='nurture')).decision, 'rejected')

	def test_assign_before_guard_recipient_limit(self):
		context = ctx(host_data={'owned_count': {'alice': 0, 'bob': 50}, 'recipient': 'bob'})
		result = act(self.flows, self.item, 'assign', context)
		self.assertEqual(result.rejection.code, 'holding.limit')
		accepted = act(self.flows, self.item, 'assign')
		self.assertEqual(accepted.patch.item.tasks[0].owner, 'bob')
		self.assertFalse(result.records)
		self.assertFalse(result.timers)
		self.assertIsNone(result.patch)

	def test_assign_rejects_inactive_or_unconfigured_task(self):
		done = changed(self.item.tasks[0], status='done', owner='alice', result_key='继续')
		self.assertEqual(act(self.flows, changed(self.item, tasks=(done,)), 'assign').rejection.code, 'task.inactive')
		sales = act(self.flows, self.item, 'move', target=Target(stage='sales')).patch.item
		self.assertEqual(act(self.flows, sales, 'assign').rejection.code, 'queue.assign')

	def test_assign_does_not_replace_recipient_with_actor(self):
		context = ctx(host_data={'owned_count': {'alice': 0}, 'recipient': ''})
		with self.subTest(guard='holding_limit'):
			with self.assertRaises(InputContractError):
				act(self.flows, self.item, 'assign', context)
		with self.subTest(guard=None):
			config = definition()
			config['guards'] = []
			flows = loaded(config=config)
			result = act(flows, create(flows).patch.item, 'assign', context)
			self.assertEqual(result.patch.item.tasks[0].owner, '')

	def test_empty_target_flow_is_not_replaced_with_current_flow(self):
		with self.subTest(source='request'):
			with self.assertRaises(InputContractError):
				act(self.flows, self.item, 'move', target=Target(flow='', stage='sales'))
		with self.subTest(source='configuration'):
			config = definition()
			config['stages'][0]['outcome']['config']['需销售跟进']['move']['flow'] = ''
			with self.assertRaises(FlowConfigError):
				engine().load_flows([config])

	def test_test_helpers_do_not_replace_invalid_empty_inputs(self):
		with self.subTest(input='config'):
			with self.assertRaises(FlowConfigError):
				loaded(config={})
		with self.subTest(input='context'):
			with self.assertRaises(InputContractError):
				create(self.flows, context={})

	def test_optional_strings_are_not_treated_as_missing(self):
		with self.subTest(field='item_id'):
			with self.assertRaises(InputContractError):
				act(self.flows, self.item, 'claim', item_id='')
		with self.subTest(field='outcome'):
			config = definition()
			config['stages'][0]['outcome']['config']['废弃'] = {'close': ''}
			with self.assertRaises(FlowConfigError):
				engine().load_flows([config])

	def test_rejection_has_no_outputs(self):
		result = act(self.flows, self.item, 'claim', ctx(tags=frozenset()))
		self.assertEqual(result.decision, 'rejected')
		self.assertEqual((result.records, result.timers, result.effects, result.candidates), ((), (), (), ()))
		self.assertEqual(self.item.tasks[0].status, 'waiting')

	def test_timer_fire_and_closed_stale(self):
		owned = act(self.flows, self.item, 'claim').patch.item
		timer = owned.tasks[0].timers[0]
		request = Request(action='timer_fire', task_key=owned.tasks[0].task_key,
			timer_key=timer.timer_key, due_at=timer.due_at)
		self.assertEqual(self.flows.act(owned, request, ctx()).rejection.code, 'timer.stale')
		result = self.flows.act(owned, request, ctx(now=timer.due_at))
		self.assertEqual(result.patch.item.tasks[0].status, 'waiting')
		self.assertEqual([record.primitive for record in result.records], ['timer_fire', 'release'])
		self.assertEqual([record.trigger for record in result.records], ['timer', 'timer'])
		stale = self.flows.act(result.patch.item, request, ctx(now=timer.due_at))
		self.assertEqual(stale.rejection.code, 'timer.stale')

	def test_flow_validation_and_detached_definitions(self):
		bad = definition()
		bad['stages'][0]['outcome']['config']['需销售跟进']['move']['stage'] = 'missing'
		with self.assertRaises(FlowConfigError):
			engine().load_flows([bad])
		bad = definition()
		bad['entry'] = [bad['entry']]
		self.assertTrue(engine().validate_flows([bad]))
		snapshot = self.flows.definitions
		snapshot[0].stages.clear()
		self.assertEqual(len(self.flows.definitions[0].stages), 2)
		with self.assertRaises(AttributeError):
			self.flows._flows = {}

class QueueTests(unittest.TestCase):
	def test_all_claim_modes(self):
		for mode in ('pick_any', 'pick_next', 'assign_only'):
			with self.subTest(mode=mode):
				config = definition(mode)
				if mode == 'assign_only':
					config['queues'][1]['assign'] = spec('host_assign')
				flows = loaded(config=config)
				item = create(flows).patch.item
				direct = act(flows, item, 'claim')
				picked = flows.pick_next([PickCandidate(candidate=flows.project(item)[0], item=item)], ctx())
				self.assertEqual(direct.decision == 'accepted', mode == 'pick_any')
				self.assertEqual(picked.decision == 'accepted', mode == 'pick_next')
				self.assertEqual(act(flows, item, 'assign').decision, 'accepted')

	def test_rejected_candidates_then_accepted(self):
		flows = loaded(config=definition('pick_next'))
		first, second = create(flows, item_id='one').patch.item, create(flows, item_id='two').patch.item
		first = changed(first, tasks=(changed(first.tasks[0], last_released_by='alice', last_released_at=NOW),))
		entries = [PickCandidate(candidate=flows.project(item)[0], item=item) for item in (first, second)]
		result = flows.pick_next(entries, ctx())
		self.assertEqual(result.patch.item.item_id, 'two')
		self.assertEqual(flows.pick_next(entries[:1], ctx()).rejection.code, 'queue.exhausted')

	def test_scrm_mechanics_with_explicit_host_policies(self):
		flows = loaded(config=definition('pick_next'))
		item = create(flows).patch.item
		item = self.pick(flows, item, ctx(tags=frozenset({'培育'})))
		item = act(flows, item, '跟进', result_key='需销售跟进').patch.item
		self.assertEqual(item.stage_key, 'sales')
		item = self.pick(flows, item, ctx(tags=frozenset({'销售'})))
		item = act(flows, item, '跟进', result_key='未接通').patch.item
		self.assertEqual(item.tasks[0].status, 'waiting')
		later = ctx(now=NOW + timedelta(hours=24), tags=frozenset({'销售'}))
		item = self.pick(flows, item, later)
		item = act(flows, item, '跟进', later, result_key='无效').patch.item
		self.assertEqual(item.status, 'closed')
		item = self.pick(flows, item, ctx('rescuer', tags=frozenset({'挽回'}), now=later.now))
		self.assertEqual((item.stage_key, item.status, item.tasks[0].owner), ('nurture', 'open', 'rescuer'))
		self.assertEqual(item.counters, {'release': 1, 'reopen': 1})

	@staticmethod
	def pick(flows, item, context):
		result = flows.pick_next([PickCandidate(candidate=flows.project(item)[0], item=item)], context)
		assert result.decision == 'accepted', result
		return result.patch.item
