import unittest

from axc_relay_engine import (
	Decision, Effect, EmptyConfig, FlowConfigError, InputContractError, IntakePlan, MergeDecision,
	PickCandidate, Plugin, Request,
)
from axc_relay_engine.testing import act, create, ctx, definition, engine, loaded, spec

class SourceEvents(Plugin):
	name = 'review_source_events'
	slot = 'effect'
	config_schema = EmptyConfig

	def decide(self, call):
		return Decision(value=(Effect(kind=self.name, payload={'primitive': call.action.primitive}),))

class TargetEvents(SourceEvents):
	name = 'review_target_events'

class HostMerge(Plugin):
	"""宿主归并测试插件。 / Host merge test plugin."""
	name = 'review_merge'
	slot = 'merge'
	config_schema = EmptyConfig
	def decide(self, call):
		return Decision(value=MergeDecision(decision='create'))
class ReviewRegressionTests(unittest.TestCase):
	def test_empty_result_mapping_fails_at_load(self):
		config = definition()
		config['stages'][0]['outcome']['config'] = {}
		with self.assertRaises(FlowConfigError):
			engine().load_flows([config])

	def test_derived_move_does_not_repeat_target_effects_for_submit(self):
		config = definition()
		config['effects'] = []
		config['stages'][0]['effects'] = [spec('review_source_events')]
		config['stages'][1]['effects'] = [spec('review_target_events')]
		flows = loaded(SourceEvents, TargetEvents, config=config)
		owned = act(flows, create(flows).patch.item, 'claim').patch.item
		result = act(flows, owned, 'submit', result_key='需销售跟进')
		self.assertEqual(result.patch.item.stage_key, 'sales')
		self.assertEqual([(event.kind, event.payload['primitive']) for event in result.effects], [
			('review_source_events', 'submit'), ('review_source_events', 'move'),
			('review_target_events', 'move'),
		])

	def test_available_actions_validates_inputs_even_without_requests(self):
		flows = loaded()
		item = create(flows).patch.item
		with self.assertRaises(InputContractError):
			flows.available_actions(item, {'actor': 'invalid'}, requests=[])
		with self.assertRaises(InputContractError):
			flows.available_actions(item.model_copy(update={'status': 'invalid'}), ctx(), requests=[])

	def test_available_actions_accepts_strict_snapshot_mapping(self):
		flows = loaded()
		item = create(flows).patch.item
		self.assertEqual(flows.available_actions(item.model_dump(), ctx()), flows.available_actions(item, ctx()))

	def test_pick_next_executes_claim_even_if_display_name_is_remapped(self):
		config = definition('pick_next')
		config['actions']['claim'] = 'assign'
		flows = loaded(config=config)
		item = create(flows).patch.item
		candidate = flows.project(item)[0]
		result = flows.pick_next([PickCandidate(candidate=candidate, item=item)], ctx())
		self.assertEqual(result.patch.item.tasks[0].owner, 'alice')
		self.assertEqual([record.primitive for record in result.records], ['claim'])

	def test_intake_create_keeps_merge_evidence_and_does_not_resolve_display_name(self):
		config = definition()
		config['merge'] = spec('review_merge')
		self.check_intake_evidence(config)
		config['actions']['create'] = 'close'
		self.check_intake_evidence(config)

	def check_intake_evidence(self, config):
		flows = loaded(HostMerge, config=config)
		plan = IntakePlan(item_id='intake', flow_key='lead_a', attributes={})
		result = flows.resolve_intake(plan, [], ctx())
		self.assertEqual(result.decision, 'accepted')
		self.assertEqual(result.patch.item.item_id, plan.item_id)
		for record in result.records:
			self.assertEqual(record.decided_by[0].plugin, HostMerge.name)

	def test_required_host_data_validates_work_item(self):
		flows = loaded()
		item = create(flows).patch.item
		request = Request(action='claim', task_key=item.tasks[0].task_key)
		with self.assertRaises(InputContractError):
			flows.required_host_data(item.model_copy(update={'status': 'invalid'}), request)
		self.assertEqual(flows.required_host_data(item.model_dump(), request),
			flows.required_host_data(item, request))
