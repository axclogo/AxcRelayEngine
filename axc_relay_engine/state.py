from hashlib import sha256
from json import dumps

from axc_relay_engine.contracts import Record, Task
from axc_relay_engine.errors import InputContractError


def changed(model, **updates):
	return type(model).model_validate(model.model_dump() | updates)


def find_task(item, key):
	return next((task for task in item.tasks if task.task_key == key), None) if item else None


def find_timer(item, task_key, timer_key):
	target = find_task(item, task_key) if task_key is not None else item
	return next((timer for timer in target.timers if timer.timer_key == timer_key), None) if target else None


def replace_task(item, task):
	return changed(item, tasks=tuple(task if old.task_key == task.task_key else old for old in item.tasks))


def check_item(item, flows, error=InputContractError):
	if item.flow_key not in flows or item.stage_key not in flows[item.flow_key].stages:
		raise error('Unknown item flow or stage')
	if len({task.task_key for task in item.tasks}) != len(item.tasks):
		raise error('Duplicate task keys')
	if item.status == 'open' and not item.tasks:
		raise error('Open items require a current task group')
	owners = [task.owner for task in item.tasks if task.status in ('owned', 'done')]
	if len(set(owners)) != len(owners) or None in owners:
		raise error('An actor may hold or complete at most one task per group')
	if item.status == 'closed':
		if item.closed_at is None or item.outcome not in flows[item.flow_key].definition.outcomes:
			raise error('Closed items require a declared outcome and closed_at')
		if item.timers or any(task.status in ('owned', 'waiting') or task.timers for task in item.tasks):
			raise error('Closed items cannot contain active tasks or timers')
	elif item.outcome is not None or item.closed_at is not None:
		raise error('Open items cannot have an outcome or closed_at')
	for task in item.tasks:
		queues = flows[item.flow_key].one(item.stage_key, 'stage_tasks').queues()
		if task.queue_key not in queues:
			raise error('Task queue does not belong to the current stage')
		if task.status == 'done' and task.result_key is None:
			raise error('Done tasks require a result key')
		if task.status == 'waiting' and task.owner is not None:
			raise error('Waiting tasks cannot have an owner')
		if task.status in ('done', 'cancelled') and task.timers:
			raise error('Completed tasks cannot have timers')
		if (task.last_released_by is None) != (task.last_released_at is None):
			raise error('Release history requires both owner and time')
	timers = list(item.timers) + [timer for task in item.tasks for timer in task.timers]
	if len({timer.timer_key for timer in timers}) != len(timers):
		raise error('Duplicate timer keys within a work item')


def make_tasks(item, specs, now):
	seed = dumps([item.item_id, item.flow_key, item.stage_key, now.isoformat(),
		[task.task_key for task in item.tasks]], ensure_ascii=False)
	return tuple(Task(
		task_key=sha256(f'{seed}|{index}'.encode()).hexdigest(), queue_key=spec.queue,
		status='waiting', enqueued_at=now, priority=spec.priority,
	) for index, spec in enumerate(specs))


def record(before, after, action, ctx, evidence):
	old_task = find_task(before, action.task_key)
	new_task = find_task(after, action.task_key)
	return Record(
		item_id=after.item_id, task_key=action.task_key, primitive=action.primitive,
		display_action=action.display_action, from_flow=before.flow_key if before else None,
		to_flow=after.flow_key, from_stage=before.stage_key if before else None, to_stage=after.stage_key,
		from_status=before.status if before else None, to_status=after.status,
		from_task_status=old_task.status if old_task else None, to_task_status=new_task.status if new_task else None,
		from_owner=old_task.owner if old_task else None, to_owner=new_task.owner if new_task else None,
		outcome=after.outcome, trigger=action.trigger, form_values=action.form_values, result_key=action.result_key,
		decided_by=tuple(evidence), at=ctx.now,
	)
