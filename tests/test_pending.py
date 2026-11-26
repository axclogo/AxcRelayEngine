import unittest

from axc_relay_engine import Decision, EmptyConfig, FlowConfigError, ModelRequests, NeedModel, Outcome, Plugin
from axc_relay_engine.testing import FixedEntry, HostRescue, act, create, ctx, definition, engine, loaded, spec

class HostModelOutcome(Plugin):
	name = 'host_model_outcome'
	slot = 'outcome'
	config_schema = EmptyConfig

	@property
	def uses_model(self):
		return True

	def decide(self, call):
		key = 'host-model-request'
		if key not in call.ctx.ai_answers:
			return NeedModel(request_id=key, model='host-model', prompt='Decide the next action', response_schema={})
		return Decision(value=Outcome(primitive='close', outcome='disposed'),
			ai_answers={key: call.ctx.ai_answers[key]})

class HostModelTimer(Plugin):
	name = 'host_model_timer'
	slot = 'timer'
	config_schema = EmptyConfig

	@property
	def uses_model(self):
		return True

	def decide(self, call):
		if self.name in call.ctx.ai_answers:
			return Decision(value=(), ai_answers={self.name: call.ctx.ai_answers[self.name]})
		return NeedModel(request_id=self.name, model='host-model', prompt='Decide timing', response_schema={})

class OtherModelTimer(HostModelTimer):
	name = 'other_model_timer'

class ModelGuard(HostModelTimer):
	name = 'model_guard'
	slot = 'guard'

class ModelTasks(HostModelTimer):
	name = 'model_tasks'
	slot = 'stage_tasks'

	def queues(self):
		return ('nurture_pool',)

class ModelRescue(HostRescue):
	name = 'model_rescue'

	@property
	def uses_model(self):
		return True

class ModelEntry(FixedEntry):
	name = 'model_entry'

	@property
	def uses_model(self):
		return True

	def decide(self, call):
		return NeedModel(request_id='entry', model='host-model', prompt='Choose entry', response_schema={})

class PendingTests(unittest.TestCase):
	def test_pending_and_stateless_recompute(self):
		config = definition()
		config['stages'][0]['outcome'] = spec('host_model_outcome')
		flows = loaded(HostModelOutcome, config=config)
		owned = act(flows, create(flows).patch.item, 'claim').patch.item
		result = act(flows, owned, 'submit', result_key='继续')
		self.assertEqual(result.decision, 'pending')
		self.assertIsNone(result.patch)
		self.assertFalse(result.records or result.timers or result.effects or result.candidates)
		self.assertEqual(owned.tasks[0].status, 'owned')
		answered = ctx(ai_answers={'host-model-request': {'matched': True}, 'unused': {'matched': False}})
		result = act(flows, owned, 'submit', answered, result_key='继续')
		self.assertEqual(result.decision, 'accepted')
		self.assertEqual(result.patch.item.status, 'closed')
		evidence = [entry for entry in result.records[0].decided_by if entry.plugin == 'host_model_outcome'][0]
		self.assertEqual(evidence.ai_answers, {'host-model-request': {'matched': True}})
		self.assertEqual(act(flows, owned, 'submit', result_key='继续').decision, 'pending')

	def test_collect_independent_model_requests(self):
		config = definition()
		config['queues'] = config['queues'][:2]
		config['timers'] = [spec('host_model_timer'), spec('other_model_timer')]
		flows = loaded(HostModelTimer, OtherModelTimer, config=config)
		result = create(flows)
		self.assertEqual({request.request_id for request in result.model_requests},
			{'host_model_timer', 'other_model_timer'})
		result = create(flows, ctx(ai_answers={'host_model_timer': {}, 'other_model_timer': {}}))
		self.assertEqual(result.decision, 'accepted')

	def test_guard_and_pick_paths_reject_models_at_load(self):
		for location, plugin in [('guard', ModelGuard), ('timer', HostModelTimer),
			('stage_tasks', ModelTasks), ('reopen', ModelRescue)]:
			with self.subTest(location=location):
				config = definition('pick_next')
				if location == 'guard':
					config['guards'].append(spec(plugin.name))
				elif location == 'timer':
					config['timers'].append(spec(plugin.name))
				elif location == 'stage_tasks':
					config['stages'][0]['tasks'] = spec(plugin.name)
				else:
					config['queues'][2]['reopen']['plugin'] = plugin.name
				with self.assertRaises(FlowConfigError):
					engine(plugin).load_flows([config])

	def test_route_entry_pending_is_not_unmatched(self):
		config = definition()
		config['entry']['plugin'] = 'model_entry'
		flows = loaded(ModelEntry, config=config)
		self.assertIsInstance(flows.route_entry(['lead_a'], {}, ctx()), ModelRequests)
		self.assertEqual(create(flows).decision, 'pending')
