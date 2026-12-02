"""测试辅助：固定入口、宿主挽回/指派与最小流程。 / Test helpers for fixed decisions and a flow."""

from datetime import datetime, timezone

from axc_relay_engine.contracts import Actor, Contract, Decision, EngineContext, HostData, Request, Target
from axc_relay_engine.engine import Engine
from axc_relay_engine.plugins.base import EmptyConfig, Plugin
from axc_relay_engine.plugins.builtin import PRESET_PLUGINS
from axc_relay_engine.plugins.registry import PluginRegistry

NOW = datetime(2026, 11, 25, 9, tzinfo=timezone.utc)

class EntryConfig(Contract):
	stage: str

class FixedEntry(Plugin):
	name = 'host_entry'
	slot = 'entry'
	config_schema = EntryConfig

	def targets(self):
		return (Target(stage=self.config.stage),)

	def decide(self, call):
		return Decision(value=self.config.stage)

class RescueConfig(Contract):
	target: Target

class HostRescue(Plugin):
	name = 'host_rescue'
	slot = 'reopen'
	config_schema = RescueConfig

	def targets(self):
		return (self.config.target,)

	def decide(self, call):
		return Decision(value=self.config.target if call.item.outcome == 'disposed' else None)

class HostAssign(Plugin):
	name = 'host_assign'
	host_data_schema = (HostData(key='recipient', subject='item', schema={'type': 'string'}),)
	slot = 'assign'
	config_schema = EmptyConfig

	def decide(self, call):
		return Decision(value=call.ctx.host_data['recipient'])


def ctx(actor='alice', tags=frozenset({'培育', '销售', '挽回'}), **updates):
	data = {'actor': Actor(key=actor, tags=tags), 'now': NOW,
		'host_data': {'owned_count': {actor: 0, 'bob': 0}, 'recipient': 'bob'}}
	return EngineContext(**(data | updates))


def spec(plugin, **config):
	return {'plugin': plugin, 'config': config}


def definition(mode='pick_any'):
	return {
		'flow_key': 'lead_a', 'name': '流程A',
		'actions': {'领取': 'claim', '跟进': 'submit', '掉落': 'release',
			'处置': {'primitive': 'close', 'outcome': 'disposed'},
			'成客': {'primitive': 'close', 'outcome': 'converted'}, '挽回': 'reopen', '指派': 'assign'},
		'outcomes': ['disposed', 'converted'], 'entry': spec('host_entry', stage='nurture'), 'merge': 'none',
		'queues': [
			{'key': 'nurture_pool', 'claim': mode, 'eligibility': spec('tag_eligibility', tags=['培育']),
				'order': spec('fifo'), 'assign': spec('host_assign')},
			{'key': 'sales_pool', 'claim': mode, 'eligibility': spec('tag_eligibility', tags=['销售']),
				'order': spec('priority_aging', minutes_per_level=60)},
			{'key': 'rescue_pool', 'kind': 'reopen', 'claim': 'pick_next',
				'reopen': spec('host_rescue', target={'flow': 'lead_a', 'stage': 'nurture'}),
				'eligibility': spec('tag_eligibility', tags=['挽回']), 'order': spec('fifo')},
		],
		'stages': [
			{'key': 'nurture', 'name': '培育', 'tasks': spec('single_task', queue='nurture_pool'),
				'form': spec('schema_form', fields=[],
					results=['需销售跟进', '暂不合适', '无响应', '废弃', '继续']),
				'outcome': {'plugin': 'result_map', 'config': {'需销售跟进': {'move': {'stage': 'sales'}},
					'暂不合适': 'release', '无响应': 'release', '废弃': {'close': 'disposed'}, '继续': 'stay'}}},
			{'key': 'sales', 'name': '销售', 'tasks': spec('single_task', queue='sales_pool'),
				'form': spec('schema_form', fields=[], results=['成交', '继续跟进', '无效', '未接通']),
				'outcome': {'plugin': 'result_map', 'config': {'成交': {'close': 'converted'},
					'继续跟进': 'stay', '无效': {'close': 'disposed'}, '未接通': 'release'}}},
		],
		'guards': [spec('holding_limit', max_owned=50), spec('release_cooldown', hours=24)],
		'timers': [spec('follow_deadline', first_follow_hours=24, interval_hours=72)],
		'effects': [spec('emit_events', actions=['处置', '成客', '挽回'])],
	}


def engine(*plugins):
	registry = PluginRegistry()
	registry.register_many(PRESET_PLUGINS)
	registry.register_many((FixedEntry, HostRescue, HostAssign) + plugins)
	return Engine(registry)


def loaded(*plugins, config=None):
	return engine(*plugins).load_flows([config if config is not None else definition()])


def create(flows, context=None, item_id='lead1'):
	return flows.act(None, Request(action='create', flow_key='lead_a', item_id=item_id),
		context if context is not None else ctx())


def act(flows, item, action, context=None, **kwargs):
	if action in ('claim', 'assign', 'release', 'submit', '跟进') and 'task_key' not in kwargs:
		kwargs['task_key'] = item.tasks[0].task_key
	return flows.act(item, Request(action=action, **kwargs), context if context is not None else ctx())
