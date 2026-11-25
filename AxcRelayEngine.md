# AxcRelayEngine 设计

AxcRelayEngine（接力引擎）是一个**纯计算、插件化的通用工作项流转引擎**。线索池（领、跟、掉、处、挽）、工单、领取排队、审核队列、质检等"一件事进入队列、按资格被领取或分配、在阶段之间按结果接力、有时限、最终办结或处置、可以重开"的流程共用同一个引擎。

- 前端组件包：AxcRelayEngine-WebUI（TypeScript + React），第 13 节说明边界。
- Python 包名：`axc_relay_engine`；核心对象称为工作项 `WorkItem`。
- 设计模式参考 AxcAgentEngine：显式注册的 `PluginRegistry`、插件必须声明 `config_schema`、流程配置只选择和配置插件不 import 代码、预置插件与宿主插件同一接口、错误直接抛出不兜底。

---

## 1. 职责划分总原则

**机制归引擎，策略归插件。**

- **引擎（机制）**：工作项"怎么变"。固定的数据模型、固定的原语动作、原语前置条件、状态转换、执行顺序、不变量、流转日志、输出指令的合法性。所有流程都一样，不可配置、不可替换。
- **插件（策略）**：工作项"要不要变、变到哪、交给谁、什么时候"。所有因业务而异的判断都是插件。预置插件和宿主自制插件使用同一接口，引擎不区分。

三条硬规则，保证不存在"引擎和插件都能做"或"两个插件位都能决定"的事：

1. **插件只返回决定，不执行副作用。** 插件不能改工作项字段、不能写日志；计时只能由 timer 位以指令形式声明，外部效果只能由 effect 位以描述形式声明，二者都由引擎校验汇总、宿主执行。
2. **引擎不做业务判断。** 引擎没有业务默认值：本次动作必须做的决定若无插件位挂载，`load_flow` 时报错。流程定义里的显式声明（如 `merge: none`、结果映射为 `stay`）是配置，不是引擎默认值。
3. **每个决定只有一个归属。** 第 3.8 节列出每个决定的唯一插件位；同一决定不得在两个插件位重复表达。

### 1.1 为什么不做成"纯机箱"（全部都是插件）

| 问题 | 纯机箱 | 机制归引擎 |
| --- | --- | --- |
| 不变量（同一工作项不会被两人同时持有、已处置的不能被普通领取、每次变化都有日志） | 由每个流程插件各自保证，任何一个写错就失效 | 引擎统一保证，插件无法绕过 |
| 宿主存储 | 每个流程插件的状态模型不同，宿主要为每种流程设计不同的表 | 所有流程同一数据模型，宿主一套表 |
| WebUI | 无法知道有哪些状态和动作，只能逐个流程适配 | 原语固定，组件通用，只显示配置的业务名称 |
| 职责边界 | 流程插件和其它插件都能决定"下一步去哪"，天然重叠 | 每个决定只有一个插件位 |

AxcAgentEngine 能做成执行策略可插拔，是因为 Agent 的循环（ReAct、POR）本身差异巨大；工作项流转的骨架在线索、工单、审核之间相同，差异全在判断上，所以骨架归引擎。

---

## 2. 适配的流程

| 流程 | 关键特征 |
| --- | --- |
| SCRM 线索 | 阶段接力（培育 → 销售），每阶段由不同分配标签的坐席领取；领取不让挑，系统按标签实时抽一条；跟进结果决定进阶段、继续、掉落、处置、成客；超期掉落；处置进入待处置池；挽回规则筛选候选，挽回领取进入指定流程和阶段；全部变化写流转日志 |
| 工单 | 指派或领取、转派、阶段推进、首次响应与解决时限、等待客户时暂停计时、关闭与重开 |
| 领取排队 | 按优先级加等待时间排队、"领下一条"、技能过滤、等待越久越靠前 |
| 审核队列 | 一审、二审、会签（3 人中 2 人通过）、驳回返工、不能审自己提交的 |
| 质检 | 对跟进记录等对象抽检，进入审核队列 |

非目标：工作项之间的依赖（A 工作项完成后 B 工作项才能开始）、阶段并行分叉与汇合、父子工作项、迭代排期、人员排班、报表。

**同一工作项"A 阶段完成后由 B 角色接手"是核心目标**（SCRM 阶段接力、审核一审到二审、工单转派），由引擎原语 `move` 加插件决定实现，不属于非目标。

---

## 3. 引擎承接的内容（机制）

### 3.1 数据模型

| 对象 | 字段 | 说明 |
| --- | --- | --- |
| `WorkItem` | `item_id`、`flow_key`、`stage_key`、`status`、`outcome`、`closed_at`、`attributes`、`counters`、`tasks`、`timers` | `status` 只有 `open / closed`；`outcome` 是关闭时的结局键，由流程定义声明 |
| `Task` | `task_key`、`queue_key`、`status`、`owner`、`enqueued_at`、`priority`、`result_key`、`form_values`、`timers`、`last_released_by`、`last_released_at` | `status` 只有 `waiting / owned / done / cancelled`。`done` 后保留 `owner`、`result_key`、`form_values`，作为会签投票事实 |
| `Timer` | `timer_key`、`action`、`due_at` 或 `remaining` | 有效计时有 `due_at`；暂停中的计时只有 `remaining`，没有 `due_at` |
| `Record` | 见 3.5 | 流转日志，每次状态变化一条 |
| `TimerCommand` | `set / pause / resume / cancel` | 见 3.6 |
| `Effect` | `kind`、`payload` | 外部效果描述 |
| `Candidate` | `kind`（`task / reopen`）、`item_id`、`task_key`（仅 task）、`queue_key`、`rank`、`eligibility_tags` | 队列候选投影，见第 6 节 |

"现在归谁处理"的唯一事实是 `Task.owner`；工作项上没有负责人字段。

### 3.2 原语动作

业务名称（领取、跟进、掉落、处置、挽回、转派、驳回）在流程定义里作为**显示名称**映射到原语，引擎只认原语。

| 原语 | 作用对象 | 前置（引擎检查） | 结果 |
| --- | --- | --- | --- |
| `create` | 新工作项 | — | `open`，进入 entry 决定的阶段，按阶段配置创建任务 |
| `claim` | 任务 | 任务 `waiting`；队列领取方式允许（6.3） | `owned`，负责人 = 操作人 |
| `assign` | 任务 | 任务 `waiting / owned`；队列允许指派 | `owned`，负责人 = assign 决定的接收人 |
| `release` | 任务 | 任务 `owned` | `waiting`，负责人清空，`counters.release += 1` |
| `submit` | 任务 | 任务 `owned` 且操作人是负责人 | 任务 `done`，保存结果与表单；随后进入结果处理（3.3） |
| `move` | 工作项 | 工作项 `open` | 进入目标阶段（可跨流程）；取消原阶段未完成任务，按目标阶段配置创建新任务 |
| `close` | 工作项 | 工作项 `open` | `closed`，写入 `outcome`、`closed_at`；取消全部未完成任务和计时 |
| `reopen` | 工作项 | 工作项 `closed` | `open`，进入目标阶段（可跨流程），创建新任务；`counters.reopen += 1` |
| `timer_fire` | 计时 | 计时有效（3.6） | 执行该计时在当前状态中声明的原语 |

- 原语前置只由引擎检查。guard 不能替代或放宽原语前置，只判断额外业务条件。
- `tasks` 只保存当前阶段、当前轮次任务组，历史由 Record 保存；多任务阶段保留本轮 done 任务作为汇总事实。离开阶段时取消未完成任务并记日志，再替换任务组。
- `release` 将原负责人和释放时间写入 `last_released_by / last_released_at`，供冷却插件读取。
- `submit` 后若结果去向为 `stay`，引擎为同一负责人在同一阶段创建一个新的 `owned` 任务，替换上一轮任务，用于下一轮跟进。
- 跨流程（`move`、`reopen`）时，工作项的 `attributes`、`counters` 原样保留，引擎不清除；是否使用这些累计值由插件决定。
- `reopen` 有两个入口，不在同一次调用里竞争：
  - **挽回池领取**：目标由该挽回池的 reopen 插件决定，请求中不得携带目标，携带即 `InputContractError`。
  - **显式重开**（例如工单重开）：请求必须携带目标阶段，不经过 reopen 插件。

映射示例（SCRM）：领取 = `claim`（领下一条）；跟进 = `submit`；掉落 = `release`；处置 = `close(outcome=disposed)`；成客 = `close(outcome=converted)`；挽回 = 从挽回池领取，即 `reopen` 加 `claim`。

### 3.3 一次动作的执行顺序

```text
1. 解析请求，检查原语前置                                               引擎
2. 原语专属的前置决定：                                                   插件
     assign → assign 位产出接收人
     submit → form 位校验并规范化表单
     create → entry 位决定入口阶段
     挽回池领取 → reopen 位给出目标
3. guard 位：对"携带接收人、目标、表单值的完整动作"逐个判断，任一拒绝即止   插件
4. 执行原语                                                             引擎
5. 结果处理（仅 submit）：                                               引擎调度
     单任务阶段：直接以本任务 result_key 调用 outcome 位
     多任务阶段：调用 completion 位汇总任务组 →
                   未完成：结束，不调用 outcome
                   完成：以汇总结果键调用一次 outcome 位
     outcome 位返回后续原语：stay / release / move / close              插件决定
     引擎执行后续原语                                                    引擎
6. 进入新阶段时：stage_tasks 位决定创建几个任务、进哪个队列               插件
7. timer 位：读取本次动作事实，产出计时指令                               插件
   引擎校验指令合法性（3.6），非法即 PluginContractError                  引擎
8. 投影：order 位算 rank，eligibility 位算标签，引擎组装 Candidate        插件 + 引擎
9. 生成流转日志                                                         引擎
10. effect 位：产出外部效果描述                                          插件
→ ActionResult
```

后续原语链长上限为 2（例如"会签完成 → move 到下一阶段"、"挽回 → claim"），超过视为流程定义错误。

**关于 `release` 作为结果去向**：只用于单任务阶段（把当前任务退回队列）。多任务阶段的结果去向只能是作用于工作项的 `move / close`，或 `stay`（不创建新任务，保持现状）；流程定义校验时检查。

### 3.4 不变量（引擎保证，插件无法绕过）

- 一个工作项同一时间只在一个流程的一个阶段，状态只有一个。
- 一个任务同一时间最多一个负责人。
- **同一阶段的任务组内，同一操作人最多持有或完成一个任务**（会签"3 人中 2 人"必须是不同的人）。
- `closed` 的工作项没有 `waiting / owned` 任务，也没有有效计时；因此不会出现在普通队列中，只能通过 `reopen` 回来。**普通领取和挽回领取不可能领到同一个工作项。**
- 每次状态、阶段、负责人变化都有一条流转日志。
- 拒绝时不产生任何状态变化、日志、计时和效果。

### 3.5 流转日志

引擎生成，插件只能通过决定对象附带"命中依据"：

```text
item_id, task_key, primitive, display_action
from_flow, to_flow, from_stage, to_stage
from_status, to_status, from_task_status, to_task_status
from_owner, to_owner, outcome
trigger: user / timer / derived
form_values, result_key
decided_by: [{plugin, slot, rule_ref, rule_snapshot, ai_answers}]
at
```

`rule_snapshot` 是插件做决定时所用配置片段的原样副本，用于事后解释"为什么掉落、为什么处置"。这是已发生事实的记录，不参与后续判断。`ai_answers` 记录本次该决定实际使用的 request_id 与 AI 答复。

### 3.6 计时

**timer 位的输入是本次动作事实**：原语、显示动作、结果键、规范化表单值、动作前后状态、`now`。插件据此决定计时，不靠比较前后状态猜测发生了什么（例如"等待客户"和"继续处理"都返回 `stay`，只有结果键能区分是否该暂停）。

指令语义：

| 指令 | 效果 |
| --- | --- |
| `set(timer_key, due_at, action)` | 建立或覆盖计时，计时有效 |
| `pause(timer_key)` | 引擎按 `due_at - now` 写入 `remaining`，**移除 `due_at`**，计时进入暂停 |
| `resume(timer_key)` | 引擎按 `now + remaining` 计算新 `due_at`，移除 `remaining` |
| `cancel(timer_key)` | 删除计时 |

多次暂停恢复时，每次暂停都按当时的 `due_at` 重新计算剩余量。

引擎校验（非法即 `PluginContractError`）：

- 同一次输出中同一 `timer_key` 只能有一条指令。
- 对 `closed` 工作项或非 `owned / waiting` 任务不得 `set / resume`。
- `pause` 只能作用于有效计时，`resume` 只能作用于暂停中的计时。

`timer_fire` 有效性：该 `timer_key` 在当前状态中存在、有 `due_at`、与回调携带的 `due_at` 相同、`due_at <= now`。否则返回 `rejected(code="timer.stale")`。引擎执行**当前状态中**声明的动作，不执行回调携带的动作。

一个计时只有一个生产方插件。工作时间计算是该插件内部使用的纯函数能力，不是独立的 timer 插件。

### 3.7 其它引擎职责

- 插件注册、配置 schema 校验、依赖检查、插件位基数检查（3.8）。
- 流程集合的加载与校验：`engine.load_flows([...])` 返回不可变的 `FlowSet`，跨流程的 `move / reopen` 目标在加载时校验存在，执行时从同一 `FlowSet` 解析，缺失即报错。宿主修改任一流程后重新加载整个集合。
- 汇总本次调用需要的 `host_data`（3.9）。
- `available_actions`：按原语前置、队列领取方式和 guard 计算当前操作人可执行的动作。
- `pick_next`：在宿主给出的候选中依次执行，返回第一条可领取的结果。
- 试算：引擎是纯计算，调用 `act` 而不提交结果就是试算，不另设执行路径。
- 条件求值不在引擎内：引擎不认识条件树，条件类预置插件依赖 AxcEval 的 Python 包 `axc_eval`，核心不认识条件树和 AI。

### 3.8 每个决定的唯一归属与插件位基数

| 决定 | 唯一归属 | 基数 |
| --- | --- | --- |
| 原语能否在当前状态执行、操作人是否负责人 | 引擎 | — |
| 队列是否允许领取或指派（`pick_next / pick_any / assign_only`） | 引擎，按队列配置执行 | — |
| 外部数据如何变成候选工作项 | intake | 单一（每个来源） |
| 身份键命中已有工作项时怎么办 | merge | 单一 |
| 新工作项进入哪个阶段 | entry | 单一（每个流程） |
| 谁有资格领取某队列的任务（标签） | eligibility | 单一（每个队列） |
| 标签无法表达的额外业务限制（持有上限、冷却期、不能审自己的、谁能关闭） | guard | 链式，逻辑与 |
| 指派给谁 | assign | 单一（每个队列） |
| 表单字段与合法性 | form | 单一（每个阶段） |
| 多任务阶段是否完成、汇总结果是什么 | completion | 单一（每个多任务阶段） |
| 结果之后去哪 | outcome | 单一（每个阶段） |
| 进入阶段时创建几个任务、进哪个队列 | stage_tasks | 单一（每个阶段） |
| 已关闭工作项是否属于某挽回池、挽回后去哪 | reopen | 单一（每个挽回池） |
| 需要哪些计时 | timer | 链式，各自的 `timer_key` 不得重叠 |
| 队列内排序值 | order | 单一（每个队列） |
| 需要对外发出什么 | effect | 链式，结果合并 |

- 宿主按标签过滤候选只是查询优化，资格定义只在 eligibility；guard 不得重复表达标签资格。
- reopen 只依据工作项和声明的业务数据判定成员与目标，不读取操作人；领取人能否领取由 eligibility 和 guard 判断。

### 3.9 宿主预查数据

插件需要外部数据时声明 `host_data_schema`，每项声明：

- 数据键与 schema；
- 查询主体：`actor`（操作人）、`item`（工作项）或 `candidate`（候选）。

`flow_set.required_host_data(item_or_candidate, request)` 按本次请求的静态作用域汇总：当前阶段和队列挂载的插件，加上本次请求可能到达的目标阶段（outcome 位配置中引用的阶段、挽回目标阶段）挂载的插件。插件不得在运行中索取未声明的数据。

---

## 4. 插件承接的内容（策略）

### 4.1 插件位

| 插件位 | 输入 | 返回 |
| --- | --- | --- |
| `intake` | 原始输入 | `IntakePlan[]`（属性、身份键） |
| `merge` | 计划、宿主查到的 matches | `create / attach(item_id) / conflict / reject` |
| `entry` | 属性 | `stage_key` 或 `None` |
| `eligibility` | 任务或候选、工作项 | 资格标签 |
| `guard` | 完整动作（原语、目标、接收人、表单值）、工作项、操作人 | `allow` 或拒绝（code、reason） |
| `assign` | 工作项、任务、`host_data` | 接收人或拒绝 |
| `form` | 阶段、提交值 | 表单声明；规范化值或拒绝 |
| `completion` | 任务组（含已完成任务的 owner、result_key、form_values） | 未完成，或完成及汇总结果键 |
| `outcome` | 工作项、结果键、表单值 | `stay / release / move / close` |
| `stage_tasks` | 阶段、工作项 | 任务规格列表 |
| `reopen` | 已关闭工作项 | 不属于本池，或目标流程与阶段 |
| `timer` | 本次动作事实（3.6） | `TimerCommand[]` |
| `order` | 任务或候选、工作项 | `rank` |
| `effect` | 动作结果 | `Effect[]` |

插件契约：

- 同步纯函数，不得访问网络、文件、数据库、时钟；需要外部数据就声明 `host_data_schema`。
- 必须声明 `config_schema`；返回值按插件位类型校验，不符合即 `PluginContractError`。
- 插件实例在加载流程集合时创建，之后只读，不在实例上保存跨调用状态（例如轮转游标必须作为 `host_data` 由宿主提供）。

### 4.2 官方预置插件

全部只依赖标准库、pydantic 与 `axc_eval`。**首期只实现第一个宿主（Raven SCRM）实际使用的插件**，其余随各自真实宿主实现。

首期（SCRM 使用）：

| 插件位 | 预置插件 | 作用 | host_data |
| --- | --- | --- | --- |
| entry | `condition_entry` | 条件树命中进入指定阶段 | — |
| eligibility | `tag_eligibility` | 按配置给队列打标签，坐席按分配标签匹配 | — |
| guard | `holding_limit` | 负责人持有上限 | `owned_count`（actor） |
| guard | `release_cooldown` | 释放后冷却期内原负责人不能再领 | — |
| guard | `actor_condition` | 按操作人属性限制非领取类动作（如谁能关闭、谁能显式重开） | — |
| form | `schema_form` | 字段（单选标签、多选标签、文本、数字）与结果选项 | — |
| outcome | `result_map` | 结果键 → 后续原语 | — |
| outcome | `condition_outcome` | 按条件树决定后续原语，可读取 `counters`（例如回收次数已达上限时，处置结果才生效） | — |
| stage_tasks | `single_task` | 一个任务进指定队列 | — |
| timer | `follow_deadline` | 领取后首次跟进时限、跟进间隔，到期 `release` | — |
| order | `fifo`、`priority_aging` | 见第 6 节 | — |
| reopen | `condition_reopen` | 条件树筛选可挽回工作项，指定目标流程与阶段 | — |
| effect | `emit_events` | 按配置的显示动作产出事件 | — |

随后续宿主实现（契约现在就固定，实现推迟）：

| 宿主 | 插件 |
| --- | --- |
| 审核队列 | `multi_task`、`quorum`（先做"N 人通过"）、`no_self_review`（声明提交人、前序负责人为 `host_data`） |
| 工单 | `task_sla`、`item_sla`（含暂停恢复与工作时间计算）、`assign` 类插件（`round_robin` 的游标由宿主提供） |
| 通用接入 | `record_intake`（字段映射） |
| 其它排序 | `priority_fifo`、`due_first` |

不做为预置插件：

- 联系方式解析与去重归并。Raven 的联系方式拆分规则归内容中心，去重规则（文本组与二维码组的冲突判定）是 SCRM 特有逻辑，作为 Raven 的宿主 intake、merge 插件实现；预置一份通用解析会与内容中心规则重复。

---

## 5. 流程定义

只做选择和配置，未声明字段直接拒绝。示例为 SCRM 流程A：

```yaml
flow_key: lead_a
name: 流程A
actions:                                  # 业务显示名称 → 原语
  领取: claim
  跟进: submit
  掉落: release
  处置: {primitive: close, outcome: disposed}
  成客: {primitive: close, outcome: converted}
  挽回: reopen
outcomes: [disposed, converted]
entry: {plugin: condition_entry, config: {rule: {...}, stage: nurture}}
merge: none
queues:
  - {key: nurture_pool, claim: pick_next, eligibility: {plugin: tag_eligibility, config: {tags: [培育]}}, order: {plugin: fifo}}
  - {key: sales_pool,   claim: pick_next, eligibility: {plugin: tag_eligibility, config: {tags: [销售]}}, order: {plugin: priority_aging, config: {minutes_per_level: 60}}}
  - key: rescue_pool
    kind: reopen
    claim: pick_next
    reopen: {plugin: condition_reopen, config: {rule: {...}, target: {flow: lead_a, stage: nurture}}}
    eligibility: {plugin: tag_eligibility, config: {tags: [挽回]}}
    order: {plugin: fifo}
stages:
  - key: nurture
    name: 培育
    tasks: {plugin: single_task, config: {queue: nurture_pool}}
    form: {plugin: schema_form, config: {fields: [...], results: [需销售跟进, 暂不合适, 无响应, 废弃]}}
    outcome:
      plugin: result_map
      config:
        需销售跟进: {move: {stage: sales}}
        暂不合适:   release
        无响应:     release
        废弃:       {close: disposed}
  - key: sales
    name: 销售
    tasks: {plugin: single_task, config: {queue: sales_pool}}
    form: {plugin: schema_form, config: {fields: [...], results: [成交, 继续跟进, 无效, 未接通]}}
    outcome:
      plugin: result_map
      config: {成交: {close: converted}, 继续跟进: stay, 无效: {close: disposed}, 未接通: release}
guards:  [{plugin: holding_limit, config: {max_owned: 50}}, {plugin: release_cooldown, config: {hours: 24}}]
timers:  [{plugin: follow_deadline, config: {first_follow_hours: 24, interval_hours: 72}}]
effects: [{plugin: emit_events, config: {actions: [处置, 成客, 挽回]}}]
```

多流程入口选择：`flow_set.route_entry(flow_keys, input, ctx)` 按宿主给的顺序依次调用各流程的 entry 插件，第一个命中返回。顺序由宿主决定（例如 Raven 的 `priority, id`）。

---

## 6. 队列、排序与领取

### 6.1 候选投影

引擎拿不到队列全体，排序和取数由宿主数据库完成；引擎输出可索引的候选投影 `Candidate`：

| 候选类型 | 来源 | rank 依据 |
| --- | --- | --- |
| `task` | 普通队列中 `waiting` 的任务 | 任务的 `enqueued_at`、`priority` 等 |
| `reopen` | 挽回池：reopen 插件判定属于本池的 `closed` 工作项 | 工作项的 `closed_at` 等 |

两类候选字段相同（`kind`、`item_id`、`task_key`、`queue_key`、`rank`、`eligibility_tags`），宿主用同一张索引表和同一种查询；领取时引擎按候选类型执行 `claim` 或 `reopen + claim`。

挽回池的成员资格与工作项的关闭状态、属性有关，不依赖操作人，因此投影可以在工作项关闭或属性变化时一次算好。挽回目标阶段首期限定为单任务阶段。

### 6.2 排序值

| order 插件 | rank |
| --- | --- |
| `fifo` | 任务 `enqueued_at`；挽回候选 `closed_at` |
| `priority_aging` | `enqueued_at - priority × N 分钟`：所有任务同速老化，不需要随时间刷新 |

rank 只在其输入（`priority`、`enqueued_at`、`closed_at`）变化时重算，引擎在结果的投影中给出新值。当前没有中途修改优先级的入口；出现真实需求时再增加只改 `priority` 的动作。

### 6.3 领取方式

| 队列 `claim` 配置 | 允许的入口（引擎强制） |
| --- | --- |
| `pick_next` | 只能通过 `pick_next(candidates)`；对指定任务直接 `claim` 返回拒绝 |
| `pick_any` | 可以对指定任务 `claim` |
| `assign_only` | 只能 `assign`，`claim` 一律拒绝 |

`pick_next` 流程：

```text
宿主：开启事务，按操作人串行化（见 9 节持有上限）；按操作人分配标签过滤，按 rank 取前 K 条，SELECT ... FOR UPDATE SKIP LOCKED
引擎：pick_next(candidates, ctx) 依次执行 guard 与原语，返回第一条成功的结果
宿主：写入结果；K 条全部被拒绝时取下一批，批数上限由宿主配置
```

---

## 7. 接入

```text
plan = flow_set.plan_intake(source_key, raw_input, ctx)    intake 插件：IntakePlan(属性, identity_keys[])
宿主按 identity_keys 查已有工作项 → matches
result = flow_set.resolve_intake(plan, matches, ctx)       merge 插件决定；create 时 entry 插件决定入口阶段
```

一条原始数据拆出多个单元时，intake 插件产出多个计划。不需要去重的流程显式写 `merge: none`，引擎对每个计划执行 `create`。

---

## 8. 公开 API

```python
registry = PluginRegistry()
registry.register_many(PRESET_PLUGINS)
registry.register(MyHostPlugin)
engine = Engine(plugin_registry=registry)

issues = engine.validate_flows([flow_dict, ...])   # 配置页保存前调用
flow_set = engine.load_flows([flow_dict, ...])      # 不可变；修改任一流程后整体重新加载

flow_set.route_entry(flow_keys, input, ctx)
flow_set.plan_intake(source_key, raw_input, ctx)
flow_set.resolve_intake(plan, matches, ctx)
flow_set.act(item, request, ctx)                   # request = 显示动作或原语 + 目标 + 表单值
flow_set.pick_next(candidates, ctx)
flow_set.available_actions(item, ctx)
flow_set.project(item)                             # 计算候选投影
flow_set.required_host_data(item_or_candidate, request)
registry.list_plugin_config_schemas()
```

`ctx = EngineContext(actor, now, host_data, ai_answers={})`，其中 `ai_answers: Mapping[str, dict]` 的键为 AxcEval 产生的 request_id。全部同步执行。

```python
class ActionResult(BaseModel):  # strict=True, extra="forbid"

	decision: Literal["accepted", "rejected", "pending"]
	rejection: Rejection | None          # plugin, code, reason, details
	patch: ItemPatch | None
	records: tuple[Record, ...]
	timers: tuple[TimerCommand, ...]
	effects: tuple[Effect, ...]
	candidates: tuple[Candidate, ...]    # 新增、更新或移除的候选投影
	model_requests: tuple[NeedModel, ...]
```

---

## 9. 宿主承接的内容

| 宿主职责 | 说明 |
| --- | --- |
| 存储 | 工作项、任务、日志、候选投影、流程定义。存储方式不受引擎约束，例如 SCRM 可以把 `closed + disposed` 的工作项放在待处置表，但必须在同一事务内移动，任一时刻只有一份权威状态 |
| 事务 | 在事务内行锁读取工作项及任务 → 调用引擎 → 写入结果。计算必须发生在锁内 |
| 持有上限 | 所有会增加某坐席持有量的入口（领取、挽回领取、指派给他），在同一事务里按该坐席串行化（例如锁坐席行），再读取 `owned_count`、调用引擎、写入 |
| 队列查询 | 按候选投影过滤、排序、`SKIP LOCKED` |
| 计时 | 按指令计时，到期调用 `timer_fire` 并带上 `due_at` |
| 效果 | 执行 Effect，例如投递事件 |
| 身份与权限 | 登录、接口权限；操作人属性与分配标签放入 `ctx.actor` |
| host_data | 按 `required_host_data` 预查 |
| 宿主插件 | 宿主特有的判断，例如 Raven 的联系方式 intake 与 merge |

宿主不得在引擎之外直接改工作项状态，否则不变量失效。

---

## 10. 错误语义

- 流程定义错误、插件未注册、依赖缺失、必须决定的插件位未挂载、单一插件位挂了多个、跨流程目标不存在、禁止路径使用 uses_model：`load_flows` 抛 `FlowConfigError`。
- 插件异常原样上抛；插件返回不符合契约、计时指令非法：`PluginContractError`。
- 输入契约错误（缺字段、未知字段、类型错误、`now` 无时区、`host_data` 缺键、挽回池领取携带目标）：`InputContractError`。
- 业务拒绝是正常结果，必须带插件名、错误码和人能看懂的原因。
- `NeedModel` 是正常决定，不是异常；待模型答复返回 `pending`，不输出任何可提交变更。AI 答复不合法时由 AxcEval 直接抛错，不当作业务拒绝。

---

## 11. 示例插件组合

| 流程 | 关键配置 |
| --- | --- |
| SCRM 流程A（培育 → 销售） | 见第 5 节 |
| 客服工单 | 指派类插件；`task_sla` 首次响应；`item_sla` 解决时限，结果"等待客户"映射为 `stay`，timer 插件按结果键 `pause`，"客户已回复"时 `resume`；显式重开携带目标阶段 |
| 排队领取 | `pick_next`、`priority_aging`、`tag_eligibility`（技能）、`holding_limit` |
| 内容审核（一审 → 二审会签） | 一审 `single_task`；二审 `multi_task(3)` + `quorum(2)`；`no_self_review`；驳回结果 `move` 回一审 |
| 质检 | 宿主把被抽检的跟进记录作为工作项 `create`，审核流程同上 |

`examples/` 为已实现插件的流程提供完整定义和端到端测试。

---

## 12. 条件求值

条件类预置插件依赖 AxcEval 的 Python 包 `axc_eval`：调用 `matches(condition, catalog, record)` 判断条件树，调用 `evaluate_decision` 执行 AI 判断方案。引擎核心不认识条件树和 AI。

每个条件类插件的 `config_schema` 必须声明字段目录（AxcConditionCatalog 形态）和每个字段值从工作项哪里取；操作人条件插件也声明操作人字段来源。记录按目录字段名展平后传给 AxcEval，插件不自行实现操作符、类型转换或条件判断。

AxcEval 尚未发布时先实现全部核心和其它预置插件；条件插件及其真实集成测试等待可安装的 Python 制品，不使用 mock 冒充 AxcEval 的判断结果。

### 12.1 AI 判断的两段式执行

1. 宿主通过 `EngineContext.ai_answers: Mapping[str, dict]` 提供已有答复，键为 AxcEval 的 request_id。
2. 插件调用 `evaluate_decision` 得到 `NeedModel` 时，返回统一的 `NeedModel(request_id, model, prompt, response_schema)` 决定，不抛异常。
3. 引擎收集本次调用路径上可求出的全部 NeedModel，返回 `ActionResult(decision="pending", model_requests=[...])`。此时 `patch=None`，`records / timers / effects / candidates` 全部为空，不提交局部计算结果。
4. 宿主调用模型后，携带 ai_answers 用同一请求重新调用。引擎从输入工作项完整重算，不保存任何中间状态。尚未确定的分支不能猜测；若答复解锁了后续 AI 判断，继续返回 pending。
5. 插件类声明 `uses_model`，根据配置是否含 AI 判断方案确定。guard 位禁止 uses_model；pick_next 队列的领取路径（目标阶段 stage_tasks、timer、挽回池 reopen）禁止 uses_model，加载时报 FlowConfigError。pick_next 永远不返回 pending；领取路径上其它被调用的插件也必须同步给出决定。
6. 流转日志 `decided_by` 保存实际用于本次判断的 request_id 和 AI 答复，不记录未使用的宿主答复。

`act` 的 pending 结果按上述契约重试；`route_entry`、`resolve_intake` 和候选投影调用到 AI 插件时同样向宿主返回 NeedModel 请求，不把未完成判断当作未命中。`available_actions` 不调用模型，仅使用原语前置、前置决定和 guard，含未决前置决定的动作不能宣称已获准。

---

## 13. WebUI 边界

- TypeScript + React 组件包，不带账号和路由，不直接调用引擎；数据通过宿主传入的 `client` 适配器获取。
- 组件：流程配置器、条件编辑（复用 AxcUIKit `condition`）、队列列表、领下一条、挽回池、工作台、表单、流转日志时间线。
- 插件参数表单由 `list_plugin_config_schemas()` 渲染，不硬编码预置插件。
- 原语固定，组件按原语渲染，显示流程定义里的业务名称。

---

## 14. 仓库与范围

```text
AxcRelayEngine/
├── axc_relay_engine/
│   ├── engine.py  contracts.py  errors.py
│   ├── core/       # 数据模型、原语、不变量、执行顺序、日志、投影、计时
│   ├── flow/       # 流程集合解析与校验
│   ├── plugins/    # base、registry、config_schema、slots
│   │   └── builtin/
│   └── testing.py
├── examples/  docs/  tests/
├── ENGINE_DEVELOPMENT_RULES.md  pyproject.toml  LICENSE(Apache-2.0)  README.md  README.zh-CN.md
```

| 阶段 | 内容 |
| --- | --- |
| 1 | AxcEval 接口对齐；核心数据模型、原语、执行顺序（含多任务阶段的调度契约）、不变量、日志、计时语义 |
| 2 | 接入、候选投影、`pick_next`、挽回池、`available_actions`、`required_host_data`；SCRM 首期预置插件 |
| 3 | WebUI 组件包 |
| 4 | Raven SCRM 改为宿主（Raven 仓库内另行立项） |
| 之后 | 审核、工单宿主出现时实现对应预置插件 |

体量目标：核心加首期预置插件约 4000 行以内（含测试）。这是目标，不是约束；不得为守数字压缩代码或删除必要验证。


仓库：`~/Desktop/WorkSpace/AxcRelayEngine`（`git@github.com:axclogo/AxcRelayEngine.git`）。
