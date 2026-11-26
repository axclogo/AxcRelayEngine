import unittest

from pydantic import BaseModel, ValidationError

from axc_relay_engine import (
	Action, ActionResult, Actor, Candidate, Decision, EmptyConfig, FlowConfigError, HostData,
	InputContractError, IntakePlan, ItemPatch, MergeDecision, ModelRequests, NeedModel, Outcome, PickCandidate,
	Plugin, PluginCall, PluginContractError, PluginRegistry, Rejection, Request, Target, Timer, TimerAction,
	TimerCommand, WorkItem,
)
from axc_relay_engine.definitions import PluginSpec
from axc_relay_engine.plugins.builtin import (
	AgingConfig, ConditionConfig, ActorConditionConfig, Destination, FieldDefinition, FIFO, FormConfig, HoldingLimit,
	LimitConfig, PriorityAging, SchemaForm, TagEligibility,
)
from axc_relay_engine.preconditions import check_action
from axc_relay_engine.state import check_item, changed
from axc_relay_engine.testing import NOW, act, create, ctx, definition, engine, loaded, spec
from axc_relay_engine.timing import apply_commands
from tests.test_condition_presets import (
	WORKER, decision as condition_decision, flow as condition_flow, load as load_condition,
)
from tests.test_scheduling import HostCompletion, HostGroup

class NoSchema(Plugin):
	name = 'edge_no_schema'
	slot = 'guard'

	def decide(self, call):
		return Decision(value=True)

class LooseConfig(BaseModel):
	value: int

class LooseSchema(Plugin):
	name = 'edge_loose'
	slot = 'guard'
	config_schema = LooseConfig

	def decide(self, call):
		return Decision(value=True)

class MissingDependency(Plugin):
	name = 'edge_missing_dependency'
	slot = 'guard'
	config_schema = EmptyConfig
	dependencies = ('edge_missing_module',)

	def decide(self, call):
		return Decision(value=True)

class PlainGuard(Plugin):
	name = 'edge_plain_guard'
	slot = 'guard'
	config_schema = EmptyConfig

	def decide(self, call):
		return True

class FalseGuard(Plugin):
	name = 'edge_false_guard'
	slot = 'guard'
	config_schema = EmptyConfig

	def decide(self, call):
		return Decision(value=False)

class AnswerGuard(Plugin):
	name = 'edge_answer_guard'
	slot = 'guard'
	config_schema = EmptyConfig

	def decide(self, call):
		return Decision(value=True, ai_answers={'x': {'ok': True}})

class EmptyModelEntry(Plugin):
	name = 'edge_empty_model_entry'
	slot = 'entry'
	config_schema = EmptyConfig

	@property
	def uses_model(self):
		return True

	def targets(self):
		return (Target(stage='nurture'),)

	def decide(self, call):
		return ModelRequests(model_requests=())

class ConflictModelEntry(EmptyModelEntry):
	name = 'edge_conflict_model_entry'

	def decide(self, call):
		first = NeedModel(request_id='x', model='a', prompt='p', response_schema={})
		second = NeedModel(request_id='x', model='b', prompt='p', response_schema={})
		return ModelRequests(model_requests=(first, second))

class AnswerEntry(EmptyModelEntry):
	name = 'edge_answer_entry'

	def decide(self, call):
		return Decision(value='nurture', ai_answers={'x': {'ok': True}})

class ModelReopen(Plugin):
	name = 'edge_model_reopen'
	slot = 'reopen'
	config_schema = EmptyConfig

	@property
	def uses_model(self):
		return True

	def targets(self):
		return (Target(stage='nurture'),)

	def decide(self, call):
		return NeedModel(request_id='x', model='m', prompt='p', response_schema={})

class UndeclaredRescue(Plugin):
	name = 'edge_undeclared_rescue'
	slot = 'reopen'
	config_schema = EmptyConfig

	def decide(self, call):
		return Decision(value=Target(stage='nurture'))

class ModelOrder(Plugin):
	name = 'edge_model_order'
	slot = 'order'
	config_schema = EmptyConfig

	@property
	def uses_model(self):
		return True

	def decide(self, call):
		return NeedModel(request_id='x', model='m', prompt='p', response_schema={})

class SourceIntake(Plugin):
	name = 'edge_source_intake'
	slot = 'intake'
	config_schema = EmptyConfig

	def decide(self, call):
		return Decision(value=())

class ModelMerge(Plugin):
	name = 'edge_model_merge'
	slot = 'merge'
	config_schema = EmptyConfig

	@property
	def uses_model(self):
		return True

	def decide(self, call):
		return NeedModel(request_id='x', model='m', prompt='p', response_schema={})

class HostA(Plugin):
	name = 'edge_host_a'
	slot = 'guard'
	config_schema = EmptyConfig
	host_data_schema = (HostData(key='edge', subject='item', schema={'type': 'string'}),)

	def decide(self, call):
		return Decision(value=True)

class HostB(HostA):
	name = 'edge_host_b'
	host_data_schema = (HostData(key='edge', subject='item', schema={'type': 'number'}),)

class ContractEdgeTests(unittest.TestCase):
	def test_outcome_and_timer_action_validation(self):
		with self.assertRaises(ValidationError):
			Outcome(primitive='move')
		with self.assertRaises(ValidationError):
			Outcome(primitive='close')
		with self.assertRaises(ValidationError):
			TimerAction(primitive='submit')
		with self.assertRaises(ValidationError):
			TimerAction(primitive='release', form_values={'x': 1})

	def test_result_and_merge_validation(self):
		item = WorkItem(item_id='x', flow_key='f', stage_key='s', status='open')
		patch = ItemPatch(item=item)
		with self.assertRaises(ValidationError):
			ActionResult(decision='rejected', rejection=Rejection(plugin='p', code='c', reason='r'), patch=patch)
		with self.assertRaises(ValidationError):
			MergeDecision(decision='attach')
		with self.assertRaises(ValidationError):
			MergeDecision(decision='conflict')

class RegistryEdgeTests(unittest.TestCase):
	def test_registration_and_binding_errors(self):
		registry = PluginRegistry()
		with self.assertRaises(FlowConfigError):
			registry.register(object)
		with self.assertRaises(FlowConfigError):
			registry.register(NoSchema)
		with self.assertRaises(FlowConfigError):
			registry.register(LooseSchema)
		registry.register(TagEligibility)
		with self.assertRaises(FlowConfigError):
			registry.register(TagEligibility)
		registry.register(MissingDependency)
		with self.assertRaises(FlowConfigError):
			registry.bind(PluginSpec(plugin='tag_eligibility'), 'guard')
		with self.assertRaises(FlowConfigError):
			registry.bind(PluginSpec(plugin='edge_missing_dependency'), 'guard')

class RuntimeEdgeTests(unittest.TestCase):
	def test_plugin_return_contracts(self):
		config = definition()
		config['guards'].append(spec('edge_plain_guard'))
		with self.assertRaises(PluginContractError):
			create(loaded(PlainGuard, config=config))
		config = definition()
		config['guards'].append(spec('edge_false_guard'))
		with self.assertRaises(PluginContractError):
			create(loaded(FalseGuard, config=config))
		config = definition()
		config['guards'].append(spec('edge_answer_guard'))
		with self.assertRaises(PluginContractError):
			create(loaded(AnswerGuard, config=config))

	def test_model_request_contracts(self):
		config = definition()
		config['entry'] = spec('edge_empty_model_entry')
		with self.assertRaises(PluginContractError):
			create(loaded(EmptyModelEntry, config=config))
		config = definition()
		config['entry'] = spec('edge_conflict_model_entry')
		with self.assertRaises(PluginContractError):
			create(loaded(ConflictModelEntry, config=config))
		config = definition()
		config['entry'] = spec('edge_answer_entry')
		with self.assertRaises(PluginContractError):
			create(loaded(AnswerEntry, config=config))

	def test_model_plugin_without_context_and_candidate_failure(self):
		config = definition()
		config['queues'][2]['claim'] = 'pick_any'
		config['queues'][2]['reopen'] = spec('edge_model_reopen')
		flows = loaded(ModelReopen, config=config)
		item = act(flows, create(flows).patch.item, 'claim').patch.item
		closed = changed(item, status='closed', outcome='disposed', closed_at=NOW, tasks=())
		with self.assertRaises(InputContractError):
			flows.project(closed)
		config = definition()
		config['queues'] = config['queues'][:2]
		config['queues'][0]['order'] = spec('edge_model_order')
		base = loaded()
		item = create(base).patch.item
		flows = loaded(ModelOrder, config=config)
		self.assertIsInstance(flows.project(item, ctx()), ModelRequests)

class StateEdgeTests(unittest.TestCase):
	def test_check_item_errors(self):
		flows = loaded()
		item = create(flows).patch.item
		timer = Timer(timer_key='same', action=TimerAction(primitive='release'), due_at=NOW)
		task = item.tasks[0]
		cases = [
			changed(item, flow_key='missing'),
			changed(item, stage_key='missing'),
			changed(item, tasks=(task, task)),
			changed(item, status='closed', closed_at=NOW),
			changed(item, outcome='disposed'),
			changed(item, tasks=(changed(task, owner='alice'),)),
			changed(item, tasks=(changed(task, status='done', owner='alice', result_key='继续', timers=(timer,)),)),
			changed(item, tasks=(changed(task, last_released_by='alice'),)),
			changed(item, tasks=(changed(task, timers=(timer,)),), timers=(timer,)),
		]
		for value in cases:
			with self.subTest(value=value):
				with self.assertRaises(InputContractError):
					check_item(value, flows._flows)

class TimingEdgeTests(unittest.TestCase):
	def test_apply_command_errors(self):
		flows = loaded()
		item = act(flows, create(flows).patch.item, 'claim').patch.item
		task = item.tasks[0]
		with self.assertRaises(PluginContractError):
			apply_commands(item, [{}], NOW)
		with self.assertRaises(PluginContractError):
			apply_commands(item, [TimerCommand(operation='cancel', timer_key='x', task_key='missing')], NOW)
		with self.assertRaises(PluginContractError):
			apply_commands(item, [TimerCommand(operation='pause', timer_key='missing', task_key=task.task_key)], NOW)

class BaseEdgeTests(unittest.TestCase):
	def test_plugin_defaults(self):
		self.assertEqual(FIFO(EmptyConfig()).queues(), ())
		with self.assertRaises(NotImplementedError):
			Plugin(EmptyConfig()).decide(PluginCall())

	def test_precondition_errors(self):
		flows = loaded()
		item = create(flows).patch.item
		with self.assertRaises(InputContractError):
			check_action(None, Action(primitive='claim', display_action='claim', task_key='x'), ctx(), flows._flows['lead_a'])
		with self.assertRaises(InputContractError):
			flows.act(item, Request(action='claim', task_key='missing'), ctx())

class BuiltinEdgeTests(unittest.TestCase):
	def test_holding_limit_and_form_validation(self):
		flows = loaded()
		item = create(flows).patch.item
		task = item.tasks[0]
		action = Action(primitive='claim', display_action='claim', task_key=task.task_key)
		plugin = HoldingLimit(LimitConfig(max_owned=1))
		with self.assertRaises(InputContractError):
			plugin.decide(PluginCall(item=item, task=task, action=action, ctx=ctx(host_data={'owned_count': []})))
		with self.assertRaises(InputContractError):
			plugin.decide(PluginCall(item=item, task=task, action=action, ctx=ctx(host_data={'owned_count': {'alice': -1}})))
		owned = changed(task, status='owned', owner='alice')
		self.assertTrue(plugin.decide(PluginCall(item=changed(item, tasks=(owned,)), task=owned, action=action,
			ctx=ctx(host_data={'owned_count': {'alice': 5}}))).value)
		with self.assertRaises(ValidationError):
			FormConfig(fields=[FieldDefinition(key='a', kind='text', required=True),
				FieldDefinition(key='a', kind='text', required=True)], results=['x'])
		with self.assertRaises(ValidationError):
			FormConfig(fields=[], results=[])
		with self.assertRaises(ValidationError):
			Destination()
		with self.assertRaises(ValidationError):
			Destination(move=Target(stage='sales'), close='done')

	def test_schema_form_optional_and_condition_config(self):
		schema = SchemaForm(FormConfig(fields=[FieldDefinition(key='note', kind='text', required=False)], results=['ok']))
		action = Action(primitive='submit', display_action='submit', task_key='t', result_key='ok')
		self.assertEqual(schema.decide(PluginCall(action=action)).value.form_values, {})
		with self.assertRaises(ValidationError):
			ConditionConfig(catalog={'fields': []}, fields={})
		with self.assertRaises(ValidationError):
			ConditionConfig(catalog={'fields': []}, fields={}, decision={'model': 'm'}, models=['m', 'm'])
		with self.assertRaises(ValidationError):
			ActorConditionConfig(catalog={'fields': []}, fields={}, rule={'combinator': 'and', 'not': False, 'rules': []},
				actions=[], triggers=['user'])
		with self.assertRaises(ValidationError):
			ActorConditionConfig(catalog={'fields': []}, fields={}, rule={'combinator': 'and', 'not': False, 'rules': []},
				actions=['close', 'close'], triggers=['user'])
		closed = WorkItem(item_id='x', flow_key='f', stage_key='s', status='closed', outcome='disposed', closed_at=NOW)
		self.assertEqual(PriorityAging(AgingConfig(minutes_per_level=60)).decide(PluginCall(item=closed)).value, NOW)

	def test_condition_entry_input_and_reopen_pending(self):
		flows = load_condition(condition_flow())
		with self.assertRaises(InputContractError):
			flows.route_entry(['condition'], [], WORKER)
		config = condition_flow()
		config['queues'][1]['claim'] = 'pick_any'
		config['queues'][1]['reopen']['config'] = {
			'catalog': {'fields': [{'name': 'outcome', 'label': 'O', 'dataType': 'string'}]},
			'fields': {'outcome': 'outcome'}, 'decision': condition_decision('outcome'),
			'models': ['m'], 'locale': 'en', 'target': {'stage': 'inbox'},
		}
		flows = load_condition(config)
		item = flows.act(None, Request(action='create', item_id='pending', flow_key='condition',
			attributes={'source': 'lead'}), WORKER).patch.item
		closed = changed(item, status='closed', outcome='disposed', closed_at=NOW, tasks=())
		self.assertIsInstance(flows.project(closed, WORKER), ModelRequests)

class FlowEdgeTests(unittest.TestCase):
	def setUp(self):
		self.flows = loaded()
		self.item = create(self.flows).patch.item

	def test_request_contract_errors(self):
		flows, item = self.flows, self.item
		requests = [
			Request(action='create', item_id='x'),
			Request(action='claim', item_id='x', task_key=item.tasks[0].task_key),
			Request(action='move'),
			Request(action='close'),
			Request(action='claim'),
			Request(action='submit', task_key=item.tasks[0].task_key),
			Request(action='claim', task_key=item.tasks[0].task_key, result_key='x'),
			Request(action='timer_fire'),
			Request(action='claim', task_key=item.tasks[0].task_key, timer_key='x'),
		]
		for request in requests:
			with self.subTest(request=request):
				with self.assertRaises(InputContractError):
					flows.act(item, request, ctx())
		with self.assertRaises(InputContractError):
			flows.act(None, Request(action='create', flow_key='lead_a'), ctx())
		with self.assertRaises(InputContractError):
			flows.act(None, Request(action='create', flow_key='missing', item_id='x'), ctx())
		with self.assertRaises(InputContractError):
			flows.act(item, Request(action='unknown'), ctx())
		with self.assertRaises(InputContractError):
			flows.act(item, Request(action='处置', outcome='converted'), ctx())
		with self.assertRaises(InputContractError):
			flows.act(item, Request(action='move', target=Target(flow='missing', stage='sales')), ctx())

	def test_route_entry_and_projection_edges(self):
		flows, item = self.flows, self.item
		with self.assertRaises(InputContractError):
			flows.route_entry(['missing'], {}, ctx())
		claimed = act(flows, item, 'claim', ctx(tags=frozenset({'培育'}))).patch.item
		self.assertEqual(flows.project(claimed), ())
		config = definition()
		config['stages'][0]['tasks'] = spec('host_group', queue='nurture_pool', count=2)
		config['stages'][0]['completion'] = spec('host_completion')
		config['stages'][0]['form'] = spec('schema_form', fields=[], results=['继续'])
		config['stages'][0]['outcome'] = {'plugin': 'result_map', 'config': {'继续': 'stay'}}
		config['stages'][0]['timers'] = []
		config['stages'][0]['tasks']['config']['count'] = 2
		with self.assertRaises(FlowConfigError):
			engine(HostGroup, HostCompletion).load_flows([config])

	def test_pick_next_edges(self):
		flows, item = self.flows, self.item
		candidate = flows.project(item)[0]
		bad_item = changed(candidate, item_id='other')
		with self.assertRaises(InputContractError):
			flows.pick_next([PickCandidate(candidate=bad_item, item=item)], ctx())
		bad_queue = changed(candidate, queue_key='missing')
		with self.assertRaises(InputContractError):
			flows.pick_next([PickCandidate(candidate=bad_queue, item=item)], ctx())
		bad_task = changed(candidate, task_key='missing')
		self.assertEqual(flows.pick_next([PickCandidate(candidate=bad_task, item=item)], ctx()).rejection.code,
			'queue.exhausted')
		pick_flows = loaded(config=definition('pick_next'))
		pick_item = create(pick_flows).patch.item
		pick_candidate = changed(pick_flows.project(pick_item)[0], task_key='missing')
		self.assertEqual(pick_flows.pick_next([PickCandidate(candidate=pick_candidate, item=pick_item)],
			ctx()).rejection.code, 'queue.exhausted')
		open_candidate = Candidate(kind='reopen', item_id=item.item_id, task_key=None, queue_key='rescue_pool',
			rank=NOW, eligibility_tags=frozenset({'挽回'}))
		self.assertEqual(flows.pick_next([PickCandidate(candidate=open_candidate, item=item)], ctx()).rejection.code,
			'queue.exhausted')
		converted = flows.act(item, Request(action='close', outcome='converted'), ctx()).patch.item
		converted_candidate = Candidate(kind='reopen', item_id=converted.item_id, task_key=None,
			queue_key='rescue_pool', rank=NOW, eligibility_tags=frozenset({'挽回'}))
		self.assertEqual(flows.pick_next([PickCandidate(candidate=converted_candidate, item=converted)],
			ctx()).rejection.code, 'queue.exhausted')
		disposed = flows.act(item, Request(action='close', outcome='disposed'), ctx()).patch.item
		disposed_candidate = Candidate(kind='reopen', item_id=disposed.item_id, task_key=None,
			queue_key='rescue_pool', rank=NOW, eligibility_tags=frozenset({'挽回'}))
		self.assertEqual(flows.pick_next([PickCandidate(candidate=disposed_candidate, item=disposed)],
			ctx(tags=frozenset())).rejection.code, 'queue.exhausted')

	def test_reopen_edges(self):
		config = condition_flow()
		config['queues'][1]['claim'] = 'pick_any'
		config['queues'][1]['order'] = spec('edge_model_order')
		flows = loaded(ModelOrder, config=config)
		item = flows.act(None, Request(action='create', item_id='projection', flow_key='condition',
			attributes={'source': 'lead'}), WORKER).patch.item
		closed = changed(item, status='closed', outcome='disposed', closed_at=NOW, tasks=())
		self.assertIsInstance(flows.project(closed, WORKER), ModelRequests)
		config = condition_flow()
		config['guards'] = [{'plugin': 'actor_condition', 'config': {
			'catalog': {'fields': [{'name': 'level', 'label': '级别', 'dataType': 'string'}]},
			'fields': {'level': 'attributes.level'},
			'rule': {'combinator': 'and', 'not': False,
				'rules': [{'field': 'level', 'operator': '=', 'value': 'manager'}]},
			'actions': ['reopen'], 'triggers': ['derived'],
		}}]
		flows = load_condition(config)
		item = flows.act(None, Request(action='create', item_id='guard', flow_key='condition',
			attributes={'source': 'lead'}), WORKER).patch.item
		closed = flows.act(item, Request(action='处置'), WORKER).patch.item
		candidate = flows.project(closed)[0]
		rescuer = ctx('rescuer', tags=frozenset({'rescuer'})).model_copy(
			update={'actor': Actor(key='rescuer', tags=frozenset({'rescuer'}), attributes={'level': None})})
		result = flows.pick_next([PickCandidate(candidate=candidate, item=closed)], rescuer)
		self.assertEqual(result.rejection.code, 'queue.exhausted')
		config = definition()
		config['queues'][2]['reopen'] = spec('edge_undeclared_rescue')
		flows = loaded(UndeclaredRescue, config=config)
		item = flows.act(None, Request(action='create', item_id='target', flow_key='lead_a'), ctx()).patch.item
		closed = changed(item, status='closed', outcome='disposed', closed_at=NOW, tasks=())
		with self.assertRaises(PluginContractError):
			flows.project(closed)

	def test_required_host_data_edges(self):
		flows, item = self.flows, self.item
		with self.assertRaises(InputContractError):
			flows.required_host_data(None, Request(action='create', flow_key='missing', item_id='x'))
		self.assertTrue(flows.required_host_data(None, Request(action='create', flow_key='lead_a', item_id='x')))
		requirements = flows.required_host_data(item, Request(action='move', target=Target(stage='sales')))
		self.assertTrue(requirements)
		second = definition()
		second['flow_key'] = 'other'
		second['queues'] = second['queues'][:2]
		flows = engine().load_flows([definition(), second])
		candidate = Candidate(kind='task', item_id='x', task_key='t', queue_key='nurture_pool', rank=NOW,
			eligibility_tags=frozenset())
		with self.assertRaises(InputContractError):
			flows.required_host_data(candidate, Request(action='claim', task_key='t'))
		config = definition()
		config['guards'].append(spec('edge_host_a'))
		config['guards'].append(spec('edge_host_b'))
		flows = loaded(HostA, HostB, config=config)
		with self.assertRaises(FlowConfigError):
			flows.required_host_data(item, Request(action='claim', task_key=item.tasks[0].task_key))
		with self.assertRaises(InputContractError):
			flows.project(item, 'bad')

	def test_intake_edges(self):
		flows = loaded()
		with self.assertRaises(InputContractError):
			flows.plan_intake('missing', {}, ctx())
		with self.assertRaises(InputContractError):
			flows.resolve_intake(IntakePlan(item_id='x', flow_key='missing', attributes={}), [], ctx())
		config = definition()
		config['merge'] = spec('edge_model_merge')
		flows = loaded(ModelMerge, config=config)
		result = flows.resolve_intake(IntakePlan(item_id='x', flow_key='lead_a', attributes={}), [], ctx())
		self.assertIsInstance(result, ModelRequests)
		config = definition()
		config['actions']['创建'] = 'create'
		config['actions']['计时'] = 'timer_fire'
		flows = loaded(config=config)
		self.assertTrue(flows.available_actions(create(flows).patch.item, ctx()))

class EngineEdgeTests(unittest.TestCase):
	def test_flow_validation_errors(self):
		with self.assertRaises(FlowConfigError):
			engine().load_flows([definition(), definition()])
		source = definition()
		source['sources'] = {'same': spec('edge_source_intake')}
		other = definition()
		other['flow_key'] = 'other'
		other['sources'] = {'same': spec('edge_source_intake')}
		with self.assertRaises(FlowConfigError):
			engine(SourceIntake).load_flows([source, other])
		self.assertEqual(engine().validate_flows([definition()]), ())
		config = definition()
		config['stages'][0]['key'] = ''
		with self.assertRaises(FlowConfigError):
			engine().load_flows([config])
		config = definition()
		config['outcomes'].append('disposed')
		with self.assertRaises(FlowConfigError):
			engine().load_flows([config])
		config = definition()
		config['stages'][1]['outcome']['config']['成交'] = {'close': 'missing'}
		with self.assertRaises(FlowConfigError):
			engine().load_flows([config])
		config = definition()
		config['queues'].append({'key': 'unused', 'kind': 'reopen', 'claim': 'pick_any',
			'eligibility': spec('tag_eligibility', tags=['x']), 'order': spec('fifo')})
		with self.assertRaises(FlowConfigError):
			engine().load_flows([config])
		config = definition()
		config['queues'][0]['claim'] = 'assign_only'
		del config['queues'][0]['assign']
		with self.assertRaises(FlowConfigError):
			engine().load_flows([config])
		config = definition()
		config['actions']['错误'] = {'primitive': 'close', 'outcome': 'missing'}
		with self.assertRaises(FlowConfigError):
			engine().load_flows([config])
		config = definition()
		config['stages'][1]['tasks'] = spec('single_task', queue='missing')
		with self.assertRaises(FlowConfigError):
			engine().load_flows([config])
		config = definition()
		config['queues'][2]['claim'] = 'pick_any'
		self.assertTrue(loaded(config=config))
