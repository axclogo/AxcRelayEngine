# 交付说明

## 本次完成范围

阶段 1 的核心机制，以及阶段 2 中不依赖 AxcEval 的功能和插件已实现。**阶段 2 尚未全部完成**：四个条件插件及真实 AxcEval 集成测试等待依赖发布。

已完成：严格数据模型、九个原语、固定执行顺序、多任务汇总、不变量、日志、计时、FlowSet 加载与校验、插件位基数、静态目标检查、host_data 预查声明、接入、候选投影、三种领取入口、挽回领取、可用动作和无状态 AI pending。

已实现十个插件：tag_eligibility、holding_limit、release_cooldown、schema_form、result_map、single_task、follow_deadline、fifo、priority_aging、emit_events。

设计表有 13 行，order 一行列出 fifo 和 priority_aging 两个插件，实际为 14 个名称。本次十个已实现，四个等待 AxcEval，没有漏掉排序插件。

未做：WebUI、Raven 接入、后续宿主预置插件、数据库或调度服务、条件求值替代实现、发布制品。项目没有业务版本、修订号或代际字段；uv.lock 的版本信息仅为标准依赖锁文件格式。

## 阶段提交

| 阶段 | 提交 | 内容 |
| --- | --- | --- |
| 设计修正 | `fc60983` | 单独提交：条件求值改为 AxcEval，补两段式 AI pending，删除待拍板部分 |
| 阶段 1 | `c0ec69c` | 开发原则与 AI 说明、已确认的两项修正、严格核心和无状态插件执行；包含阶段 2 所需机制基础 |
| 阶段 2（非 AxcEval 部分） | 见提交 `feat: add SCRM presets and verify relay workflows` | 十个插件、完整机制回归测试、可运行示例、公开 API 与交付说明 |

提交均在本地，未推送远端。

## 第 8 节公开 API 对照

| 设计 API | 当前实现 | 对照结果 |
| --- | --- | --- |
| PluginRegistry / register_many / register | 已实现显式注册及重复检查 | 一致 |
| Engine(plugin_registry=registry) | 已实现 | 一致 |
| validate_flows | 返回错误消息 tuple，合法为空；首个配置错误即止 | 一致；原文未规定 issues 的具体对象结构 |
| load_flows | 严格校验后返回不可变 FlowSet，外部定义不影响已加载实例 | 一致 |
| route_entry | 有序首个命中；未决返回 ModelRequests | 一致，包含本次要求的 AI 扩展 |
| plan_intake | 宿主 intake 插件返回计划；source 在 flows 的 sources 映射配置 | 一致；补充了原文未展开的配置表示 |
| resolve_intake | merge:none 直接 create；宿主 merge 支持 create/attach/conflict/reject | 一致；conflict/reject 必须有拒绝原因 |
| act | accepted/rejected/pending；pending 和拒绝不输出变更 | 一致 |
| pick_next | 每条输入为 PickCandidate(candidate, item)，重算资格，全部失败返回 queue.exhausted | 一致；补充了无存储引擎所需的快照输入 |
| available_actions | 默认返回供展示的动作模板；增加可选 requests 参数，对完整请求做前置决定和 guard 精查 | 原文缺少尚未填写表单、目标时的语义；处理见下表 |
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
| available_actions：“按原语前置、队列领取方式和 guard 计算” | 尚未填写的表单和目标无法形成第 3.3 节要求的“完整动作”，无法声称已经通过全部 guard | 默认只提供展示模板；缺输入的 submit/move/reopen 不调用依赖完整输入的 guard。可传完整 requests 精查，实际提交始终完整校验。该区别在 API 文档明确说明 |
| project(item)；插件可声明 host_data，条件判断可 NeedModel | 单独 item 无法提供宿主预查数据和 AI 答复 | 保留原调用，增加显式可选 ctx；有需要而未提供就报 InputContractError，不使用隐式数据 |
| “收集本次调用路径上全部 NeedModel” | 上游 AI 答案尚未确定时，后续分支本身未知 | 收集已知路径中的独立请求；遇到无法确定的分支先返回 pending；宿主答复后完整重算，可再次 pending，不猜测分支 |
| “同一次输出中同一 timer_key 只能有一条指令”；单任务 stay 换新任务 | 旧任务计时消失、新任务同名计时建立，不能同时输出同键 cancel 和 set | set 表示覆盖该工作项内的同名计时；不重复输出旧 cancel。旧 task_key 回调仍被拒绝为 timer.stale |

## 验证

最终验证命令与结果在本次提交前运行：

```sh
uv run --cache-dir /private/tmp/axc-relay-uv-cache python -m unittest discover -v
uv run --isolated --python 3.11 --cache-dir /private/tmp/axc-relay-uv-cache python -m unittest discover -q
uv run --cache-dir /private/tmp/axc-relay-uv-cache python -m examples.minimal
```

- Python 3.13.15：48 项测试通过。
- Python 3.11.16：48 项测试通过。
- 示例输出：`accepted closed finished ()`。
- 检查 Tab 缩进、120 列及函数不超过 50 行；未生成测试报告、覆盖率或截图。

测试覆盖九个原语的正常与拒绝路径、assign 先于 guard、多任务先汇总且 outcome 只调用一次、真实 timer_fire → submit → close 链超过上限时报错；计时 set/pause/resume/cancel 和过期回调；领取入口限制、候选全部被拒绝、跨流程和挽回；AI pending 零输出、独立请求汇总、带答复重算、实际使用答复入日志、禁止路径加载失败。

SCRM 顺序已通过机制测试：入库 → 培育领取 → 需销售跟进 → 销售领取 → 未接通掉落 → 冷却结束后再领取 → 无效处置 → 挽回领取回培育。该测试使用明确注册的宿主固定入口和宿主挽回策略，不伪装为条件插件，也不作为真实 AxcEval 端到端验收。

## AxcEval 发布后的剩余工作

当前 AxcEval 仓库只有 AxcEval.md 与 README.md，没有 Python 包或发布制品。

1. 获取可安装 wheel 与实际 Python 接口，把真实依赖加入 uv 配置和锁文件。
2. 实现 condition_entry、condition_outcome、condition_reopen、actor_condition；各配置声明目录与字段来源，展平后直接调用 AxcEval。
3. 用真实 matches / evaluate_decision 验证条件、AI 请求与答复校验，并用第 5 节完整 SCRM 定义执行端到端测试。

不加入占位条件插件、不自行实现操作符、不用 mock 冒充 AxcEval 判断。当前发布前置条件尚未满足。
