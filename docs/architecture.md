# 课舟架构与开发指南

本文描述当前源码。每次发布对应的变化见[更新日志](CHANGELOG.md)，运行与备份步骤见 [README](../README.md)。

## 从界面到任务进程

```text
Vue 3 / TypeScript ── HTTP + SSE ── FastAPI 本机服务
                                      ├─ app/routes       按业务组织接口
                                      ├─ app/database     课程、批次、任务、事件
                                      ├─ app/store        设置与登录会话
                                      └─ app/subprocess_runner
                                              │ stdin 作业 / stdout 事件
                                              ▼
                                        worker/__main__.py
                                           ├─ task → runner → features
                                           └─ session / sync / catalog → queries
                                              │
                                              ▼
                                           courseark
                             platform / execution / content / answers

Electron → 启动内置 Python → 加载同一套 Vue 页面
```

各层的依赖方向如下。

| 目录 | 主要责任 | 改动后优先验证 |
| --- | --- | --- |
| `app/` | 本机 API、数据迁移、任务状态机、调度和事件流 | `tests/test_scheduler_isolation.py`、`tests/test_nplus1.py` |
| `worker/` | 接收一次作业、初始化执行环境、登录、分发和上报 | `tests/test_execution_runtime.py`、`tests/test_worker_features.py` |
| `courseark/platform/` | 平台 HTTP 会话、课程、章节、页面响应和访问限制 | `tests/test_transport_resilience.py`、`tests/test_shared_cooldown.py` |
| `courseark/execution/` | 课程、视频、测验、作业、考试和下载流程 | `tests/test_quiz_refresh.py`、`tests/engine/` |
| `courseark/content/` | 页面及表单解析、文本和字形处理、答案质量 | `tests/test_work_form.py`、`tests/test_answer_quality.py` |
| `courseark/answers/` | 模型客户端、缓存表定义和访问 | `tests/test_bank_reliability.py`、`tests/test_question_bank.py` |
| `frontend/src/` | Vue 视图、请求、事件订阅、目录选择与表单 | Vitest、`tools/vue_check.py` |
| `desktop/src/` | 本机服务生命周期、窗口、IPC 与导航限制 | `desktop/test/`、运行时和打包验收脚本 |

安装和运行均使用项目内部模块。旧项目只作为可选的数据来源，程序不会从旧目录加载 Python 模块。

## 一次作业如何执行

1. `POST /api/runs` 收到功能、目标、覆盖参数和可选定时时间。`app/task_model.py` 将已保存的默认值和本次覆盖合并，校验后只保留该功能使用的字段。指定考试地址时必须只有一个目标，课程与班级均要匹配。
2. `Database.create_run_with_tasks` 在同一事务内写入批次和所有子任务。任一子任务写入失败，整个批次回滚。失败响应不会留下部分可调度的任务。
3. 调度器按队列顺序选择已到期且账号空闲的任务。启动前在锁内重读任务，核对状态、时间、并发上限和账号。无法解析的参数会明确报错，禁止按空范围执行。
4. `app/subprocess_runner.py` 使用当前解释器运行 `worker/__main__.py`。作业类型来自 `task`、`sync`、`session`、`catalog`。作业内容由标准输入一次写入，UTF-8 JSON 的上限为 4 MiB。参数与凭据不写到临时作业文件，也不放进命令行。
5. `worker/login.py` 与 `courseark/context.py` 为本轮作业准备独立的配置、HTTP 客户端、事件出口和控制状态。并发执行通过 `copy_context()` 传递当前上下文。结束时释放所持资源。
6. `worker/runner.py` 负责任务生命周期，`worker/features.py` 选择具体流程，`worker/progress.py` 汇总进度。查询任务走 `worker/queries.py`。私有查询结果只由相应父进程读取，禁止把整个结果当作公共日志发布。

`courseark/config.py` 负责默认值与参数约束。任务级参数保存在数据库快照中。登录凭据、外部服务密钥和本机路径在启动时单独注入。配置导出会遮盖密钥，仍需核对自定义地址等字段后再分享。

## 调度、重试与退出

- 状态转换由 `app/task_model.py` 定义，`app/task_events.py` 将 Worker 消息转换为任务字段和事件。进度事件到达终态之后不能把任务重新改为运行中。
- 同一账号的活动任务互斥。「正在暂停」仍占用账号和并发名额，Worker 确认暂停后释放。继续执行时重新检查同账号任务和并发上限，冲突时保留暂停状态。版本号用于识别迟到的确认，服务退出时停止信号优先。停止与启动在同一调度锁内重新核对最新状态。
- `control/<task_id>.json` 只保存命令、版本、时间和原因。Worker 在请求间、等待中和阶段边界响应 `run`、`pause`、`stop`。进行中的网络请求可能需要等到返回或超时。
- 重试在同一调度锁内查重和创建。系统先校验原快照，再核对同账号、课程、班级及功能的在途任务。执行参数一致时复用，范围冲突时提示等待或先停止。恢复过程中勾选条目与全部模式冲突、章节范围无效或考试链接不匹配都会阻止启动。
- 原任务保留，新任务写入 `retry_of`。批次和「需处理」按后续执行结果计算。主动停止后续任务时，原失败仍可重新处理。在详情中可查看并下载原任务日志。原记录已清理或所属账号、课程、班级、功能不一致时不提供跳转。
- 服务退出时先发送停止命令，各子进程共用关闭期限。进程输出流关闭只代表管道结束，必须确认进程退出后才能释放账号和清理停止指令。服务重启时保留排队任务，将原在途任务标为中断，并向已有控制文件写入停止命令。磁盘中旧 PID 可能已复用，不能据此终止进程。

## 从日志定位失败

先看任务详情的阶段、具体条目和首个错误。一次失败可能同时出现在请求、条目和任务汇总日志中，日志行数不能直接换算成失败任务数。

| 观察到的现象 | 处理位置与行为 | 用户侧核对 |
| --- | --- | --- |
| `getaddrinfo failed`、DNS 解析失败 | HTTP 层识别名称解析故障，限制读取重试 | 核对本机网络、DNS、代理 |
| TLS EOF、连接重置、超时 | 区分安全连接中断、远端重置与超时。视频批量执行连续出现 3 次网络失败后停止分配新任务，收尾已发出的请求 | 检查网络稳定性、系统时间和代理 |
| HTTP 401、返回登录页 | 在解析课程或题目之前识别登录失效 | 核对账号状态并重新验证登录 |
| HTTP 202、明确要求人工验证 | 中止本轮受影响的流程，报告具体阶段 | 本人在平台完成验证 |
| 普通 HTTP 403 | 跨进程共享冷却。整批章节测验最多等待一次短冷却，首次通常 120 至 180 秒，重复拒绝会停止 | 检查账号、选课权限和平台提示 |
| HTTP 429 | 解析 `Retry-After` 的秒数或日期，未提供有效值时默认暂停 120 秒。限流不计入人工验证次数 | 在环境自检中查看剩余时间 |
| 未解析到题目 | 区分未开放、截止、权限不足、登录失效和内容未知。没有可信的完成证据时不计成功 | 打开原条目确认是否可见 |
| 提交后未收到明确结果 | 平台 POST 禁用自动重试和自动重定向。结果未知时保留提示 | 先在平台确认提交记录，再决定是否人工重试 |

`courseark/platform/cooldown.py` 用跨进程文件锁保护读取、合并和原子替换。迟到的成功响应不能清除后续限制。写入失败时保留当前进程中的等待状态并记录告警。共享文件为数据目录中的 `antispider_state.json`。

### 课程与测验

添加或重新启用账号、更换凭据、主动验证登录时，验证通过后自动同步课程。登录进程只通过私有管道把本次会话交给只读同步进程，后者不再提交一次密码。登录响应或个人栏提供平台昵称，取不到时保留上次有效昵称和手填备注。普通任务进程仍独立登录。

应用启动和主界面重新打开时，最多并行同步两个已启用账号。启动设置关闭时不自动刷新，迷你监控窗口不触发同步。正在同步的账号和 10 秒内重复的打开请求会合并。每次重新读取课程名单，15 分钟内同账号、课程、班级和选课标识都一致的可信进度可直接复用，正在执行或有新任务结果的课程除外。复用不延长缓存时间。点击「同步课程」可强制查询全部开放课程。

`worker/queries.py` 通过私有消息发送名册。`app/sync_service.py` 校验后在内存展示预览，并逐项更新进度，成功结束才提交快照。课程已关闭时保留历史进度且不发起查询。遇到平台验证、限流或连续 5 次读取失败时停止追加请求。开放课程进度读取失败时保留上次可信记录并标记 `progress_stale`。课程页独立读取各班级和功能的最近任务索引，避免遗漏超出账号最近 12 条结果的记录。

目录缓存按 `account_id / course_id / class_id / kind` 分组。旧库升级时仅迁移能够唯一定位班级的记录。读取失败可返回同班级旧缓存和错误提示。`useCourseCatalog.ts` 丢弃过期响应，切换范围时重置旧选项。

视频阶段结束后，`QuizReader` 重新核对课程、班级与章节，按原任务点标识匹配。已由平台确认完成的条目会跳过。只读重试由这一层统一控制，避免与传输层重试叠加。条目缺失、重复拒绝、验证要求或异常内容会保留失败原因与未执行数量。

### 作业与考试

平台字段由 `courseark/content/` 解析。作业令牌、课程参数和考试参数分别属于各自页面，不能混用。作业页的 `totalQuestionNum` 属于页面令牌。考试地址中的 `tId` 是考试标识，`id` 是参与关系标识。完整入口需为学习通 HTTPS 地址，必填参数不得重复。登录、人脸、考试码或验证码等验证由本人完成。

任务执行程序会独立登录。桌面验证窗只更新已核对身份的本机浏览器缓存，不会把窗口中的 Cookie 传给任务进程。逐题进度以 `answer_result`、`work_progress` 等事件记录。入口校验与表单解析的回归样本见 [test_exam_answer_page.py](../tests/test_exam_answer_page.py) 和 [test_exam_form.py](../tests/test_exam_form.py)。

## 存储、账号和迁移

网页版使用项目下的 `data/`，Windows 安装版和便携版共用 `%APPDATA%\AutoCxWebUI`。`AUTOCXWEBUI_DATA_DIR` 可指定另一数据目录。打包目录仅包含程序和静态资源。**升级前退出所有旧版本并备份完整数据目录。**

| 数据 | 处理方式 |
| --- | --- |
| `accounts.json`、`accounts.json.bak` | 写入前保留上次有效内容，损坏文件需要在账号页确认恢复。修改密码会使该账号的缓存失效，更换登录名生成新的账号标识。 |
| `webui.db` | SQLite WAL。版本 4 包含班级维度的目录、进度更新时间标记、重试来源及查询索引。旧表通过增量迁移升级。 |
| `settings.backup.json` | 从本机设置生成的备份，可能含密钥。用户主动导出的配置使用脱敏值。 |
| `question_bank.db` | 各账号共用的本机答题缓存。表结构、选项编码和题目键由 `courseark/answers/schema.py` 统一定义。 |
| `logs/`、`control/`、`tasks/` | 分别保存任务日志、运行控制指令和旧版遗留文件。启动时清理匹配旧命名规则的作业快照。日志与任务历史的保留时间分开设置。 |

账号凭据、数据库与本机备份没有静态加密。不要上传这些原始文件。清除浏览器会话不等于删除账号，删除账号也不会重写历史任务的所属身份。会话写入时检查账号和版本，身份变化后异步结果会被丢弃。

正常启动只使用本机数据。显式配置 `AUTOCXWEBUI_SOURCE_CLI_DIR` 后，启动时可尝试导入旧版 `config.yml` 和 `data/question_bank.db`，配置仅补空缺，已有题库不自动合并。手动迁移可在设置、答题缓存中操作。仅解析数据，原文件保持只读。

## 答题缓存的导入和恢复

- `app/bank_io.py` 在临时目录恢复 SQLite 数据和 WAL，只对私有文件执行查询。界面允许上传主文件及其同名的 `-wal`、`-shm`。共享内存索引由 SQLite 自行重建。复制前关闭旧软件能避免源库在读取时继续变化。
- `app/routes/bank.py` 使用线程池处理磁盘和数据库操作。普通设置刷新只检测旧配置文件是否存在。仅切换到「迁移旧版题库」才查询旧库统计。
- `app/question_bank_manager.py` 先对输入去重，再按每组 500 个键读取已有记录。默认保留首次出现的值，选择覆盖时采用最后一条。预览后更改格式、内容、文件或覆盖选项需要重新预览。
- 写入使用 `BEGIN IMMEDIATE`。合法记录在同一次事务内写入。格式错误单列显示，写入失败则回滚该批次。预览与提交之间若其他任务写入同题，最终数量以提交结果为准。

## 日志、事件和界面

标准输出为 JSON Lines。每个任务的监控线程单独接收进度、运行日志和异常堆栈。`courseark/redaction.py` 处理文本和结构化敏感字段。诊断信息只应包含错误类别、阶段和定位所需信息，完整签名地址仅在受限的单任务详情请求中按需返回。

`TaskManager` 将状态和事件放在同一数据库事务内，成功提交后才发布给订阅者。订阅中断时按事件 ID 补读。前端首次连接使用 `tail=100`，之后沿用上次确认的游标，忽略失效连接的回调。临时事件不推进持久化游标。事件清理不会复用旧 ID。

`tools/audit_logs.py` 只读统计 `.log` 文件。默认检查项目和桌面日志目录。指定 `AUTOCXWEBUI_DATA_DIR` 时仅检查该数据目录，传入 `--logs` 时仅检查显式列出的目录。各类指标可重叠，同一文件可能包含多次失败，同一异常也可能在调用栈中出现多次。输出只含固定分类、读取错误数、文件数和行数。

总览和账号工作台采用分组查询。课程、当前任务和最近任务按账号合并，每个账号最多返回 12 条最近结果。多任务事件按游标分段读取。导出日志会固定读取上界，避免持续写入时导出一直无法结束。文件日志默认保留 7 天，终态任务默认不开启按天清理。

前端的六个主要页面为总览、课程、任务、账号、答题缓存和设置。`store.ts` 维护共享状态和刷新版本，各视图按需读取详情。`ModalShell.vue` 把对话框和抽屉挂到外壳之外，Esc 和焦点由 `services/modal.ts` 管理。「已结束」页的终态筛选在 SQL 分页前完成。`useTaskDetail.ts` 只接受当前任务的响应。一次读取期间收到的事件合并为一次补读。临时网络故障保留上次结果并提示，任务已清理时清空详情。

## 桌面窗口与本机服务

`app/local_http.py` 校验请求的本机地址，接受 `127.0.0.1`、`localhost` 和 `[::1]`。浏览器写请求需要同一协议、主机和端口。桌面进程和本机脚本可以直接请求，不必伪造 `Origin`。API 响应禁止缓存，事件流和下载按原顺序分段发送。说明中的访问限制仅针对浏览器和监听地址，不能替代操作系统的本机权限隔离。

`desktop/src/main.cjs` 负责单实例、启动、异常重连和退出。`server-manager.cjs` 分配回环端口，核对健康检查返回的数据目录。退出时通过仅本机使用的随机令牌请求优雅关闭，逾时后只处理所持有的进程树。令牌不会传给后台作业。

`window-manager.cjs` 只注册一次窗口命令。服务重启时销毁旧子窗，主窗复用新的服务地址。关闭主窗同时销毁隐藏的迷你窗。应用窗口使用上下文隔离和沙箱，通过 `preload.cjs` 暴露限定操作。普通浏览器不需要该桥接对象。

`verification.cjs` 使用独立内存分区，不挂应用 preload。主窗先取出该账号的 Cookie 和会话版本。用户手动完成验证，页面成功导航到受支持的 HTTPS 考试地址后，窗口只报告一次。后端校验 Cookie 域名、有效期、账号身份和版本。成功后通过提示按钮带入对应的账号、课程和班级。过期或不匹配的结果不能覆盖原缓存。关闭窗口时清理分区。

## 验证与边界

1. `python -m pytest tests -q` 使用临时数据。`tests/conftest.py` 在收集用例前重定向路径，普通服务测试阻止真实平台 Worker 启动。
2. `npm --prefix frontend test`、`npm --prefix frontend run build`、`node tools/audit_api_paths.mjs` 分别覆盖前端逻辑、类型与静态资源构建、请求路径核对。
3. `python tools/smoke_test.py --mock` 使用本机服务和模拟任务。`python tools/ui_check.py` 复用 Vue 浏览器验收流程，输出截图与结果报告。
4. `npm --prefix desktop test` 覆盖窗口、会话和服务生命周期。准备内置解释器后执行 `npm --prefix desktop run smoke:runtime`。生成 Windows 安装版和便携版后执行 `npm --prefix desktop run smoke:packaged`。脚本把运行文件与源码、Electron 归档与桌面源码、内嵌 Python 与暂存目录逐项对照，检查清单、版本和 SHA-256。随后在独立用户目录验证启动、迷你窗口调用、Cookie 隔离和退出，并检查安装目录没有生成字节码缓存。
5. 离线测试覆盖本机行为。实际 DNS、网络、平台权限、真实登录、人工验证、提交结果和外部模型可用性仍需在授权的实际环境核对。检查真实提交记录前避免重复提交。

## 从源码开发

在仓库根目录运行命令。只需要使用网页版时，按 [README](../README.md) 启动即可。开发环境需要 Python 3.10 或更高版本、Node.js 22.12 或更高版本以及 npm。

### 安装依赖与本地检查

在已激活的 Python 虚拟环境中执行以下命令。

```sh
python -m pip install -r requirements-dev.txt
python -m playwright install chromium
npm --prefix frontend ci
python -m pytest tests -q
npm --prefix frontend test
npm --prefix frontend run build
node tools/audit_api_paths.mjs
python tools/smoke_test.py --mock
python tools/ui_check.py
```

运行 `python tools/ui_check.py --serve --port 8899` 可在 [127.0.0.1:8899](http://127.0.0.1:8899) 预览模拟账号和任务。此入口停用调度、账号自动同步与真实登录。浏览器检查的截图和报告默认写入 `docs/vue-validation/`。只将核对过的演示截图放入 `docs/screenshots/`。

使用 Vite 开发时，先启动监听 8848 端口的本机服务，再执行 `npm --prefix frontend run dev`。修改前端后将 `npm --prefix frontend run build` 生成的 `webui_static/vue/` 一起提交。

### 构建 Windows 桌面版

在 Windows x64 上使用 CPython 3.13 x64 和 PowerShell。首次准备运行时需要联网下载依赖。

```powershell
npm --prefix desktop ci
npm --prefix desktop exec -- install-electron
npm --prefix desktop test
$env:AUTOCXWEBUI_BUILD_PYTHON = py -3.13 -c "import sys; print(sys.executable)"
npm --prefix desktop run dist:win
npm --prefix desktop run smoke:runtime
npm --prefix desktop run smoke:packaged
```

打包结果位于 `desktop/dist/`。`smoke:packaged` 会比对当前源码、归档、运行时和依赖，并在隔离的临时用户目录中启动解包版与便携版。

### 发布

同步更新 `app/__init__.py`、前端和桌面端的 `package.json` 与 `package-lock.json`、README 下载链接以及 [更新日志](CHANGELOG.md)。版本标题按 `## v主版本.次版本.修订号 · 摘要` 编写。推送匹配版本的 Git 标签后，[发布工作流](../.github/workflows/release-desktop.yml) 会在 Windows 上运行测试、构建和验收，再上传安装版、便携版及两者的 `SHA256SUMS.txt`。

历史版本的发布材料请查阅[发行记录](https://github.com/Xinghe-0203/CourseArk/releases)。开发快照和早期调研文档保留在对应版本的 Git 历史中。
