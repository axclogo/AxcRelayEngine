# AxcRelayEngine

纯计算、插件化的工作项接力引擎。机制归引擎，策略归插件，存储、事务和外部调用归宿主。

项目原则：**代码是负债，功能是价值。简单、稳定、不易出错。** 不引入状态机框架、内部消息队列、后台调度或业务版本字段。

当前已实现九个原语、插件执行顺序、多任务汇总、不变量、日志、计时、流程加载、候选投影、领取、挽回、接入和两段式 AI pending。已提供十个非条件预置插件。AxcEval 尚无可安装制品，四个条件插件和真实 AxcEval 集成测试未完成；本次不宣称首期全部验收完成。

## 运行

Python 3.11+，环境和依赖只用 uv：

```sh
uv sync
uv run python -m unittest discover -v
uv run python -m examples.minimal
```

当前从仓库运行，不制作发布制品。直接依赖只有 pydantic；待 AxcEval 提供真实 Python wheel 后加入 axc_eval 并锁定制品地址，不安装猜测的同名包。

## 使用

```python
from axc_relay_engine import Engine, PluginRegistry, PRESET_PLUGINS

registry = PluginRegistry()
registry.register_many(PRESET_PLUGINS)
registry.register(MyEntryPlugin)
flows = Engine(registry).load_flows([flow_dict])
result = flows.act(item, request, ctx)
```

完整可运行示例见 [examples/minimal.py](examples/minimal.py)。示例注册明确的宿主固定入口，不替代或模拟 AxcEval。

- `accepted`：宿主在事务中保存 `result.patch.item`、日志、计时指令、效果和新的候选集合。
- `rejected`：业务拒绝，读取 `rejection`；没有可提交变更。
- `pending`：宿主执行 `model_requests`，将答复按 request_id 放入 `ctx.ai_answers`，用同一请求和权威工作项重新调用；没有中间状态需要保存。

引擎不持有数据库里的工作项。`pick_next` 接收 `PickCandidate(candidate=候选, item=当前工作项)`；候选标签会在执行时重新检查。候选结果是该工作项的完整当前集合，宿主按工作项替换索引，空集合删除旧候选。

## 预置插件

已实现：`tag_eligibility`、`holding_limit`、`release_cooldown`、`schema_form`、`result_map`、`single_task`、`follow_deadline`、`fifo`、`priority_aging`、`emit_events`。

等待 AxcEval：`condition_entry`、`condition_outcome`、`condition_reopen`、`actor_condition`。这些名称尚未注册，使用时直接报 FlowConfigError，不返回伪造结果。

## 文档

- [唯一功能契约](AxcRelayEngine.md)
- [AI 开发说明](AGENTS.md)
- [工程规则](ENGINE_DEVELOPMENT_RULES.md)
- [公开 API 和宿主接入细节](docs/API.md)
- [交付说明、提交与待完成事项](docs/DELIVERY.md)
