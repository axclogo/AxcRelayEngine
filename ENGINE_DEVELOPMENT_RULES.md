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

所有插件均为同步纯函数，不访问网络、文件、数据库或时钟。模型由宿主调用，引擎只返回 pending 请求并在答复后完整重算。
All plugins are synchronous pure functions with no network, file, database or clock access. The host calls models; the engine returns pending requests and recomputes after answers.

条件求值只依赖 axc_eval，不实现条件语言，不伪造依赖。契约使用 pydantic strict 与 extra=forbid。
Condition evaluation uses axc_eval exclusively. Do not implement a condition language or fake the dependency. Use strict pydantic contracts with extra=forbid.

不要引入状态机框架、内部队列、后台任务或版本字段；只保留契约必要的状态、候选投影和前置检查。
Do not introduce state machine frameworks, internal queues, background jobs or version fields; retain only contractual states, projections and preconditions.

环境与依赖统一使用 uv。测试不生成过程报告。约 4000 行是目标，不是压缩代码的理由。
Use uv for environments and dependencies. Tests produce no process reports. Roughly 4000 lines is a target, not a reason to compress code.
