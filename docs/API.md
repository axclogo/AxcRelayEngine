# 公开 API 与宿主接入

本文件说明当前实现的具体类型，不替代根目录设计契约。

## 数据与调用

契约类型从 `axc_relay_engine` 导入，使用 pydantic，strict、extra=forbid。Python 输入不把字符串转换为数字，也不把列表偷偷转换为 tuple。持久化 JSON 可通过 `WorkItem.model_validate_json()` 读取。

```python
ctx = EngineContext(
	actor=Actor(key="坐席ID", tags=frozenset({"销售"}), attributes={}),
	now=带时区的datetime,
	host_data={"owned_count": {"坐席ID": 3}},
	ai_answers={},
)
request = Request(action="跟进", task_key="任务ID", result_key="未接通", form_values={})
result = flows.act(item, request, ctx)
```

`create` 的 item 为 None，请求携带 item_id、flow_key、attributes。显式 move/reopen 携带 `Target(flow=可省略的流程键, stage=阶段键)`。assign 的接收人只能由 assign 插件决定。

`ItemPatch.item` 是新的完整工作项快照。宿主必须在自己的事务内读取权威工作项、调用引擎、保存结果；引擎不做锁、并发版本或数据库更新。

`Candidate` 是索引投影，不包含完整业务状态。`pick_next` 的输入为 `PickCandidate(candidate, item)` 序列，按宿主提供的顺序尝试，不自行排序、查询或锁定。每个候选的 item 必须是事务内读取的当前快照。

accepted 的 `candidates` 是该工作项的完整当前集合。宿主用它替换该工作项的旧索引；空集合表示移除所有旧候选。pending/rejected 的空 candidates 没有删除含义，整个结果都不得提交。

## 方法

| 方法 | 返回与说明 |
| --- | --- |
| `registry.register(PluginClass)` / `register_many(classes)` | 显式注册；重名、缺 schema 或不严格的 schema 报 FlowConfigError |
| `registry.list_plugin_config_schemas()` | 插件名称到 JSON Schema 的字典 |
| `engine.validate_flows(definitions)` | 错误消息 tuple；合法时为空，发现配置错误即停止，不继续猜测 |
| `engine.load_flows(definitions)` | 不可变 FlowSet；修改后整体重载；definitions 属性返回独立副本 |
| `flows.route_entry(flow_keys, input, ctx)` | 按给定顺序返回首个 EntryMatch、None 或 ModelRequests |
| `flows.plan_intake(source_key, raw_input, ctx)` | IntakePlan tuple 或 ModelRequests；source_key 在 FlowSet 内唯一 |
| `flows.resolve_intake(plan, matches, ctx)` | create 时返回 ActionResult；其它返回 MergeDecision；等待模型时透传请求 |
| `flows.act(item, request, ctx)` | ActionResult；所有计算在独立输入副本上进行 |
| `flows.pick_next(candidates, ctx)` | accepted 或 rejected；全部失败为 queue.exhausted；绝不返回 pending |
| `flows.available_actions(item, ctx, requests=None)` | 默认返回动作输入模板；传入完整请求列表时执行前置决定与 guard 精查，返回获准请求 |
| `flows.project(item, ctx=None)` | Candidate tuple 或 ModelRequests；需要宿主数据或模型答复时必须提供 ctx |
| `flows.required_host_data(item_or_candidate, request)` | HostData tuple，汇总当前与可能到达的静态插件作用域 |

默认 `available_actions` 用于显示入口；提交、移动、重开尚缺表单或目标时，只能检查已知的原语前置。不要把“显示了按钮”当成提交授权。完整请求可传 `requests=[request, ...]` 精查，真正写入始终调用 act。无法解决的模型前置决定不会被当作已获准。

`required_host_data` 可接收 WorkItem、PickCandidate 或 Candidate；如果单独 Candidate 的 queue_key 在多个流程中同名，使用 PickCandidate 明确所属工作项。create 使用 None 和携带 flow_key 的请求。

## 插件

继承 Plugin，声明 name、slot、config_schema，提供 `decide(call)`。config_schema 是严格的 pydantic 配置模型。result_map 的配置本身是“结果键 → 去向”的映射，因此使用严格 RootModel；值对象仍拒绝多余字段。

插件返回 `Decision(value=对应插件位的值, rule_ref=规则引用, ai_answers=实际使用的答复)`，或 `NeedModel` / `ModelRequests`。普通返回值不符合插件位契约报 PluginContractError；插件自己的异常原样上抛。

| 插件声明 | 用途 |
| --- | --- |
| `uses_model` 属性 | 根据配置判断是否会等待模型；guard 和 pick_next 调用路径禁止为 True |
| `targets()` | 静态声明可能进入的 Target，供加载检查与宿主数据预查 |
| `queues()` | stage_tasks 声明可能创建任务的队列 |
| `multiple_tasks` | 多任务阶段必须挂 completion；单任务阶段不挂 completion |
| `results()` / `outcomes()` / `followups()` | 声明结果键、关闭结局和后续动作，用于静态校验 |
| `timer_keys()` | timer 插件拥有的计时键；同一工作项内不允许重名或重复指令 |
| `host_data_schema` | HostData tuple，声明键、主体 actor/item/candidate 和数据 schema |
| `dependencies` | 加载时检查的 Python 模块名 |

插件只读自己的配置。call 是独立快照；每个插件只能看到自己声明的 host_data 键。同步执行，不访问网络、文件、数据库或时钟，也不保存跨调用状态。所有时间取 ctx.now。

holding_limit 的 owned_count 按接收人 ID 提供计数，例如 `{"owned_count": {"坐席A": 2, "坐席B": 49}}`。assign 时检查插件选出的接收人，宿主需预查可能接收人的计数，并按最终接收人串行化事务。HostData 对外 JSON 使用 `model_dump(by_alias=True)` 输出 schema 字段。

schema_form 字段配置：`key`、`kind`（single/multi/text/number）、`required`，单选/多选另有 `options` 字符串列表；`results` 为允许的结果键列表。表单无效返回正常业务拒绝，不做猜测转换。

## 计时与日志

计时指令携带 timer_key 和可选 task_key；task_key 为空时作用于工作项。set 覆盖同一计时键，pause 移除 due_at，resume 用 now + remaining 恢复。宿主保存并按新指令替换外部调度。任务换轮时同名计时的 set 已表示覆盖，不再输出重复 cancel；旧任务回调会被判为 timer.stale。

计时回调仅提供 task_key、timer_key、due_at；动作读取当前 Timer.action。已经删除、暂停、换轮、尚未到期或到期时间不匹配的回调都拒绝为 timer.stale。

records 保留状态、阶段和负责人变化；旧任务组不留在当前 tasks 内。decided_by 保存插件配置快照和实际使用的 AI 答复，不把宿主传入但未使用的答复写入日志。

## AxcEval 接入边界

当前没有实现条件类插件，也没有注册替代实现。AxcEval 发布后，按真实 Python 包接口添加目录、字段来源映射和薄适配层，调用 matches / evaluate_decision，补四个插件及真实集成测试。

pending 测试使用显式的宿主模型决策插件，检验引擎暂停、汇总、重算和日志协议，不模拟 AxcEval 的条件计算或模型答复校验。
