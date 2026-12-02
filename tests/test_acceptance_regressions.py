import unittest
from copy import deepcopy
from datetime import timedelta

from axc_relay_engine import (
	FlowConfigError, InputContractError, PickCandidate, Request, Target, TimerAction, TimerCommand,
)
from axc_relay_engine.state import changed
from axc_relay_engine.testing import act, create, ctx, definition, engine, loaded, spec
from axc_relay_engine.timing import apply_commands
from tests.test_edges import HostA, HostB

class HostDataScopeTests(unittest.TestCase):
	def test_claim_does_not_expand_outcome_targets(self):
		config = definition()
		config['queues'] = config['queues'][:2]
		config['stages'][0]['guards'] = [spec(HostA.name)]
		config['stages'][1]['guards'] = [spec(HostB.name)]
		flows = loaded(HostA, HostB, config=config)
		context = ctx(host_data=dict(ctx().host_data) | {'edge': 'current'})
		item = create(flows, context).patch.item
		request = Request(action='claim', task_key=item.tasks[0].task_key)
		self.assertEqual(flows.act(item, request, context).decision, 'accepted')
		requirements = flows.required_host_data(item, request)
		self.assertEqual(next(value for value in requirements if value.key == 'edge'), HostA.host_data_schema[0])
		with self.assertRaises(FlowConfigError):
			flows.required_host_data(item, Request(action='submit', task_key=item.tasks[0].task_key,
				result_key='需销售跟进'))

	def test_submit_does_not_expand_future_submissions(self):
		config = definition()
		config['queues'] = config['queues'][:2]
		config['stages'][0]['guards'] = [spec(HostA.name)]
		future = deepcopy(config['stages'][1])
		future.update(key='future', guards=[spec(HostB.name)])
		config['stages'].append(future)
		config['stages'][1]['outcome']['config']['继续跟进'] = {'move': {'stage': 'future'}}
		flows = loaded(HostA, HostB, config=config)
		item = create(flows, ctx(host_data=dict(ctx().host_data) | {'edge': 'current'})).patch.item
		requirements = flows.required_host_data(item,
			Request(action='submit', task_key=item.tasks[0].task_key, result_key='需销售跟进'))
		self.assertEqual(next(value for value in requirements if value.key == 'edge'), HostA.host_data_schema[0])

	def test_preflight_rejects_invalid_action_requests(self):
		flows = loaded()
		item = create(flows).patch.item
		for request in (Request(action='not_an_action'), Request(action='move'), Request(action='claim')):
			with self.subTest(request=request):
				with self.assertRaises(InputContractError):
					flows.required_host_data(item, request)

	def test_same_scope_schema_conflict_is_still_an_error(self):
		config = definition()
		config['stages'][0]['guards'] = [spec(HostA.name), spec(HostB.name)]
		flows = loaded(HostA, HostB, config=config)
		item = create(flows, ctx(host_data=dict(ctx().host_data) | {'edge': 'current'})).patch.item
		with self.assertRaises(FlowConfigError):
			flows.required_host_data(item, Request(action='claim', task_key=item.tasks[0].task_key))

	def test_rescue_guard_does_not_block_ordinary_actions_or_closed_projection(self):
		config = definition()
		config['stages'][0]['guards'] = [spec(HostA.name)]
		config['queues'][2]['guards'] = [spec(HostB.name)]
		flows = loaded(HostA, HostB, config=config)
		context = ctx(host_data=dict(ctx().host_data) | {'edge': 'current'})
		item = create(flows, context).patch.item
		requests = (Request(action='claim', task_key=item.tasks[0].task_key),
			Request(action='close', outcome='disposed'))
		for request in requests:
			with self.subTest(action=request.action):
				self.assertEqual(flows.act(item, request, context).decision, 'accepted')
				requirements = flows.required_host_data(item, request)
				self.assertEqual(next(value for value in requirements if value.key == 'edge'), HostA.host_data_schema[0])
		closed = flows.act(item, requests[1], context).patch.item
		entry = PickCandidate(candidate=flows.project(closed)[0], item=closed)
		with self.assertRaises(FlowConfigError):
			flows.required_host_data(entry, Request(action='reopen'))

	def test_create_and_explicit_targets_are_bounded(self):
		config = definition()
		config['stages'][1]['guards'] = [spec(HostA.name)]
		future = deepcopy(config['stages'][1])
		future.update(key='future', guards=[spec(HostB.name)])
		config['stages'].append(future)
		config['stages'][1]['outcome']['config']['继续跟进'] = {'move': {'stage': 'future'}}
		flows = loaded(HostA, HostB, config=config)
		item = create(flows).patch.item
		initial = flows.required_host_data(None, Request(action='create', item_id='new', flow_key='lead_a'))
		self.assertNotIn('edge', {value.key for value in initial})
		for primitive in ('move', 'reopen'):
			with self.subTest(primitive=primitive):
				requirements = flows.required_host_data(item, Request(action=primitive, target=Target(stage='sales')))
				self.assertEqual(next(value for value in requirements if value.key == 'edge'), HostA.host_data_schema[0])

	def test_timer_preflight_uses_the_stored_action(self):
		config = definition()
		config['stages'][1]['guards'] = [spec(HostA.name)]
		flows = loaded(HostA, config=config)
		item = act(flows, create(flows).patch.item, 'claim').patch.item
		task, timer = item.tasks[0], item.tasks[0].timers[0]
		request = Request(action='timer_fire', task_key=task.task_key, timer_key=timer.timer_key, due_at=timer.due_at)
		self.assertNotIn('edge', {value.key for value in flows.required_host_data(item, request)})
		timer = changed(timer, action=TimerAction(primitive='move', target=Target(stage='sales')))
		item = changed(item, tasks=(changed(task, timers=(timer,)),))
		requirements = flows.required_host_data(item, request)
		self.assertEqual(next(value for value in requirements if value.key == 'edge'), HostA.host_data_schema[0])

	def test_rescue_preflight_uses_candidate_target_without_client_target(self):
		first, second = definition(), definition()
		second['flow_key'] = 'other'
		second['queues'] = second['queues'][:2]
		second['stages'][0]['guards'] = [spec(HostA.name)]
		first['queues'][2]['reopen']['config']['target']['flow'] = 'other'
		flows = engine(HostA).load_flows([first, second])
		closed = act(flows, create(flows).patch.item, 'close', outcome='disposed').patch.item
		candidate = flows.project(closed)[0]
		entry = PickCandidate(candidate=candidate, item=closed)
		for source in (candidate, entry):
			with self.subTest(snapshot=isinstance(source, PickCandidate)):
				requirements = flows.required_host_data(source, Request(action='reopen'))
				self.assertEqual(next(value for value in requirements if value.key == 'edge'), HostA.host_data_schema[0])
		with self.assertRaises(InputContractError):
			flows.required_host_data(entry, Request(action='reopen', target=Target(stage='sales')))

class TimerPreviewTests(unittest.TestCase):
	def test_stale_callbacks_are_not_available(self):
		flows = loaded()
		item = act(flows, create(flows).patch.item, 'claim').patch.item
		task, timer = item.tasks[0], item.tasks[0].timers[0]
		request = Request(action='timer_fire', task_key=task.task_key, timer_key=timer.timer_key, due_at=timer.due_at)
		paused = apply_commands(item, (TimerCommand(operation='pause', timer_key=timer.timer_key,
			task_key=task.task_key),), ctx().now)
		closed = act(flows, item, 'close', outcome='disposed').patch.item
		cases = ((item, request, ctx()), (paused, request, ctx(now=timer.due_at)),
			(closed, request, ctx(now=timer.due_at)),
			(item, request.model_copy(update={'timer_key': 'missing'}), ctx(now=timer.due_at)),
			(item, request.model_copy(update={'due_at': timer.due_at - timedelta(seconds=1)}), ctx(now=timer.due_at)))
		for snapshot, callback, context in cases:
			with self.subTest(status=snapshot.status, callback=callback, now=context.now):
				self.assertEqual(flows.act(snapshot, callback, context).rejection.code, 'timer.stale')
				self.assertEqual(flows.available_actions(snapshot, context, requests=[callback]), ())

	def test_timer_guard_matches_execution_without_consuming_timer(self):
		config = definition()
		config['guards'].append(spec('actor_condition',
			catalog={'fields': [{'name': 'actor', 'label': '操作人', 'dataType': 'string'}]},
			fields={'actor': 'key'}, actions=['timer_fire'], triggers=['timer'],
			rule={'combinator': 'and', 'not': False,
				'rules': [{'field': 'actor', 'operator': '=', 'value': 'manager'}]}))
		flows = loaded(config=config)
		item = act(flows, create(flows).patch.item, 'claim').patch.item
		task, timer = item.tasks[0], item.tasks[0].timers[0]
		request = Request(action='timer_fire', task_key=task.task_key, timer_key=timer.timer_key, due_at=timer.due_at)
		denied, allowed = ctx(now=timer.due_at), ctx('manager', now=timer.due_at)
		self.assertEqual(flows.act(item, request, denied).rejection.code, 'actor.condition')
		self.assertEqual(flows.available_actions(item, denied, requests=[request]), ())
		before = item.model_dump()
		self.assertEqual(flows.available_actions(item, allowed, requests=[request]), (request,))
		self.assertEqual(item.model_dump(), before)
		self.assertEqual(flows.act(item, request, allowed).patch.item.tasks[0].status, 'waiting')

class RescueConfigOrderTests(unittest.TestCase):
	def test_invalid_target_queue_reports_config_error(self):
		for cross in (False, True):
			for queue in ('missing', 'rescue_pool'):
				with self.subTest(cross=cross, queue=queue):
					first, second = definition(), definition()
					second['flow_key'] = 'other'
					first['queues'][2]['reopen']['config']['target']['flow'] = 'other' if cross else 'lead_a'
					(second if cross else first)['stages'][0]['tasks']['config']['queue'] = queue
					definitions = [first, second] if cross else [first]
					with self.assertRaises(FlowConfigError):
						engine().load_flows(definitions)
					self.assertTrue(engine().validate_flows(definitions))

	def test_valid_cross_flow_rescue_config_still_loads(self):
		first, second = definition(), definition()
		second['flow_key'] = 'other'
		first['queues'][2]['reopen']['config']['target']['flow'] = 'other'
		self.assertEqual(engine().validate_flows([first, second]), ())
