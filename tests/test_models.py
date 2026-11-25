import unittest
from datetime import datetime, timedelta, timezone

from pydantic import ValidationError

from axc_relay_engine import ActionResult, Actor, EngineContext, NeedModel, Timer, TimerAction, WorkItem

class ModelTests(unittest.TestCase):
	def test_json_roundtrip_has_no_protocol_revision(self):
		item = WorkItem(item_id='one', flow_key='flow', stage_key='stage', status='open')
		self.assertEqual(WorkItem.model_validate_json(item.model_dump_json()), item)
		self.assertTrue({'version', 'revision', 'generation'}.isdisjoint(WorkItem.model_fields))

	def test_strict_extra_and_frozen_contracts(self):
		with self.assertRaises(ValidationError):
			Actor(key=42)
		with self.assertRaises(ValidationError):
			Actor(key='a', unknown=True)
		with self.assertRaises(ValidationError):
			Actor(key='a').key = 'b'

	def test_timer_requires_exactly_one_time_representation(self):
		action = TimerAction(primitive='release')
		with self.assertRaises(ValidationError):
			Timer(timer_key='t', action=action)
		with self.assertRaises(ValidationError):
			Timer(timer_key='t', action=action,
				due_at=datetime(2026, 11, 25, tzinfo=timezone.utc), remaining=timedelta(seconds=1))

	def test_pending_preserves_model_request(self):
		request = NeedModel(request_id='id', model='model', prompt='question', response_schema={})
		result = ActionResult(decision='pending', model_requests=(request,))
		self.assertEqual(ActionResult.model_validate_json(result.model_dump_json()), result)
		self.assertIsNone(result.patch)
