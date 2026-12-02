"""Full SCRM flow with real AxcEval condition plugins. 使用真实 AxcEval 条件插件的完整 SCRM 流程。"""

from datetime import datetime, timedelta, timezone

from axc_relay_engine import (
	Actor, Engine, EngineContext, PickCandidate, PluginRegistry, PRESET_PLUGINS, Request,
)

NOW = datetime(2026, 11, 26, 9, tzinfo=timezone.utc)

ENTRY_CATALOG = {'fields': [{'name': 'source', 'label': '来源', 'dataType': 'string'}]}
REOPEN_CATALOG = {'fields': [{'name': 'outcome', 'label': '结局', 'dataType': 'string'}]}
ENTRY_RULE = {'combinator': 'and', 'not': False,
	'rules': [{'field': 'source', 'operator': '=', 'value': 'douyin'}]}
REOPEN_RULE = {'combinator': 'and', 'not': False,
	'rules': [{'field': 'outcome', 'operator': '=', 'value': 'disposed'}]}

def spec(plugin, **config):
	return {'plugin': plugin, 'config': config}

SCRM_FLOW = {
	'flow_key': 'lead_a',
	'name': '流程A',
	'actions': {
		'领取': 'claim',
		'跟进': 'submit',
		'掉落': 'release',
		'处置': {'primitive': 'close', 'outcome': 'disposed'},
		'成客': {'primitive': 'close', 'outcome': 'converted'},
		'挽回': 'reopen',
	},
	'outcomes': ['disposed', 'converted'],
	'entry': {'plugin': 'condition_entry', 'config': {
		'catalog': ENTRY_CATALOG, 'fields': {'source': 'attributes.source'}, 'rule': ENTRY_RULE, 'stage': 'nurture',
	}},
	'merge': 'none',
	'queues': [
		{'key': 'nurture_pool', 'claim': 'pick_next',
			'eligibility': spec('tag_eligibility', tags=['培育']), 'order': spec('fifo')},
		{'key': 'sales_pool', 'claim': 'pick_next',
			'eligibility': spec('tag_eligibility', tags=['销售']),
			'order': spec('priority_aging', minutes_per_level=60)},
		{'key': 'rescue_pool', 'kind': 'reopen', 'claim': 'pick_next',
			'reopen': {'plugin': 'condition_reopen', 'config': {
				'catalog': REOPEN_CATALOG, 'fields': {'outcome': 'outcome'}, 'rule': REOPEN_RULE,
				'target': {'flow': 'lead_a', 'stage': 'nurture'},
			}},
			'eligibility': spec('tag_eligibility', tags=['挽回']), 'order': spec('fifo')},
	],
	'stages': [
		{'key': 'nurture', 'name': '培育',
			'tasks': spec('single_task', queue='nurture_pool'),
			'form': spec('schema_form', fields=[], results=['需销售跟进', '暂不合适', '无响应', '废弃']),
			'outcome': {'plugin': 'result_map', 'config': {
				'需销售跟进': {'move': {'stage': 'sales'}}, '暂不合适': 'release',
				'无响应': 'release', '废弃': {'close': 'disposed'},
			}}},
		{'key': 'sales', 'name': '销售',
			'tasks': spec('single_task', queue='sales_pool'),
			'form': spec('schema_form', fields=[], results=['成交', '继续跟进', '无效', '未接通']),
			'outcome': {'plugin': 'result_map', 'config': {
				'成交': {'close': 'converted'}, '继续跟进': 'stay',
				'无效': {'close': 'disposed'}, '未接通': 'release',
			}}},
	],
	'guards': [spec('holding_limit', max_owned=50), spec('release_cooldown', hours=24)],
	'timers': [spec('follow_deadline', first_follow_hours=24, interval_hours=72)],
	'effects': [spec('emit_events', actions=['处置', '成客', '挽回'])],
}

def context(key, tags, now=NOW):
	return EngineContext(actor=Actor(key=key, tags=frozenset(tags)), now=now,
		host_data={'owned_count': {key: 0}})

def load_flows():
	registry = PluginRegistry()
	registry.register_many(PRESET_PLUGINS)
	return Engine(registry).load_flows([SCRM_FLOW])

def pick(flows, item, ctx):
	candidate = flows.project(item)[0]
	result = flows.pick_next([PickCandidate(candidate=candidate, item=item)], ctx)
	assert result.decision == 'accepted', result
	return result.patch.item

def scenario():
	flows = load_flows()
	nurture, sales = context('alice', ['培育']), context('bob', ['销售'])
	rescuer = context('carol', ['挽回'], NOW + timedelta(hours=24))

	created = flows.act(None, Request(action='create', item_id='lead-1', flow_key='lead_a',
		attributes={'source': 'douyin'}), nurture)
	assert created.decision == 'accepted', created
	claimed = pick(flows, created.patch.item, nurture)
	moved = flows.act(claimed, Request(action='跟进', task_key=claimed.tasks[0].task_key,
		result_key='需销售跟进'), nurture)
	assert moved.decision == 'accepted', moved
	released = flows.act(pick(flows, moved.patch.item, sales),
		Request(action='跟进', task_key=moved.patch.item.tasks[0].task_key, result_key='未接通'), sales)
	assert released.decision == 'accepted', released
	later = context('bob', ['销售'], NOW + timedelta(hours=24))
	disposed = flows.act(pick(flows, released.patch.item, later), Request(action='跟进',
		task_key=released.patch.item.tasks[0].task_key, result_key='无效'), later)
	assert disposed.decision == 'accepted', disposed
	rescued = pick(flows, disposed.patch.item, rescuer)
	return {'created': created.patch.item, 'claimed': claimed, 'moved': moved.patch.item,
		'released': released.patch.item, 'disposed': disposed.patch.item, 'rescued': rescued}

def main():
	result = scenario()
	print(result['created'].stage_key, result['moved'].stage_key, result['released'].tasks[0].status,
		f"{result['disposed'].status}:{result['disposed'].outcome}",
		f"{result['rescued'].status}:{result['rescued'].stage_key}:{result['rescued'].tasks[0].owner}")

if __name__ == '__main__':
	main()
