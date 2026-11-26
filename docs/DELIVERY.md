# 交付说明

## 本次完成范围

阶段 1 的核心机制和阶段 2 的全部插件范围已实现。AxcEval 0.3.0 的 Python wheel 已接入，四个条件插件、真实 AxcEval 集成测试和完整 SCRM 端到端流程完成。

已完成：严格数据模型、九个原语、固定执行顺序、多任务汇总、不变量、日志、计时、FlowSet 加载与校验、插件位基数、静态目标检查、host_data 预查声明、接入、候选投影、三种领取入口、挽回领取、可用动作和无状态 AI pending。

已实现十四个插件：tag_eligibility、holding_limit、release_cooldown、schema_form、result_map、single_task、follow_deadline、fifo、priority_aging、emit_events、condition_entry、condition_outcome、condition_reopen、actor_condition。

设计表有 13 行，order 一行列出 fifo 和 priority_aging 两个插件，实际为 14 个名称；本次全部实现，没有漏掉排序插件，也没有占位条件插件。

未做：WebUI（含条件编辑器页面与组件包）、Raven 接入、审核/工单等后续宿主预置插件、数据库或调度服务、发布制品。条件编辑器由 AxcUIKit 提供，但本仓库不包含 WebUI。项目没有业务版本、修订号或代际字段；uv.lock 的版本信息仅为标准依赖锁文件格式。

## 阶段提交

| 阶段 | 提交 | 内容 |
| --- | --- | --- |
| 设计修正 | `fc60983` | 单独提交：条件求值改为 AxcEval，补两段式 AI pending，删除待拍板部分 |
| 阶段 1 | `c0ec69c` | 开发原则与 AI 说明、已确认的两项修正、严格核心和无状态插件执行；包含阶段 2 所需机制基础 |
| 阶段 2（非 AxcEval 部分） | `a775ca7` | 十个插件、完整机制回归测试、可运行示例、公开 API 与交付说明 |
| 阶段 2（AxcEval 条件插件） | `09203e9` | 四个条件插件、AxcEval 0.3.0 依赖、真实条件与 AI 两段式测试、完整 SCRM 流程 |
| 契约清理与交付补全 | `34854af` | 计时覆盖与键唯一、timer_fire 触发器、动作 outcome 校验、输入严格性、模板 guard、cancelled owner、LICENSE/双 README/testing.py |
| 覆盖率与极端用例 | 见提交 `test: raise coverage above 90 with edge cases` | 93 项测试，包内语句/分支覆盖率 99%；补齐校验、计时、并发边界和异常路径 |

提交均在本地，未推送远端。

## 第 8 节公开 API 对照

| 设计 API | 当前实现 | 对照结果 |
| --- | --- | --- |
| PluginRegistry / register_many / register | 已实现显式注册及重复检查 | 一致 |
| Engine(plugin_registry=registry) | 已实现 | 一致 |
| validate_flows | 返回错误消息 tuple，合法为空；首个配置错误即止 | 一致；原文未规定 issues 的具体对象结构 |
| load_flows | 严格校验后返回不可变 FlowSet，外部定义不影响已加载实例 | 一致 |
| route_entry | 有序首个命中；未决返回 ModelRequests | 一致，包含 AI 扩展 |
| plan_intake | 宿主 intake 插件返回计划；source 在 flows 的 sources 映射配置 | 一致；补充了原文未展开的配置表示 |
| resolve_intake | merge:none 直接 create；入口 pending 返回 ModelRequests；宿主 merge 支持 create/attach/conflict/reject | 一致；conflict/reject 必须有拒绝原因 |
| act | accepted/rejected/pending；pending 和拒绝不输出变更 | 一致 |
| pick_next | 每条输入为 PickCandidate(candidate, item)，重算资格，全部失败返回 queue.exhausted | 一致；补充了无存储引擎所需的快照输入 |
| available_actions | 默认返回供展示的动作模板；模板阶段运行 accepts_partial guard；可选 requests 对完整请求做前置决定和 guard 精查 | 原文缺少尚未填写表单、目标时的语义；处理见下表 |
| project(item) | 原调用方式保留；增加可选 ctx，支持声明的宿主数据和模型答复 | 必要扩展；不读取隐式上下文或时钟 |
| required_host_data | 汇总当前和静态可达目标的声明；支持 WorkItem / Candidate / PickCandidate | 一致；队列同名有歧义时需携带 item |
| list_plugin_config_schemas | 输出 pydantic JSON Schema | 一致 |
| EngineContext | actor、带时区 now、host_data、ai_answers | 一致 |
| ActionResult | pydantic；原输出字段及 model_requests | 一致；ItemPatch 使用完整新快照 |

## 原文问题与处理

用户已明确同意的两项最小修正已同步回设计文档；其余说明作为具体接口落地与限制记录在此，没有另行改变根设计中的业务规则。

| 原文 | 问题原因 | 处理 |
| --- | --- | --- |
| “同一阶段的任务组内，同一操作人最多持有或完成一个任务”；“stay 为同一负责人创建新的 owned 任务” | 若保留旧轮 done 任务，就会禁止正常连续跟进 | **用户已确认**：tasks 只保留当前阶段、当前轮次；单任务 stay 换轮，多任务保留本轮投票，历史进 Record |
| release_cooldown：“释放后冷却期内原负责人不能再领” | 原 Task 没有释放人和时间 | **用户已确认**：增加 last_released_by、last_released_at，release 写入 |
| candidates：“新增、更新或移除的候选投影” | Candidate 没有删除操作字段 | 用完整当前候选集合表达结果，宿主按工作项整组替换；空集合表达移除，不增加删除协议或差异计算层 |
| pick_next(candidates, ctx) | Candidate 仅含索引信息，不含任务和业务状态；纯计算引擎不能自行查库 | 输入同时携带候选与事务内工作项快照；不是新增业务入口 |
| available_actions：“按原语前置、队列领取方式和 guard 计算” | 尚未填写的表单和目标无法形成第 3.3 节要求的“完整动作”，无法声称已经通过全部 guard | 默认只提供展示模板；submit/move/reopen 的模板阶段只运行声明 `accepts_partial` 的 guard（actor_condition 已声明），其它 guard 需传完整 requests 精查；实际提交始终完整校验 |
| project(item)；插件可声明 host_data，条件判断可 NeedModel | 单独 item 无法提供宿主预查数据和 AI 答复 | 保留原调用，增加显式可选 ctx；有需要而未提供就报 InputContractError，不使用隐式数据 |
| “收集本次调用路径上全部 NeedModel” | 上游 AI 答案尚未确定时，后续分支本身未知 | 收集已知路径中的独立请求；遇到无法确定的分支先返回 pending；宿主答复后完整重算，可再次 pending，不猜测分支 |
| “同一次输出中同一 timer_key 只能有一条指令”；单任务 stay 换新任务 | 旧任务计时消失、新任务同名计时建立，不能同时输出同键 cancel 和 set | set 在整个工作项范围内覆盖同名计时（移除工作项和全部任务的同名计时再写入目标）；不重复输出旧 cancel。旧 task_key 回调仍被拒绝为 timer.stale |
| 条件插件“必须声明字段目录和每个字段值从工作项哪里取” | 原文未规定来源语法、配置形态和缺失值语义 | 配置为 `catalog` + `fields`（目录字段名 → 来源），要求覆盖全部目录字段；来源根按插件位限定；缺失属性、计数或表单键按空值传给 AxcEval，类型不符由 AxcEval 直接报错 |
| “调用 evaluate_decision 执行 AI 判断方案”；“根据配置是否含 AI 判断方案确定 uses_model” | 原文未说明模型白名单、locale 放在哪里，也未说明 rule 与 decision 的配置关系 | entry/outcome/reopen 配置恰好提供 `rule` 或 `decision`；decision 模式必须提供 `models` 白名单和 `locale`；request_id 与答复按 AxcEval 协议进入 NeedModel / ai_answers；guard 与 pick_next 路径仍由引擎禁止 uses_model |
| condition_outcome：“按条件树决定后续原语，可读取 counters” | 原文未规定它与 result_map 的关系，也没有说明多结果阶段如何路由 | 实现 `matched` / `unmatched` 两个去向，条件二选一；不按 result_key 路由，多结果映射继续使用 result_map；多任务阶段的去向不得为 release |
| actor_condition：“限制非领取类动作（如谁能关闭、谁能显式重开）” | guard 只看到原语和触发器，仅凭原语无法区分显式重开与挽回派生重开 | 增加 `actions` 与 `triggers`；两者都命中才执行条件。流程级 guard 配 `[close, reopen]` + `[user]` 即可限制显式动作，不影响挽回派生重开 |
| condition_entry 在 create 与 route_entry 的输入 | create 传 request.attributes，route_entry 传宿主 input，原文未说明二者关系 | 两处统一要求输入是属性映射；条件只读取 attributes.<key> |
| AxcEval 的安装方式 | AxcEval 不发布 PyPI，制品只覆盖部分平台 | pyproject 按平台锁定 GitHub Release 0.3.0 wheel 地址，uv.lock 同时锁定 URL 与 hash；当前支持 macOS arm64、Linux x86_64/aarch64。其它平台核心可用，但条件插件因缺少 axc_eval 无法加载 |
| timer 键唯一性；timer_fire 触发器 | 原校验只覆盖单 stage 链；timer_fire 记录沿用请求默认 user | 同一 flow 内 timer_key 全局唯一，跨流程 move/reopen/timer 目标流程之间也检查交集；timer_fire 进入 guard/记录/facts 前标记 trigger=timer |
| 动作映射声明 outcome | 原校验只检查 outcome 是否已声明，未限制原语 | 非 close 动作声明 outcome 在 load_flows 直接 FlowConfigError |
| resolve_intake 入口 AI pending | create 路径经 act 返回 ActionResult，与 route_entry 的 ModelRequests 不一致 | 入口 pending 统一返回 ModelRequests；create 成功仍返回 ActionResult |
| 请求 task_key 严格性 | create/move/close/reopen 可携带无意义的 task_key | 仅 claim/assign/release/submit 和 timer_fire 可携带 task_key |
| cancelled 任务负责人 | 取消 owned 任务时保留 owner，日志 to_owner 仍是原负责人 | cancelled 任务清空 owner；done 任务继续保留 owner 作为投票事实 |

## 验证

最终验证命令与结果在本次提交前运行：

```sh
uv run --cache-dir /private/tmp/axc-relay-uv-cache python -m unittest discover -v
uv run --isolated --python 3.11 --cache-dir /private/tmp/axc-relay-uv-cache python -m unittest discover -q
uv run --cache-dir /private/tmp/axc-relay-uv-cache python -m examples.minimal
uv run --cache-dir /private/tmp/axc-relay-uv-cache python -m examples.scrm
uv run --with coverage coverage run --branch -m unittest discover -q
uv run --with coverage coverage report --include='axc_relay_engine/*'
```

- Python 3.13.15：93 项测试通过。
- Python 3.11.16：93 项测试通过。
- 包内语句覆盖率 99%，分支覆盖率 99%（1685 statements，8 missed；618 branches，6 partial）；coverage 只作为本地临时工具，不加入项目依赖，也不提交报告文件。
- 示例输出：`accepted closed finished ()`、`nurture sales waiting closed:disposed open:nurture:carol`。
- 检查 Tab 缩进、120 列及函数不超过 50 行；未生成测试报告、覆盖率或截图。

测试覆盖九个原语的正常与拒绝路径、assign 先于 guard、多任务先汇总且 outcome 只调用一次、真实 timer_fire → submit → close 链超过上限时报错；计时 set/pause/resume/cancel、跨目标覆盖、跨 stage/跨流程 timer_key 冲突和过期回调；timer_fire 的 timer 触发器；动作 outcome 加载校验；请求 task_key 严格性；cancelled 任务清空 owner；领取入口限制、候选全部被拒绝、跨流程和挽回；AI pending 零输出、独立请求汇总、带答复重算、实际使用答复入日志、禁止路径加载失败。极端情况还包括：空/多任务 count、非法队列、非法 completion 结果键、多任务 stay/release、非法 outcome/target、timer 指令的五类契约错误、模型插件无 ctx、空/冲突 model request、未声明依赖、错误 schema、未知 target/queue、候选 item/task 不匹配、ambiguous candidate queue、host_data schema 冲突。

条件插件测试使用真实 AxcEval，不 mock 求值：entry/outcome/reopen 的条件分支、字段来源与缺失值、非法目录与非法规则加载失败、真实 evaluate_decision 的 pending、答复、非法答复和 precondition skipped、actor_condition 的 actions/triggers、pick_next 挽回池禁止模型。完整 SCRM 流程使用第 5 节定义，经条件入口入库 → 培育领取 → 需销售跟进 → 销售领取 → 未接通掉落 → 冷却结束后再领取 → 无效处置 → 条件挽回领取回培育。

## 仓库交付

已补 Apache-2.0 [LICENSE](../LICENSE)、英文 [README](../README.md) 与中文 [README.zh-CN](../README.zh-CN.md)、[`axc_relay_engine/testing.py`](../axc_relay_engine/testing.py)。设计 §14 的 `core/`、`flow/`、`plugins/config_schema.py`、`plugins/slots.py`、`plugins/builtin/` 是目录示意；实际按职责落在 `execution.py`、`state.py`、`timing.py`、`runtime.py`、`preconditions.py`、`definitions.py` 和 `plugins/builtin.py`，功能与测试一致，不额外引入空目录或占位模块。

## 剩余范围

AxcEval 阻塞项已清除，没有条件插件占位或 mock。按 AGENTS.md 的范围，WebUI（条件编辑器页面与组件包）、Raven 接入、审核/工单等后续宿主预置插件、数据库或调度服务、发布制品不在本仓库本次实现。
