import unittest
from datetime import timedelta

from axc_relay_engine import (
	ActionResult, InputContractError, PluginContractError, Request, TimerAction, TimerCommand,
)
from axc_relay_engine.state import changed, check_item
from axc_relay_engine.timing import apply_commands
from axc_relay_engine.testing import NOW, act, create, ctx, loaded

class TimerTests(unittest.TestCase):
	def setUp(self):
		self.flows = loaded()
		self.item = act(self.flows, create(self.flows).patch.item, 'claim').patch.item
		self.task = self.item.tasks[0]

	def command(self, operation, **kwargs):
		return TimerCommand(operation=operation, timer_key='follow_deadline', task_key=self.task.task_key, **kwargs)

	def test_pause_resume_repeated_and_stale_callback(self):
		old = self.task.timers[0]
		paused = apply_commands(self.item, [self.command('pause')], NOW + timedelta(hours=1))
		self.assertIsNone(paused.tasks[0].timers[0].due_at)
		self.assertEqual(paused.tasks[0].timers[0].remaining, timedelta(hours=23))
		request = Request(action='timer_fire', task_key=self.task.task_key, timer_key=old.timer_key, due_at=old.due_at)
		self.assertEqual(self.flows.act(paused, request, ctx(now=old.due_at)).rejection.code, 'timer.stale')
		resumed = apply_commands(paused, [self.command('resume')], NOW + timedelta(hours=5))
		self.assertEqual(resumed.tasks[0].timers[0].due_at, NOW + timedelta(hours=28))
		self.assertIsNone(resumed.tasks[0].timers[0].remaining)
		again = apply_commands(resumed, [self.command('pause')], NOW + timedelta(hours=7))
		self.assertEqual(again.tasks[0].timers[0].remaining, timedelta(hours=21))
		stale = self.flows.act(resumed, request, ctx(now=old.due_at + timedelta(hours=10)))
		self.assertEqual(stale.rejection.code, 'timer.stale')
		cancelled = apply_commands(again, [self.command('cancel')], NOW)
		self.assertFalse(cancelled.tasks[0].timers)

	def test_timer_illegal_commands(self):
		with self.assertRaises(PluginContractError):
			apply_commands(self.item, [self.command('resume')], NOW)
		with self.assertRaises(PluginContractError):
			apply_commands(self.item, [self.command('pause'), self.command('cancel')], NOW)
		paused = apply_commands(self.item, [self.command('pause')], NOW)
		with self.assertRaises(PluginContractError):
			apply_commands(paused, [self.command('pause')], NOW)
		with self.assertRaises(PluginContractError):
			apply_commands(self.item, [self.command('set')], NOW)
		with self.assertRaises(PluginContractError):
			apply_commands(self.item, [self.command('cancel', due_at=NOW)], NOW)

	def test_empty_task_reference_does_not_target_work_item(self):
		command = TimerCommand(operation='set', timer_key='empty_reference', task_key='', due_at=NOW,
			action=TimerAction(primitive='close', outcome='disposed'))
		with self.assertRaises(PluginContractError):
			apply_commands(self.item, (command,), NOW)
		item_timer = command.model_copy(update={'task_key': None})
		self.assertEqual(apply_commands(self.item, (item_timer,), NOW).timers[0].timer_key, 'empty_reference')

	def test_closed_set_resume_rejected(self):
		closed = act(self.flows, self.item, 'close', outcome='disposed').patch.item
		with self.assertRaises(PluginContractError):
			apply_commands(closed, [self.command('set', due_at=NOW, action=TimerAction(primitive='release'))], NOW)
		with self.assertRaises(PluginContractError):
			apply_commands(closed, [self.command('resume')], NOW)

	def test_set_overwrites_same_key_across_targets(self):
		item_timer = TimerCommand(operation='set', timer_key='follow_deadline', due_at=NOW + timedelta(hours=1),
			action=TimerAction(primitive='close', outcome='disposed'))
		with_item = apply_commands(self.item, [item_timer], NOW)
		self.assertFalse(with_item.tasks[0].timers)
		self.assertEqual(with_item.timers[0].timer_key, 'follow_deadline')
		check_item(with_item, self.flows._flows)
		task_timer = self.command('set', due_at=NOW + timedelta(hours=2), action=TimerAction(primitive='release'))
		with_task = apply_commands(with_item, [task_timer], NOW)
		self.assertFalse(with_task.timers)
		self.assertEqual(with_task.tasks[0].timers[0].timer_key, 'follow_deadline')
		check_item(with_task, self.flows._flows)

	def test_set_overwrites_current_action(self):
		command = self.command('set', due_at=NOW, action=TimerAction(primitive='close', outcome='disposed'))
		item = apply_commands(self.item, [command], NOW)
		result = self.flows.act(item, Request(action='timer_fire', task_key=self.task.task_key,
			timer_key='follow_deadline', due_at=NOW), ctx())
		self.assertEqual(result.patch.item.outcome, 'disposed')

class InvariantTests(unittest.TestCase):
	def test_duplicate_owner_and_invalid_closed(self):
		flows = loaded()
		item = act(flows, create(flows).patch.item, 'claim').patch.item
		task = changed(item.tasks[0], task_key='second')
		with self.assertRaises(InputContractError):
			check_item(changed(item, tasks=item.tasks + (task,)), flows._flows)
		with self.assertRaises(InputContractError):
			check_item(changed(item, status='closed', outcome='disposed', closed_at=NOW), flows._flows)

	def test_task_group_belongs_to_its_stage(self):
		flows = loaded()
		item = create(flows).patch.item
		for tasks in ((), (changed(item.tasks[0], queue_key='sales_pool'),),
			(changed(item.tasks[0], status='done', owner='alice'),)):
			with self.subTest(tasks=tasks):
				with self.assertRaises(InputContractError):
					check_item(changed(item, tasks=tasks), flows._flows)

	def test_unavailable_result_shapes(self):
		from pydantic import ValidationError
		with self.assertRaises(ValidationError):
			ActionResult(decision='rejected')
