from axc_relay_engine.contracts import Timer, TimerCommand
from axc_relay_engine.errors import PluginContractError
from axc_relay_engine.state import changed, find_task, replace_task


def apply_commands(item, commands, now):
	seen = set()
	for command in commands:
		if not isinstance(command, TimerCommand):
			raise PluginContractError('timer must return TimerCommand objects')
		key = command.timer_key
		if key in seen:
			raise PluginContractError(f'Duplicate timer command: {key}')
		seen.add(key)
		item = apply_command(item, command, now)
	return item


def clear_timer(item, key):
	"""移除工作项和全部任务上的同名计时。 / Remove one timer key from the item and every task."""
	item = changed(item, timers=tuple(timer for timer in item.timers if timer.timer_key != key))
	for task in item.tasks:
		item = replace_task(item, changed(task, timers=tuple(timer for timer in task.timers if timer.timer_key != key)))
	return item

def apply_command(item, command, now):
	target = find_task(item, command.task_key) if command.task_key is not None else item
	if target is None:
		raise PluginContractError('Timer target task does not exist')
	operation = command.operation
	inactive = item.status == 'closed' or target.status not in ('open', 'owned', 'waiting')
	if operation in ('set', 'resume') and inactive:
		raise PluginContractError('Cannot set or resume a timer on an inactive target')
	if operation == 'set':
		if command.due_at is None or command.action is None:
			raise PluginContractError('set requires due_at and action')
		item = clear_timer(item, command.timer_key)
		target = find_task(item, command.task_key) if command.task_key is not None else item
		timers = {timer.timer_key: timer for timer in target.timers}
		timers[command.timer_key] = Timer(timer_key=command.timer_key, action=command.action, due_at=command.due_at)
		result = changed(target, timers=tuple(timers.values()))
		return replace_task(item, result) if command.task_key is not None else result
	timers = {timer.timer_key: timer for timer in target.timers}
	previous = timers.get(command.timer_key)
	if command.due_at is not None or command.action is not None:
		raise PluginContractError('Only set may supply due_at and action')
	update_timer(timers, command, previous, now)
	result = changed(target, timers=tuple(timers.values()))
	return replace_task(item, result) if command.task_key is not None else result


def update_timer(timers, command, previous, now):
	if previous is None:
		raise PluginContractError('Timer does not exist')
	if command.operation == 'cancel':
		del timers[command.timer_key]
	elif command.operation == 'pause':
		if previous.due_at is None:
			raise PluginContractError('Only an active timer can be paused')
		timers[command.timer_key] = changed(previous, due_at=None, remaining=previous.due_at - now)
	elif command.operation == 'resume':
		if previous.remaining is None:
			raise PluginContractError('Only a paused timer can be resumed')
		timers[command.timer_key] = changed(previous, due_at=now + previous.remaining, remaining=None)


def cancellations(before, after):
	if before is None:
		return ()
	retained = {(None, timer.timer_key) for timer in after.timers}
	retained.update((task.task_key, timer.timer_key) for task in after.tasks for timer in task.timers)
	old = [(None, timer) for timer in before.timers]
	old.extend((task.task_key, timer) for task in before.tasks for timer in task.timers)
	return tuple(TimerCommand(operation='cancel', task_key=key, timer_key=timer.timer_key)
		for key, timer in old if (key, timer.timer_key) not in retained)
