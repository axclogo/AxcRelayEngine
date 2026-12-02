# AxcRelayEngine Development Rules

## 1. Code Quality

谨记：代码是负债，功能才是价值。禁止垃圾、临时、遗留、废弃、重复的代码进入项目。

Remember: code is liability, functionality is value. Do not introduce junk, temporary, legacy, dead, or duplicated code.

代码应在不牺牲阅读性、扩展性、健壮性的前提下尽可能精简。不要为了少写几行代码牺牲结构清晰度，也不要为了抽象而引入没有实际价值的复杂层。

Code should stay as concise as possible without sacrificing readability, extensibility, or robustness. Do not trade clear structure for fewer lines, and do not add abstractions that do not remove real complexity.

代码注释必须使用英中双语。注释只解释必要的设计意图、边界、复杂逻辑或非显而易见的行为，禁止写重复代码字面含义的空注释。

Code comments must be bilingual in English and Chinese. Comments should explain design intent, boundaries, complex logic, or non-obvious behavior only. Do not add empty comments that merely restate the code.

### Python Coding Standard

- 代码紧凑；方法之间保留 1 个空行，类之间保留 1 个空行；每行不超过 120 字符；使用 Tab 缩进。
- Keep code compact. Use one blank line between methods and one blank line between classes. Keep lines at or below 120 characters. Use Tab indentation.

- 注释保持简洁单行，格式为 `"""简洁描述"""`；行内注释放在代码末尾。
- Keep comments short and single-line, using `"""Concise description"""`. Put inline comments at the end of the code line.

- 命名规则：变量和函数使用小写下划线，类名使用驼峰，常量使用全大写，私有成员使用单下划线前缀。
- Naming: variables and functions use lower_snake_case, classes use PascalCase, constants use UPPER_CASE, and private members use a single leading underscore.

- 导入顺序：标准库、第三方库、本地模块；各组之间用一个空行分隔。
- Import order: standard library, third-party libraries, local modules. Separate groups with one blank line.

- 函数不超过 50 行，参数不超过 5 个，异常捕获必须使用具体异常类型。
- Functions must stay within 50 lines, accept no more than 5 parameters, and catch specific exception types.

- 优先使用 f-string；布尔判断直接写 `if items:`，不要写冗余比较。
- Prefer f-strings. Use direct boolean checks such as `if items:` instead of redundant comparisons.

## 2. Failure Policy

禁止为配置错误、运行错误、流程错误等致命错误做任何形式的兜底、降级、静默跳过或继续运行。

Do not add any fallback, degradation, silent skip, or forced continuation for fatal configuration errors, runtime errors, or workflow errors.

配置错就直接报错；资源缺失就直接报错；插件加载失败就直接报错；插件依赖缺失就直接报错；插件 hook 出错就直接报错。

Invalid configuration must fail directly. Missing resources must fail directly. Plugin load failures must fail directly. Missing plugin dependencies must fail directly. Plugin hook failures must fail directly.

引擎不为任何宿主的错误使用买单，不通过兜底、兼容错误写法、自动修正错误输入来掩盖问题；宿主用错就直接崩溃或报错。

The engine must not pay for any host misuse. Do not hide host errors through fallbacks, compatibility with invalid patterns, or automatic correction of invalid input. If the host uses the engine incorrectly, fail or raise directly.

上报错误后，必须先核实是否确实为 bug；确认是 bug 后，修复必须补齐对应测试用例，覆盖复现路径和修复后的正确行为。

After an error is reported, first verify whether it is a real bug. Once confirmed, the fix must include matching tests that cover the reproduction path and the corrected behavior.

## 3. AxcRelayEngine Boundaries / 接力引擎边界

机制归引擎，策略归插件，副作用归宿主。流程配置只选择已注册插件与配置参数。
Mechanisms belong to the engine, policies to plugins, and side effects to the host. Flow definitions select registered plugins and configuration only.

规则插件均为同步纯函数，不访问网络、文件、数据库或时钟。新增 processor 设计在宿主侧执行任务，不能放入 decide、试算或数据库事务锁内。
Rule plugins are synchronous pure functions with no network, file, database or clock access. The proposed processor protocol runs tasks on the host side, outside decide, dry runs and database transaction locks.

电销派单与回传属于同一处理插件；effect 只声明提交后的通知和同步。转移目标由入口决定，是否审批与冻结归 move 的 guard；冻结、恢复和审批后的原子执行归核心协调，宿主提供事务与权威数据。
Dispatch and callbacks belong to one processor; effects describe post-commit notifications and synchronization. Entry points choose transfer targets, move guards require approval and freezing, and the core coordinates atomic execution using host-provided transactions and authoritative data.

外部任务已受理与人工审批等待不得混为一种状态。处理结果先保存，再重算提交或等待审批，不能因重算再次拨号或派单。新设计尚未实现，文档更新不构成代码实现授权。
Keep external task acceptance and human approval distinct. Save processing results before resubmission or approval; recomputation must not redispatch tasks. These extensions remain unimplemented, and documentation changes do not authorize implementation.

冻结暂停新派单与业务提交，不自动取消在途处理或丢掉回传。审批驳回终结本份提交提议，不自动重提；解除冻结不能依赖外部取消、通知或业务 guard。回调结果与提交结局需明确区分，业务变更和提交回执同事务保存。
Freezing defers new dispatch and business submission without discarding in-flight results. Rejection ends that submission proposal without automatic resubmission. Thawing must not depend on external cancellation, notifications, or business guards. Persist business changes and submission receipts atomically.

条件求值只依赖 axc_eval，不实现条件语言，不伪造依赖。契约使用 pydantic strict 与 extra=forbid。
Condition evaluation uses axc_eval exclusively. Do not implement a condition language or fake the dependency. Use strict pydantic contracts with extra=forbid.

不要引入状态机框架、内部队列、后台任务或版本字段；只保留契约必要的状态、候选投影和前置检查。
Do not introduce state machine frameworks, internal queues, background jobs or version fields; retain only contractual states, projections and preconditions.

环境与依赖统一使用 uv。测试不生成过程报告。约 4000 行是目标，不是压缩代码的理由。
Use uv for environments and dependencies. Tests produce no process reports. Roughly 4000 lines is a target, not a reason to compress code.

## 4. 开发与修复规则 / Development and Fix Rules

以下规则针对已经出现的具体问题，约束所有开发者与 AI，不评价个人或模型。简单是用更少机制正确完成契约，不是省掉必要检查，也不是把正常场景全部禁止。

These rules apply to every developer and AI. Simplicity means fulfilling the contract with fewer mechanisms, without dropping necessary checks or banning valid scenarios.

| 问题 | 应该怎么做 | 不能怎么做 |
| --- | --- | --- |
| 缺失值被掩盖 | 区分缺键、显式 None、合法空值和契约声明的默认值。必需来源缺失直接报错；条件语义交给真实 AxcEval | 用 `.get()`、`or`、异常捕获把必需数据缺失变成空值、零、未命中或放行。不是禁止所有 `.get()`，而是禁止用它掩盖错误 |
| 校验范围过大 | 明确检查所保护的不变量、适用对象和实际冲突范围，同时验证合法组合仍能执行 | 为方便检查扩大禁用范围；例如仅因两个流程都声明 follow_deadline 就禁止它们接力。也不能为了通过测试删掉真正必要的计时冲突检查 |
| 只检查入口或单个插件 | 沿请求追到返回结果，检查前置决定、guard、原语、派生动作、目标阶段、计时、投影和效果中实际会调用的插件 | 只检查被领取队列，漏掉领取后的其他任务投影 |
| 修复变成扩建 | 在已有职责所在处修改；错误直接暴露。优先删除错误限制或复用现有机制 | 顺手增加状态机框架、全局扫描框架、兼容分支、重试、默认值策略、版本字段或备用执行路径；没有当前需求就不新增机制 |
| 用实现定义正确性 | 从契约和业务场景推导预期；发现旧测试断言错误行为时，改掉错误断言并补正确回归 | 因为现有代码这样做、旧测试这样写，就保留错误行为；不能新增开关同时支持新旧错误写法 |
| 在文档里事后合理化 | 对真正的契约冲突先记录原文、原因、影响和最小建议，按 AGENTS.md 确认后再改。普通实现细节自行处理 | 把实现自行增加的限制写进交付说明，就宣称符合契约；或把每个正常实现细节都变成用户审批事项 |

Keep missing data distinct from explicit nulls, constrain checks to real conflicts, inspect the complete execution path, and fix the owning code directly. Do not preserve a bug through compatibility or justify a contract change merely by documenting it.

## 5. 回归与验收规则 / Regression and Acceptance Rules

修复按以下顺序完成，不另建报告系统或检查框架：

1. **复现问题。** 用最小真实场景说明输入、契约预期和实际结果；确认问题后再改，不凭假想风险扩展需求。
2. **写有效回归。** 回归在修复前应暴露问题，修复后通过；验证错误输入被拒绝，也验证相邻合法场景没有被误伤。优先断言输出与业务状态，只有契约明确要求时才断言内部调用顺序或次数。
3. **做最小修复。** 修改已有代码和错误测试，不保留旧错误路径。条件计算使用真实 AxcEval；宿主测试插件只验证引擎机制，必须明确身份，不伪装成 AxcEval。
4. **验证并如实交付。** 先跑对应回归，再跑受影响测试及必要的完整测试。记录实际命令、环境、结果和未解决事项；代码或验证范围有变化时才重新执行相应检查。

Reproduce the real failure, add a regression that fails before the fix, make the smallest correction, and report the checks actually run. Verify both rejection of invalid inputs and continued support for valid scenarios.

不以测试数量、语句或分支覆盖率作为验收标准，不为追数字引入 coverage 工具、过程文件或机械测试。用 uv 和 unittest；不生成覆盖率、测试报告或截图，结果只写入交付说明。

Test counts and coverage percentages are not acceptance criteria. Use uv and unittest; do not add coverage tooling or generated reports to chase metrics. Record results in the delivery notes only.

交付结论区分三个层次：代码已实现；指定场景已测试；契约验收已通过。测试全绿但存在已复现缺陷时，必须说明未通过验收。历史测试结论注明对应提交；发现反例后更新结论，不能用新增测试数量掩盖未解决问题。

Distinguish implementation, verified scenarios, and contract acceptance. Passing tests do not establish acceptance when a reproduced defect remains. Tie historical results to their commits and revise conclusions when counterexamples are found.
