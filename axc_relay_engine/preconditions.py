from axc_relay_engine.contracts import Rejection
from axc_relay_engine.errors import InputContractError
from axc_relay_engine.state import find_task


def rejected(code, reason):
	return Rejection(plugin='engine', code=code, reason=reason)


def check_action(item, action, ctx, flow, pickup=False):
	primitive = action.primitive
	if primitive == 'create':
		return rejected('item.exists', '工作项已存在') if item else None
	if item is None:
		raise InputContractError(f'{primitive} requires a work item')
	if primitive == 'reopen':
		return rejected('item.open', '工作项尚未关闭') if item.status != 'closed' else None
	if primitive == 'timer_fire':
		return None
	if item.status != 'open':
		return rejected('item.closed', '工作项已关闭')
	if primitive in ('move', 'close', 'timer_fire'):
		return None
	task = find_task(item, action.task_key)
	if task is None:
		raise InputContractError('Task does not exist')
	if primitive == 'claim':
		return check_claim(item, task, ctx, flow, pickup)
	if primitive == 'assign':
		if task.status not in ('waiting', 'owned'):
			return rejected('task.inactive', '任务不能被指派')
		if flow.queues[task.queue_key].assign is None:
			return rejected('queue.assign', '队列未启用指派')
	if primitive == 'release' and task.status != 'owned':
		if not (action.trigger == 'derived' and task.status == 'done'):
			return rejected('task.not_owned', '任务未被持有')
	if primitive == 'submit' and (task.status != 'owned' or task.owner != ctx.actor.key):
		return rejected('task.not_owner', '只有任务负责人可以提交')
	return None


def check_claim(item, task, ctx, flow, pickup):
	if task.status != 'waiting':
		return rejected('task.not_waiting', '任务不在等待中')
	mode = flow.queues[task.queue_key].claim
	if pickup != 'rescue' and ((pickup and mode != 'pick_next') or (not pickup and mode != 'pick_any')):
		return rejected('queue.claim', '领取入口与队列配置不符')
	return check_owner(item, task.task_key, ctx.actor.key)


def check_owner(item, task_key, owner):
	if any(task.task_key != task_key and task.owner == owner and task.status in ('owned', 'done')
		for task in item.tasks):
		return rejected('task.duplicate_owner', '同一人不能持有或完成同组多个任务')
	return None
