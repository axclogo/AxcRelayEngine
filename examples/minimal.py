"""Run a host-defined fixed entry without AxcEval. 不依赖 AxcEval 的宿主固定入口示例。"""

from datetime import datetime, timezone

from axc_relay_engine import (
	Actor, Decision, EmptyConfig, Engine, EngineContext, Plugin, PluginRegistry, PRESET_PLUGINS, Request, Target,
)

class InboxEntry(Plugin):
	name = 'inbox_entry'
	slot = 'entry'
	config_schema = EmptyConfig

	def targets(self):
		return (Target(stage='inbox'),)

	def decide(self, call):
		return Decision(value='inbox')

FLOW = {
	'flow_key': 'work', 'name': '简单接力', 'entry': {'plugin': 'inbox_entry'}, 'merge': 'none',
	'actions': {'领取': 'claim', '完成': 'submit'}, 'outcomes': ['finished'],
	'queues': [{'key': 'pool', 'claim': 'pick_any',
		'eligibility': {'plugin': 'tag_eligibility', 'config': {'tags': ['worker']}}, 'order': {'plugin': 'fifo'}}],
	'stages': [{'key': 'inbox', 'name': '待处理', 'tasks': {'plugin': 'single_task', 'config': {'queue': 'pool'}},
		'form': {'plugin': 'schema_form', 'config': {'fields': [], 'results': ['完成']}},
		'outcome': {'plugin': 'result_map', 'config': {'完成': {'close': 'finished'}}}}],
}


def main():
	registry = PluginRegistry()
	registry.register_many(PRESET_PLUGINS)
	registry.register(InboxEntry)
	flows = Engine(registry).load_flows([FLOW])
	context = EngineContext(actor=Actor(key='alice', tags=frozenset({'worker'})),
		now=datetime(2026, 11, 25, 9, tzinfo=timezone.utc))
	result = flows.act(None, Request(action='create', item_id='work-1', flow_key='work'), context)
	item = result.patch.item
	result = flows.act(item, Request(action='领取', task_key=item.tasks[0].task_key), context)
	item = result.patch.item
	result = flows.act(item, Request(action='完成', task_key=item.tasks[0].task_key, result_key='完成'), context)
	print(result.decision, result.patch.item.status, result.patch.item.outcome, result.candidates)

if __name__ == '__main__':
	main()
