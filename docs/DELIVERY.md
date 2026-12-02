# 交付说明

## 计数初始化修复（2026-12-01）

原文只规定 `counters.release += 1`、`counters.reopen += 1`，未明确创建初值，导致首次条件判断读取计数时报缺键。用户本次已明确授权：创建时将这两个内置计数初始化为 0，不加兜底兼容。处理限定为在现有 create 路径写入初值、递增直接读取；不为已有快照补值，不为其它计数提供默认值。

核心修改仅在 `execution.py`：create 写入两个 0，两处递增移除 `.get(..., 0)`。回归移除条件测试中手工填初值的步骤，验证直接创建、接入创建、首次真实 AxcEval 条件判断、AI pending 重算、首次挽回、重复累加、跨流程保留累计值及缺键直接报错。修复前选取的 7 项回归出现 5 个失败和 3 个错误（含子测试）；修复后通过。

首轮文档复审发现中英文 README 仍称计数初值待明确，修正后重新计数，最后连续三轮如下：

| 轮次 | 范围与证据 | 结果 |
| --- | --- | --- |
| 1 | 对照 create/release/reopen 契约，追踪 act、resolve_intake、阶段进入、stay、挽回领取与条件取值；确认只有创建写初值，两处递增直接索引，不重置累计值、不修改输入快照 | 通过 |
| 2 | 全量 unittest 133 项；额外验证拒绝 release 不计数、timer_fire 派生 release 只加 1、过期回调不重复计数 | 通过 |
| 3 | 对照根设计、API、中英文 README 与本说明；核对本次代码及回归差异、无缺键补值分支、无新增依赖；git diff --check | 通过 |

测试命令：`PYTHONDONTWRITEBYTECODE=1 uv run --no-sync --cache-dir /private/tmp/axc-relay-uv-cache python -m unittest discover -s tests`。本次两个示例 `python -m examples.minimal`、`python -m examples.scrm` 同样通过（使用相同 uv 前缀）；31 个核心及测试 Python 文件通过缩进、行宽、函数大小、具体异常捕获与 Python 3.11 语法检查。

环境为已有 Python 3.13.15、pydantic 2.14.4、真实 axc-eval 0.3.0；未安装环境或依赖，未运行 Python 3.11 全量测试，未生成过程报告。该计数问题已修复、所列回归和三轮自查通过，无本项遗留问题；不代表未实现的 processor、审批、冻结通过验收。本次改动留在工作区，未提交。

## AxcEval 0.4.0 重新对接（2026-12-02）
**依据。** AxcEval 0.4.0 CHANGELOG 标注 Breaking：删除 `validate_decision`、`evaluate_decision`、`DecisionResult` 与模型白名单；`matches`、`validate_catalog`、`validate_condition` 保留。用户确认：升级 0.4.0 重做对接，废弃代码全部删除。

**变更。**
- 依赖：pyproject 三个平台 wheel 改为 v0.4.0，uv.lock 更新 URL 与 hash；已装环境导出 `matches`、`validate_catalog`、`validate_condition`、`evaluate_plugin` 等，无 `evaluate_decision`。
- 条件插件：配置只有 `catalog`、`fields`、`rule`（actor_condition 另有 actions、triggers）；`decision`、`models`、`locale` 出现即 FlowConfigError。删除 `model_condition`、`evaluate_model`、`validate_decision`、`uses_model`。
- 核心：删除 `NeedModel`、`ModelRequests`、`EngineContext.ai_answers`、`Decision.ai_answers`、`Evidence.ai_answers`、`ActionResult` 的 `pending` 与 `model_requests`、`Plugin.uses_model`、registry 的 guard 模型检查、engine 的 `check_sync` 与 pick_next 路径模型检查、Calls 的请求收集，以及 execution/flow 中全部 `calls.requests` 分支和 `pick_next must not return pending`。插件返回值只剩 Decision；原来为 pending 返回 None 而保留的 `is None` 判断一并删除。
- 测试：删除 `tests/test_pending.py` 和其它文件中的宿主模型插件与 pending/模型路径用例（这些行为已不存在）；新增 `test_removed_ai_decision_options_are_rejected`，验证 entry 与 actor_condition 对三个已删除选项都报 FlowConfigError。
- 文档：根设计第 12 节改为只用 `matches`，删除 12.1 两段式 AI 执行，ActionResult、EngineContext、日志 decided_by、错误语义和未实现设计中涉及 AI pending 的表述同步删除；API、中英文 README、工程规则同步。历史交付记录保留原文。

**未接入。** 0.4.0 新增的 `validate_plugin`、`evaluate_plugin`（`needPlugin` 两段式）需要宿主执行外部插件并回传，属于宿主侧执行协议，不能进入纯计算 decide；本次未接入，需另行设计并确认。审批申请结局里的 `pending` 是申请状态，与 AI 无关，保留。

**文档事故。** 编辑根设计时，脚本按文本定位第 12 节，误匹配到 §3.8 之前的“条件求值不在引擎内”一条，把从该条到 §4 之前的工作区未提交内容（约 50 行，含 §3.8 决定归属表、§3.9 宿主预查数据及之后新增的条目）替换掉；该区未提交改动没有任何备份。已按 HEAD 版本恢复 §3.8、§3.9，补回此前命令输出中可见的三行工作区内容（effect 行、processor 行、"驳回、撤回、失效的清理"条），约 14 行工作区新增内容仍缺失，需要用户从自己的来源核对恢复。损坏前后的副本见 `/tmp/AxcRelayEngine.damaged.md`（恢复前）与 `/tmp/head.md`（HEAD）。

**三轮自查。**
| 轮次 | 范围与证据 | 结果 |
| --- | --- | --- |
| 1 | 契约与调用路径：grep 全部 Python 无 NeedModel、ModelRequests、ai_answers、uses_model、pending 决定、evaluate_decision、locale 残留；逐个检查 act、route_entry、plan_intake、resolve_intake、project、pick_next、available_actions 中被删分支后的返回值 | 通过 |
| 2 | 业务回归：Python 3.13.15 与 3.11.16 各跑全量 unittest 113 项；`examples.minimal`、`examples.scrm` 输出与此前一致；新增删除选项拒绝用例 | 通过 |
| 3 | 文档与实现一致性：根设计、API、中英文 README、工程规则 grep AI/模型/pending/0.3.0 残留；`git diff --check` | 通过；根设计 §3.9 附近缺失内容见上 |

验证范围限于本仓库单元测试与示例，未生成报告。代码已改、测试通过；根设计文档有未恢复缺失，不能宣称验收通过。改动留在工作区，未提交。

## 验收复盘（2026-11-26）

对提交 `a721dbb` 的验收中，现有 93 项测试通过，但另行复现下列三个问题，故该提交**暂不通过验收**。下文原有“全部完成”和覆盖率数据是此前交付记录，不代表这些问题已解决。本节记录发现及修复要求，不替代代码修复；后续修复须补充实际提交和回归结果后再更新状态。

| 已复现问题 | 实际影响 | 必须避免的习惯与修复方向 |
| --- | --- | --- |
| 条件来源 `attributes.soucre` 拼错，`.get()` 将缺键填成 None；条件为 `source != blocked`，实际属性为 `source=blocked` 时仍 accepted | 配置错误被当成正常条件结果，导致错误放行 | 缺失与显式空值分开处理，必需来源缺失直接报错，不补空、不自写条件求值；计数初值如有契约缺口需单独明确，不能顺便引入默认值策略 |
| 两个 SCRM 流程都使用 follow_deadline，配置跨流程 move 即被“跨流程 timer_key 必须唯一”拒绝 | 合法接力流程无法加载 | 只约束实际冲突，保留合法跨流程流转；不靠禁止所有重名、改造命名空间或增加兼容开关来掩盖问题 |
| 多任务阶段的 A 队列为 pick_next，B 队列为 pick_any 且 order 使用模型；加载通过，领取 A 后投影 B，最终抛出 pick_next must not return pending | 加载校验漏掉实际调用路径，错误推迟到领取时才暴露 | 覆盖领取之后实际会发生的投影调用，在加载时检查该路径的模型依赖；不扩大为整个流程集合禁止 AI |

这些是项目层面的教训，不归因于某一个开发者：AI 路径遗漏在先前核心实现中已经存在，本轮补全也未发现。后续统一执行 [开发与修复规则](../ENGINE_DEVELOPMENT_RULES.md#4-开发与修复规则--development-and-fix-rules) 和 [回归与验收规则](../ENGINE_DEVELOPMENT_RULES.md#5-回归与验收规则--regression-and-acceptance-rules)。修复回归必须挑战旧实现，不能继续断言上述错误行为正确。

此前记录中的“缺失字段按空值处理”和“跨流程计时键全部互斥”已被本次验收指出有问题，不能作为新增功能或测试的依据。此前 coverage 命令与百分比仅是历史记录，不是后续要求；本项目不以覆盖率验收，不再运行这些命令或生成相应过程文件。

### 本次修复状态

修复提交见 `fix: address acceptance regressions`。三项复现均已补回归并修复：

- 条件来源键缺失直接报 `InputContractError`；只有显式 None 交给 AxcEval 按空值语义处理。`attributes.soucre` 拼写错误不再 accepted。
- 移除跨流程 timer_key 全互斥；保留同一 stage/queue 动作链的重叠检查和运行期重复 timer_key 检查。两个都使用 follow_deadline 的 SCRM 流程可跨流程 move/reopen。
- pick_next 加载时检查同一多任务阶段中其它会被重新投影队列的 eligibility/order；B 队列模型 order 不再等到领取 A 才报错。其它位置的 AI 插件不受影响。

验证结果：Python 3.13.15 与 3.11.16 各 **103 项测试通过**；examples 输出正常；本轮未生成覆盖率、测试报告或截图。

当时未解决项：`create` 未初始化内置计数，首次条件判断会报缺键。该问题已获 2026-12-01 用户明确授权，处理见本文开头的计数初始化修复。此处三项场景的历史测试结论不代表整个契约验收通过。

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
| 覆盖率与极端用例 | `a721dbb` | 93 项测试与边界用例；覆盖率仅本地测量，不作为验收 |
| 验收问题修复 | `8f4a482` | 条件缺失来源报错、移除跨流程计时键过度限制、pick_next 投影队列模型检查 |
| 单任务投影误禁修复 | 见提交 `fix: narrow single-task pick_next model check` | 其他队列模型检查仅在 multiple_tasks=True 时执行 |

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
| 条件插件“必须声明字段目录和每个字段值从工作项哪里取” | 原文未规定来源语法、配置形态和缺失值语义 | 配置为 `catalog` + `fields`（目录字段名 → 来源），要求覆盖全部目录字段；来源根按插件位限定；来源键缺失直接 InputContractError，显式 None 才按空值传给 AxcEval，类型不符由 AxcEval 直接报错 |
| “调用 evaluate_decision 执行 AI 判断方案”；“根据配置是否含 AI 判断方案确定 uses_model” | 原文未说明模型白名单、locale 放在哪里，也未说明 rule 与 decision 的配置关系 | entry/outcome/reopen 配置恰好提供 `rule` 或 `decision`；decision 模式必须提供 `models` 白名单和 `locale`；request_id 与答复按 AxcEval 协议进入 NeedModel / ai_answers；guard 与 pick_next 路径仍由引擎禁止 uses_model |
| condition_outcome：“按条件树决定后续原语，可读取 counters” | 原文未规定它与 result_map 的关系，也没有说明多结果阶段如何路由 | 实现 `matched` / `unmatched` 两个去向，条件二选一；不按 result_key 路由，多结果映射继续使用 result_map；多任务阶段的去向不得为 release |
| actor_condition：“限制非领取类动作（如谁能关闭、谁能显式重开）” | guard 只看到原语和触发器，仅凭原语无法区分显式重开与挽回派生重开 | 增加 `actions` 与 `triggers`；两者都命中才执行条件。流程级 guard 配 `[close, reopen]` + `[user]` 即可限制显式动作，不影响挽回派生重开 |
| condition_entry 在 create 与 route_entry 的输入 | create 传 request.attributes，route_entry 传宿主 input，原文未说明二者关系 | 两处统一要求输入是属性映射；条件只读取 attributes.<key> |
| AxcEval 的安装方式 | AxcEval 不发布 PyPI，制品只覆盖部分平台 | pyproject 按平台锁定 GitHub Release 0.3.0 wheel 地址，uv.lock 同时锁定 URL 与 hash；当前支持 macOS arm64、Linux x86_64/aarch64。其它平台核心可用，但条件插件因缺少 axc_eval 无法加载 |
| timer 键唯一性；timer_fire 触发器 | 原校验曾把“所有流程 timer_key 互斥”当成执行保证，阻止合法跨流程 move/reopen | 加载只检查同一 stage/queue 动作链内同时运行的 timer 插件键重叠；跨 stage/跨流程同键不预禁；运行期同一次输出重复 timer_key 仍报 PluginContractError。timer_fire 进入 guard/记录/facts 前标记 trigger=timer |
| 动作映射声明 outcome | 原校验只检查 outcome 是否已声明，未限制原语 | 非 close 动作声明 outcome 在 load_flows 直接 FlowConfigError |
| resolve_intake 入口 AI pending | create 路径经 act 返回 ActionResult，与 route_entry 的 ModelRequests 不一致 | 入口 pending 统一返回 ModelRequests；create 成功仍返回 ActionResult |
| 请求 task_key 严格性 | create/move/close/reopen 可携带无意义的 task_key | 仅 claim/assign/release/submit 和 timer_fire 可携带 task_key |
| pick_next 的实际投影路径 | 多任务阶段同阶段其它队列的任务会在领取后重新投影，其 eligibility/order 的 uses_model 未在加载时检查 | 对每个 pick_next 队列，仅在 multiple_tasks=True 时检查同阶段其它任务队列的 eligibility/order；单任务阶段不会误禁备选队列；其它位置的 AI 插件不受影响 |
| 计数初值 | 原文仅规定 release/reopen 累加，未规定创建初值 | 用户于 2026-12-01 明确授权：create 初始化 release/reopen 为 0，递增直接读取，不补缺键、不增加初值入口或兼容分支 |
| cancelled 任务负责人 | 取消 owned 任务时保留 owner，日志 to_owner 仍是原负责人 | cancelled 任务清空 owner；done 任务继续保留 owner 作为投票事实 |

## 验证

最终验证命令与结果在本次提交前运行：

```sh
uv run --no-sync python -m unittest discover -v
uv run --isolated --python 3.11 --cache-dir /private/tmp/axc-relay-uv-cache python -m unittest discover -q
uv run --no-sync python -m examples.minimal
uv run --no-sync python -m examples.scrm
```

- Python 3.13.15：103 项测试通过。
- Python 3.11.16：103 项测试通过。
- 示例输出：`accepted closed finished ()`、`nurture sales waiting closed:disposed open:nurture:carol`。
- 检查 Tab 缩进、120 列及函数不超过 50 行；未生成覆盖率、测试报告或截图。覆盖率数字不作为验收依据。

测试覆盖九个原语的正常与拒绝路径、assign 先于 guard、多任务先汇总且 outcome 只调用一次、真实 timer_fire → submit → close 链超过上限时报错；计时 set/pause/resume/cancel、跨目标覆盖、同链 timer_key 重叠和运行期重复命令、过期回调；timer_fire 的 timer 触发器；动作 outcome 加载校验；请求 task_key 严格性；cancelled 任务清空 owner；领取入口限制、候选全部被拒绝、跨流程和挽回；AI pending 零输出、独立请求汇总、带答复重算、实际使用答复入日志、禁止路径加载失败。极端情况还包括：空/多任务 count、非法队列、非法 completion 结果键、多任务 stay/release、非法 outcome/target、timer 指令的五类契约错误、模型插件无 ctx、空/冲突 model request、未声明依赖、错误 schema、未知 target/queue、候选 item/task 不匹配、ambiguous candidate queue、host_data schema 冲突。

条件插件测试使用真实 AxcEval，不 mock 求值：entry/outcome/reopen 的条件分支、来源键缺失报错与显式 None、非法目录与非法规则加载失败、真实 evaluate_decision 的 pending、答复、非法答复和 precondition skipped、actor_condition 的 actions/triggers、pick_next 挽回池禁止模型。完整 SCRM 流程使用第 5 节定义，经条件入口入库 → 培育领取 → 需销售跟进 → 销售领取 → 未接通掉落 → 冷却结束后再领取 → 无效处置 → 条件挽回领取回培育。

## 仓库交付

已补 Apache-2.0 [LICENSE](../LICENSE)、英文 [README](../README.md) 与中文 [README.zh-CN](../README.zh-CN.md)、[`axc_relay_engine/testing.py`](../axc_relay_engine/testing.py)。设计 §14 的 `core/`、`flow/`、`plugins/config_schema.py`、`plugins/slots.py`、`plugins/builtin/` 是目录示意；实际按职责落在 `execution.py`、`state.py`、`timing.py`、`runtime.py`、`preconditions.py`、`definitions.py` 和 `plugins/builtin.py`，功能与测试一致，不额外引入空目录或占位模块。

## 剩余范围

AxcEval 阻塞项已清除，没有条件插件占位或 mock。按 AGENTS.md 的范围，WebUI（条件编辑器页面与组件包）、Raven 接入、审核/工单等后续宿主预置插件、数据库或调度服务、发布制品不在本仓库本次实现。

## 后续场景评估（2026-11-30，未实施）

用户要求先沉淀使用场景，逐步收敛引擎与插件职责。场景及待办见 [TODO.md](TODO.md)。下列建议尚未修改根契约；此前讨论的字段、接口名与具体冻结规则不视为用户已确认的方案。

| 契约原文 | 新需求与冲突原因 | 待评估建议 |
| --- | --- | --- |
| §4.1：“同步纯函数，不得访问网络、文件、数据库、时钟” | 用户要求程序、Agent、电销和线下跟进系统实际处理任务，执行侧需要外部调用或等待回传 | 保持规则插件纯计算，单独明确处理与适配协议；宿主承担通信运行环境和回调，不直接放宽现有 decide 的约束 |
| §4.1：merge 返回“create / attach(item_id) / conflict / reject” | 用户要求插件决定保留 A、转到 B、两个流程都跑；当前没有归并后的转移决定 | 优先复用 merge，评估补转移决定；并行处理复用独立工作项，不建设流程分叉框架 |
| §2：“非目标：工作项之间的依赖（A 工作项完成后 B 工作项才能开始）” | 转移需等待独立人工审批结果，涉及关联协调 | 评估限定于转移申请的协调机制，复用审批任务，不扩建通用依赖系统 |
| §3.1：WorkItem “status 只有 open / closed” | 用户提出冻结来源流程，当前模型和原语没有冻结与恢复语义 | 先定义冻结对任务、候选、计时、在途处理的具体影响，再确定最小表达；不预先增加状态或字段 |

本轮仅新增需求 TODO 和冲突登记，未修改引擎代码、根功能契约或依赖；未运行测试，不产生新的验收结论。

## 两个场景驱动的设计收敛（2026-11-30，仅文档）

此节保留当时的设计记录；冻结作废在途运行、旧 due_at 重放及撤回再次检查 close guard 的做法，已被下方“设计再审”纠正，当前契约以根设计为准。

授权依据：用户明确要求“再评估……职责重叠、拆得太碎……结合电销跟进和审批转移两个场景收敛……先改设计文档别写代码”。以下先登记调整理由，再同步根设计。本次授权是修改设计，不代表相关实现已完成，也不授权编写代码。

| 原文／此前建议 | 发现的问题 | 本次处理 |
| --- | --- | --- |
| §1：“插件只返回决定，不执行副作用”；§4.1：“同步纯函数” | 电销派单和 Agent 执行需要执行侧接口；直接放开 decide 会破坏试算和重算 | 14 个规则插件位维持纯计算；仅新增 processor 执行侧协议，由宿主提交事务后调用。启动和回传属于同一插件，不再拆派单、回调、Agent 等插件位 |
| §4.1：guard 返回“allow 或拒绝” | 让 merge、outcome、手动转移入口各自指定审批，会产生多个审批规则来源；新增 transfer/approval 插件位又与动作许可重叠 | guard 对 move 可返回 RequireApproval；一次 move 最多一个审批方案提供者，其余 guard 仍作业务许可检查。人工等待使用独立审批申请，绝不复用 AI pending |
| §4.1：merge 返回“create / attach / conflict / reject” | 缺少重复线索触发转移的表达 | 增加 transfer，只给来源和目标；是否审批、是否冻结统一由 move 路径上的 guard 决定。结果触发和人工发起的 move 走同一路径 |
| §3.3：执行后续原语；拒绝不输出变更 | submit 派生 move 若需审批，先提交任务 done 再等待，驳回时难以恢复且会留下半次动作 | 返回 approval_required 时整个原始动作尚未提交，只给完整申请提议；开启审批时对原始工作项建立冻结。批准后重算原始请求并校验其仍指向获批目标 |
| §2：工作项依赖为非目标；§3.1：只有 open/closed | 独立审批必须能关联来源；冻结不能假装 close 或换阶段，否则销毁原任务上下文 | 增加仅限审批申请的协调机制与冻结关联，保留 open/closed；审批复用普通工作项。冻结不改变来源任务组，恢复只恢复本次暂停的计时 |
| §3.6：“一个计时只有一个生产方插件” | 冻结是核心机制，若再让 timer 插件独立暂停同一计时，会重复或错误恢复 | 业务计时由 timer 唯一生产；冻结跟踪本次暂停集合与原 due_at。取消的来源任务计时不恢复，工作项级计时按普通动作规则处理，拒绝时只恢复本次暂停集合 |
| 此前建议 processor 只有 async process，一次返回最终结果 | 电销、外勤可能立即受理，稍后回传；长期等待函数无法表达持久关联 | 收敛为一个处理插件内的 start 与 receive 两种入口；返回完成、已受理或过程事件，不把受理当完成。取消为有实际能力时的执行操作，不新增插件位 |
| §8：ActionResult 仅 accepted/rejected/pending | 人工审批提议有明确业务含义，既不是 AI pending，也不是已发生的转移 | 设计增加 approval_required 与申请提议；已有三种结果语义不变。执行及审批关联由协调接口处理，公开 API 与现有实现差异显式列出 |

结论：不为减少数量而合并查询边界、权限与字段校验或单任务与任务组决定；保留 14 个规则插件位，新增 1 个处理插件类别。不另设审批、转移策略、冻结、回调和派单插件位。引擎不增加后台队列、通用工作项依赖图或兼容分支。

新增协议尚未实现。本次已同步根设计、工程边界说明、TODO 和 API 的实现状态提示。已检查 `git diff --check`、文档代码块成对、相对文件链接存在、规则插件位清单恰为 14 类；确认无 Python、依赖或锁文件变更。未运行代码测试，不将历史测试结果当作新设计的验证结果。

仍需实现前补齐严格 schema、协调日志关联字段和处理注册构造签名；第三方具体厂商接口、查询与明确重新启动能力随实际接入确认。业务回归预期已写入根设计 11.1、11.2，尚未执行。当前代码不具备 processor、RequireApproval、hold 或审批协调能力。

## 设计再审：异步回传、驳回与恢复（2026-11-30，仅文档）

用户要求从头复审设计并继续简化，不写代码。本次先登记可复现的设计问题，再修正文档；不是对尚未实现功能的代码验收。

| 旧设计原文／缺口 | 具体反例 | 修正与简化 |
| --- | --- | --- |
| “冻结……将本任务在途处理运行标为失效” | 电销已拨出，转移审批冻结后被驳回：任务恢复了，真实通话结果却再不能提交，只能重新派单 | 冻结只暂停新处理启动与业务提交，不撤销既有外部事实；回传照常保存，解冻后仍有效的结果继续提交。只有释放、换负责人、离开阶段、关闭等才使运行失效 |
| “Waiting 保存外部任务号与 run_id 关系” | 完成回调早于派单响应，既有规则无法关联；稍后的 Waiting 还可能覆盖 Completed | 调用前保存 run_id 与固定输入，回传优先携带关联号；不能回传关联号的系统先存已鉴权原始事件，再补关联。Completed 固定，迟到受理或过程事件不能覆盖 |
| “重复回传……不能重复提交”但未定义提交与回执的同一事务 | submit 已保存、结果回执未保存时崩溃，回调重送；或派单指令重复被工作进程取出 | 处理提交的结局与引擎变更同事务保存；派单前在短事务内占用本次 run，外部调用不持锁，结果未知时不自动再发 |
| “审批拒绝……恢复本申请冻结的来源” | 引起审批的 Completed 重送，又自动 submit、又开相同审批；驳回与新的独立缓冲结果被混为一谈 | 驳回终结本次提交提议，不自动重提；来源任务未 done。其它在冻结期间到达的独立结果解冻后重新校验，不能全部丢弃或全部重放 |
| “取消 outcome 执行正常 close 检查……关闭被拒绝……整组不提交” | 撤回被审批工作项的 close guard 拒绝，来源长期被冻结；候选投影若需 AI 也会阻塞解冻 | 授权撤回／权威驳回后的关联清理是核心固定后果，不再跑关闭业务 guard、outcome、timer、effect 或外部取消。候选刷新使用既有 project，不能挡住解除冻结 |
| hold 保存“原 due_at”；批准可特殊消费已暂停计时 | 特殊绕过 timer.stale 太复杂；若审批拒绝后恢复已到期的触发计时，还会重复发起相同审批 | 开启审批事务中核验并消费一次触发计时，保存其待执行 move；批准执行该 move，不重放 timer_fire。拒绝不复活触发计时，hold 只保留实际暂停计时的定位 |
| 按“原始请求重算”但取消／驳回也依赖原提出人和新流程配置 | 提出人离职、审批配置变更或目标已不存在时，取消旧申请仍可能失败，来源无法恢复 | 申请保存开启时的审批绑定与取消结局；只有批准执行才需要当前业务规则与提出人授权，驳回／撤回只核对当前关联与操作者权限 |
| 清理失效申请时统一重置来源投影 | 非冻结来源已经到了 B，清理 A 的旧申请却删除 B 的合法候选 | 仅实际解除了本申请 hold 的来源刷新候选；其它来源任务、计时和投影不动 |

保留 14 个规则插件位和 1 类 processor，不新增插件位、版本号或重试框架。具体 SDK 能否回传关联号、支持幂等键和外部取消，仍须按真实厂商确认，不能在设计中假定已支持。

本轮从头检查根设计，并按两条完整路径及反例修订数据职责、冻结、处理协议、审批协调、公开接口边界和业务回归预期；同步 TODO、API 状态说明及工程规则。清理后的候选刷新复用 project，以待刷新工作项标识与事务记录表达，没有增加刷新插件或后台框架。

文档检查结果：`git diff --check` 通过；代码块成对、相对文件链接、14 个规则插件位清单以及被替代旧规则检查通过。确认没有 Python、依赖或锁文件变更，未运行代码测试。结论是八项设计问题已在文档中修正；不是实现完成或验收通过。严格 schema、实际厂商能力及未来实现的业务回归仍需落实。

## 现有代码最小清理（2026-11-30）

用户要求直接修正本轮代码审查指出的两处冗余，已完成：

- 条件插件第一次求值已返回 needModel 后，带答复的第二次求值不再把 skipped 转成条件未命中；由已有契约检查直接抛出 PluginContractError。第一次求值因前置条件不满足返回 skipped 的正常语义保留。
- 前置检查删除 move/close 分支中重复的 timer_fire；计时回调仍走原有提前返回和 timer.stale 检查。

这是删除不可达／不符合依赖契约的分支，没有新增防御、兼容或兜底机制。真实 AxcEval 在相同输入下不会先 needModel 再 skipped，因此未伪造求值结果制造回归；使用现有真实求值、非法答复、计时触发及关闭后过期回调测试验证相邻合法路径。

使用已有 Python 3.13.15 环境，无安装或依赖修改：

- `uv run --no-sync --cache-dir /private/tmp/axc-relay-uv-cache python -m unittest tests.test_condition_presets tests.test_engine tests.test_boundaries tests.test_execution_edges`：44 项通过。
- `uv run --no-sync --cache-dir /private/tmp/axc-relay-uv-cache python -m unittest discover -s tests`：103 项通过。
- `git diff --check`：通过。

本次仅完成上述两处代码清理与现有测试验证；不代表新增 processor、审批、冻结设计已实现或通过验收。

## 连续自查与最小修复（2026-11-30）

用户要求重新核对先前交付，发现问题即修复并重置连续通过计数。本轮检查阶段 1、2 的现有实现、测试、示例与公开说明；新增 processor、审批和冻结仍仅为设计，不据此扩建实现。以下代码修正均在工作区，尚未提交。

### 已复现并修复

| 问题 | 修复前证据 | 最小处理 |
| --- | --- | --- |
| pick_next 挽回漏查来源阶段模型插件 | 关闭项来自 sales、挽回目标为 nurture 时，来源 sales 的模型 timer/effect 未触发加载错误 | 按可能的来源阶段检查 timer/effect；来源队列、不参与领取的 form/outcome 不一概禁用 |
| result_map 空映射通过加载 | 配置 `{}` 时预期的 FlowConfigError 未抛出，后续提交才会找不到结果键 | RootModel 声明最少一个映射项；正常缺项仍由已有结果覆盖检查处理 |
| 派生动作事实顺序和作用域错误 | submit → move 的效果为来源 move、目标 move、来源 submit、目标 submit，目标多执行一次 | 原语完成时先登记事实，再执行后续原语；timer_fire 同步按发生顺序登记，无新增调度机制 |
| 两个预查 API 漏验输入 | available_actions 空请求列表放过非法 ctx；两接口放过非法工作项，合法工作项字典又可能抛 AttributeError | available_actions、required_host_data 在入口复用已有严格解析与工作项检查；删除每个动作重复解析工作项的代码 |
| 内部原语被显示动作映射改变 | `actions['claim']='assign'` 时 pick_next 给 bob 指派而非让 alice 领取；同名 create 映射也破坏入库创建 | 内部固定构造 claim/create，用户直接提交的显示动作仍正常解析；不增加保留字限制或兼容分支 |
| 归并后创建丢失 AI 决策依据 | 模型 merge 返回 create 后，创建日志只有 entry 等依据，没有 merge 的 request_id/答复 | 归并和创建共享同次 Execution 的 Calls，日志及 effect 所见记录均保留归并依据 |
| SCRM 示例时间倒退 | 挽回任务入队时间为 11 月 26 日，前一步处置却在 11 月 27 日 | 修正示例 ctx.now，端到端测试断言挽回不早于处置；不向核心增加时钟或自动修正 |

新增 `tests/test_review_regressions.py` 的 9 个业务回归，并强化已有 SCRM 测试的时间断言。缺陷回归均已在修复前观察到失败；相邻合法场景也验证通过。宿主模型测试插件明确标注用途，没有替代或伪造 AxcEval 条件求值。

另外删除条件插件 uses_model 的多余 getattr 默认值，以及 check_request 从未使用的 item 参数；沿用既有异常和执行机制。上节两处删除仍保留，没有回填兜底。

### 连续检查记录

发现上述问题期间计数归零；收尾文档核对又发现测试行数少记一行，已修正为 2339，计数再次归零。下表记录重新执行的最后三轮，而非累计曾通过的轮次：

| 轮次 | 范围与证据 | 结果 |
| --- | --- | --- |
| 1 | 逐文件重读核心和预置插件；对照原语、加载、pending、日志和领取路径；扫描 32 个 Python 文件的 Tab、120 列、函数 50 行及最多 5 个显式参数（不含 self/cls）、具体异常类型；按 Python 3.11 语法解析，核对严格契约与插件 schema | 未发现新问题 |
| 2 | 全量 unittest 112 项；额外验证 16 组同／跨流程、来源／目标阶段和 timer/effect 模型组合；验证来源队列 timer 与来源 outcome 使用模型但不参与挽回时仍可无答复领取；运行两个示例 | 全部通过，未发现新问题 |
| 3 | 公开 API 对照、实现／未实现清单、工程规则、文档链接、实际行数、最终差异与依赖边界 | 未发现新问题 |

实际命令：

```sh
uv run --no-sync --cache-dir /private/tmp/axc-relay-uv-cache python -m unittest tests.test_review_regressions
uv run --no-sync --cache-dir /private/tmp/axc-relay-uv-cache python -m unittest discover -s tests
uv run --no-sync --cache-dir /private/tmp/axc-relay-uv-cache python -m examples.minimal
uv run --no-sync --cache-dir /private/tmp/axc-relay-uv-cache python -m examples.scrm
git diff --check
```

使用已有 Python 3.13.15 和真实 axc_eval 0.3.0；未安装 Python、依赖或工具，未改 pyproject.toml、uv.lock。本轮没有运行 Python 3.11 环境的全量测试，3.11 检查仅限语法，不借用历史双环境测试结论。未生成测试报告、覆盖率或截图。

### 结论边界

- 本轮修正属于现有契约内的执行和校验修复，没有修改根设计业务规则；没有增加框架、版本字段、重试、兼容或降级路径。
- 当时待确认的内置计数初值已于 2026-12-01 获用户授权，见本文开头修复记录。新增 processor、审批、冻结仍未实现，不在计数修复范围内，不能宣称整个设计验收通过。
- 核心与测试当前共 4453 行（2114 + 2339，含空行；另有示例 162 行），超过约 4000 行目标。未为数字压缩代码或删除有效回归。
- 本轮修复已完成，最后连续三轮未发现新问题；结论只针对列明的代码和验证范围，不等于整个设计验收通过。历史测试全绿不再替代当前验收证据。
