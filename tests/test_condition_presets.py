import unittest

from axc_relay_engine import (
	Actor, Engine, EngineContext, FlowConfigError, InputContractError, PickCandidate,
	PluginRegistry, PRESET_PLUGINS, Request, Target,
)
from examples.scrm import context as scrm_context, load_flows as scrm_flows, scenario
from axc_relay_engine.testing import NOW, act, ctx, spec
from tests.test_scheduling import HostCompletion, HostGroup

WORKER = ctx().model_copy(update={'actor': Actor(key='alice', tags=frozenset({'worker'}),
	attributes={'level': None})})
RESCUER = ctx('rescuer', tags=frozenset({'rescuer'}))
MANAGER = EngineContext(actor=Actor(key='manager', tags=frozenset({'worker'}), attributes={'level': 'manager'}),
	now=NOW)

def flow():
	return {
		'flow_key': 'condition', 'name': '条件', 'merge': 'none', 'outcomes': ['done', 'disposed'],
		'actions': {'领取': 'claim', '跟进': 'submit', '掉落': 'release',
			'处置': {'primitive': 'close', 'outcome': 'disposed'}},
		'entry': {'plugin': 'condition_entry', 'config': {
			'catalog': {'fields': [{'name': 'source', 'label': '来源', 'dataType': 'string'}]},
			'fields': {'source': 'attributes.source'},
			'rule': {'combinator': 'and', 'not': False,
				'rules': [{'field': 'source', 'operator': '=', 'value': 'lead'}]},
			'stage': 'inbox',
		}},
		'queues': [
			{'key': 'pool', 'claim': 'pick_any',
				'eligibility': spec('tag_eligibility', tags=['worker']), 'order': spec('fifo')},
			{'key': 'rescue', 'kind': 'reopen', 'claim': 'pick_next',
				'reopen': {'plugin': 'condition_reopen', 'config': {
					'catalog': {'fields': [{'name': 'outcome', 'label': '结局', 'dataType': 'string'}]},
					'fields': {'outcome': 'outcome'},
					'rule': {'combinator': 'and', 'not': False,
						'rules': [{'field': 'outcome', 'operator': '=', 'value': 'disposed'}]},
					'target': {'stage': 'inbox'},
				}},
				'eligibility': spec('tag_eligibility', tags=['rescuer']), 'order': spec('fifo')},
		],
		'stages': [{'key': 'inbox', 'name': '待处理', 'tasks': spec('single_task', queue='pool'),
			'form': spec('schema_form', fields=[], results=['继续']),
			'outcome': {'plugin': 'condition_outcome', 'config': {
				'catalog': {'fields': [{'name': 'release_count', 'label': '回收', 'dataType': 'number'}]},
				'fields': {'release_count': 'counters.release'},
				'rule': {'combinator': 'and', 'not': False,
					'rules': [{'field': 'release_count', 'operator': '>=', 'value': 1}]},
				'matched': {'close': 'done'}, 'unmatched': 'stay',
			}}}],
		'guards': [], 'timers': [],
	}

def load(config=None, plugins=()):
	registry = PluginRegistry()
	registry.register_many(PRESET_PLUGINS)
	registry.register_many(plugins)
	return Engine(registry).load_flows([config or flow()])

def create(flows, attributes=None, context=None, item_id='item'):
	attributes = {'source': 'lead'} if attributes is None else attributes
	result = flows.act(None, Request(action='create', item_id=item_id, flow_key='condition',
		attributes=attributes), context or ctx())
	assert result.decision == 'accepted', result
	return result.patch.item

class ConditionEntryTests(unittest.TestCase):
	def test_rule_entry_create_and_route(self):
		flows = load()
		self.assertEqual(create(flows).stage_key, 'inbox')
		self.assertEqual(flows.route_entry(['condition'], {'source': 'lead'}, ctx()).stage_key, 'inbox')
		self.assertIsNone(flows.route_entry(['condition'], {'source': 'other'}, ctx()))
		rejected = flows.act(None, Request(action='create', item_id='other', flow_key='condition',
			attributes={'source': 'other'}), ctx())
		self.assertEqual(rejected.rejection.code, 'entry.unmatched')
		with self.assertRaises(InputContractError):
			flows.act(None, Request(action='create', item_id='missing', flow_key='condition',
				attributes={}), ctx())
		with self.assertRaises(ValueError):
			create(flows, {'source': 1}, item_id='wrong_type')

class ConditionOutcomeTests(unittest.TestCase):
	def test_counter_condition_switches_destination(self):
		flows = load()
		item = act(flows, create(flows, item_id='stay'), 'claim', WORKER).patch.item
		stayed = act(flows, item, 'submit', WORKER, result_key='继续')
		self.assertEqual(stayed.decision, 'accepted')
		self.assertEqual(stayed.patch.item.status, 'open')
		self.assertEqual(stayed.patch.item.tasks[0].owner, 'alice')
		self.assertEqual(stayed.patch.item.counters, {'release': 0, 'reopen': 0})
		stayed_evidence = next(item for item in stayed.records[0].decided_by if item.plugin == 'condition_outcome')
		self.assertEqual(stayed_evidence.rule_ref, 'unmatched')

		item = create(flows, item_id='close')
		item = act(flows, item, 'claim', WORKER).patch.item
		item = act(flows, item, 'release', WORKER).patch.item
		item = act(flows, item, 'claim', WORKER).patch.item
		closed = act(flows, item, 'submit', WORKER, result_key='继续')
		self.assertEqual(closed.patch.item.status, 'closed')
		self.assertEqual(closed.patch.item.outcome, 'done')
		self.assertEqual(closed.patch.item.counters, {'release': 1, 'reopen': 0})
		closed_evidence = next(item for item in closed.records[0].decided_by if item.plugin == 'condition_outcome')
		self.assertEqual(closed_evidence.rule_ref, 'matched')

	def test_form_and_result_sources(self):
		config = flow()
		config['stages'][0]['form']['config']['fields'] = [{'key': 'note', 'kind': 'text', 'required': True}]
		config['stages'][0]['outcome'] = {'plugin': 'condition_outcome', 'config': {
			'catalog': {'fields': [{'name': 'result', 'label': '结果', 'dataType': 'string'},
				{'name': 'note', 'label': '备注', 'dataType': 'string'}]},
			'fields': {'result': 'result_key', 'note': 'form.note'},
			'rule': {'combinator': 'and', 'not': False, 'rules': [
				{'field': 'result', 'operator': '=', 'value': '继续'},
				{'field': 'note', 'operator': '=', 'value': 'ok'}]},
			'matched': {'close': 'done'}, 'unmatched': 'stay',
		}}
		flows = load(config)
		item = act(flows, create(flows, item_id='form'), 'claim', WORKER).patch.item
		accepted = act(flows, item, 'submit', WORKER, result_key='继续', form_values={'note': 'ok'})
		self.assertEqual((accepted.patch.item.status, accepted.patch.item.outcome), ('closed', 'done'))

	def test_multitask_condition_outcome_cannot_release(self):
		config = flow()
		config['queues'] = config['queues'][:1]
		config['stages'][0]['tasks'] = spec('host_group', queue='pool', count=2)
		config['stages'][0]['completion'] = spec('host_completion')
		config['stages'][0]['outcome']['config'].update(matched='release', unmatched='stay')
		with self.assertRaises(FlowConfigError):
			load(config, (HostGroup, HostCompletion))

class ConditionReopenTests(unittest.TestCase):
	def test_first_rescue_reads_zero_and_next_rescue_reads_one(self):
		config = flow()
		config['queues'][1]['reopen']['config'].update(
			catalog={'fields': [{'name': 'count', 'label': '挽回次数', 'dataType': 'number'}]},
			fields={'count': 'counters.reopen'},
			rule={'combinator': 'and', 'not': False,
				'rules': [{'field': 'count', 'operator': '=', 'value': 0}]})
		flows = load(config)
		closed = act(flows, create(flows), 'close', outcome='disposed')
		self.assertEqual(len(closed.candidates), 1)
		rescued = flows.pick_next([PickCandidate(candidate=closed.candidates[0], item=closed.patch.item)], RESCUER)
		self.assertEqual(rescued.patch.item.counters, {'release': 0, 'reopen': 1})
		closed_again = act(flows, rescued.patch.item, 'close', RESCUER, outcome='disposed')
		self.assertEqual(closed_again.candidates, ())
		self.assertEqual(closed_again.patch.item.counters, {'release': 0, 'reopen': 1})

	def test_only_matching_closed_items_are_candidates(self):
		flows = load()
		done = act(flows, create(flows, item_id='done'), 'claim', WORKER).patch.item
		done = act(flows, done, 'release', WORKER).patch.item
		done = act(flows, done, 'claim', WORKER).patch.item
		done = act(flows, done, 'submit', WORKER, result_key='继续').patch.item
		self.assertEqual(done.outcome, 'done')
		self.assertEqual(flows.project(done), ())
		disposed = act(flows, create(flows, item_id='rescue'), '处置', WORKER).patch.item
		candidate = flows.project(disposed)[0]
		self.assertEqual((candidate.kind, candidate.queue_key), ('reopen', 'rescue'))
		result = flows.pick_next([PickCandidate(candidate=candidate, item=disposed)], RESCUER)
		self.assertEqual(result.decision, 'accepted')
		self.assertEqual(result.patch.item.status, 'open')
		self.assertEqual(result.patch.item.stage_key, 'inbox')
		self.assertEqual(result.patch.item.tasks[0].owner, 'rescuer')
		self.assertEqual(result.patch.item.counters['reopen'], 1)

def actor_flow():
	config = flow()
	config['stages'][0]['outcome'] = {'plugin': 'result_map', 'config': {'继续': {'close': 'disposed'}}}
	config['guards'] = [{'plugin': 'actor_condition', 'config': {
		'catalog': {'fields': [{'name': 'level', 'label': '级别', 'dataType': 'string'}]},
		'fields': {'level': 'attributes.level'},
		'rule': {'combinator': 'and', 'not': False,
			'rules': [{'field': 'level', 'operator': '=', 'value': 'manager'}]},
		'actions': ['close'], 'triggers': ['user'],
	}}]
	return config

class ActorConditionTests(unittest.TestCase):
	def test_default_available_actions_honors_partial_guard(self):
		config = flow()
		config['actions']['重开'] = 'reopen'
		config['guards'] = [{'plugin': 'actor_condition', 'config': {
			'catalog': {'fields': [{'name': 'level', 'label': '级别', 'dataType': 'string'}]},
			'fields': {'level': 'attributes.level'},
			'rule': {'combinator': 'and', 'not': False,
				'rules': [{'field': 'level', 'operator': '=', 'value': 'manager'}]},
			'actions': ['reopen'], 'triggers': ['user'],
		}}]
		flows = load(config)
		worker = WORKER
		item = flows.act(None, Request(action='create', item_id='available', flow_key='condition',
			attributes={'source': 'lead'}), worker).patch.item
		closed = act(flows, item, '处置', worker).patch.item
		self.assertNotIn('重开', [request.action for request in flows.available_actions(closed, worker)])
		self.assertIn('重开', [request.action for request in flows.available_actions(closed, MANAGER)])
		precise = Request(action='重开', target=Target(stage='inbox'))
		self.assertEqual(flows.available_actions(closed, worker, requests=[precise]), ())
		self.assertEqual(flows.act(closed, precise, worker).rejection.code, 'actor.condition')

	def test_tags_source(self):
		config = actor_flow()
		config['guards'][0]['config'].update(
			catalog={'fields': [{'name': 'role', 'label': '角色', 'dataType': 'array',
				'values': [{'value': 'manager', 'label': 'Manager'}]}]},
			fields={'role': 'tags'},
			rule={'combinator': 'and', 'not': False,
				'rules': [{'field': 'role', 'operator': 'hasAny', 'value': ['manager']}]})
		flows = load(config)
		item = create(flows, item_id='tags')
		boss = ctx('boss', tags=frozenset({'manager'}))
		self.assertEqual(act(flows, item, '处置', boss).decision, 'accepted')
		self.assertEqual(act(flows, item, '处置', WORKER).rejection.code, 'actor.condition')

	def test_actions_and_triggers_scope(self):
		flows = load(actor_flow())
		worker_item = create(flows, item_id='worker')
		self.assertEqual(act(flows, worker_item, 'claim', WORKER).decision, 'accepted')
		denied = act(flows, worker_item, '处置', WORKER)
		self.assertEqual(denied.rejection.code, 'actor.condition')
		self.assertEqual(act(flows, worker_item, '处置', MANAGER).decision, 'accepted')
		derived = act(flows, create(flows, item_id='derived'), 'claim', WORKER).patch.item
		derived = act(flows, derived, 'submit', WORKER, result_key='继续')
		self.assertEqual(derived.decision, 'accepted')
		self.assertEqual(derived.patch.item.outcome, 'disposed')
		rescued = flows.pick_next([PickCandidate(candidate=flows.project(derived.patch.item)[0],
			item=derived.patch.item)], RESCUER)
		self.assertEqual(rescued.decision, 'accepted')
		self.assertEqual(rescued.patch.item.tasks[0].owner, 'rescuer')

class ConditionConfigTests(unittest.TestCase):
	def test_invalid_catalogs_rules_and_sources(self):
		cases = []
		for fields in ({}, {'source': 'attributes.source', 'extra': 'attributes.extra'},
			{'source': 'attributes'}, {'source': 'counters.source'}):
			config = flow()
			config['entry']['config']['fields'] = fields
			cases.append(config)
		config = flow()
		config['entry']['config']['rule'] = {'combinator': 'and', 'not': False,
			'rules': [{'field': 'missing', 'operator': '=', 'value': 'x'}]}
		cases.append(config)
		config = flow()
		config['entry']['config']['catalog'] = {'fields': [
			{'name': 'source', 'label': '来源', 'dataType': 'number', 'values': [{'value': 'a', 'label': 'A'}]}]}
		cases.append(config)
		for config in cases:
			with self.subTest(config=config['entry']['config']):
				with self.assertRaises(FlowConfigError):
					load(config)

	def test_removed_ai_decision_options_are_rejected(self):
		for slot, key in (('entry', None), ('guards', 0)):
			for option, value in (('decision', {}), ('models', ['m']), ('locale', 'en')):
				with self.subTest(slot=slot, option=option):
					config = actor_flow() if slot == 'guards' else flow()
					target = config['guards'][0] if key is not None else config['entry']
					target['config'][option] = value
					with self.assertRaises(FlowConfigError):
						load(config)
	def test_all_condition_plugins_are_registered(self):
		names = {plugin.name for plugin in PRESET_PLUGINS}
		self.assertTrue({'condition_entry', 'condition_outcome', 'condition_reopen', 'actor_condition'} <= names)

class ScrmEndToEndTests(unittest.TestCase):
	def test_full_flow_with_condition_entry_and_reopen(self):
		result = scenario()
		self.assertEqual((result['created'].stage_key, result['created'].status), ('nurture', 'open'))
		self.assertEqual(result['moved'].stage_key, 'sales')
		self.assertEqual(result['released'].tasks[0].status, 'waiting')
		self.assertEqual((result['disposed'].status, result['disposed'].outcome), ('closed', 'disposed'))
		self.assertEqual(result['rescued'].counters, {'release': 1, 'reopen': 1})
		self.assertEqual(result['rescued'].attributes, {'source': 'douyin'})
		self.assertEqual((result['rescued'].status, result['rescued'].stage_key), ('open', 'nurture'))
		self.assertEqual(result['rescued'].tasks[0].owner, 'carol')
		self.assertGreaterEqual(result['rescued'].tasks[0].enqueued_at, result['disposed'].closed_at)

	def test_route_entry_uses_the_same_condition(self):
		flows = scrm_flows()
		context = scrm_context('alice', ['培育'])
		match = flows.route_entry(['lead_a'], {'source': 'douyin'}, context)
		self.assertEqual((match.flow_key, match.stage_key), ('lead_a', 'nurture'))
		self.assertIsNone(flows.route_entry(['lead_a'], {'source': 'other'}, context))
		rejected = flows.act(None, Request(action='create', item_id='other', flow_key='lead_a',
			attributes={'source': 'other'}), context)
		self.assertEqual(rejected.rejection.code, 'entry.unmatched')
