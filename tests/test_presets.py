import unittest
from datetime import timedelta

from axc_relay_engine import PluginCall
from axc_relay_engine.plugins.builtin import AgingConfig, PriorityAging
from axc_relay_engine.state import changed
from axc_relay_engine.testing import NOW, act, create, ctx, definition, loaded

class PresetTests(unittest.TestCase):
	def test_form_field_types_and_unknown_values(self):
		config = definition()
		config['stages'][0]['form']['config']['fields'] = [
			{'key': 'label', 'kind': 'single', 'required': True, 'options': ['a', 'b']},
			{'key': 'labels', 'kind': 'multi', 'required': True, 'options': ['a', 'b']},
			{'key': 'note', 'kind': 'text', 'required': True},
			{'key': 'score', 'kind': 'number', 'required': True},
		]
		flows = loaded(config=config)
		item = act(flows, create(flows).patch.item, 'claim').patch.item
		values = {'label': 'a', 'labels': ['a', 'b'], 'note': 'hello', 'score': 3}
		self.assertEqual(act(flows, item, 'submit', result_key='继续', form_values=values).decision, 'accepted')
		invalid = [{}, values | {'unknown': True}, values | {'score': '3'}, values | {'score': True},
			values | {'score': float('nan')}, values | {'label': 'c'}, values | {'labels': ['c']}]
		for value in invalid:
			with self.subTest(value=value):
				result = act(flows, item, 'submit', result_key='继续', form_values=value)
				self.assertEqual(result.rejection.code, 'form.invalid')
				self.assertIsNone(result.patch)

	def test_priority_aging_uses_enqueue_time_and_priority(self):
		flows = loaded()
		item = create(flows).patch.item
		task = changed(item.tasks[0], priority=3)
		plugin = PriorityAging(AgingConfig(minutes_per_level=60))
		result = plugin.decide(PluginCall(item=item, task=task))
		self.assertEqual(result.value, NOW - timedelta(hours=3))

	def test_release_fifo_requeues_at_release_time(self):
		flows = loaded()
		item = act(flows, create(flows).patch.item, 'claim').patch.item
		later = ctx(now=NOW + timedelta(hours=2))
		result = act(flows, item, 'release', later)
		self.assertEqual(result.candidates[0].rank, later.now)
