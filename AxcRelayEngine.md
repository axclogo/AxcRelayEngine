# AxcRelayEngine 设计

AxcRelayEngine（接力引擎）是一个**纯计算、插件化的通用工作项流转引擎**。线索池（领、跟、掉、处、挽）、工单、领取排队、审核队列、质检等"一件事进入队列、按资格被领取或分配、在阶段之间按结果接力、有时限、最终办结或处置、可以重开"的流程共用同一个引擎。

- 前端组件包：AxcRelayEngine-WebUI（TypeScript + React），第 13 节说明边界。
- Python 包名：`axc_relay_engine`；核心对象称为工作项 `WorkItem`。
- 设计模式参考 AxcAgentEngine：显式注册的 `PluginRegistry`、插件必须声明 `config_schema`、流程配置只选择和配置插件不 import 代码、预置插件与宿主插件同一接口、错误直接抛出不兜底。

**实现状态**：现有代码实现了 14 个规则插件位及 14 个预置插件。本文新增的处理插件、转移决定、人工审批与冻结为本轮收敛的设计，尚未实现；新增契约见 3.10、4.4、7.1—7.3、8.1。不得把设计能力当作当前代码已经支持，也不保留新旧语义兼容分支。

---

## 1. 职责划分总原则

**机制归引擎，策略归插件。**

- **引擎（机制）**：工作项"怎么变"。固定的数据模型、固定的原语动作、原语前置条件、状态转换、执行顺序、不变量、流转日志、输出指令的合法性。所有流程都一样，不可配置、不可替换。
- **规则插件（策略）**：工作项"要不要变、变到哪、交给谁、什么时候"。所有因业务而异的判断都是插件。预置插件和宿主自制插件使用同一接口，引擎不区分。
- **处理插件（执行适配）**：完成具体任务，包括程序处理、Agent 执行、电销和线下跟进系统的派单与回传。统一处理协议，由宿主在事务提交后调用；不直接改变工作项状态，不决定最终流向。
- **宿主**：存储、事务、身份、外部资源与回调入口，落实引擎输出。业务选择仍交给规则插件，不另写一套流转判断。

三条硬规则，保证不存在"引擎和插件都能做"或"两个插件位都能决定"的事：

1. **规则插件只返回决定，不执行副作用。** 所有插件均不能直接改工作项或流转日志。业务计时由 timer 声明；提交后的通知、同步由 effect 声明。任务启动与终止由核心根据任务事实及 processor 绑定生成处理指令，不能再由 effect 派同一单。处理插件的外部调用发生在宿主侧，不进入引擎试算或重算。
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

非目标：通用工作项依赖图、阶段并行分叉与汇合、父子工作项框架、迭代排期、人员排班、报表。仅支持第 7.2 节限定的“转移申请等待审批工作项”关联，不把这一需求扩展为通用依赖框架。同一业务线索同时跑 A、B，使用宿主关联的两个独立工作项。

**同一工作项"A 阶段完成后由 B 角色接手"是核心目标**（SCRM 阶段接力、审核一审到二审、工单转派），由引擎原语 `move` 加插件决定实现，不属于非目标。

---

## 3. 引擎承接的内容（机制）

### 3.1 数据模型

| 对象 | 字段 | 说明 |
| --- | --- | --- |
| `WorkItem` | `item_id`、`flow_key`、`stage_key`、`status`、`outcome`、`closed_at`、`attributes`、`counters`、`tasks`、`timers`；新增 `hold` | `status` 只有 `open / closed`；`hold` 为本次审批冻结关联或空，不增加第三种业务状态 |
| `Task` | `task_key`、`queue_key`、`status`、`owner`、`enqueued_at`、`priority`、`result_key`、`form_values`、`timers`、`last_released_by`、`last_released_at` | `status` 只有 `waiting / owned / done / cancelled`。`done` 后保留 `owner`、`result_key`、`form_values`，作为会签投票事实 |
| `Timer` | `timer_key`、`action`、`due_at` 或 `remaining` | 有效计时有 `due_at`；暂停中的计时只有 `remaining`，没有 `due_at` |
| `Record` | 见 3.5 | 流转日志，每次状态变化一条 |
| `TimerCommand` | `set / pause / resume / cancel` | 见 3.6 |
| `Effect` | `kind`、`payload` | 外部效果描述 |
| `Candidate` | `kind`（`task / reopen`）、`item_id`、`task_key`（仅 task）、`queue_key`、`rank`、`eligibility_tags` | 队列候选投影，见第 6 节 |
| `ApprovalProposal / ApprovalRequest`（新增） | 待执行业务请求与触发依据、来源、固定目标、提出人、审批依据及绑定；落库申请另含申请 ID、审批工作项 ID、结局 | 未执行的提议与已开启的持久申请；外部提交另关联原 run_id，见 7.2 |
| `Hold`（新增） | 审批申请 ID、本次暂停的计时定位集合 | 剩余量只保存在已有 Timer.remaining，不保存整份工作项或旧计时快照 |
| `ProcessingCommand`（新增） | 启动或取消、工作项、任务、负责人及处理绑定 | 不混入通知类 Effect，见 4.4 |

"现在归谁处理"的唯一事实是 `Task.owner`；工作项上没有负责人字段。

处理运行关联由宿主保存：run_id、工作项和任务、负责人、发起时的处理绑定与固定输入、外部任务关联、Completed 及提交结局。run_id 是一次外部执行的关联标识，不是工作项版本。核心不保存外部 SDK 对象或活跃协程；同一 run_id 不得被重新绑定到另一任务、输入或一次新派单。

### 3.2 原语动作

业务名称（领取、跟进、掉落、处置、挽回、转派、驳回）在流程定义里作为**显示名称**映射到原语，引擎只认原语。

| 原语 | 作用对象 | 前置（引擎检查） | 结果 |
| --- | --- | --- | --- |
| `create` | 新工作项 | — | `open`，明确初始化 `counters.release = 0`、`counters.reopen = 0`，进入 entry 决定的阶段，按阶段配置创建任务 |
| `claim` | 任务 | 任务 `waiting`；队列领取方式允许（6.3） | `owned`，负责人 = 操作人 |
| `assign` | 任务 | 任务 `waiting / owned`；队列允许指派 | `owned`，负责人 = assign 决定的接收人 |
| `release` | 任务 | 任务 `owned` | `waiting`，负责人清空，`counters.release += 1` |
| `submit` | 任务 | 任务 `owned` 且操作人是负责人 | 任务 `done`，保存结果与表单；随后进入结果处理（3.3） |
| `move` | 工作项 | 工作项 `open` | 进入目标阶段（可跨流程）；取消原阶段未完成任务，按目标阶段配置创建新任务 |
| `close` | 工作项 | 工作项 `open` | `closed`，写入 `outcome`、`closed_at`；取消全部未完成任务和计时 |
| `reopen` | 工作项 | 工作项 `closed` | `open`，进入目标阶段（可跨流程），创建新任务；`counters.reopen += 1` |
| `timer_fire` | 计时 | 计时有效（3.6） | 执行该计时在当前状态中声明的原语 |

- 原语前置只由引擎检查。guard 不能替代或放宽原语前置，只判断额外业务条件。
- 本节 9 个业务原语保持不变。审批开启、结束及冻结变更由专用协调接口执行，不把审批提议当作已经完成的 move，也不允许宿主直接改 hold。
- 任何来源的 move，包括人工请求、merge 选择的转移、outcome 派生动作、timer_fire 派生动作，都经过同一 guard 审批检查；显式调用 move 不能绕过审批要求。
- `tasks` 只保存当前阶段、当前轮次任务组，历史由 Record 保存；多任务阶段保留本轮 done 任务作为汇总事实。离开阶段时取消未完成任务并记日志，再替换任务组。
- `release` 将原负责人和释放时间写入 `last_released_by / last_released_at`，供冷却插件读取。
- 两个内置计数仅在 `create` 时初始化；`release`、`reopen` 直接递增对应计数，不为已有快照补缺失键，也不为其它计数提供默认值。
- `submit` 后若结果去向为 `stay`，引擎为同一负责人在同一阶段创建一个新的 `owned` 任务，替换上一轮任务，用于下一轮跟进。
- 跨流程（`move`、`reopen`）时，工作项的 `attributes` 和累计 `counters` 保留，不清零；`reopen` 仍将其对应计数加 1。是否使用这些累计值由插件决定。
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
3. guard 位：检查完整动作；拒绝即止；move 可要求审批                      插件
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

任一 move 的 guard 要求审批时，继续收齐该动作其余 guard 的许可检查；业务拒绝优先，不创建注定被拒绝的审批。没有拒绝则返回 `approval_required` 及申请提议，**整个原始请求**的 patch、records、timers、effects、candidates、processing_commands 均为空。即使是 submit → move，也不提前保存 submit 的 done 状态；等待审批的提交值保存在申请中。批准后按 7.2 重算待执行业务请求，不重跑外部处理，也不重放已消费的到期回调。

成功返回前，核心依据最终任务状态与处理绑定生成 processing_commands。投影、展示动作、试算、拒绝、approval_required 均不会直接启动外部处理。单任务 stay 产生新轮任务，是否需要启动处理按新任务绑定判断，不重复启动旧任务。

**关于 `release` 作为结果去向**：只用于单任务阶段（把当前任务退回队列）。多任务阶段的结果去向只能是作用于工作项的 `move / close`，或 `stay`（不创建新任务，保持现状）；流程定义校验时检查。

### 3.4 不变量（引擎保证，插件无法绕过）

- 一个工作项同一时间只在一个流程的一个阶段，状态只有一个。
- 一个任务同一时间最多一个负责人。
- **同一阶段的任务组内，同一操作人最多持有或完成一个任务**（会签"3 人中 2 人"必须是不同的人）。
- `closed` 的工作项没有 `waiting / owned` 任务，也没有有效计时；因此不会出现在普通队列中，只能通过 `reopen` 回来。**普通领取和挽回领取不可能领到同一个工作项。**
- 每次状态、阶段、负责人变化都有一条流转日志。
- 拒绝时不产生任何状态变化、日志、计时和效果。
- 冻结工作项保留原阶段、任务和负责人，不输出普通候选，不允许普通业务原语改变它；只有关联审批的协调操作可以解除冻结或执行已批准动作。
- 同一工作项同时最多一个待处理的转移审批申请；同一申请最多落实一次。检查依赖宿主在事务内提供当前申请和工作项，核心不自行查库。

### 3.5 流转日志

引擎生成，插件只能通过决定对象附带"命中依据"：

```text
item_id, task_key, primitive, display_action
from_flow, to_flow, from_stage, to_stage
from_status, to_status, from_task_status, to_task_status
from_owner, to_owner, outcome
trigger: user / timer / derived
form_values, result_key
decided_by: [{plugin, slot, rule_ref, rule_snapshot}]
at
```

`rule_snapshot` 是插件做决定时所用配置片段的原样副本，用于事后解释"为什么掉落、为什么处置"。这是已发生事实的记录，不参与后续判断。

审批提议不是已发生的流转日志。实际开启、撤回、拒绝、冻结恢复及批准执行均记录申请关联和操作人；批准执行保留原提出人、审批工作项与最终审批事实，不能把审批人伪装成来源任务负责人。申请提议保存审批 guard 的配置依据；它不自动成为未来所有动作的授权。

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

暂停时已经到期的计时保留实际的非正 remaining；不补一个新的正时长。恢复后按实际到期状态处理，只有已作为审批触发被消费的计时不再恢复。

引擎校验（非法即 `PluginContractError`）：

- 同一次输出中同一 `timer_key` 只能有一条指令。
- 对 `closed` 工作项或非 `owned / waiting` 任务不得 `set / resume`。
- `pause` 只能作用于有效计时，`resume` 只能作用于暂停中的计时。

`timer_fire` 有效性：该 `timer_key` 在当前状态中存在、有 `due_at`、与回调携带的 `due_at` 相同、`due_at <= now`。否则返回 `rejected(code="timer.stale")`。引擎执行**当前状态中**声明的动作，不执行回调携带的动作。

一个计时只有一个生产方插件。工作时间计算是该插件内部使用的纯函数能力，不是独立的 timer 插件。

审批冻结是核心对现有计时施加的暂停屏障，不是第二个业务计时生产方。开启冻结与解除冻结不调用 timer 插件重复 pause/resume；批准执行业务动作时恢复正常 timer 调度。被取消的来源任务计时不恢复；工作项级计时按普通动作和 timer 规则决定保留或取消，仍保留且未被重新设置的本次暂停计时才恢复剩余量。最终每个 timer_key 只输出一条有效指令，不输出先恢复再立即取消的重复指令；timer 插件自身输出的冲突仍然报错，不能靠合并指令掩盖。

### 3.7 其它引擎职责

- 插件注册、配置 schema 校验、依赖检查、插件位基数检查（3.8）。
- 流程集合的加载与校验：`engine.load_flows([...])` 返回不可变的 `FlowSet`，跨流程的 `move / reopen` 目标在加载时校验存在，执行时从同一 `FlowSet` 解析，缺失即报错。宿主修改任一流程后重新加载整个集合。
- 汇总本次调用需要的 `host_data`（3.9）。
- `available_actions`：按原语前置、队列领取方式和 guard 计算当前操作人可执行的动作。
- `pick_next`：在宿主给出的候选中依次执行，返回第一条可领取的结果。
- 试算：引擎是纯计算，调用 `act` 而不提交结果就是试算，不另设执行路径。
- 条件求值不在引擎内：引擎不认识条件树，条件类预置插件依赖 AxcEval 的 Python 包 `axc_eval`，核心不认识条件树。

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
| 动作成功后需要哪些通知、业务同步 | effect | 链式，结果合并；不得再次派发 processor 任务 |
| 具体任务如何处理、如何解释外部回传 | processor（新增执行侧协议） | 每个阶段内的任务队列最多绑定一个处理插件，宿主调用 |

- 宿主按标签过滤候选只是查询优化，资格定义只在 eligibility；guard 不得重复表达标签资格。
- reopen 只依据工作项和声明的业务数据判定成员与目标，不读取操作人；领取人能否领取由 eligibility 和 guard 判断。

### 3.9 宿主预查数据

插件需要外部数据时声明 `host_data_schema`，每项声明：

- 数据键与 schema；
- 查询主体：`actor`（操作人）、`item`（工作项）或 `candidate`（候选）。

`flow_set.required_host_data(item_or_candidate, request)` 按本次请求的静态作用域汇总：当前阶段和队列挂载的插件，加上本次请求可能到达的目标阶段（outcome 位配置中引用的阶段、挽回目标阶段）挂载的插件。插件不得在运行中索取未声明的数据。

- 驳回、撤回、失效的清理不调用原业务许可或外部接口，候选刷新也不挡住解冻；原提出人离职不能让来源永久冻结。相关接口权限和关联完整性仍必须检查，见 7.2、8.1。
---

## 4. 插件承接的内容

### 4.1 规则插件位

| 插件位 | 输入 | 返回 |
| --- | --- | --- |
| `intake` | 原始输入 | `IntakePlan[]`（属性、身份键） |
| `merge` | 计划、宿主查到的 matches | `create / attach(item_id) / transfer(item_id, target) / conflict / reject`；transfer 为新增 |
| `entry` | 属性 | `stage_key` 或 `None` |
| `eligibility` | 任务或候选、工作项 | 资格标签 |
| `guard` | 完整动作（原语、目标、接收人、表单值）、工作项、操作人 | `allow`、拒绝（code、reason）；对 move 可新增 RequireApproval（审批目标、是否冻结） |
| `assign` | 工作项、任务、`host_data` | 接收人或拒绝 |
| `form` | 阶段、提交值 | 表单声明；规范化值或拒绝 |
| `completion` | 任务组（含已完成任务的 owner、result_key、form_values） | 未完成，或完成及汇总结果键 |
| `outcome` | 工作项、结果键、表单值 | `stay / release / move / close` |
| `stage_tasks` | 阶段、工作项 | 任务规格列表 |
| `reopen` | 已关闭工作项 | 不属于本池，或目标流程与阶段 |
| `timer` | 本次动作事实（3.6） | `TimerCommand[]` |
| `order` | 任务或候选、工作项 | `rank` |
| `effect` | 动作结果 | 通知、同步等 `Effect[]`，不包括处理任务派发 |

规则插件契约：

- 同步纯函数，不得访问网络、文件、数据库、时钟；需要外部数据就声明 `host_data_schema`。
- 必须声明 `config_schema`；返回值按插件位类型校验，不符合即 `PluginContractError`。
- 插件实例在加载流程集合时创建，之后只读，不在实例上保存跨调用状态（例如轮转游标必须作为 `host_data` 由宿主提供）。
- RequireApproval 是确定的业务许可要求。仅 move 可以返回此决定；其他动作返回它是 PluginContractError。同一次 move 出现多个审批方案直接报契约错误，不按插件顺序挑选，也不临时拼成多级审批；多级审批在指定审批流程内表达。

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

本轮新增设计的实现方向：Agent 处理适配、具名业务系统的处理适配、按业务条件要求转移审批的 guard。它们均未实现；不先创建空插件、万能 HTTP 插件或通用审批插件。前三者分别复用 processor、processor、guard，具体名称不作为本轮架构约束。

### 4.3 职责重叠与粒度结论

结论：保留 14 个规则插件位，仅新增 1 类 processor 处理协议。合并的是重复决策与执行入口，不为减少数字而把不同调用时机和返回契约塞进一个万能插件。

| 容易混淆的位置 | 收敛边界 | 是否合并 |
| --- | --- | --- |
| intake / merge | intake 产生身份键；宿主查询；merge 根据匹配结果决定归并。中间有真实数据查询边界 | 保留，不让输入整理插件查询数据库 |
| entry / outcome / reopen | 分别处理新建入口、提交后的去向、已关闭项的挽回归属及目标。只共享目标结构，不共享入口语义 | 保留，不增加万能路由插件 |
| eligibility / guard | eligibility 只输出可索引的领取标签；guard 判断完整动作的额外限制 | 保留；禁止两处重复表达同一资格规则 |
| order / eligibility | 分别给数据库查询提供排序值、资格标签，查询和领取时调用需求不同 | 保留；不为取得标签强制执行排序逻辑 |
| stage_tasks / assign | 前者决定任务数量和队列，后者决定某次指派的具体接收人 | 保留；禁止任务生成插件直接写 owner |
| form / guard | form 检查提交内容；guard 检查操作业务许可 | 保留；第三方字段映射不再变成第二套表单规则 |
| completion / outcome | 前者只汇总多任务，后者只在阶段完成后决定去向 | 保留；单任务不调用 completion，多任务只调用一次 outcome |
| processor / 电销派单 / 回传适配 / Agent | 都围绕一个处理运行接收任务、转换外部协议、产生业务结果 | 合为一种处理协议；start、receive 是同一插件的入口，不是新插件位 |
| processor / effect | processor 执行尚待完成的任务；effect 同步已经接受的业务事实 | 分开语义，取消重叠派单：effect 不启动 processor 任务 |
| merge / outcome / 转移策略 / 审批策略 | 入口决定目标，所有 move 统一经过 guard；审批条件只在此判断一次 | 不增 transfer 或 approval 插件位，扩展 guard 的许可决定 |
| timer / 冻结恢复 | timer 声明业务时限；冻结是核心屏障，精确记录暂停集合 | 不增冻结插件；不让 timer 与冻结各暂停或恢复一次 |

### 4.4 统一任务处理协议（新增，未实现）

processor 不加入纯计算的 decide 调用链。显式注册 name、严格 config_schema 和所需输入声明；资源由宿主构造执行实例时明确注入。配置校验与处理执行分开，加载 FlowSet 不实例化 Agent 或发起网络请求。注册和配置错误直接暴露，不扫描插件目录或自动加载第三方代码。

| 入口／结果 | 职责 |
| --- | --- |
| start | 接收工作项与任务快照、负责人、run_id、已声明业务输入，执行程序、调用 Agent 或向第三方派单 |
| Completed | 返回 result_key、form_values；宿主仍通过 submit 接受业务结果，插件不自行完成任务 |
| Waiting | 第三方已受理，返回外部任务关联；运行继续等待，不能据此 submit |
| receive | 同一处理插件按发起时绑定解释已鉴权、已关联的回传，返回 Progress 或 Completed；不得再次派单 |
| Progress | 通话中、签到、录音和附件等过程事实，由宿主保存；不能自动完成任务 |
| cancel（仅外部支持时） | 宿主对已失效运行请求外部取消；没有取消能力不伪装取消成功，也不影响核心拒绝旧运行提交 |

start 使用统一异步调用接口；本地程序也遵循同一签名，不增加自动探测同步／异步的兼容分支。异步是执行方式，Waiting 才表示需要持久等待外部结果，不能混淆。只有实际接收回传的插件实现 receive，只有能请求外部取消的插件声明取消能力；不增加生命周期 hook 集合。

任务首次获得负责人、新轮 owned 任务或实际换负责人时，核心对配置了 processor 的任务输出 start 指令；释放、离开阶段、关闭或换负责人时使旧运行失效并输出 cancel 指令。冻结与解冻不创建新运行，也不取消既有运行。终止指令在保存业务变更的事务内定位到旧 run_id，不能迟到后取消新运行；已完成的运行无须再请求外部取消。

派单前先在宿主短事务中保存固定输入、绑定和 run_id，并占用本次启动机会；事务提交后才调用 start。再次读取同一指令不能再次启动。冻结与“开始派单”的确认在同一来源锁下排序：先冻结则等待，先确认开始则按在途处理，不承诺阻止已离开事务的网络请求。崩溃或超时后结果未知，保留该 run 并暴露问题；只有经外部查询确认未创建，或外部明确支持同一 run_id 的幂等请求，才可由明确操作继续，不自动重发，不创建新 run 来掩盖未知结果。

一次 run 只接收一份固定 Completed。相同重送只确认既有结果；不同的最终结果是冲突，不能覆盖。迟到的 Waiting 只能补外部关联，Progress 可补充录音等事实，二者不能把 Completed 改回处理中。回调早于受理响应时，优先使用派单时提供的 run_id；第三方不能回传它时，宿主先保存已鉴权原始事件，取得外部任务关联后再解释，不能猜任务、丢回调或重复派单。外部关联按系统与账户范围区分。

Completed 先保存，再尝试业务提交；提交结局与引擎变更必须同一事务保存。approval_required 关联同一审批提议或申请，rejected 保留拒绝原因等待明确处理；重复回调不能触发新的提交或审批。审批驳回终结该份提交的自动处理，不能因此重新 start。释放后同人重领是新运行，旧结果不能只凭 owner 相同通过；冻结则只暂缓提交，不使原运行失效。

程序、Agent、电销、外勤共用上述边界。Agent 适配调用 AxcAgentEngine，输出格式严格校验、不自动修补；其模型和工具体系不复制到 Relay。第三方状态翻译与结果映射由适配插件负责，流程接受哪些结果仍以 form 为准。录音、文件、过程明细归宿主业务存储；当前 submit 不写 attributes，不能通过适配器绕过这一限制。

Agent 在领取提交后执行，不影响 pick_next 的同步领取。人工任务不配置 processor，直接走同一 submit 契约。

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

### 5.1 处理与审批配置边界（新增，未实现）

- 阶段新增 processors 映射：键为该阶段声明的任务队列，值仍为 plugin + config。每个键最多一个处理插件；未绑定的任务由人工或宿主显式处理。核心校验引用与配置，执行实例和外部凭据不进入流程定义。
- 需要审批的转移，在来源流程／阶段的 guards 挂载相应规则插件。其配置声明适用 move 条件、审批流程及阶段、是否冻结来源，并声明所引用目标，加载时校验存在。merge、outcome 不再重复配置审批和冻结。
- 审批流程照常配置任务、资格、指派、提交、汇总和去向，不配置 processor 也能由人工执行。审批流程显式声明通过、拒绝、申请取消各自对应的关闭 outcome；协调器不从结果中文名称猜测含义。
- 同一处理绑定对应一个业务任务，不新增“人工／AI／电销”任务类型。处理方改变不改变流转原语；任务绑定只选择已注册能力，不导入任意模块路径。

---

## 6. 队列、排序与领取

### 6.1 候选投影

引擎拿不到队列全体，排序和取数由宿主数据库完成；引擎输出可索引的候选投影 `Candidate`：

| 候选类型 | 来源 | rank 依据 |
| --- | --- | --- |
| `task` | 普通队列中 `waiting` 的任务 | 任务的 `enqueued_at`、`priority` 等 |
| `reopen` | 挽回池：reopen 插件判定属于本池的 `closed` 工作项 | 工作项的 `closed_at` 等 |

被冻结的工作项不输出普通候选；核心拒绝其普通领取，即使宿主误传了冻结前缓存的候选也不能领走。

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

### 7.1 重复进入与统一转移入口（新增，未实现）

宿主按业务身份查询匹配项，查询范围必须覆盖本业务允许归并的流程；引擎不访问数据库，也不假定只在本流程查重。merge 只有以下职责：

| 决定 | 执行含义 |
| --- | --- |
| attach | 保留已有工作项；宿主关联此次来源，不自动改字段或流转 |
| create | 按入库计划新建工作项；若已有 A，A 保留，B 是另一个工作项，不复制 A 的任务和日志 |
| transfer | 选定一个已有 open 工作项和目标，交给引擎执行标准 move；不是直接修改 flow_key |
| conflict / reject | 返回有原因的业务结果，不执行变更 |

transfer 只能引用本次宿主提供的匹配工作项，且需要当前完整快照。来源关闭时不能以 transfer 绕过 reopen；对 closed 的挽回仍走明确的重开契约。归并选择和后续 move 在同一事务内使用当前数据。

三种入口统一为同一动作路径：重复进入由 merge 选择 move，提交完成由 outcome 选择 move，人工由显式请求提出 move。来源、目标、原语前置和 guard 检查相同；是否审批及冻结只由 guard 决定。不新增转移策略插件，不在宿主复制审批判断。

### 7.2 转移审批的持久等待（新增，未实现）

guard 对 move 返回 RequireApproval，指定审批目标与是否冻结。引擎给出 ApprovalProposal，不立即修改来源。submit → move 的提议必须保留原提交内容；电销已发生的事实仍保存在宿主，未提交的是 Relay 的任务完成与流转，不是把通话事实抹掉。

申请保存来源工作项、流程与阶段、任务组 task_key、待执行业务请求与提出人、固定目标、审批 guard 依据及开启时的审批绑定（审批流程／阶段、通过／拒绝／取消的 outcome、冻结要求）。外部结果提交还关联原 run_id。宿主提供申请 ID 和审批工作项 ID；结局为 pending、applied、rejected、cancelled。pending 表示尚未落实，审批是否已通过直接读审批工作项，不再复制一套审批状态。保存业务依据用于校验和审计，不增加版本字段或全量状态快照。

| 步骤 | 核心与插件 | 宿主 |
| --- | --- | --- |
| 提出 | 完整计算到 guard 要求审批，返回无业务变更的提议 | 保存提交来源与提议关联，重复回传不新建申请 |
| 开启 | 核实当前来源、原提交仍有效和已有申请；创建申请、独立审批工作项及可选 hold | 锁定来源和申请关系，整组保存；不因冻结取消在途电销 |
| 等待 | 来源冻结或正常继续；审批任务使用已有规则插件 | 已发出的外部处理可回传，先保存，不在冻结期间 submit |
| 通过 | 读取权威审批通过事实，校验来源与原 run，重算待执行业务请求；只能落实固定目标 | 提供原提出人的当前授权与业务数据；保存执行结果及该提交结局 |
| 拒绝 | 结束本次提议，解除本申请冻结，来源不标 done；不重算被否决的业务请求 | 记录本份提交已被驳回，重复回传只确认结局 |
| 撤回／失效 | 结束申请及未完成审批，清理属于本申请的 hold；不改变后来新任务组 | 鉴权操作者，整组保存清理结果；重复通知不再次恢复计时 |

开启时审批工作项复用 entry、guard、stage_tasks 等现有机制；指定阶段须与入口结果一致。创建被拒绝时，申请、触发消费和来源冻结均不提交。开启成功后，人工审批任务的最终关闭事实与待落实的申请关联一起持久保存；宿主按此继续 resolve_approval。通知只是唤醒手段，不是唯一依据，通知丢失或重复不能丢掉审批结局。

**到期触发只消费一次。** 若起点为 timer_fire → move，open_approval 在上述事务内按普通计时规则核验并消费该到期计时，保留“由该计时提出”的审计事实，申请中待执行的是对应 move。批准时重新校验并执行 move，不再调用 timer_fire；驳回不复活已消费计时。其余计时照常按是否冻结暂停。删除“保留旧 due_at 后特殊绕过 stale”的路径，也不因驳回重新触发相同审批。

**批准与清理走两条明确的路径。** 批准仍检查当前来源、提出人授权、提交合法性、普通 guard 和相同审批依据；来源任务组或原提交 run 已失效、目标或审批依据改变时，取消旧申请，不能扩大授权。普通业务拒绝不执行部分转移，申请保留供明确处理或撤回。审批通过只是授权依据，不保证原请求永远合法。

驳回、撤回、失效不再调用来源业务请求、原提出人权限、当前目标配置或审批工作项的普通 close guard。操作者鉴权和申请关联核对通过后，结束未完成的关联审批、取消其任务与计时、记录取消结局、清空其候选并解除本申请 hold，是核心清理的固定后果；不能借此关闭无关工作项。使用申请开启时保存的取消 outcome；已经关闭的审批事实不改写。清理不调用业务 outcome、timer、effect、模型或外部 cancel，避免一个取消检查或通知失败把来源永久冻结。

清理结果仍以一组变更原子保存。**只有实际解除本申请 hold 的来源**才需要重新投影；来源未冻结或已经进入新的任务组时，不改其任务、计时和候选。需刷新的来源通过既有 project 按当前快照计算，ApprovalResult 明确列出；完成前维持其冻结期间的候选移除，不拿旧候选充数，也不回滚解冻。刷新错误显式报出并保留待办，宿主继续处理，不增加核心调度或降级分支。通知根据已保存的申请结局执行，不作为清理成功的前置条件。

驳回或撤回终结的是这份提交提议，不否定来源的整个任务。相同 Completed 不能自动重提审批或重新派单；负责人可通过明确的新业务操作继续处理，原事实和驳回原因保留。冻结期间另行到达、尚未提交且与被驳回提议无关的 Completed，可在解冻后按当前任务重新提交。二者不能用“所有旧回传都作废”或“全部再试一次”统一处理。

一次申请最多落实一次。审批提交先保存终局及其待结算关联；后续 resolve_approval 将申请结局、来源变更和对应提交回执一次保存。中间可恢复地等待，不要求把人工等待塞进同一事务。多级审批在一个审批流程内表达，本次不增加嵌套审批申请。非冻结来源离开原任务组或原提交 run 失效后，resolve_approval 清理旧关联；新申请不能绕过尚未结束的关联，也不由宿主自写失效规则。

### 7.3 电销跟进的异步回传（新增，未实现）

| 步骤 | 唯一职责 |
| --- | --- |
| 领取 | eligibility、guard 判断；核心设置 owner 并输出处理启动指令 |
| 派单 | 宿主保存运行与固定输入，短事务确认仅启动一次，提交后调用 processor.start；冻结时尚未开始则等待 |
| 受理 | Waiting 补外部任务号与 run_id 关系；不能覆盖先到的 Completed，不调用 submit |
| 过程回传 | 宿主鉴权及定位运行；同一 processor.receive 翻译 Progress；宿主保存录音等业务事实 |
| 最终回传 | 同一 processor.receive 产出 Completed；宿主保存固定结果；未冻结且运行有效才尝试 submit |
| 业务提交 | form 校验结果；guard 判断许可；多任务经 completion；outcome 决定 stay、release、move、close |
| 后续 | timer 计算时限、核心生成投影和处理指令、effect 声明通知同步；宿主原子保存后执行 |

外部已受理、过程状态、最终结果是三种不同事实，不能按收到回调就完成任务。回传入口不能指定任意内部工作项或任意负责人；宿主按已保存关联定位并提供真实授权身份。重复、迟到、释放后同人重领的旧结果，均在运行关联和当前任务校验处处理，不在每个厂商插件中各写一套规则。

要求审批后继续使用已保存 Completed；不能再次派单。网络失败不是“未接通”“客户无效”等业务结果；技术错误直接暴露，是否人工介入由明确业务操作决定，不自动降级。

运行收件、去重和业务提交协调集中在公共宿主接入层；厂商插件只处理自己的外部协议。宿主提供事务与存储，不为每个厂商重写这套规则，也不据此引入核心消息队列或通用事务框架。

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

`ctx = EngineContext(actor, now, host_data)`。全部核心计算 API 同步执行；宿主侧 processor.start 是独立的异步执行接口。

```python
class ActionResult(BaseModel):  # strict=True, extra="forbid"

	decision: Literal["accepted", "rejected", "approval_required"]
	rejection: Rejection | None          # plugin, code, reason, details
	patch: ItemPatch | None
	records: tuple[Record, ...]
	timers: tuple[TimerCommand, ...]
	effects: tuple[Effect, ...]
	candidates: tuple[Candidate, ...]    # 新增、更新或移除的候选投影
	processing_commands: tuple[ProcessingCommand, ...]  # 新增，尚未实现
	approval_proposal: ApprovalProposal | None          # 新增，尚未实现
```

approval_required 只有提议，无 patch、records、timers、effects、candidates 或 processing_commands。accepted 才能含可提交变更。处理运行的 Waiting 不属于 ActionResult.decision，不增加一种引擎半提交状态。

### 8.1 新增设计的公开边界（未实现）

| 接口／对象 | 收敛后的职责 | 与现有实现的差异 |
| --- | --- | --- |
| 处理注册与阶段 processors 绑定 | 显式注册处理名称和配置 schema；加载时校验引用，宿主注入资源并构造执行实例 | 当前没有此类注册和绑定；不扩展现有 decide 为执行接口 |
| processor.start / receive | 同一处理插件接收任务、解释异步回传 | 当前没有处理协议；不单设派单和回调插件位 |
| resolve_intake | merge 的 transfer 交标准 move 路径，返回成功、拒绝或审批提议 | 当前 merge 不支持 transfer |
| act | move 的 guard 可要求审批；返回整体原始请求的提议，绝不提交局部执行；accepted 可含处理指令 | 当前只有 accepted/rejected，无处理指令 |
| open_approval | 输入提议、当前来源、宿主提供的新 ID 和 ctx，核实规则仍要求该审批，原子计算申请、审批工作项和可选冻结 | 新增纯计算协调接口，不做存储 |
| resolve_approval | 输入当前申请、来源、审批工作项、相关运行回执与 ctx；批准分支重算业务请求，其余分支执行关联清理 | 新增；不能接受客户端直接传“已批准”代替审批事实 |
| cancel_approval | 输入申请、来源、审批工作项和操作者 ctx，撤回未落实的申请、结束未完成审批并恢复本次冻结 | 新增；不执行来源业务动作，不取消已落实的转移 |
| ApprovalResult | 返回申请变更、关联工作项变更及日志计时、源提交结局和 reproject_item_ids；宿主整组保存并登记需刷新候选的工作项 | 清理不依赖投影完成；复用已有 project，不增加刷新插件或调度服务 |
| available_actions / project | 识别冻结；精确判断 move 时区分可直接执行和需审批，可发起不等于已批准 | 当前尚无冻结与需审批展示信息 |

ApprovalResult 只有整组 accepted 或 rejected；rejected 不含可提交的申请或工作项变更。**审批驳回已完成清理时，协调结果是 accepted，申请结局是 rejected**，不能因同名词而丢掉应保存的解冻变更。open_approval 的阶段创建、触发计时消费和来源冻结必须共同成功；批准重算不能生成新的嵌套申请，旧授权失效先清理旧申请，再由明确的新业务操作提出。

协调操作读取宿主提供的当前事实，包括已有申请及原提交 run 的当前回执（适用时）；宿主对来源、申请、相关审批和运行加锁，按同一顺序串行化并提供完整数据，不能把未知当作没有。ID 由宿主提供；核心计算变更，宿主不拼 patch。只有批准重算需要原提出人的当前授权；驳回、撤回、失效只需相应操作者权限和权威关联。审批通过与撤回同时到达时，由申请锁下先提交的有效结局生效，后者读取既有结局，不重复变更。

清理依据已存的申请绑定和当前契约对象，不要求原目标或审批规则配置仍存在，也不要求原提出人账号仍可用；关联损坏、错误 hold 等真实契约错误仍直接报错，不强行恢复。清理后若当前流程配置缺失，正常业务操作和 project 继续明确报错，不自动补回配置。reproject_item_ids 的来源候选在清理事务内保持移除；宿主持久保存刷新待办，按当前快照调用 project，不能迟到写回解冻时的旧投影。刷新错误不再锁住来源，结果也不得宣称候选已经刷新完成。

本节固定接口责任和输入输出边界。具体 Python 参数封装、日志关联字段及注册构造签名在实现前补齐严格 schema；不能把尚未实现的接口加入当前 API.md 的“已支持”清单。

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
| 处理执行（新增） | 提交任务变更与运行关联后调用 processor，保存外部任务关联、过程记录和 Completed；不在事务锁内等待外部系统 |
| 回调（新增） | 认证来源、保存回传并定位运行；固定一份最终结果，冻结只暂缓提交；业务提交回执与引擎变更同事务保存 |
| 审批存储（新增） | 保存申请关联、审批结局和待结算事实，原子保存协调结果与待刷新候选；不自行判断审批条件或改冻结字段 |

宿主不得在引擎之外直接改工作项状态，否则不变量失效。

---

## 10. 错误语义

- 流程定义错误、插件未注册、依赖缺失、必须决定的插件位未挂载、单一插件位挂了多个、跨流程目标不存在：`load_flows` 抛 `FlowConfigError`。
- 插件异常原样上抛；插件返回不符合契约、计时指令非法：`PluginContractError`。
- 输入契约错误（缺字段、未知字段、类型错误、`now` 无时区、`host_data` 缺键、挽回池领取携带目标）：`InputContractError`。
- 业务拒绝是正常结果，必须带插件名、错误码和人能看懂的原因。
- 条件类插件的 AxcEval 校验与求值错误由 AxcEval 直接抛错，不当作业务拒绝。
- `RequireApproval` 是 guard 对 move 的正常决定；返回 approval_required 而非抛异常。多个方案、非 move 要求审批、嵌套审批或不合法的处理结果为 PluginContractError。
- 被冻结来源的普通操作、失效运行提交属于明确拒绝；失效申请通过协调清理终结，不能只拒绝执行却留下冻结。重复完成通知按已保存结局确认，不产生第二份变更。同一 run 的不同最终结果是契约冲突；网络错误、解析错误不伪装成业务拒绝或业务完成。
- 审批通过不保证后续执行必然成功：当前规则或数据导致拒绝时保持整体未执行，错误直接暴露，不解冻后继续凑合转移。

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

### 11.1 电销跟进的职责验收场景（设计，未执行）

| 场景 | 必须观察到的结果 |
| --- | --- |
| 领取成功后电销受理，稍后回传“需销售跟进” | 只有一次派单；受理时仍 owned；最终结果经 form、guard、outcome 后才转阶段 |
| 收到通话中、录音、重复完成回传 | 前两者只保存过程事实；重复完成不重复 submit，不生成第二轮拨号 |
| 任务释放后同一人重新领取，旧电销回传到达 | 旧 run_id 不能提交新运行，即使 task_key 或 owner 相同 |
| effect 配置通知已完成跟进 | 通知只同步已接受事实，不再派发相同电销任务 |
| 完成回调早于派单受理响应 | 通过 run_id 关联或先保存原始事件；后到 Waiting 不能覆盖 Completed |
| 相同 Completed 重发，或同一 run 给出不同 Completed | 相同结果确认既有回执；不同结果报冲突，不覆盖、不产生第二次业务提交 |
| 业务提交保存后服务崩溃，回调再次送达 | 同事务的提交回执已存在；不重复提交，也不丢失审批关联 |
| 派单指令被两个执行者同时取到，或请求超时结果未知 | 只有一个执行者占用该 run 的启动；未知结果保留原 run，不自动重新拨号 |
| 冻结发生在派单前，或网络请求已经开始后 | 前者等待原派单；后者保存真实回传，冻结期间不提交；解冻不创建新 run |

### 11.2 审批转移的职责验收场景（设计，未执行）

| 场景 | 必须观察到的结果 |
| --- | --- |
| 重复进入选择保留 A／同时跑 | 分别 attach／create；不因重复输入自动转移 |
| 重复进入、人工 move、submit 派生 move 都要求同一审批 | 同一来源 guard 作出要求，入口不能绕过；目标由发起入口决定，guard 不改目标 |
| submit → move 要审批，后来拒绝 | 申请期间未提交原 submit；冻结解除后原任务仍可处理，不留下无法提交的 done 任务 |
| 冻结前已有一个业务暂停计时，另一个有效计时 | 拒绝后仅恢复本次暂停的那个；旧到期回调无效 |
| timer_fire → move 要求审批 | 开启时原计时只消费一次，批准执行 move；驳回不恢复该触发计时，也不重复申请 |
| 不冻结来源，审批期间原任务组已结束或转走 | 后来的通过不能移动新的任务组；核心结束失效申请 |
| 非冻结来源已到 B 且产生合法候选，再清理 A 的旧申请 | 只结束旧关联与旧审批；不清空 B 的候选，不改变 B 的任务和计时 |
| 通过后又收到重复通知，或批准重算业务拒绝 | 前者不再执行，后者不解冻、不写半次变更，申请可明确撤回 |
| 手动转移冻结时已有电销在途，拒绝后解冻 | 仍有效的通话结果可以继续提交；不会丢结果或重新拨号 |
| 审批仍在等待时撤回申请 | 解除本次冻结，同时关闭未完成审批任务；已发生的审批历史不改写 |
| 由 Completed 引发的审批被驳回，随后收到同一回调 | 确认本次提交已驳回，不自动再次申请；任务仍可由明确的新业务操作处理 |
| 申请撤回时审批 close guard 会拒绝，或原提出人已离职 | 授权的关联清理仍可解除冻结；不再调用无关业务许可或要求离职人重新登录 |
| 解冻后的候选投影计算报错 | 解冻及申请结局已保存，候选暂保持移除且刷新待办可见；不宣称刷新成功，不重新冻结 |
| 审批通过、撤回或重复 resolve 同时到达 | 同一申请锁下只落实一个终局；不会先解冻后转移或重复恢复计时 |
| 保存审批终局后服务中断，通知丢失 | pending 申请与已关闭审批事实仍在，宿主可继续结算，不靠一次通知维持正确性 |
| 开启审批创建被拒绝 | 申请、触发计时消费、来源冻结均不部分保存 |

以上是未来实现必须满足的业务回归，不是现有测试已通过的声明。

---

## 12. 条件求值
条件类预置插件依赖 AxcEval 0.4.0 的 Python 包 `axc_eval`：加载时调用 `validate_catalog`、`validate_condition`，执行时调用 `matches(condition, catalog, record)` 判断条件树。引擎核心不认识条件树。
每个条件类插件的 `config_schema` 必须声明字段目录（AxcConditionCatalog 形态）、每个字段值从工作项哪里取和条件树 `rule`；操作人条件插件也声明操作人字段来源。记录按目录字段名展平后传给 AxcEval，插件不自行实现操作符、类型转换或条件判断。
AxcEval 0.4.0 删除了原 AI 判断接口（`validate_decision`、`evaluate_decision`）。引擎因此没有 NeedModel、pending、`ctx.ai_answers`、`uses_model`，条件插件不再接受 `decision`、`models`、`locale`。0.4.0 新增的插件决定接口（`validate_plugin`、`evaluate_plugin`）要求调用方在宿主侧执行外部插件并回传结果，属于宿主侧执行协议，不进入纯计算的 decide 路径；本阶段不接入，接入需另行设计并经用户确认。
条件插件及其真实集成测试使用真实 AxcEval，不使用 mock 冒充 AxcEval 的判断结果。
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

本轮新增设计范围：processor 协议、电销回传边界、merge 转移、guard 审批要求、冻结及审批协调。此轮只改设计文档，不将这些能力计入阶段 1、2 已完成实现；实现需按新契约另行开展。核心仍只依赖标准库、pydantic、axc_eval；Agent SDK 和厂商 SDK 放在宿主侧适配依赖中，不因新增处理协议扩入核心安装依赖。

体量目标：核心加首期预置插件约 4000 行以内（含测试）。这是目标，不是约束；不得为守数字压缩代码或删除必要验证。


仓库：`~/Desktop/WorkSpace/AxcRelayEngine`（`git@github.com:axclogo/AxcRelayEngine.git`）。
