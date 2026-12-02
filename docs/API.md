# 公开 API 与宿主接入

本文件说明当前实现的具体类型，不替代根目录设计契约。

**设计与实现差异（2026-11-30）**：根设计现已补充 processor、merge.transfer、guard.RequireApproval、approval_required、冻结与审批协调。这些均未实现；本文件下面的 API 仍是当前代码能力。新增接口责任见 [根设计第 8.1 节](../AxcRelayEngine.md#81-新增设计的公开边界未实现)，不得按设计示意调用当前不存在的字段或方法。

设计再审已明确：冻结只暂缓新启动和提交，在途回传仍保存；审批清理与候选刷新分开；到期触发开启审批时只消费一次，不再保存旧 due_at 绕过 stale。上述仍是未实现设计，不改变本文件下方对现有 API 的描述。

## 数据与调用

契约类型从 `axc_relay_engine` 导入，使用 pydantic，strict、extra=forbid。Python 输入不把字符串转换为数字，也不把列表偷偷转换为 tuple。持久化 JSON 可通过 `WorkItem.model_validate_json()` 读取。

```python
ctx = EngineContext(
	actor=Actor(key="坐席ID", tags=frozenset({"销售"}), attributes={}),
	now=带时区的datetime,
	host_data={"owned_count": {"坐席ID": 3}},
)
request = Request(action="跟进", task_key="任务ID", result_key="未接通", form_values={})
result = flows.act(item, request, ctx)
```

`create` 的 item 为 None，请求携带 item_id、flow_key、attributes。显式 move/reopen 携带 `Target(flow=可省略的流程键, stage=阶段键)`。assign 的接收人只能由 assign 插件决定。`task_key` 只允许由 claim/assign/release/submit 和 timer_fire 携带；create/move/close/reopen 携带即 InputContractError。

`ItemPatch.item` 是新的完整工作项快照。宿主必须在自己的事务内读取权威工作项、调用引擎、保存结果；引擎不做锁、并发版本或数据库更新。

`Candidate` 是索引投影，不包含完整业务状态。`pick_next` 的输入为 `PickCandidate(candidate, item)` 序列，按宿主提供的顺序尝试，不自行排序、查询或锁定。每个候选的 item 必须是事务内读取的当前快照。

accepted 的 `candidates` 是该工作项的完整当前集合。宿主用它替换该工作项的旧索引；空集合表示移除所有旧候选。rejected 的空 candidates 没有删除含义，整个结果都不得提交。

## 方法

| 方法 | 返回与说明 |
| --- | --- |
| `registry.register(PluginClass)` / `register_many(classes)` | 显式注册；重名、缺 schema 或不严格的 schema 报 FlowConfigError |
| `registry.list_plugin_config_schemas()` | 插件名称到 JSON Schema 的字典 |
| `engine.validate_flows(definitions)` | 错误消息 tuple；合法时为空，发现配置错误即停止，不继续猜测 |
| `engine.load_flows(definitions)` | 不可变 FlowSet；修改后整体重载；definitions 属性返回独立副本 |
| `flows.route_entry(flow_keys, input, ctx)` | 按给定顺序返回首个 EntryMatch 或 None |
| `flows.plan_intake(source_key, raw_input, ctx)` | IntakePlan tuple；source_key 在 FlowSet 内唯一 |
| `flows.resolve_intake(plan, matches, ctx)` | create 分支返回 ActionResult；其它返回 MergeDecision |
| `flows.act(item, request, ctx)` | ActionResult；所有计算在独立输入副本上进行 |
| `flows.pick_next(candidates, ctx)` | accepted 或 rejected；全部失败为 queue.exhausted |
| `flows.available_actions(item, ctx, requests=None)` | 默认返回动作输入模板；传入完整请求列表时执行前置决定与 guard 精查，返回获准请求 |
| `flows.project(item, ctx=None)` | Candidate tuple；需要宿主数据时必须提供 ctx |
| `flows.required_host_data(item_or_candidate, request)` | HostData tuple，汇总当前与可能到达的静态插件作用域 |

默认 `available_actions` 用于显示入口；提交、移动、重开尚缺表单或目标时，只运行声明了 `accepts_partial` 的 guard（`actor_condition` 已声明），其它 guard 需要完整请求时再检查。不要把“显示了按钮”当成提交授权。完整请求可传 `requests=[request, ...]` 精查，真正写入始终调用 act。

`required_host_data` 可接收 WorkItem、PickCandidate 或 Candidate；如果单独 Candidate 的 queue_key 在多个流程中同名，使用 PickCandidate 明确所属工作项。create 使用 None 和携带 flow_key 的请求。

`available_actions` 与 `required_host_data` 在入口按严格契约校验工作项；空动作列表也不能跳过输入校验。`pick_next` 内部固定执行 claim，`resolve_intake` 的创建分支固定执行 create，不把内部原语再次当作显示动作名解析。归并后创建与普通创建共用执行机制，归并决定的依据一并进入日志。

## 插件

继承 Plugin，声明 name、slot、config_schema，提供 `decide(call)`。config_schema 是严格的 pydantic 配置模型。result_map 的配置本身是“结果键 → 去向”的映射，因此使用严格 RootModel；值对象仍拒绝多余字段。

插件返回 `Decision(value=对应插件位的值, rule_ref=规则引用)`。普通返回值不符合插件位契约报 PluginContractError；插件自己的异常原样上抛。

| 插件声明 | 用途 |
| --- | --- |
| `targets()` | 静态声明可能进入的 Target，供加载检查与宿主数据预查 |
| `queues()` | stage_tasks 声明可能创建任务的队列 |
| `multiple_tasks` | 多任务阶段必须挂 completion；单任务阶段不挂 completion |
| `accepts_partial` | guard 可在缺少目标/表单值的 `available_actions` 模板阶段判断；默认 False |
| `results()` / `outcomes()` / `followups()` | 声明结果键、关闭结局和后续动作，用于静态校验 |
| `timer_keys()` | timer 插件拥有的计时键；同一工作项内不允许重名或重复指令 |
| `host_data_schema` | HostData tuple，声明键、主体 actor/item/candidate 和数据 schema |
| `dependencies` | 加载时检查的 Python 模块名 |

插件只读自己的配置。call 是独立快照；每个插件只能看到自己声明的 host_data 键。同步执行，不访问网络、文件、数据库或时钟，也不保存跨调用状态。所有时间取 ctx.now。

holding_limit 的 owned_count 按接收人 ID 提供计数，例如 `{"owned_count": {"坐席A": 2, "坐席B": 49}}`。assign 时检查插件选出的接收人，宿主需预查可能接收人的计数，并按最终接收人串行化事务。HostData 对外 JSON 使用 `model_dump(by_alias=True)` 输出 schema 字段。

schema_form 字段配置：`key`、`kind`（single/multi/text/number）、`required`，单选/多选另有 `options` 字符串列表；`results` 为允许的结果键列表。表单无效返回正常业务拒绝，不做猜测转换。

## 条件插件

`condition_entry`、`condition_outcome`、`condition_reopen`、`actor_condition` 直接调用 AxcEval 0.4.0，不自行解释操作符。四个配置都声明：

- `catalog`：AxcConditionCatalog，加载时用 `validate_catalog` 校验。
- `fields`：目录字段名 → 工作项或操作人取值来源。必须覆盖目录的全部字段；缺项、多项或未知来源直接 `FlowConfigError`。

四个插件都提供 `rule`，加载时用 `validate_condition` 校验。AxcEval 0.4.0 删除了 AI 判断接口，`decision`、`models`、`locale` 不再是合法配置项，出现即 `FlowConfigError`。

来源写法：

| 插件 | 可用来源 |
| --- | --- |
| `condition_entry` | `attributes.<key>`；输入是属性映射（create 的 attributes 或 route_entry 的 input） |
| `condition_outcome` | `attributes.<key>`、`counters.<key>`、`form.<key>`、`result_key`、`stage_key`、`status`、`flow_key`、`item_id` |
| `condition_reopen` | `attributes.<key>`、`counters.<key>`、`outcome`、`stage_key`、`status`、`flow_key`、`item_id` |
| `actor_condition` | `key`、`tags`、`attributes.<key>` |

`attributes`、`counters`、`form` 用第一个点号后的剩余部分作为键，属性键本身可以包含点号。来源键缺失直接报 `InputContractError`，不会自动补成空值；只有显式 `None` 才作为空值传给 AxcEval。值的类型不符合目录时 AxcEval 抛 `ValueError`，不转成业务拒绝。日期与时间按 AxcEval 协议传 ISO 字符串。操作人 `tags` 排序后作为字符串数组传入，保证同一组标签得到相同记录。

`create` 明确写入 `counters={"release": 0, "reopen": 0}`，`resolve_intake` 创建工作项也使用同一路径；请求不接收 counters 初始值。`release`、`reopen` 直接递增对应计数，跨阶段、跨流程不重置累计值。已有快照缺少被递增的键时直接抛 `KeyError`，不补零；条件插件读取任何缺失计数仍报 `InputContractError`，其它计数没有默认值。



pick_next 挽回路径还检查来源流程各阶段实际可能执行的 timer/effect，以及挽回队列和目标领取路径。来源阶段按关闭工作项所在阶段确定，不能用目标阶段名代替；不会因此禁止不参与该路径的来源 form、outcome 或普通队列排序插件。

`condition_outcome` 的 `matched` / `unmatched` 与 result_map 的去向写法相同：`stay`、`release`、`{move: {flow?, stage}}`、`{close: outcome}`。它按条件二选一，不按结果键路由；需要“结果键 → 去向”时使用 result_map。多任务阶段的 `matched` / `unmatched` 不得为 `release`。

`condition_reopen` 额外声明 `target`；只有条件命中的已关闭工作项才投影为挽回候选，目标阶段必须是单任务阶段。

`actor_condition` 是 guard，额外声明 `actions`（原语列表）和 `triggers`（`user` / `timer` / `derived` 列表）；只有两者都命中才执行条件，条件不命中返回 `actor.condition` 拒绝。流程级 guard 配 `actions: [close, reopen]`、`triggers: [user]`，即可限制“谁能关闭、谁能显式重开”，不影响挽回派生重开和计时派生动作。

```yaml
entry:
  plugin: condition_entry
  config:
    catalog: {fields: [{name: source, label: 来源, dataType: string}]}
    fields: {source: attributes.source}
    rule: {combinator: and, not: false, rules: [{field: source, operator: "=", value: douyin}]}
    stage: nurture
```

## 计时与日志

计时指令携带 timer_key 和可选 task_key；task_key 为空时作用于工作项。set 在整个工作项范围内覆盖同名计时：先移除工作项和全部任务上的同名计时，再写入目标；pause 移除 due_at，resume 用 now + remaining 恢复。宿主保存并按新指令替换外部调度。任务换轮时同名计时的 set 已表示覆盖，不再输出重复 cancel；旧任务回调会被判为 timer.stale。加载时只拒绝同一动作链内同时运行的 timer 插件键重叠；跨 stage/跨流程的相同键不预先禁止，执行时同一次输出出现重复 timer_key 仍报 PluginContractError。

计时回调仅提供 task_key、timer_key、due_at；动作读取当前 Timer.action。已经删除、暂停、换轮、尚未到期或到期时间不匹配的回调都拒绝为 timer.stale。

records 保留状态、阶段和负责人变化；旧任务组不留在当前 tasks 内。cancelled 任务清空 owner，done 任务保留 owner 作为投票事实。decided_by 保存本次动作路径上实际调用的插件配置快照。

timer/effect 的动作事实按原语发生顺序处理；submit 派生 move 时，目标阶段收到 move 事实，不再额外收到来源阶段的 submit 事实。插件仍读取本次计算的最终工作项，关闭后的非法设置计时指令照常报错。

## 测试辅助

`axc_relay_engine.testing` 提供固定入口、宿主挽回/指派插件、最小流程定义和 `ctx/act/create` 辅助，供宿主或项目测试构造无 AxcEval 依赖的引擎场景。它不替代真实条件求值；条件场景仍应使用 AxcEval。

## AxcEval 接入边界

四个条件插件已实现并注册。加载时调用 `validate_catalog`、`validate_condition` 校验配置；执行时调用 `matches`。引擎和预置插件都没有操作符实现、类型转换或条件树解释器，也没有 mock 的求值结果。

AxcEval 依赖从 GitHub Release 锁定 0.4.0 的平台 wheel，不发布到 PyPI；当前提供 macOS arm64 与 Linux x86_64/aarch64。0.4.0 新增的 `validate_plugin`、`evaluate_plugin` 需要宿主执行外部插件并回传，属于宿主侧执行协议，本阶段未接入。
