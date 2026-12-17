# 课舟 CourseArk 更新日志

[使用说明](../README.md) · [架构与开发指南](architecture.md) · [所有发行版](https://github.com/Xinghe-0203/CourseArk/releases)

## v3.1.1 · 登录后自动同步，课程名单先显示

- 新增及重新启用账号、更换登录信息或验证登录通过后，自动读取昵称和课程，保留手填备注。启动时也会刷新已启用账号。
- 同步先显示课程，再逐门补齐进度。自动刷新可复用 15 分钟内未变化的进度。需要查最新平台记录时，点击「同步课程」完整刷新。
- 已关闭课程保留原进度，跳过无法访问的任务点页。页面分别显示暂无任务点、正在同步、进度未更新和课程关闭。
- 课程页补齐较早的历史任务。长任务详情保留最近 500 条执行事件，并在计划日志过长时用完整的任务点快照统计剩余数量。
- 修复清空数字选项后创建任务失败的问题。读取、保存和导入设置时均隐藏 API Key。

---

## v3.1.0 · 重试保留原日志，课程与任务按班级隔离

**升级前请退出旧版并备份完整数据目录。** Windows 安装版和便携版共用 `%APPDATA%\AutoCxWebUI`，网页版默认使用项目下的 `data/`。首次启动会将本地数据库升级至版本 4。

### 任务与课程

- 在重试任务的详情中点击「查看原任务日志」，可以回查、筛选并下载上一次的日志。相同参数的任务不重复排队，选择范围冲突时会明确提示。
- 只有在后台确认暂停后才释放并发名额。继续执行时复查同账号任务和并发上限，忽略迟到的旧回执。
- 同一门课在不同班级的目录和进度分开保存。同步中断时保留上次可信进度，显示需要刷新的课程。

### 稳定性与隐私

- 区分域名解析失败、连接中断、平台拒绝访问与请求过频。任务共享平台冷却时间。提交结果不明确时，请先在平台核对记录。
- 题库导入支持预览和批量去重，写入失败会回滚。修复窗口重启、登录缓存串用与退出后残留进程的问题。
- 四类后台作业共用独立的 CourseArk 引擎。凭据通过管道传递，停止写入临时作业文件。本机账号和设置仍需妥善保管。
- 新增 `python tools/audit_logs.py`，可统计日志中的故障类别，输出不含原文与文件名。更新使用截图和开发指南。

**离线验收**　Windows x64 本地通过 912 项 Python 测试、54 项前端测试、19 项桌面端测试、26 项浏览器检查及 53 项模拟接口检查。另有 1 项 POSIX 路径测试在 Windows 跳过。

---

## v3.0.1 · 章节测验刷新与失败提示

- **视频结束后刷新课程。** 进入章节测验前，重新获取原课程和班级的章节目录，按章节和任务点编号核对待做测验。跳过平台已确认完成的项目。
- **读取失败最多重试一次。** 读取课程、章节或题目时遇到短暂网络故障，通常等待 2 秒后刷新再试。遇到允许重试的 HTTP 403，整批测验最多等待一次平台冷却。登录失效或平台要求人工验证时立即停止。
- **显示失败位置和进度。** 等待期间可在任务动态查看原因和预计重试时间。重试仍失败时，当前测验标为受阻，后续测验保持未开始。任务详情显示测验名称、具体原因、是否重试和已保留的进度，可直接打开日志。
- **减少重复提交。** 读取重试只发生在作答前。提交响应超时或提交后跳转到 404 页面时，请先在学习通核对交卷结果，应用不会因此自动重交。

---

## v3.0.0 · 界面重构 + 任务管理补齐 + 失败原因与错误处理重构

> 目标（用户原话）：刷新项目、完整理解后重构；重新完整设计界面（课程/连带选项/各种设置悬浮窗太乱、重复太多）；
> 完善信息展示、错误提示与异常处理；参考同类项目补必需功能。
>
> 本版是**不兼容的界面重构**：路由、页面与前端组件全部重写，后端接口以**增量**方式演进（旧接口语义保留）。

### 一、界面重构（前端整体重写，不引入 UI 组件库）

- **信息架构收敛为 6 页 + 1 子窗**：
  | 页面 | 路由 | 职责 |
  | --- | --- | --- |
  | 总览 | `#/overview` | 需要处理（带下一步动作）、正在执行、今日统计、最近结束、需要注意的动态 |
  | 课程 | `#/courses` | 账号 × 课程的唯一入口：任务点进度、最近任务、创建任务、同步课程 |
  | 任务 | `#/tasks` | 所有任务的唯一列表：进行中 / 需处理 / 已结束 / 全部；批量控制与历史清理 |
  | 账号 | `#/accounts` | 增删改、验证登录、同步课程、登录缓存、账号文件损坏恢复 |
  | 答题缓存 | `#/bank` | 搜索、导入（源 CLI / .db / JSON-CSV）、导出、清理异常与清空 |
  | 设置 | `#/settings` | AI 服务（含连接测试）、学习方式、调度、存储、界面与通知、备份迁移、环境自检 |
  | 迷你监控 | `#/mini` | Electron 小窗：运行中任务与暂停/停止按钮 |

- **删除重复与浮层**：去掉总览/课程进度/学习任务/已完成四套课程表与任务表的互相重复；去掉页面内三个浮动小窗（进度 / 逐题 / 告警）与顶栏小窗开关、`windows/manager.ts`、`ProgressWindow`、`AnswerFeedWindow`、`AlertWindow`；实时进度改为贴底**运行条**（可折叠、可直接暂停/停止/跳到任务页）；任务详情统一为右侧抽屉（概览 / 任务点 / 答题 / 日志 / 参数）。
- **取消「账号勾选 → 课程勾选 → 两种建任务按钮」的连锁选择**：唯一入口是一个「新建任务」对话框（顶栏 / 课程行 / 任务页共用），支持多账号多课程、独立作业/考试的条目勾选、粘贴考试答题页、定时开始、批次备注、参数预设。
- **设计系统**：`styles/tokens.css`（浅色 + 深色两套令牌）→ `base.css` → `components.css` → `shell.css`；状态胶囊、进度条、提示条（callout）、空状态、页签、弹窗/抽屉、菜单、toast、分页全部组件化。
- **交互与可访问性**：
  - 弹窗/抽屉按**栈**管理：`Esc` 只关最上层；外壳在主内容上施加 `inert`；Tab 在弹窗内循环，打开时聚焦第一个可操作元素。
  - **toast 带严重级别**（info/success/warning/error）与可选操作按钮；错误提示不会自动消失前先给足 8 秒。
  - **确认框为 promise 形态**，破坏性操作二次确认；清空答题缓存需要输入「清空」才能继续。
  - 主题：浅色 / 深色 / 跟随系统，localStorage 持久化；桌面端与网页端一致。
  - 任务完成/失败：页面在后台时发**本机系统通知**（Notification API，默认开启，可在设置关闭）；页面在前台只对失败/停止给出提示。
  - 视图自动刷新：SSE 合并 500ms + 10 秒心跳；页面隐藏时断开事件流，回前台增量续传（游标存在 sessionStorage）。

- **总览图表**采用环形指标和横向条形图，区分暂无数据与实际为零。手机端优先显示需要处理的事项。

### 二、任务管理补齐

- **失败原因具体到任务点**：Worker 的 `work_result` 现在统一携带 `detail`（`courseark/runtime.py` 在 `emit` 处兜底补齐），Web 进程把「哪些任务点没完成、为什么」汇成一句话：`storage.work.units` 的 `detail` → `work_progress.failure_summary`。
  - 任务列表新增 `issues: {count, summary}`；任务详情新增 `units`（计划顺序、状态、说明）与 `issues.items`；`error` 里笼统的「部分内容未完成，请在任务详情查看具体问题」会被替换成具体原因（旧任务在读取时同样替换）。
  - 单元没有说明时按状态给出默认解释（未处理/受阻/跳过…），不会出现「只知道没完成、不知道为什么」。
- **定时开始**：`tasks.not_before`（新列，旧库自动升级）；创建任务可带 `not_before`，`POST /api/tasks/{id}/schedule` 可改可取消；调度器只取已到时间的 pending；任务视图带 `not_before`、排队信息 `queue: {position, reason, label}`（reason：`scheduled` / `account_busy` / `slots_full` / `starting`）。
- **批量控制**：`POST /api/tasks/control`（按 `task_ids` 或与列表一致的筛选条件；operation=pause/resume/stop/retry）；逐条返回接受/拒绝与原因。「继续」对已结束任务等于用原参数重新执行。
- **删除与清理**：`DELETE /api/tasks/{id}`（只允许终态）；`POST /api/tasks/cleanup`（按状态、账号、关键词、结束时间、`keep_latest` 清理，`preview=true` 先统计；进行中的任务永远不删）；空批次一并清理。
- **保留期自动清理**：新设置 `storage.task_retention_days`（默认 0＝不清理）；调度器每小时与事件清理一起执行，分批删除终态任务（连同事件）。
- **批次备注**：创建任务可写 `note`（≤200 字），任务列表与详情显示 `run_note`。
- **任务点视图**：`/api/tasks/{id}` 的 `units` 按计划顺序给出 `{id,name,kind,kind_label,status,status_label,detail,current,total}`。
- **Worker 退出码翻译**（`task_manager.worker_exit_hint`）：`exit=1` → 查看日志；`exit=2` → 任务文件缺失；`0xC000013A` → 休眠/被结束；`0xC0000005` → 内存访问错误；未知负数 → 被系统终止，并指向环境自检。
- **控制被拒绝时的说明**：不再出现「当前状态(pausing)不允许该操作」，改为「任务正在暂停，等暂停完成后再继续」这类可执行的话。

### 三、后端加固与错误处理

- **新增 `app/errors.py`（统一异常处理）**：
  - `ApiError(status, detail, code=..., action=..., **extra)`；
  - 422 翻译成人话（「数量上限 limit 不能大于 500」「缺少必填项 学习通账号 username」），原始错误放 `errors`；
  - 路由不存在的 404 明确方法+路径；405 同理；所有 `HTTPException` 带 `code`；
  - 未捕获异常 → JSON 500（`code=internal_error` + 12 位引用号），完整堆栈只写日志（`courseark.errors`）。
- **设置模块重写**（`app/settings.py`）：
  - 规则表驱动（数值范围 / 布尔（兼容 `"false"`、`"0"`）/ 枚举 / 字符串），读取与导入宽松，界面提交严格；
  - 类型/地址/路径错误 → `400 invalid_setting` + `field`（界面定位到输入框）；取值被钳制/恢复默认 → 响应顶层 `adjustments: [{path, submitted, applied, reason}]`（只回执本次提交过的字段）；
  - 只读派生键（`features` / `source_config` / `secrets` / `adjustments` / `storage.{backend,database,table,backup,host_mode}`）不再写回存储；
  - 新增 `ui.desktop_notifications`（默认 true）、`storage.task_retention_days`（默认 0）；`storage.download_dir` 保留兼容但以 `defaults.download.path` 为准；下载目录不得为数据目录本身。
- **账号文件防损**（`app/accounts.py`）：
  - 损坏时**不再**把文件当「没有账号」并写回（旧行为会清空全部账号）；读取返回空并登记问题，写入一律 `AccountsFileError` → 503「已暂停修改」；
  - 每次成功写入前把当前完好文件留作 `accounts.json.bak`；`POST /api/accounts/recover` 用备份恢复（损坏文件另存 `.corrupt-时间`）；`GET /api/accounts` 在损坏时返回 `storage` 状态；环境自检与总览「需要处理」同时提示。
- **调度公平与恢复**：
  - `_tick` 改为分页扫描全部排队任务（每页 200）：队首 N 条都属于忙碌账号时，不再饿死其它账号；
  - 重启恢复只把真正开始过的任务标记为 interrupted；**排队中的任务保持排队**（旧行为会把它们一起作废）；
  - 续跑幂等改为按 `(账号,课程,班级,功能)` 精确查询在途任务（不再只看最近 100 条；`stopping` 不算在途）。
- **事件 id 不复用**：删除任务会删掉它的事件行，可能带走全表最大 id；新增 `settings_meta.event_id_floor` 水位（落库时持久化），新事件 id 只增不减，避免 SSE 游标把新事件当重复丢掉。
- **任务文件清理**：Worker 退出即删除含账号密码明文的任务文件；启动时清掉上一次运行遗留的任务/控制文件（旧 Worker 先处理完再清）。
- **题库**：
  - `question_bank.enabled` 开关真正生效（`worker/common.py` 不再写死 `True`，任务文件带 `question_bank_enabled`）；
  - 总览改用轻量计数（不再每次全表扫描乱码判定）；`stats(light=True)` 可跳过扫描；
  - `preview_records` 分块查询（>500 条不再有「too many SQL variables」风险）。
- **路由异常补齐**：`sync`/`session` 子进程启动失败 → 503（`sync_unavailable` / `session_unavailable`）；题库导入的 JSON/模型错误 → 400/422；账号级批量控制纳入 `exam`（课程页管理的三类任务一致）。
- **总览的「需要处理」**：`/api/overview` 新增 `attention: [{key,level,title,detail,action,route,ids?}]`，汇总账号文件、登录失败、AI 未配置、平台要求人机验证（不绕过）、失败/中断未重跑（排除已点「不再提醒」与已有在途任务）、暂停与定时任务。
- **AI 连接测试**：`POST /api/settings/llm/test` 用当前（可先不保存的）地址/密钥/模型发最小请求，失败分类：`missing_key` / `invalid_url` / `unreachable` / `timeout` / `auth_failed`(401/403) / `not_found`(404) / `rate_limited`(429) / `server_error`(5xx) / `bad_format` / `empty_reply`；响应不回传密钥。
- **环境自检**：`app/diagnostics.py` + `GET /api/system/diagnostics`：运行环境、数据目录可写、磁盘余量、后台程序文件、依赖库与字体映射、AI 配置、账号文件健康与登录失败、平台风控状态（冷却/需人工验证）、调度、疑似僵尸任务、存储与保留期、答题缓存、下载目录、日志体积、Playwright/源配置；单项异常不影响其余，问题项必须带 `action`。
- **健康检查**：`/api/health` 增加 `version` 与 `uptime_seconds`。

### 四、接口增量一览

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/tasks/{id}/events` | `latest=true` 时使用 `before_id` 和响应中的 `next_before_id` 向前翻页 |
| POST | `/api/tasks/control` | 批量暂停/继续/停止/重新执行（id 列表或筛选条件） |
| POST | `/api/tasks/cleanup` | 清理历史（preview 先统计；只碰终态） |
| DELETE | `/api/tasks/{id}` | 删除终态任务（事件与残留文件一并清理） |
| POST | `/api/tasks/{id}/schedule` | 设置/取消定时开始 |
| POST | `/api/settings/llm/test` | AI 连接测试 |
| GET | `/api/system/diagnostics` | 环境自检 |
| POST | `/api/accounts/recover` | 账号文件从备份恢复 |
| GET | `/api/health` | +`version`、`uptime_seconds` |
| GET | `/api/overview` | +`attention`；queue 项带 `live`/`queue`/`run_note`/`issues` |
| GET | `/api/tasks` / `/api/tasks/{id}` | +`issues` / `queue` / `not_before` / `run_note` / `units` |
| POST | `/api/runs` | +`note`、`not_before` |

兼容性：`PATCH /api/settings` 响应顶层仍是设置字典（只在顶层追加 `adjustments`）；`/api/overview` 原有 7 个键不变；`/api/accounts/{id}/tasks/{pause|resume|stop}` 保留（`changed` 含义为「未接受指令的任务数」）。

### 五、修复清单（除上述重构外的具体缺陷）

1. **调度饿死**：队首全是忙碌账号的任务时，其它账号任务永远轮不到（实测场景：同账号 8 个排队任务挡住全局槽）。
2. **重启误伤排队任务**：`pending`（从未启动）也被标记 interrupted；排了一晚上的队重启一次全作废。
3. **续跑幂等窗口太小**：在途任务 >100 条时重复建任务。
4. **删除历史后事件 id 复用**：SSE 客户端把新事件当重复丢弃，界面停止自动刷新。
5. **账号文件损坏会清空账号**：解析失败返回空列表，下一次写回覆盖原文件。
6. **`question_bank.enabled` 死开关**：关掉后任务仍用缓存。
7. **总览每次刷新全表扫描题库**：题库大时整页变慢。
8. **题库预览 >500 条报 `too many SQL variables`**。
9. **`bool("false") == True`**：设置里字符串开关被反向解释。
10. **Worker 异常退出只有 `exit=N`**：增加可执行的原因与建议；任务文件含明文密码且从不删除。
11. **测试会真实登录学习通**：`tests/conftest.py` 在用例存在排队任务且停留超过一拍时会拉起 Worker 去登录假账号。现在 `sandbox` 夹具拦截四类 Worker 子进程（`runner/sync_runner/session_runner/catalog_runner`），其它子进程照常放行；需要验证启动参数的用例自行 patch `subprocess.Popen`。
12. **验收工具会真实联网**：`tools/ui_check.prepare()` 此前只停用调度器，启动后的后台自动同步会拿种子账号真实登录（截图里账号很快变「登录失败」）。现在同时关闭自动同步并替换 `sync_account`/`SessionService.fetch`/`fetch_catalog`/`open_browser` 为明确拒绝。
13. **`open(..., "r", "utf-8")`**：把编码当 `buffering` 传入（新增代码自测发现）。
14. **前端 `include_live=true`**：后端参数是整数，422 直接暴露在任务页（已改为 1；顺带验证了新的 422 人话提示）。
15. **历史 SSE 补发会重复弹通知**：打开页面时把过去的失败重新提示；现在只对 2 分钟内发生的结果提醒。
16. **页内打开的弹窗被外壳的 `inert` 冻住**（用户反馈「这个页面点击无任何反应」）：外壳在弹窗打开时给整页加 `inert`，而「添加账号 / 导入题库 / 清理历史 / 定时开始」四个对话框是在页面组件里渲染的，于是弹窗自己也被冻结——看得见、点不动。`ModalShell` 改为 Teleport 到 `body`，`inert` 只作用于页面背景；验收脚本补了「空表单点添加必须报字段原因」「页签/确认框/清理历史/定时弹窗必须可交互」的断言。
17. **添加账号的「添加」按钮空表单时被静默禁用**：点击没有任何反馈。改为按钮始终可点（保存中除外），点击时校验并在字段下方写明原因、聚焦第一个无效字段。
18. **「快速完成」视频实际从未生效**（重要）：`deal_video` 用 `logger.contextualize(instant_probe=True)` 包住快速完成探测，但 v2.4.0 把日志切到 `_ModuleLogger` 后没有这个方法 → AttributeError 被内层 `except` 当成探测失败 → **instant/hybrid 一律回退真实播放**（一个 10 分钟的视频就真播 10 分钟）。补上线程本地的 `runtime.contextualize()`，并让 loguru 桥接按同一上下文过滤探测日志；instant 探测现在真的执行（hybrid 先试快速完成，失败才按真实时长）。
19. **任务点计数只在整门课结束时一次性上报**：总览「今日任务点」与任务详情「任务点完成」在长课程运行期间一直显示 0（用户反馈「完成任务点貌似不会计数」，实机 72 个任务点、跑 18 分钟后仍是 0）。改为每个任务点完成即计数：`CourseExecution.result` / `VideoBatch.batch_run_videos` 逐项调用 `ui.count_success/failed/skipped`，`TaskProgress` 加锁并保持快照顺序；删除收尾的 `record_course_result` 补报，避免双计。
20. **所有任务点一上来就被标成「进行中」**：`CourseExecution` 在发现阶段给每个 job 都发 `work_started`（视频/测验其实只是入队），实机 72 个任务点瞬间 71 个「进行中」。改为视频在真正开始播放时上报（`VideoBatch._process_video`）、测验在作答前上报；排队中的任务点在列表里显示「未开始/未处理」。
21. **任务日志文件长期 0 字节**：`add_file_logger` 挂的是 loguru 文件 sink，但 CLI 日志全部走 `runtime.logger → EventSink`，loguru 收不到任何记录。文件日志改为 `EventSink(file_path=…)` 直接写（脱敏、10 MB 滚动、退出关闭），worker 启动时清理超过保留期的旧日志；新增端到端测试验证 `data/logs/<task>.log` 有内容。
22. **长视频期间「当前动态」看起来不更新**：live 快照只取业务事件，「当前动作」会十分钟停在上一段业务结果；任务详情「最近动态」也不含播放进度，且日志事件会把任务阶段覆盖成 `log`。改为「业务事件 / 播放进度」取更新时间较新的一条，任务详情把「现在 · 正在播放 …（已用时/预计剩余）」并入动态面板，并忽略日志类事件的 stage 覆盖。
23. **点了「重新执行」详情抽屉还停在旧任务上**（用户反馈）：`retry` 只是新建一个排队任务，抽屉仍显示原任务的「任务未完成的部分」与「重新执行」按钮，看起来像没生效。现在重新执行/对已结束任务继续成功后，抽屉自动切换到新任务（排队中），提示条说明「已打开新任务的详情；原任务保留在历史记录里」；任务详情在 `detailTaskId` 变化时立即重新加载。验收脚本补了对应断言（22/22）。
24. **AI 连接测试把推理型模型的正常响应误报为「没有返回内容」**（用户反馈）：探测只发 `max_tokens:16`，`deepseek-flash` 这类推理模型会先把额度花在思考上，返回 `finish_reason=length` 且 `content=""`（接口本身完全可用）。现在探测器额度提到 64；正文为空且被截断时自动用 256 额度重试一次；识别 `reasoning_content`/`reasoning` 与分段 `content` 列表；只有推理过程或额度耗尽时按「连接成功，但模型没有返回正文」给出黄色提示与处置建议；真正空响应仍报 `empty_reply`。用用户保存的配置实测已恢复为「连接成功，模型已正常回复」（reply=1）。
25. **任务详情信息太少：看不出执行过哪些任务点、成功还是失败**（用户反馈）：概览只有总数字与「播放完成 / 开始播放」这类没有名称的动态；任务点页签默认只筛「未完成」，已成功的任务点根本看不到。现在 `GET /api/tasks/{id}` 增加 `unit_timeline`（从 `work_started/work_result` 事件恢复名称、类型、状态、原因、时间），概览新增「执行记录」逐条列出最新结果并汇总「本次成功 / 失败 / 受阻 / 跳过 / 此前已完成 / 执行中」；动态里的播放/完成事件补上任务点名；「此前已完成」与本次成功分开（`already_done`），已完成的单元不再误用「任务结束时还没有处理到」的默认说明；任务点页签默认列出全部并支持「已执行 / 未完成」筛选。事件缺失或旧任务按 `units` 状态补记录，运行中任务显示「执行中 · 正在处理这个任务点…」。

26. **一次 DNS/网络中断会把队列里的视频逐个记成失败**（日志定位）：`Video.get_status` 吞掉原始异常，`run_video` 只给出「视频状态读取失败，请检查网络或平台验证」，串行批次仍对后面每个视频各等 30 秒并各记一次失败（实测 12-12 16:55 一次 DNS 中断连续失败 5 个，任务最后只报「部分内容未完成」）。现在保留 `status_error` 并识别 DNS/连接/TLS 断连类错误；网络失败先自动等 5 秒重试一次（实机单次 DNS 抖动后下一条立即成功），重试后仍连续 3 个视频失败才取消后续刷取、保留已完成计数，任务以「网络连接失败：…」结束；Worker 顶层异常与登录请求也做同样的人话翻译，不再把 urllib3 堆栈当任务原因。
27. **长课程读取目录阶段界面像卡住**：目录扫描按章节逐页请求（每章约 4 次），121 章的课程要 6 分钟以上，期间任务点进度是 0/0；读取阶段被停止后详情只说「任务已按指令停止」，看不出已经扫到 96/121 章。现在未确认任务点范围时，概览直接显示「读取课程目录 · 96/121 章节 · 79%」并说明该阶段不会开始任务点；读取阶段被停止时给出明确提示与「重新执行」入口；运行中尚未轮到的任务点显示「还没有轮到处理」，不再写「任务结束时还没有处理到」。

28. **重新执行后旧任务的错误记录还留在列表里**（用户反馈）：失败/停止的任务点「重新执行」只是新建一条 pending 任务，旧任务仍占着「需处理」列表与历史，失败原因、未完成任务点和日志一直留着。现在单任务「重新执行 / 已结束任务继续」在新任务创建成功后自动删除旧任务（含事件、未完成项、日志、逐题记录）；批量重新执行同样清理被替换的旧任务。删除失败时只提示、不挡住新任务；详情仍自动切到新任务。

29. **历史日志翻页遗漏**。按事件 ID 连续读取较早记录，同一时间戳下的多条日志也能完整显示。阅读历史时保留已加载内容，点击「返回最新日志」恢复更新。
30. **桌面开发版同步失败**。默认优先使用项目虚拟环境，缺少 Python 模块时给出具体名称和自检入口。同步失败只记录一次，点击总览中的同步告警会打开账号页。

### 六、测试与验收（本机实测）

- 后端：`pytest tests -q` → **686 passed, 2 skipped**（基线 598；新增 `tests/test_v3_backend.py`、`tests/test_v3_tasks.py` 及网络/计数相关用例）。
- 桌面端通过 9 项单元测试。
- 前端：`vitest run` → **43 passed**；`vue-tsc --noEmit` 通过；`vite build` 通过（产物入库 `webui_static/vue/`）。
- 界面验收：`python tools/vue_check.py` → **24/24 通过**（含明/暗主题截图与「执行记录 / 任务点页签」断言，输出 `docs/vue-validation/`）。
- 进程链路：`python tools/smoke_test.py --mock` → **53/53 通过**。
- 接口一致性：`node tools/audit_api_paths.mjs` → 前端请求全部命中后端路由。

### 七、版本与迁移

- 版本号统一为 **3.0.0**（`app/__init__.py`、`frontend/package.json`、`desktop/package.json` 及 lock）。
- 数据升级是自动的：`tasks` 表加 `not_before`、`settings_meta` 记录事件 id 水位；旧任务照常显示（失败原因在读取时补全）。
- 旧前端路由 `#/progress`、`#/completed` 分别重定向到 `#/courses`、`#/tasks?tab=done`；Electron 小窗路由 `#/mini` 不变。

---

## v2.5.5 · 反爬冷却跨进程共享 + 续跑幂等（对照 CLI 定位根因）

> 起因：用户指出「同一个账号用 D:\CODE\AutoChaoxingCLI\AutoChaoxingCLI 可以完整刷
> Photoshop 这门课，但用课舟（WebUI）就是刷不动」。这个对照非常关键——同一个账号、
> 同一门课、同一台机器，一边 0 次 202，一边 145 次。

### 一、对照取证

| | CLI（AutoChaoxingCLI） | WebUI（课舟） |
| --- | --- | --- |
| 进程模型 | **单进程**，`_client = RequestClient()` 一个单例 | 每个任务一个 Worker **子进程** |
| 反爬冷却存放 | 进程内存 → **全局唯一** | 各进程一份 → **互不可见** |
| 同账号并发 | `accounts.max_workers` 只是账号级，单账号内串行 | `scheduler.max_active_workers = 20` |
| 实测 202 | **0 次**（三个日志文件全部为 0） | **145 次**（Photoshop 单课 60 次） |

CLI 三个日志（`autochaoxing.log` 3.8MB + 两个滚动文件）里 `状态码202` 与
`触发反爬虫` 都是 **0**；Photoshop 阶段每分钟约 34~42 次 GET。同一账号在 WebUI 里
却是「冷却 130~186 秒 → 第一枪又 202」的无限续期。

**根因**：`RequestClient._antispider_until` 是进程内存里的 `time.monotonic()`。
CLI 只有一个客户端，A 课程触发冷却后整个程序停手；WebUI 有 N 个 Worker 进程，
A 进程在冷却时 B 进程照常发请求 —— 平台看到的是「永远有人在请求」，
所以冷却对平台完全无效。

### 二、第二处根因：续跑不幂等，把 1 个任务放大成 20 个

同一份数据里还有一条惊人的记录：

```
run-ecb3250c6ce8：25 个任务 / 1 门课程
「重试任务已创建（来源 6f9b8872）」×26，全部落在 9 秒内（1796120123→1796120132）
原任务 6f9b8872 状态：interrupted ← 从未改变
```

`retry_task` 是「用原参数快照**新建** pending 任务」，原任务状态不变；而总览的
「继续执行」横幅是按 interrupted 任务算的，所以**横幅永远存在**。用户以为没生效
就连点了 26 次，于是同一门课排了 27 个任务，调度器（上限 20）把它们一起放出来。

### 三、修法

1. **反爬冷却跨进程共享**（`courseark/platform/http.py`）
   - 冷却截止时间与连续计数写入 `<数据目录>/antispider_state.json`
     （原子替换写，0.5s 读取缓存避免高频 stat）。
   - `_throttle` / `needs_manual_verification` / `antispider_until` 全部读共享值；
     时间基准从 `monotonic()` 改为 `time.time()`（跨进程可比）。
   - 200 正常返回时把共享计数清零，所有进程一起恢复。
2. **续跑幂等**（`app/task_manager.py::retry_task`）
   同一 `(账号, 课程, 班级, 功能)` 已有在途任务（pending/running/paused…）时
   **直接返回它**，不再新建。连点「继续执行」只会复用同一个任务。
3. **同步 Worker 也检查共享判定**（`worker/sync_runner.py`）
   判定需要人工验证时提前收尾并上报 `antispider_required`，不再逐门课硬撑。

### 四、验证

- 新增用例：
  - `test_antispider_cooldown_is_shared_across_processes`：两个客户端实例共享同一
    状态文件，A 触发 3 次后 B 也立刻判定需要验证；清零后两边一起恢复。
  - `test_retry_is_idempotent_while_a_replacement_is_queued`：连续 retry 三次只得到
    一个 pending 任务。
- 全量：`pytest tests -q` → **599 passed, 1 skipped**；
  `npm --prefix frontend test` → 50 passed；`tools/ui_check.py` → 64 项全通过；
  `tools/smoke_test.py --mock` → 53 通过 0 失败。

---

## v2.5.4 · 反爬判定重构：Photoshop 类长章节课程不再空转

> 起因：用户反馈「刷 PS 这门课总是不成功」。回放桌面版数据目录
> （`%APPDATA%\AutoCxWebUI/webui.db`）里 Photoshop 图形图像处理的 4 个任务后，
> 确认**不是课程本身的问题，是反爬处理策略的问题**：一门 121 章的课程，
> 抓到第 48~60 章就必然触发 202，然后此后**每页都死在同一次冷却里**。

### 一、取证（Photoshop 121 章，4 个任务都卡在 5.x~6.x 章）

- 全库 `task_events`：**145 次** 202 反爬，其中 **202 次集中在 Photoshop**（4 个任务：
  44 / 44 / 22 / 7 次），其它课程最高 10 次。
- 单个任务里「同一页被反复打回」：`5.9.3 调整色相和饱和度` 的 4 页，每一页都是
  **冷却结束 → 第一枪 202 → 再等 120~180 秒 → 再 202**，实测从首次 202 到放弃用了
  **2946 秒（49 分钟）**，随后下一章继续撞同一面墙。
- 相邻 202 的间隔：`143, 147, 184, …, 149, 173` 秒 —— **全部 ≥ 冷却时长**，
  说明「冷却一结束就打」这个节奏对平台来说是同一个自动化会话，毫无说服力。
- 触发前的请求量：Photoshop 每个任务在首次 202 前已发出 **115~151 次** `knowledge/cards`，
  而同账号并发的 3 个任务把同 IP 速率叠到 **~2.5 req/s**。
- 同账号同时跑 3 个任务（`ea1c8616 / 082d9a91 / 61c6b934`）的请求峰值正好落在
  Photoshop 撞墙的窗口里。

### 二、三个根因

1. **每个请求都随机换 UA**（`RequestClient._inject_ua` → `random.choice(USER_AGENT_POOL)`）。
   Cookie 是登录那一刻那个 UA 签发的，之后同一 Cookie 在几十种浏览器之间跳变，
   是「自动化脚本」最明显的指纹。大请求量课程最先被判定。
2. **反爬只冷却、不升级**。`_trigger_antispider` 固定 120s + 抖动，冷却后第一枪必再 202；
   `max_retries=3` 意味着单页要空转 4 次冷却 ≈ 8~12 分钟，才会前进到下一页继续撞。
   平台要的是**人工验证**，不是等时间。
3. **同账号可并发多个任务**。同一 Cookie 同时开 3 个任务，请求速率叠加，
   等于自己加速撞墙。

### 三、修法

- `courseark/platform/http.py`
  - UA 改为**进程内固定**（`_fixed_ua`），`rotate_ua` 只决定跨进程是否可能不同；
    同一会话内不再跳变。已有显式 UA 不被覆盖。
  - 新增连续反爬计数 `_antispider_streak`：200 正常返回即清零；
    第 1 次常规冷却，第 2 次起**冷却翻倍**（最长 8×），达到
    `ANTISPIDER_GIVE_UP_AFTER = 3` 时置 `needs_manual_verification`，不再冷却重试。
- `courseark/execution/chapters.py`
  - `_safe_doGet` 在连续反爬达到阈值时立即放弃本页，日志写明「需要人工验证」；
  - `deal_chapter` 一旦判定需要验证，就置 `antispider_blocked` 并发
    `antispider_required` 事件（level=error），**不再继续翻页**。
- `courseark/execution/course.py`：发现阶段被判定需验证时**直接终止整门课**，
  抛 `AntispiderException("连续 N 次触发平台反爬验证，请在学习通完成人机验证后再执行")`，
  剩余章节不再逐页撞墙。
- `courseark/execution/video.py`：视频上报的重试同样遵守该判定。
- `app/task_manager.py`：**同账号串行**。调度时跳过「该账号已有非暂停任务的 pending 行」，
  不同账号之间仍可并行（`_busy_accounts()`）。这条把同 Cookie 的请求速率压回单任务水平。
- `app/presentation.py` / `app/narrative.py`：新增 `antispider_required` 分类与叙事
  （`kind=notice`、标题「需要人工验证」、动作「打开学习通完成验证后继续任务」），
  任务详情顶部会以警示条显示，而不是当成普通日志。
- 前端：`TaskDrawer` 的验证提示条识别「需要人工验证」；设置页把
  `max_active_workers` 与 `rotate_ua` 的说明改成与当前行为一致。

### 四、影响与验证

- **任务总耗时**：长章节课程不再在冷却里空转；撞墙时几秒内就给出
  「请去学习通完成人机验证」的结论，而不是耗 49 分钟然后继续跑下一章。
- **不再无限续期**：冷却指数退避 + 连续 3 次即放弃，避免「越跑越触发」的负循环。
- 新增用例：
  - `test_user_agent_is_fixed_within_one_process`（UA 固定、显式 UA 不被覆盖）
  - `test_antispider_streak_escalates_and_gives_up`（冷却升级 + 200 清零）
  - `test_same_account_runs_one_task_at_a_time`（同账号串行、跨账号并行）
  - `test_antispider_required_event_is_visible_with_action`（可见告警 + 动作提示）
- 全量：`python -m pytest tests -q` → **597 passed, 1 skipped**；
  `npm --prefix frontend test` → 50 passed；`python tools/ui_check.py` → **64 项全通过**；
  `python tools/smoke_test.py --mock` → 53 通过 0 失败。
- 顺手修掉 smoke 里一个长期不稳的断言：SSE backlog 原先固定 `sleep(1.5)` 后立刻取数，
  而新进程里 httpx 首次建连可能要 2~3 秒，于是「补发正常」被误判成失败（实测连续 3 次必挂，
  与本次改动无关）。改成轮询到有数据（最多 10 秒）。

---

## v2.5.3 · 填空题乱码答案拦截、旧缓存清理与界面重构

> 起因：用户反馈「有些填空题提交上的答案是乱码字，这些只能在学习通的网站上看到」。
> v2.5.2 修好了题干里的**部首码位**，但字体轮廓反查失败/字体数据缺失时，还会留下
> 另一类残留：文本里是一批「能正常显示、但不是原字」的生僻汉字（`忑速忝忔忞忟…`）。
> 模型照着这些字作答，答案就是乱码；旧版本把这种答案写进答题缓存后，后续命中再原样
> 提交，问题会一直复现。

### 一、根因（本机 3,242 条缓存取证）

- 有 **6** 条答案本身是乱码残留（例：`忑速忝忔忞忟热处忕为，和`）；
- 有 **30** 条题干含同类型生僻字残留（模型据此作答会产出乱码）；
- 另有 **1,602** 条旧缓存题干仍带康熙部首/部首补充码位（v2.5.2 归一后 hash 已对不上，
  属于失效缓存，但仍会占列表）。三类合计命中 1,662 行。
- 旧缓存在 `QuestionBank.lookup` 命中后直接返回答案，没有质量检查；这是「网站能看到
  乱码答案」的最后一环。

### 二、修法：在解析、作答、缓存三层同时拦截

- 新增 `courseark/content/answer_quality.py`：识别私用区/替换符/康熙部首/兼容表意、
  控制字符、常见 mojibake，以及 GB2312 之外的生僻字（数量 ≥3 且占比 ≥30%，
  且至少一个「GB2312 与 Big5 都装不下」的强证据字）。第三个条件是防误杀的关键：
  纯繁体文本（`社會主義核心價值觀`、`液壓傳動系統`）trad 占比很高但 exotic 为 0，
  不会被判乱码；`饕餮`、`魑魅魍魉` 本身在 GB2312 内，同样不误判。
- `work_form.parse_questions`：题干/选项带残留时直接置 `unreadable`，模型不再看到乱码题；
  `deal_exam._answerable` 增加第二道闸，覆盖旧解析器入口。
- `answer_validation.normalize_answer`：填空题/简答题的答案含残留时返回空，交由严格重试/跳过，
  不把乱码写进表单。
- `utils/question_bank.py`：`lookup` 命中前校验题干与答案，异常按未命中处理并累计
  `rejected`；`save`/`batch_save` 拒绝写入乱码记录。
- `work_form` 题号兜底从 `\d{6,}` 改为 `\d+`，并从兜底里移除末尾带空序号的
  `answerEditor<qid><n>`，避免真实 3 位题号被漏掉（漏题会重新触发 code-2）。
- `work_form.build_submission`：页面 `tiankongsize` 为 `0`/空时回退到解析出的空数，
  不能只填第 1 空把其余留空（多空填空题会因此提交不完整）。

### 三、界面重构：把「后端已经有的信息」真正显示出来

> 背景：这次不只修乱码，还把「数据和操作已经存在、界面却没给」的几处一起补上。
> 原则：**同一条信息只出现一次，每个按钮都能说清它做什么。**

- **总览**
  - 新增「今日」统计条：完成任务点 / 答题 / 缓存命中 / AI 调用 / 提交成功 / 待处理 /
    并发上限 / 缓存命中率，全部来自 `/api/overview.today`——这些字段后端一直返回，
    界面此前一处未用。全为 0 时整条不渲染，新装用户不会先看到一排零。
  - 新增「最近异常」条：从 `recent_events` 里取 warning/error，**按文案归并**成一行 +
    次数（实测同一句「登录失败」会连刷 4 条），并给「处理异常」入口。
  - 调度队列表格每行新增暂停 / 继续 / 停止 / 详情四个操作，与 `app/task_model.py`
    的状态迁移表严格对齐；停止走 `ConfirmDialog` 二次确认。
  - 队列的「进度」列改成「4/8 + 创建时间」两行，列宽收窄，操作区才有位置。
- **账号与课程**
  - 列表直接显示 `login_state` 三态徽标（已验证 / 登录失败 / 待验证）与失败原因，
    此前只显示「登录时自动验证」；手机号改用接口的 `username_masked` 打码展示，
    平台昵称（`display_name`）单独一行。
  - 课程同步失败标红；登录时间用等宽字体展示。
  - 课程弹窗顶部新增「任务点合计」条（合计 fn/all、可学习门数、剩余任务点），
    每门课右侧带彩色任务点徽标，不再需要逐门心算。
  - 账号工作台头部同步显示打码手机号 + 登录状态 + 最近登录时间。
- **学习任务**
  - 工具条重排：查找 / 选模块 / 统计提示 / 全选账号留在工具条，其余动作移到下方
    「选择条」——没选账号时选择条只显示一行引导文案（虚线），选了以后才出现
    「已选 N 个账号 · M 门课程」与批量暂停/继续/停止、为所选账号新建任务、创建任务。
    此前四个按钮平铺在同一行，分不清先后顺序。
- **答题缓存**
  - 工具条收敛：导入（主按钮）+「导出缓存」下拉（JSON/CSV 合一）+ 分隔线 + 清空全部。
    两个并列的导出链接不再抢注意力，导出后给出提示。
- **偏好设置**
  - 删除与「学习方式」完全重复的「作答偏好」tab（同一个 `ParameterForm` 渲染两份，
    改一处另一处仍是旧值）。`ParameterForm` 每个字段补上说明文案。
- **全局样式**
  - 补回 v2.4.0 样式重写时误删的 `.muted` / `.hint`：模板里 23 处 `class="muted"`
    一直按正文墨色渲染，和标题抢注意力。
  - 修 `settings-backup[open]` 的 `content` 乱码（`2` → `−`）。
  - 控件高度收敛成 `--h-control` / `--h-control-sm` 两档 token，按钮、输入、搜索框、
    分页、筛选条不再各写 25/26/27/28/30px。
  - 账号登录态新增 `.status.ok` / `.status.unknown` 两个语义类，与任务状态共用色板。

### 四、操作一致性与请求收敛（深挖第二轮）

- **停止任务统一二次确认**：任务记录页的 `停止` 之前点一下就直接发指令，
  与总览页「停止必须确认」的行为不一致（属于破坏性操作）。现在 `TaskList`
  也走 `ConfirmDialog`。
- **任务详情抽屉补齐操作**：此前只能在列表行里暂停/继续/停止，打开详情后想
  停掉必须关弹窗再找那一行。抽屉头现在按状态给出「暂停 / 继续 / 停止」，
  终态只留「继续执行」一个入口——后端 `resume` 与 `retry` 对终态任务本来就是
  同一件事（用原参数快照新建 pending 任务），两个按钮并存会让用户以为有区别。
- **`/api/tasks?include_live=1`**：列表接口可选随行返回非终态任务的 live 快照。
  前端原来拿完列表再对**每个**运行中任务各打一次 `/tasks/{id}`（每次 4 次事件表
  查询 + 一次 500 条 `answer_result`）——8 个任务是 8 次详情请求，每 10 秒一轮。
  改为一次列表请求后，`store.ts` 删掉 `refreshLives` 的 N+1 轮询，
  `TaskList` 也改用 `include_live=1`。7,232 事件的任务单次详情 SQL 约 11ms，
  即每轮省下约 90ms DB 时间与 7 次 HTTP 往返。
- **任务点四数口径统一**：账号工作台的 `missionNumbers()` 与进度页的 `numbersOf()`
  曾是两份完全相同的实现（含「已完成大于总数」时夹在 0–100 的兜底）。现在收敛到
  `mission.ts` 的 `missionNumbers()`，并补了 3 条边界用例（待完成不为负、百分比 =100、全零）。
- **新增 `tools/audit_api_paths.mjs`**：把后端 `@router` 注册的路径与前端
  `request()/fetch()` 的字面量做形状比对（参数段折叠成 `:x`），一条命令即可发现
  「前端调了但后端没注册」的 404 隐患。当前结果：45 条路由 / 32 条前端请求，
  **全部匹配**；未直接请求的 14 条均为 SSE、下载链接或工具脚本使用。

### 五、界面：答题缓存可直接看到并清理

- `/api/question-bank/stats` 增加 `suspicious`，`/search` 每行返回 `quality` 原因；
  新增 `DELETE /api/question-bank/anomalies`。
- 「答题缓存」页：顶部出现「旧版 / 疑似乱码缓存」提示条，行内标红并显示原因，
  「清理缓存」走 `ConfirmDialog` 二次确认；清理后正常题目会重新调用 AI。
- 手机端布局修正：账号菜单从横向滚动改为两列网格（不再只露出半张卡片，隐藏头像给账号名留宽度）；
  「已完成」列表改为逐行卡片，去掉「容器边框 + 行分隔线」的嵌套感；浮窗改为左右贴边并限高 46vh，
  进度小窗显示时页面底部预留滚动空间，避免遮住保存按钮/最后一行。

### 六、桌面版打包（v2.5.3）

- 版本号升到 **2.5.3**（`desktop/package.json`、`frontend/package.json` 及两份 lock）。
- 新增 **`PYTHONDONTWRITEBYTECODE=1`**（`desktop/src/server-manager.cjs` 与
  `app/subprocess_runner.worker_env()` 两处）：打包后 `app-runtime` 位于安装目录
  （`%LOCALAPPDATA%\Programs\CourseArk`，通常只读），允许写 `.pyc` 会在首次启动时
  尝试创建 `__pycache__`，轻则留垃圾目录，重则因无权限报错。实测原先「冒烟前 0 个
  `__pycache__`、冒烟后出现 26 个 `.pyc`」，修复后冒烟前后均为 0。
- 产物：`CourseArk-2.5.3-Setup.exe`（NSIS 安装版）与 `CourseArk-2.5.3-Portable.exe`
  （便携版），各约 164 MB，含内置 Python 3.13.12 运行时。
- 打包内容抽查：`webui_static/vue/assets/index-*.js` 含本轮全部新增文案
  （今日统计「完成任务点」、登录三态「登录失败/已验证」、乱码清理「疑似乱码」、
  导出缓存下拉、详情抽屉操作、`include_live=1`）；`app/routes/tasks.py` 含
  `include_live`、`courseark/content/answer_quality.py` 与 `clean_anomalies` 均已入包；
  `app.asar` 的 `package.json` 版本为 2.5.3、`server-manager.cjs` 含新环境变量。
- 冒烟：`npm --prefix desktop test` 8 项、`smoke:runtime`、`smoke:packaged`
  全部通过（打包版能加载 Vue 并正常停掉 Python 后端）。

### 七、验证

- `python -m pytest tests -q`：**593 passed, 1 skipped**（新增 14 个用例：乱码识别（含纯繁体不误判）、
  缓存命中拒绝、写入拒绝、清理接口、短题号兜底、页面空数为 0 时的填空回退、
  `_answerable` 拒绝残留题干、`/api/tasks?include_live=1` 快照）。
- `npm --prefix frontend run build`：`vue-tsc --noEmit` + Vite 构建通过。
- `npm --prefix frontend test`：**50 passed**（Node 26 的实验性 localStorage 在单测环境不可用，
  新增 `frontend/vitest.setup.ts` 提供内存态 polyfill，只影响测试；另加 2 个
  `loginState()` 文案用例与 `missionNumbers()` 边界用例）。
- `python tools/ui_check.py`：**64 项**界面断言全部通过。新增断言覆盖：今日统计条、
  异常归并、队列行内指令入口、账号登录三态与打码手机号、课程弹窗任务点合计、
  答题缓存导出下拉、疑似乱码缓存提示与清理；视口覆盖 390px / 1440px / 1920px。

### 八、改动文件（v2.5.3 摘要）

| 文件 | 改动 |
| --- | --- |
| `courseark/content/answer_quality.py` | 新增：乱码/生僻残留检测（码位区段 + 汉字统计特征） |
| `courseark/content/work_form.py` | 题干/选项残留标 `unreadable`；短题号兜底；空数为 0 时回退 |
| `courseark/execution/work.py` | `_answerable` 第二道闸，覆盖旧解析器入口 |
| `courseark/content/answer_validation.py` | 填空题/简答题答案含残留时判无效 |
| `courseark/answers/cache.py` | `lookup`/`save`/`batch_save` 跳过异常记录 |
| `app/question_bank_manager.py` | `suspicious` 统计、`quality` 行内原因、`clean_anomalies` |
| `app/routes/bank.py` | 新增 `DELETE /api/question-bank/anomalies` |
| `app/routes/tasks.py` · `app/main.py` | `/api/tasks?include_live=1` 批量 live 快照 + `LIVE_STATUSES` |
| `frontend/src/store.ts` · `components/TaskList.vue` · `components/TaskDrawer.vue` | 去掉 N+1 轮询、停止二次确认、抽屉内任务操作 |
| `tools/audit_api_paths.mjs` | 新增：前后端路由形状比对 |
| `desktop/src/server-manager.cjs` · `app/subprocess_runner.py` | 打包版禁止写 `.pyc`（安装目录只读） |
| `desktop/{package.json,package-lock.json}` · `frontend/*` | 版本号 2.5.2 → 2.5.3 |
| `frontend/src/views/OverviewDashboard.vue` | 今日统计条、异常归并、队列行内暂停/继续/停止 |
| `frontend/src/views/AccountsView.vue` | 登录三态与失败原因、打码手机号、课程任务点合计 |
| `frontend/src/views/SettingsView.vue` · `components/ParameterForm.vue` | 去掉重复 tab、字段说明、`content` 乱码修复 |
| `frontend/src/components/AccountWorkspace.vue` | 工具条/选择条重排、账号头登录态 |
| `frontend/src/views/BankView.vue` | 乱码提示条、行内标红、二次确认清理、导出下拉 |
| `frontend/src/styles/{tokens,base}.css` · `format.ts` | 控件高度 token、补回 `.muted`、`loginState()` |
| `frontend/src/components/AccountWorkspace.vue` · `views/CompletedView.vue` · `styles/{shell,windows}.css` | 手机端布局与浮层修正 |
| `frontend/vite.config.ts` · `vitest.setup.ts` | Node 26 实验性 localStorage 的测试 polyfill |
| `tools/ui_seed.py` · `tools/vue_check.py` | 乱码缓存样例、登录三态种子与新增断言（64 项） |
| `tests/test_answer_quality.py` · `tests/test_work_form.py` · `tests/engine/test_core_behaviors.py` · `tests/test_api.py` | 14 个新用例 |

---

## v2.5.2 · 题干里的部首字符归位（答题乱码）

> 起因：用户反馈「我看我提交的答题内容是乱码字」。回放 11-07 与 11-10 两批实机日志后
> 确认：提交的**答案**本身没有问题，乱码来自**题干与选项**——加密字体把真实汉字换成了
> 部首字形，轮廓反查只能查到部首码位，于是题干里出现 `⽤`（U+2F64）、`⻚`（U+2EDA）、
> `⻅`（U+2EC5）这类「看着像字、其实是部首」的字符。

### 一、取证：乱码只在题干，不在答案

- `task_events` 全库扫描（25,482 条 `message` + `payload_json`）：私用区、U+FFFD、
  mojibake（`Ã Â â€ ï¼`）、控制字符、`\uXXXX` / `&#NNN;` 转义 —— **五类全部 0 命中**。
- 841 条 `answer_result` 的 `answer` 字段：582 条非空答案、**0 条含异常字符**，
  327 个非 ASCII 字符全部落在 CJK / 全角 / 中文标点区。
- `answer` 干净的原因：`courseark/content/answer_validation.py` 的 `normalize_answer`
  第一步就是 `unicodedata.normalize("NFKC", answer)`，答案侧本来就会归一。
- 题干侧统计：`answer_result` 的 `question` 字段里 **114 条含康熙部首**、
  **9 条含部首补充区字符**；11-07 有 119/546 条，11-10 只剩 2/295 条。

### 二、根因：参考表里只有部首码位，没有汉字孪生

- `courseark/resources/font_map_table.json`（30,884 条）是 `字形名 → 轮廓哈希` 表，
  其中 `uni2F00–uni2FDF`（康熙部首）209 条、`uni2E80–uni2EFF`（部首补充）114 条。
- 对每个部首码位的哈希在表内找同哈希的其他字形名：**有 CJK 孪生 0 条、无孪生 323 条**
  —— `uni2F64`（⽤）的哈希唯一对应部首，`uni7528`（用）**根本不在表里**。
  所以 `_load_reference_map` 按 `chr(int(glyph_name[3:], 16))` 建映射时，
  轮廓命中必然解出部首，不是「取首个取错」。
- `courseark/content/work_form.py` 早在 v2.5.0（`c2b80b4`）就有 `_normalize_radicals`，
  但 `_RADICAL_RE` 只写了 `[\u2F00-\u2FD5\uF900-\uFAD9]`，**不含 U+2E80–U+2EFF**
  —— 这就是 11-10 仍有 `常⻅热处理缺陷` 被判不可读的原因。
- 位图兜底不背这个锅：`courseark/resources/font_ref_cx.bin`（7,027 条码位）里
  康熙部首 0、部首补充 0、常规汉字 6,763，`core/font_bitmap.py` 只会返回常规汉字。

### 三、修法：新建 `courseark/content/text_norm.py`，在解码源头归位

- `normalize_radicals(value)`：只处理 `U+2E80–U+2EFF`、`U+2F00–U+2FDF`、`U+F900–U+FAD9`
  三段；康熙部首与兼容表意区走 `unicodedata.normalize("NFKC", ch)`
  （实测 `U+2F00–U+2FDF` 可映射 214/224），部首补充区走内置 `_SUPPLEMENTAL` 表
  （114 条，NFKC 只能覆盖 2 条，必须手工给目标字，简体优先）。函数幂等。
- `courseark/content/work_form.py`：删掉自己的 `_RADICAL_RE` 与函数体，
  `_normalize_radicals = normalize_radicals` 转发；`norm_text` 调用点不变。
- `courseark/content/font_decoder.py`：`_build_mapping_via_contour` 命中参考表时先
  `normalize_radicals(...)` 再写进 `char_map`；位图兜底 `decode_characters` 的结果
  同样逐条归位。这样题干、选项、答题缓存的 key 从源头就是干净汉字。

### 四、影响与验证

- 题库缓存：`core/question_bank.py` 的 hash 是 `md5(question_text + options)`，
  题干归一后旧缓存会全部 miss 一次，重新积累即可（不影响正确性）。
- `U+2F3E ⼾` 的 NFKC 结果是 `U+6236 戶`（繁体）而非简体「户」，按 Unicode 标准行为保留。
- 新增 `tests/test_text_norm.py`（6 个用例）：康熙部首、部首补充区、兼容表意区、
  纯文本原样、幂等性、以及「`parse_questions` 输出的题干与选项不含 U+2E80–U+2FDF」。
- 全量回归：`python -m pytest tests -q` → **579 passed, 1 skipped**。

### 改动文件（v2.5.2，摘要）

| 文件 | 改动 |
| --- | --- |
| `courseark/content/text_norm.py` | 新增，部首码位归位（康熙部首 NFKC + 部首补充手工表） |
| `courseark/content/work_form.py` | 删除本地 `_RADICAL_RE`，改为转发 `normalize_radicals` |
| `courseark/content/font_decoder.py` | 轮廓映射与位图兜底的解码结果在源头归位 |
| `tests/test_text_norm.py` | 新增 6 个用例，含题干/选项无部首的断言 |

---

## v2.5.1 · 提交失败排查与修复（答题 / 直播）

> 起因：用户反馈「现在很多科目提交失败了」。逐条回放实机日志后定位到四类互不相干的
> 缺陷——提交题号集合不全（code-2）、主观题被页面标成单选题而被判不可读、作业接口
> 返回空壳时整段放弃、直播心跳缺 Referer 且未开播被记成失败。四类都已修复并补回归测试。

### 一、`answerwqbid` 只写已作答题号 → 平台回「无效的参数：code-2」

- 现象：`电工电子技术` 6 个章节测验、41 题全部 `提交失败! 无效的参数：code-2！`；
  `2.9 章节测验` 识别 10 题只答出 3 题，`3.7 / 6.13 / 9.7 / 10.7 / 11.13` 各少 1 题。
- 全库统计（`task_events` 里 `exam_stats` 的 `提交结果`）：**全题成功 25 次、全失败 35 次、
  部分成功 0 次** —— 只要答出的题数少于页面题数，提交必被拒。
- 根因：`courseark/content/work_form.py` 的 `build_submission` 把 `answerwqbid` 拼成
  「**已作答**题号 + 尾逗号」，而页面 `ready2Submit()` 填的是「**全部**题号 + 尾逗号」
  （`docs/research-github.md` 抓包与 SuperAutoStudy `Decode.java:331-336` 均如此，
  `docs/architecture.md` 与旧 CHANGELOG 也一直写着「全部题号」）。
- 修法：新增 `page_question_ids(controls)`，从页面控件名反推全部题号
  （优先 `answertype*/tiankongsize*`，退而 `answer*`，保持页面顺序去重），
  `build_submission` 改为「页面全部题号 → 已作答补充 → `fallback_qids`」；
  `deal_exam._submit_answers` 新增 `page_qids` 参数，把本页题号顺序传下去。
- 注意：题号正则不能用 `\d{6,}`（真实 qid 只有 3 位，且 `answerEditor<qid><n>`
  末尾还有空序号），统一用 `\d+`。

### 二、主观题被页面标成「单选题」→ 判不可读 → 题目答不全

- 现象：`液压与气动传动` 的 `1.1 液压传动工作原理与系统组成` 10 题全部
  `status: unreadable`、`note: 选择题未解析出选项`，其中题干是
  「液压系统由哪几部分组成？各部分的作用是什么？」——明明是问答题。
- 根因：`courseark/content/work_form.py` 的 `parse_questions` 只看题型文字与选项，
  页面把主观题标成 `typename="单选题"` 且无 `li.option` 时直接判不可读，
  整道题被丢弃，进而题目答不全（触发上面的 code-2），或 0 题可答时连提交都不发。
- 修法：判不可读前先看有没有作答控件——有 `textarea` / `contenteditable` 就按
  「填空题（有 `tiankongsize`）」或「简答题」处理；只有既无选项也无输入框时才判不可读。

### 三、`api/work` 返回空壳 → 整门课被判未完成

- 现象：`机械制造工艺`（`1.6 / 4.4 / 4.7`）、`国家安全教育`（`3.1.2`）的作业日志只有
  `[答题] '…' 共 0 道题，开始答题...` 一行，随后 `测验有未作答题目或平台未确认完成`。
- 根因：`api/work` 对这些作业只回一个不含题目节点的空壳 HTML，解析结果为空后
  提交段直接跳过，`course_execution` 判 `blocked`。
- 修法：`_fetch_work_questions` 在接口无题时回退到新方法 `_fetch_questions_from_page`
  （GET `mooc-ans/work/doHomeWorkNew`，同样过字体解码、隐藏域与表单解析），
  并把 0 题时的日志从 `info` 改成 `warning`「平台没有返回题目内容，本题无法作答」。

### 四、直播：心跳缺 Referer，未开播的直播被记成失败

- 现象：`新编大学生军事课教程（2019新大纲）` 10 个直播任务点全部 `failed`——
  7 个 `saveTimePc` 一律回 `@fail`（全库 `@success` 0 次），3 个在 `liveinfo` 阶段
  `duration` 就是 `None/<=0`（未开播或已结束）。
- 根因：`courseark/platform/media/base.py` 的基类只保留 `User-Agent`，Referer 被丢掉；
  `live.do_finish()` 因此只带 UA 打 `zhibo.chaoxing.com/saveTimePc`（跨域 GET）。
- 修法：`do_finish()` 显式补 `Referer: mooc1.chaoxing.com/ananas/modules/live/index.html`、
  `X-Requested-With`、`Accept`；`liveinfo` 无时长时记 `skipped`（新增 `Live.skipped`），
  `batch_run_videos` 不再把它算进 `failed`，`work_result` 用 `info` 级 `skipped` 上报
  （判断必须写 `is True`，Mock 对象会凭空长出属性，`bool()` 会误判）。

### 五、失败原因不再是同一句「部分内容未完成」

- `courseark/execution/course.py` 新增 `_quiz_blocked_reason(result)`，
  按「平台拒绝 / 题干选项未识别 / 部分题未被接受 / 平台未确认」四档给出具体说明；
  `deal_exam` 在六个提交失败分支各写 `self.submit_error`（提交前校验未通过、
  平台未返回响应、触发反爬、平台拒绝提交（附 msg）、返回内容无法解析、请求异常），
  并把 `unreadable` 题数一并返回，任务详情里能直接看到是「哪一类」失败。
  另：`questions == 0` 时单独给「平台没有返回题目内容（作业接口与详情页都没有解析到题目），
  请在网页端核对」，不再笼统说成「测验有未作答题目」。

### 六、验证

- `python -m pytest tests -q` → **573 passed, 1 skipped**（本轮前 559）。
- 新增回归测试：`tests/test_work_form.py` 3 个（部分作答仍提交全部题号、
  `page_question_ids` 顺序、主观题误标单选可作答）、
  `tests/engine/test_core_behaviors.py` 1 个（部分作答保留全部页面题号）、
  `tests/test_modernization.py` 1 个（`api/work` 空壳回退详情页）、
  `tests/test_live_heartbeat.py` 6 个（Referer、拒绝原因、空响应、缺 streamName、
  无时长记 skipped、批量统计不算失败）、`tests/test_course_execution.py` 4 个
  （平台原文优先、题干未识别、部分接受、页面无题）。

### 改动文件（提交失败排查，摘要）

| 文件 | 改动 |
| --- | --- |
| `courseark/content/work_form.py` | `page_question_ids` 新增；`build_submission` 用全部题号；主观题按填空/简答处理 |
| `courseark/execution/work.py` | 传 `page_qids`；六个失败分支写 `submit_error`；`api/work` 空壳回退详情页 |
| `courseark/execution/course.py` | `_quiz_blocked_reason` 说清 blocked 原因 |
| `courseark/platform/media/live.py` | 心跳补 Referer；`last_error` / `skipped` |
| `courseark/execution/video.py` | 未开播直播记 `skipped`，不算失败 |
| `tests/`、`tests/engine/` | 12 个新回归用例 |

## v2.5.0 · 全面检查与重构、应用内考试验证窗

> 本轮：后端结构重构（路由按域拆分 + 子进程样板合并）、前端组件体系收敛
> （页面归位 views/、共享组件抽取、令牌收编）、工作区清理与依赖拆分，
> 以及桌面端「应用内安全验证窗」——考试人机验证不再要求用户在外部浏览器里
> 手动复制地址。数据库 Schema 与既有 API 契约无变更（新增两条 Cookie 接口见下）。

### 一、工作区清理与依赖拆分

- 清理 `desktop/.cache/`（11 MB Python 嵌入包下载缓存）与 `docs/vue-validation/`
  旧验收截图（目录随验收脚本重建，已 gitignore）。
- `tools/ui_seed.py` 去除 UTF-8 BOM（此前 AST 解析报 invalid non-printable character）。
- 依赖拆分：`requirements.txt` 只留运行依赖；`pytest` / `httpx` / `playwright`
  移入新文件 `requirements-dev.txt`。`tools/launcher.py` 给终端用户建环境时
  安装列表因此变小；开发验收按 README 先装 dev 依赖。

### 二、后端重构

- **子进程样板合并**：task_manager / sync_service / session_service / catalog_service
  四处各自维护的「Popen + JSON Lines 逐行解析 + env 注入 + 优雅终止 + 原子写任务文件」
  收敛到新模块 `app/subprocess_runner.py`（`worker_env` / `spawn` / `iter_lines` /
  `parse_record` / `write_json_atomic` / `wait_exit` / `stop_process`）。
  行为差异保留在各调用方：sync 的非 JSON 行记为 log 事件（其余跳过）、
  session 等待超时后强杀（其余放弃）。`task_manager._creationflags` 随之删除。
- **路由按域拆分**：`app/main.py` 里 794 行的 `_register_routes`（50 个路由挤一个函数）
  拆成 `app/routes/` 七个模块——`system`（health / 内部关机 / SSE）、`overview`、
  `accounts`（含会话、课程、目录、账号级批量控制）、`workspace`、`tasks`
  （批次、任务、事件检索/导出、历史、已完成）、`settings`（含预设）、`bank`。
  `main.py` 从 1538 行降到约 990 行，保留：惰性单例、请求模型、视图序列化辅助
  （`_task_view` / `_event_view` / `_completed_view` / `_live_view` 等——
  tests 直接引用这些名字）、CSRF 守卫、自动同步与静态托管。
  路由模块经 `from .. import main` 在**调用时**动态取 `db/hub/manager/sessions`：
  conftest 的 sandbox/app_client 逐测试整体替换单例的机制不受影响。
  实现注记：本机 FastAPI 的 `include_router` 会把路由包成惰性 `_IncludedRouter`
  （没有 `.path`），而测试需要从 `app.routes` 按 path 找 SSE endpoint；
  注册改为把各 router 的 APIRoute 直接并入 `app.router.routes`，
  行为与逐条装饰注册一致。

### 三、前端组件体系收敛与视觉细化

- **页面归位**：`OverviewDashboard / AccountsView / CompletedView / BankView /
  SettingsView` 五个页面级组件从 `components/` 移入 `views/`，
  `components/` 只留可复用部件（复用关系零变化，router 导入同步更新）。
- **共享组件抽取**（消除三类各写各的重复）：
  - `ProgressBar.vue`：此前 10 处手写 `<div class="progress-track"><i :style>`，
    aria 属性与 indeterminate 判定各有一套；现在一个出口，`label` / `small` /
    `indeterminate` 可选。
  - `EmptyState.vue`：12 处空态结构不一（有图没图、有动作没动作看手气）；
    统一为「软圆底图标 + 标题 + 说明 + 动作」；`base.css` 的 `.empty > svg`
    让未迁移的空态也获得同款圆底。答题缓存页保留完整插画（`:deep` 放开圆底）。
  - `Pagination.vue`：三处「上一页 / 区间 / 下一页」收敛；区间分隔符从 `—` 改为 `-`。
- **令牌收编**：`tokens.css` 新增 `--navy-deep` / `--primary-contrast` / `--scrim` /
  `--topbar-bg` / `--toast-bg` / `--toast-ink` / `--scroll-thumb(-active)` /
  `--ok-glow(-soft)` / `--warn-glow-soft` 十一枚派生令牌；按钮、弹窗遮罩、toast、
  滚动条、品牌标、引擎心跳辉光全部改走令牌（约 15 处字面色值清零）。
- **体验统一**：按钮 `:active` 加 0.5px 下压触感；删掉无引用的
  `.button[aria-disabled]` 死选择器；任务列表读取失败改为就地「重试」
  （此前写全局 `state.error` 会与宿主页错误条互相覆盖）；告警小窗开关图标
  `CheckCircle2`（对勾，语义误导）改 `TriangleAlert`；顶栏页面说明文案改按
  路由名映射（此前按 `state.view` 双源，`/mini` 场景各说各话）。

### 四、应用内考试验证窗（桌面端，T16）

v2.2.2 的「粘贴答题页地址」在真实考试可用，但用户要在外部浏览器完成平台
安全验证（滑块/考试码）后再复制地址。本轮把这段流程收进应用（方案来源见
`docs/research-github.md` 的 2026-11 调研增量）：

- **后端**：`GET/POST /api/accounts/{id}/session/cookies`——导出已保存会话的
  Cookie（供验证窗注入登录态）与把验证后的窗口会话 Cookie 写回缓存
  （白名单字段：name/value/domain/path/expires/secure/httpOnly/sameSite）。
  服务只监听本机回环；无会话时导出返回 409 提示先「获取会话」。
- **桌面壳**（`desktop/src/main.cjs` + `preload.cjs`）：
  - 新 IPC `verify:open`：按账号开 `persist:cx-<id>` 持久分区的 `BrowserWindow`，
    注入 Cookie、UA 与 Worker 对齐（减少双端指纹差异），窗口**不挂 preload、
    不注任何脚本**——验证全部由用户手动完成；
  - 导航策略：学习通域名留在窗内，其它链接交系统浏览器；
  - 被动捕获：`webRequest.onBeforeRedirect/onCompleted` 监听带 `enc=` 的
    `reVersionTestStartNew` / `doHomeWorkNew` / `selectWorkQuestion` 与考试
    start 跳转，捕获后把地址 + 窗口 Cookie 发给主窗（`verify:captured`）。
- **前端**：主窗收到捕获事件后自动回写 Cookie 并把地址预填进新建考试任务的
  「考试答题页地址」（一次性消费，用完清空避免下次误用过期地址）；新建向导里
  考试条目的「打开考试页」在桌面端改走验证窗（无可用会话时提示并回落系统浏览器）。
- 平台风控边界不变：程序不绕过任何人机验证、不碰考试页 DOM；地址与 Cookie
  只是「替用户带路」。

### 五、章节测验提交修复（2026-11 实机日志定位）

**现象**：课程任务点的章节测验逐题作答正常，提交时报
`[N.M 章节测试N] 答题提交失败 → 提交异常: Url: https://mooc1.chaoxing.com/addStudentWorkNewWeb?... Status: 404`，
任务以「部分内容未完成」失败（11-06 多门课程复现）。

**根因**：测验表单内嵌在 `/mooc-ans/work/doHomeWorkNew` 文档里，action 是**不带前导斜杠的
相对地址**（`addStudentWorkNewWeb?_classId=..&token=..`）。`work_form.absolute_action`
对这类 action 一律按域名根解析，丢掉 `/mooc-ans/work/` 前缀 → POST 打到
`/addStudentWorkNewWeb` 被 302→404。异常日志里的 `Method: GET` 是误导：
`RequestException` 硬编码报告 GET（还把 302 跟随后的最终地址当请求地址），排查时先被带偏。

**修复**：
- `absolute_action(action, base_url)`：无前导斜杠的相对 action 优先按页面真实地址
  （urljoin）解析；已知作业端点（`addStudentWorkNewWeb/New`）解析后不在 `/mooc-ans/` 下时
  归位到规范路径（兜底，端点依据 research-github §1 与旧版 SUBMIT_URL 双证）。
- `work_form.parse_form` / `exam_form.parse_form` 透传 `base_url`；`deal_exam` 的题目
  接口与独立作业两条取题路径分别传 `doHomeWorkNew` 页面地址与实际抓取的页面地址，
  考试流程（`deal_exam_room`）传 `start_url`。
- `request_client` 的 `RequestException` 标签反映真实方法（POST 失败不再误标 GET）。
- 回归测试 2 条：相对 action 三种形态（带 base_url / 无 base_url / 缺 mooc-ans 前缀）
  + 异常方法标签。

### 六、AI 作答链路修复：判断题随机、科目上下文与题目解析（2026-11 日志取证）

对 11-06 任务日志的完整复查发现并修复三类问题：

- **判断题被校验器判无效而随机作答（主缺陷）**：LLM 对「Vuex 的 actions 可以直接修改
  state」返回 `F`（正确答案），但 `normalize_answer` 的判断题集合只收
  `true/false/对/错/√/×`，不收 `T/F` → 重试仍 `F` → 「无法用于该题型」→ **随机**。
  修复：归一化收编 `T/F`（含全角 Ｆ、`(F)`、`T.` 等装饰）、全角字母数字 NFKC、
  选择题答案的括号/句点包裹；SYSTEM_PROMPT 判断题规则显式禁止缩写。
- **AI 科目上下文强化**：提示词的课程行改为「课程（学科范围）」，并显式要求
  「先根据课程名与作答内容判断本题考查的学科与章节主题，再按该学科教材口径作答」；
  新增 debug 日志输出提示词前段（排查「AI 不知道在做哪一科」直接可见）。
  三条作答链路（章节测验/独立作业/考试）都经同一 `_answer_question` 传入课程与作答内容。
- **题目解析优化**：字体解密会把部分汉字还原成康熙部首区字符（如「⾃定义」的 ⾃），
  题干/选项统一按区段（U+2F00–2FD5、U+F900–FAD9）逐字符归位到常规汉字——
  LLM 阅读更稳，同一道题的答题缓存 key 不再因部首变体漏命中；题干的
  `[单选题]`/【判断题】方括号形态题型标记与圆括号一并清理。
- 日志系统复查结论：`data/logs` 的 0 字节文件是被中断任务的残留（非缺陷，总量 7.8MB
  正常写入）；`log_retention_days` 清理在 worker/runner 落实；本轮连同上一节共修掉
  两处误导性日志（POST 误标 GET、提交异常吞掉真实 URL）。

### 七、AI 作答效率与稳健性完善（批量作答 / 提交重试 / 章节上下文）

承接上节日志取证后的链路完善：

- **批量作答**：答题主流程改为「门控 + 缓存预取 → 批量 LLM → 统一按题序上报」。
  一次请求携带 6 题（`llm_batch_size`），同批题目互相印证学科范围，
  API 调用次数降为原来的约 1/6（此前每题一次，10 题测验约 10 次调用 + 重试）。
  批内未解析的题整批严格重试一次；仍失败时分流——本批至少解出一题（LLM 可用）
  回退逐题链路，全败视为 LLM 不可用、直接走随机/跳过兜底，不对每题发起
  注定失败的调用。逐题实时事件（进度/逐题明细/统计）语义不变。
- **章节名进 AI 上下文**：测验标题（"12.6 章节测试7"）不含学科信息，
  现把所属章节名（如"第三章 Vuex状态管理"）作为「补充说明：所属章节」
  传入提示词，AI 判断考点范围不再只靠课程名。
- **提交网络重试**：提交请求对连接类异常（超时/断连/读响应失败）自动重试一次
  （间隔 2 秒，走可暂停的 sleep）；反爬虫冷却与平台业务拒绝（code-2 等）不重试。
  重复提交同一份表单安全（平台按最后一次保存为准）。
- 回归：`pytest tests/engine` 38 passed（新增 3 条：批量单次调用、
  批量全败短路兜底、提交网络重试）、`pytest tests` 515 passed。

### 八、日志种类补全与课程点/考试稳定性（2026-11 第二轮）

以全库事件种类审计（event×level×stage 聚合 + presentation/narrative 覆盖检查）为起点：

- **结构化提交事件 `work_submit`**：测验/考试的提交成败此前只有普通 log 行
  （39 条 error 淹没在 3700 条 debug 里），无法按事件类型筛选。现在两条提交链路
  都发 `work_submit`（payload：kind/media/ok/fail），动态流标题「提交结果」、
  详情带成败题数，有失败归 answer 类并附处置建议。
- **章节页抓取失败升级**：`deal_chapter` 页面读取最终失败此前只记 debug 并静默跳过
  ——章节悄悄丢任务点，最后表现成「平台还有 N 个任务点未完成但识别不到」。
  升级为 warning + 新事件 `chapter_warning`（章节名/失败页/总页数），
  任务详情直接可见根因并提示重跑补齐。
- **考试提交备用域名兜底**：同类项目实测提交 host 不一致（yatori 用 mooc1-api、
  CxKitty 用 mooc1，见 research-github §3.4）。考试提交主域连接/HTTP 失败时
  自动换 `mooc1-api.chaoxing.com` 重试一次（反爬虫冷却不重试）。
- 顺手清掉 `deal_course.py`、`llm_client.py` 的 UTF-8 BOM（与 ui_seed 同款问题）。
- 日志审计其余结论：presentation/narrative 对全部 20 种 event×level 组合无分类缺口；
  `exam_stats`/`work_progress` 的可见性牵动实时进度视图且「提交结果」复用同一事件名，
  不做按名隐藏（避免误伤）。
- 回归：`pytest tests/engine` 40 passed（新增 2 条）、`pytest tests` 517 passed
  （新增 2 条）、smoke --mock 53 项全过。

### 九、验证

- `python -m pytest tests -q`：515 passed, 1 skipped（含新增
  `tests/test_session_cookies.py` 6 条）
- `python -m pytest tests/engine -q`：38 passed（章节测验提交回归 2 条 + 答案归一化/
  题干归一回归 3 条 + 批量作答与提交重试 3 条）
- `python tools/smoke_test.py --mock`：53 项全过
- `npm --prefix desktop test`：8 passed；`node --check` main.cjs / preload.cjs 通过
- `npx vue-tsc --noEmit` 与 `npm --prefix frontend run build`：通过
- `python tools/vue_check.py`：57 项全过（分页文案断言同步更新为 `-` 分隔）

---

## v2.5.0 · 检查、清理与界面打磨

> 本轮做三件事：删掉无人引用的代码与临时产物、修一批真实交互缺陷、把设计令牌真正用起来。
> 数据库 Schema 与 API 契约只有一处扩展（`/api/completed` 新增 `status` 参数），旧数据无需迁移。

### 一、工作区清理

- 删除本地临时目录 `.tmp-gate/`（13 MB，134 个验收沙箱）、`.tmp-ui/`（7.7 MB，一次性截图与
  调试脚本），两者都由本机验收流程生成，不入库。
- 删除与 `.agents/` 完全重复的 `agent/` 技能包副本、`skills-lock.json`、`data/skills` 失效软链、
  `data/uitest`、`data/server.log`、`data/settings.json.migrated` 与各级 `__pycache__`。
- **修掉一个测试污染缺陷**：`tests/test_nplus1.py` 用 `dirname()` 取了三次仓库根，
  实际指向父目录 `D:\CODE\AutoChaoxingCLI`，导致每次跑测试都在仓库外留下
  `.tmp-gate/test-nplus1-*`（实测 9.3 MB）并把父目录塞进 `sys.path`。
  改为 `tempfile.mkdtemp()`，临时数据落在系统 temp 并随用例删除。
- 删除 `docs/layout-research.md`（45 KB）：它描述的是 v2.3.0 之前的界面（`ProblemsView.vue` /
  `NoticeBar.vue` / 站内问题中心），这些代码已不存在，文档也没有进任何索引。
- 删除仓库根目录的 `answer.py`（79 KB）：它 `import openai` 与 `api.answer_check`，而本仓库
  既没有 `api/` 目录也没有 openai 依赖，是外部项目的副本，且未被 .gitignore 覆盖（一次
  `git add -A` 就会误提交）。
- `.gitignore` 重写：按「运行数据 / 本地环境 / 构建产物 / 验收截图 / 临时目录」分组，
  新增 `.ruff_cache/`、`.mypy_cache/`、`.coverage`、`htmlcov/`，用 `.tmp-*/` 覆盖全部本机临时目录，
  移除已不存在的 `.agents/`、`agent/`、`skills-lock.json` 条目。

### 二、通知子系统残留

v2.3.0 已删除通知功能，本轮清掉最后几处遗留：

- `app/main.py`、`app/settings.py` 的 4 处 docstring 仍在写「导入 LLM/题库/通知配置」「失败只记通知」，
  与现状不符（失败写的是任务事件），改为「任务事件 / 请求参数」。
- `frontend/src/components/SettingsView.vue` 的 `secret()` 正则还匹配已删除的 `sendkey|bark.key`，
  收敛为 `api_key|token`。
- `frontend/src/api.ts` 的超时提示「请检查问题中心」指向已删除的页面，改为
  「请检查后台服务是否仍在运行」。

### 三、真实交互缺陷

- **进度小窗开关是死按钮**：顶栏切换的是 `windows.map.progress.open`，而 `ProgressWindow.vue`
  用自己的局部 `closed` / `minimized`，按钮 `.on` 会亮但小窗不动。现在开合、最小化统一走
  `WindowManager`，顶栏按钮、小窗标题栏与「关闭」三处操作同一份状态。
- **两个浮窗完全重叠**：逐题小窗与告警小窗都 `position:fixed; right:16px; top:topbar+10px`，
  同时打开时后开的那个把前一个盖住。改为 `App.vue` 里一个 `.float-stack` 纵向容器承载两者，
  容器只负责定位与堆叠，单个小窗只描述自身尺寸。
- **Esc 会一次关掉两层弹窗**：`ModalShell` 每个实例都监听 `document` 的 `keydown`。
  改为弹窗栈：只有最顶层响应 Escape 与 Tab 焦点陷阱；`inert` 从 `.workspace`/`.sidebar`
  改为整个 `.shell`（此前三个浮窗在弹窗后面仍可聚焦），焦点落在第一个可操作控件而非容器本身。
- **「已完成」页筛选时不能翻页、且丢字段**：状态筛选原先改打 `/api/history` 取前 200 条本地过滤，
  分页被隐藏、逐题汇总与结果说明也不在返回结构里。`/api/completed` 新增 `status` 参数
  （`succeeded,failed,stopped,interrupted`，逗号分隔），前端统一走该接口，筛选与分页同时成立。
  对应把 v2.2.3 的契约测试 `test_counterexample_status_query_cannot_hide_failures`
  改写为 `test_completed_status_filter_is_server_side`（旧断言的前提是「status 不是契约参数」）。
- **停止类操作没有确认**：批量停止、停止账号、单任务停止都是单击即执行。新增
  `ConfirmDialog.vue`，批量停止与停止账号先确认；暂停/继续可逆，保持直接执行。
  「清除登录缓存」同样加了确认（此前只有删除账号有确认）。
- **搜索无结果时误报「暂无账号」**：学习任务页的空状态只看 `profiles.length`，
  搜不到时提示「在账号与课程中添加账号」，用户会以为账号被删了。现在区分
  「搜索无命中（给清空搜索）」与「确实没有账号（给去添加）」。
- **空状态是死胡同**：任务记录、课程进度、答题缓存的空状态都只给文字不给按钮。
  现在分别补「清空筛选条件」「去添加账号 / 去同步课程」「导入缓存」。
- **账号课程弹窗里的指引点不到**：弹窗会把整页 `inert`，但空状态仍让用户去点页面上的
  「同步课程」。改为在弹窗内直接提供「立即同步课程」。
- **新建任务的主按钮灰着不说原因**：`创建 N 项任务` 在 `loading || !targets.length` 时禁用，
  但旁边没有任何说明。现在按钮上方直接写出阻塞原因（读取中 / 未选账号 / 未勾选课程或作业 /
  正在创建）。
- **向导里同一条错误显示两次**：`state.error` 由 `ModalShell` 统一渲染，`NewTask` 又渲染一遍。
  删掉 `NewTask` 里的那份，只保留向导自身的校验错误。
- **任务记录 tab 不持久、默认过滤也不对**：切到「任务记录与历史」后刷新会跳回「按账号展开」，
  而且该 tab 用 `TaskList` 默认的 `active` 过滤，只看到当前任务。现在 tab 写进路由 query，
  历史 tab 以 `all` 起始。
- **「去创建任务」其实没打开向导**：总览最近完成的空状态按钮调 `navigate('tasks')`，
  只跳到学习任务页。改为直接打开新建任务弹窗。
- **加载态与空态长得一样**：`App.vue` 与「已完成」页把 loading 直接塞进 `.empty` 的虚线框，
  用户会以为页面已经空了。新增 `.loading-state`（脉冲圆点 + `role="status"`）；
  「已完成」页只在首次加载时占位，已有列表时保留旧行、只在筛选条旁提示「正在刷新…」。
- **两处色调类名与 CSS 对不上**：新建任务里 `catalogStatusTone()` 返回 `ok|warn|muted`，
  CSS 却写的是 `.done/.idle`，两种色调从未生效；答题小窗的 `is-ok/is-warn/is-err` 与
  `base.css` 的 `.pill.ok/.warn/.danger` 同样不匹配。两处都改为对齐后的类名。
- 其它小修：`TaskList` 的账号下拉补 `:key`（此前 Vue 会报重复 key）；暂停/继续/停止图标按钮
  补 `title`；品牌链接改 `@click.prevent`（此前 hash 跳转与 router.push 同时触发）；
  刷新按钮在请求期间禁用并转圈；浮窗开关补 `aria-pressed`；逐题小窗与告警小窗的
  `role="status"` 改 `role="region"`（整块面板每 2 秒重渲染，屏幕阅读器会被反复打断）；
  「已完成」每行的结果说明去掉 `role="status"`（30 行会同时成为 live region）。
- **表格表头口径统一**：账号课程表 30px、课程进度表 32px、其余 34px，字距 0.05/0.06em 混用；
  现在统一 34px / 0.06em / `--fs-meta`。

### 四、设计令牌落地

- `tokens.css` 补齐此前被引用但未定义的 `--r-pill`（圆角实际为 0），以及
  `--ok-line/--ok-ink/--warn-line/--warn-ink/--danger-line/--danger-ink/--info-line/--info-ink`
  八枚状态色、`--sp-1..6` 间距、`--fs-meta/small/body/title/display` 字号、`--z-*` 层级、
  `--shadow-1..3` 与 `--focus-ring`。
- 按钮、输入框、弹窗、空状态、状态胶囊、区块标题、页脚统一改用令牌；`base.css` 里
  `.stat/.metrics/.tbl/.panel/.hint/.mono/button.plain/.avatar.large` 与 `shell.css` 的
  `.breadcrumb` 等无引用样式删除。
- 视觉微调：按钮 28→30px、状态胶囊改全圆角、弹窗圆角与阴影统一、侧栏导航改圆角药丸 +
  2px 选中条、内容区 `max-width:1680px` 居中、顶栏毛玻璃、表格表头统一 34px。
- 新增 `prefers-reduced-motion` 兜底，系统开启「减少动态效果」时关闭过渡与动画。

### 五、验证

- `python -m pytest tests -q`：509 passed, 1 skipped
- `python -m pytest tests/engine -q`：30 passed
- `npm --prefix frontend test`：47 passed
- `npx vue-tsc --noEmit` 与 `npm --prefix frontend run build`：通过

---

## v2.5.0 · 留白与行高修正

> 承接「课程进度页与学习任务二级菜单」。上一轮把信息压得太紧，实机截图（1919×913、
> 5 个真实账号 / 150 门课程）里左列账号菜单的「刘畅」与下一行「23 门 · 1071 / 1206 任务点」
> 字面直接压在一起，课程行的「待完成 19」也与「5 / 24」相撞。本轮只改 CSS：组件结构、类名、
> `aria-label`、`data` 与全部逻辑零改动，`tools/vue_check.py` 57 项断言一条未改。

### 一、重叠的总根因

- `frontend/src/styles/base.css` 的 `button, .button` 规则带 `line-height: 1`（为让 28px 定高按钮里的
  单行文字垂直居中）。这个行高会被按钮内部的多行文本继承：`.account-pick`（`height:auto`）里的
  `.pick-copy b`（13px 标题）+ `.pick-copy small`（11px 说明）都是 `display:block`，却共用 1em 行盒，
  而汉字字面高度约 1.15em ⇒ 两行的字身互相侵入。`.course-name b/small`、`.course-mission b/small`、
  `.account-name h2/small` 同理。
- 修法两层：
  1. 全局兜底 —— `button b, button strong, button small { line-height: 1.45; }`（插在
     `button:hover:not(:disabled), .button:hover` 之前，附注释说明原因）；
  2. 每处多行文本块显式行高 —— 标题 `line-height: 1.45`、说明 `line-height: 1.5`，
     上下再补 `margin-top: 2px` 与 `gap: 3~4px`。

### 二、留白与字号（按页面）

- **学习任务页**（`frontend/src/components/AccountWorkspace.vue`，35 处）：`.account-workspace` gap 10→14、
  `.workspace-toolbar` gap 6→8、`.workspace-scope` `gap:6px 12px`→`8px 14px` / padding `5px 10px`→`8px 12px`；
  账号竖列 `.account-menu-head` padding `6px 10px`→`9px 12px`、`.account-menu-item` gap 7→9 /
  padding `0 8px 0 10px`→`0 10px 0 12px`、`.account-pick` gap 7→9 / padding `7px 0`→`10px 0`
  （单行高度约 40→52px）；账号头 padding `8px 12px`→`12px 14px`、`.account-name h2` 13→13.5px、
  `.account-name small` 10.5→11px；五格数字 `.account-numbers > div` `gap:1px`→`3px` /
  padding `6px 10px`→`9px 12px`、`strong` 15→16px、`span` 10→10.5px；
  实时卡与最近结果 padding `8px 12px`→`12px 14px`；`.account-course-heading` padding
  `8px 12px 6px`→`13px 14px 9px`；课程表 `.course-row-head` 高 24→30px、`.workspace-course`
  上下 padding 6→11px、列 gap 12→16。
- **课程进度页**（`frontend/src/views/ProgressView.vue`，28 处）：`.progress-view` gap 12→16、
  `.progress-summary` `gap:8px 24px`→`14px 28px` / padding `12px 16px`→`16px 20px`、大号数字 24→26px、
  三格事实条 `gap:1px`→`4px` / padding `6px 9px`→`10px 12px`；`.progress-account-head` padding
  `8px 12px`→`12px 14px`；`.progress-course-head` 高 26→32px、`.progress-course` padding 7→12px。
- **其余五个行式表格页**（`TaskList.vue` 13 处 / `CompletedView.vue` 13 处 / `BankView.vue` 7 处 /
  `AccountsView.vue` 10 处 / `OverviewDashboard.vue` 13 处）：表头统一 28→34px；行内 padding
  由 7~11px 提到 11~15px；`.queue-row` min-height 40→46px、`.recent-row` 36→42px；
  `.execution-scroll` max-height 300→320px、padding 11→14px；`.bank-stats > div` 与 `.bank-item`
  padding `8px 11px`→`13px 14px`；`.account-row` padding `11px 12px`→`15px 14px`；
  `.completed-body` margin-top 2→7px。
- **设置页与新建任务弹窗**（`SettingsView.vue` 15 处 / `NewTask.vue` 35 处）：`.settings-layout`
  侧栏 168→180px、gap 12→16；`.settings-nav` button 高 28→32px；`.panel-head` padding
  `11px 14px`→`14px 16px`、`.panel-body` `12px 14px 14px`→`16px 16px 18px`、`.panel-foot`
  `9px 14px`→`12px 16px`。向导弹窗 `.wizard` gap 10→16、步骤条 padding `6px 10px`→`10px 12px`、
  序号圆 17→20px、`.wizard-accounts` 卡最小宽 210→220px、`.wizard-account` padding `7px 9px`→`11px 12px`、
  `.course-option` 与 `.catalog-item` padding `5px 8px`→`9px 10px`、`.feature-grid` button 高 30→32px。
- **任务详情抽屉与三个浮窗**（`TaskDrawer.vue` 41 处 / `ProgressWindow.vue` 17 处 /
  `styles/windows.css` 19 处）：抽屉 `.drawer` gap 9→14、四格指标 padding `6px 9px`→`10px 12px`、
  逐题卡 padding `7px 9px`→`11px 12px`、`.answer-question` 行高 1.55→1.65、事件行 padding
  `5px 9px`→`9px 12px`。进度小窗 268→**300px** 宽、body padding 8→12、已用时/预计剩余两格改
  `display:grid; gap:2px`。逐题与告警浮窗 320→**340px** 宽、max-height 340→380px、最小化态
  208→**220px**、`.feed-row` padding `6px 9px`→`10px 12px`、`.alert-list > li` `7px 9px`→`11px 12px`。

### 三、顺带修掉的两处排版缺陷

- **完成度末列贴边**：`.course-progress` 里 `progress-track` 用 `minmax(0,1fr)` 撑满，导致
  「21%」与「查看」被挤到右缘。改成 `grid-template-columns: minmax(0,1fr) 40px auto` + gap 12px、
  百分比 `text-align: right`；列宽 168→188px（进度页 128→152px）。
- **390px 下五格数字折成 3+2 留一格空白**：1080px 断点里 `.account-numbers > div:last-child
  { grid-column: span 2 }`，让末格跨两列铺满。
- **窄屏账号头挤成一团**：1080px 以下 `.workspace-account-head` 仍是
  `26px minmax(0,1fr) auto auto` 四列，头像、账号名、状态徽标与「创建任务 / 暂停 / 停止 /
  学习通」六个按钮被压到同一行。断点里改为两列 `26px minmax(0,1fr)`：状态徽标落到第二列
  `justify-self: start`，`.head-actions` 用 `grid-column: 1 / -1` 独占一行并左对齐。

### 四、弹窗底部按钮被裁（真实缺陷）

- 现象：新建学习任务弹窗（`ModalShell` + `.modal.wide`）底部「取消 / 上一步 / 创建 N 项任务」
  被弹窗下边缘切掉下半，按钮行下方还露出滚动内容的残影。
- 根因：`.modal` 是 `display:flex; flex-direction:column; max-height:min(88vh,900px); overflow:hidden`，
  但中间层 `.modal-body` 只有 `padding` + `overflow:auto`，没有 `flex:1 1 auto` 与 `min-height:0`，
  拿不到剩余高度；而 `.wizard-foot` 用 `position:sticky; bottom:0` 贴滚动视口底，正好落在
  `.modal-body` 的 16px padding-bottom 里被裁。
- 修法两步：`.modal-body` 补 `flex:1 1 auto; min-height:0`；`.wizard-foot` 改
  `margin-bottom:-16px; padding-bottom:16px; position:sticky; bottom:-16px`，让底栏自身铺满那段
  padding。未改 `ModalShell` 结构（它仍只有默认 slot），账号页、答题缓存页、任务抽屉五处调用不受影响。

### 五、验证

- `npx vue-tsc --noEmit` 无输出；`npm run build` 通过：`index.html` 0.49 kB、
  `index-*.css` 77.54 kB（gzip 12.30）、`index-*.js` 245.31 kB（gzip 86.45）、`MiniView-*.js` 1.71 kB。
- `python tools/vue_check.py` **57 项全过 / errors []**（断言与选择器一条未改）；`npm test` 7 files / 47 tests。
- 截图全部重跑（`docs/vue-validation/` 38 张）：左列账号菜单两行分离、课程行「5 / 24」与
  「待完成 19」分行、完成度列三元素不贴边、弹窗底部按钮完整且无残影。

### 改动文件（留白与行高修正，摘要）

| 领域 | 文件 |
|---|---|
| 根因兜底 | `frontend/src/styles/base.css`（按钮内多行文本行高 + `.modal-body` 弹性高度） |
| 学习任务页 | `frontend/src/components/AccountWorkspace.vue` |
| 课程进度页 | `frontend/src/views/ProgressView.vue` |
| 其余表格页 | `frontend/src/components/TaskList.vue`、`CompletedView.vue`、`BankView.vue`、`AccountsView.vue`、`OverviewDashboard.vue` |
| 设置与向导 | `frontend/src/components/SettingsView.vue`、`NewTask.vue` |
| 抽屉与浮窗 | `frontend/src/components/TaskDrawer.vue`、`frontend/src/components/ProgressWindow.vue`、`frontend/src/styles/windows.css` |

---

## v2.5.0 · 课程进度页与学习任务二级菜单

> 承接上一轮「界面重做」。本轮仍只动前端表现层与导航：后端接口、数据库 Schema、
> `store.ts` / `api.ts` / `types.ts` / `format.ts` / `mission.ts` / `live.ts` 的既有导出全部沿用，
> 旧数据无需迁移。改动动机来自实机截图：学习任务页把「5 格数字 + 实时任务 + 最近结果 + 课程网格」
> 塞进同一张 420px 宽的卡片，同一行里「已完成」既是任务状态又是任务点进度的开头，读起来是一团。

### 一、新增「课程进度」主页面

- **为什么单独成页**：用户关心的是「哪门课还有多少任务点没学」，这件事跨账号、跨课程、按任务点
  计数，和「这一轮任务跑得怎么样」是两个问题。混在任务卡里时只能看到当前展开的账号，
  需要滚动六个卡片逐个数。新页把「账号 × 课程 × 平台任务点」一次性摊平。
- 路由 `#/progress`（`frontend/src/views/ProgressView.vue` **新增**），导航放在「工作台」组
  「工作总览」与「学习任务」之间，图标 `ChartColumn`。
- **页头摘要**（`.progress-summary`）：左侧 `平台任务点进度` + 大号 `已完成 / 总数`
  （`94 / 432`）+ 一句 `N 个账号 · N 门课程 · N 个任务点待完成 · N 门正在执行`；
  中间整体完成度进度条 + 百分比；右侧三格事实条（正在执行 / 有未完成 / 剩余任务点）。
- **筛选**：关键词匹配账号标签、手机号、课程名；范围下拉「全部课程 / 执行中 / 有未完成 / 已完成」，
  右侧显示命中课程数。
- **按账号分组**：每个账号一段（`.progress-account`），段头是头像 + 账号名 + `手机号 · N 门课程`
  + 状态徽标（正在执行 / 已暂停 / 就绪 / 已停用 / 正在同步）+ 该账号的 `已完成 / 总数 百分比`；
  段内是四列表格「课程 / 平台任务点 / 本轮任务 / 完成度」，每门课一行。
- **课程行四列语义**（这是本轮修掉的核心问题）：
  - 第一列课程名 + `作者 · 缓存 MM/DD HH:mm`；
  - 第二列只放数字 `已完成 / 总数` 与一行 `待完成 N`，不再输出「已完成 5 / 24，待完成 19」整句——
    因为第三列状态徽标本身就写着「已完成」「进行中」，两句「已完成」并排必然误读；
  - 第三列本轮任务：状态徽标 + 功能名（课程任务点 / 独立作业 / 独立考试）+ `X / Y 项` + 「详情」，
    点击复用既有任务详情抽屉；没有任务时按课程开放状态说「还没有执行过」或「课程已关闭」；
  - 第四列任务点进度条 + 百分比。
- 新增 `frontend/src/course.ts`（**新增**，被进度页与学习任务页共用）：
  `courseKey(accountId, course)`（`[accountId, course_id, class_id, cpi].join(":")`，与 `store.ts`
  里 `selectedCourses` 的 key 口径一致）、`taskForCourse(workspace, course)`（先找执行中的任务，
  再找任意历史任务，最后回落到 `recent`，同 `course_id` + `class_id`）、
  `courseRows(workspaces)` 把工作区展平成 `CourseRow[]`。此前 `AccountWorkspace.vue` 里有一份
  同样的三级回退实现，两处口径容易分叉，现在只有一份。

### 二、学习任务页改为竖向二级菜单

- **左侧账号竖列**（`nav.account-menu`，`aria-label="账号列表"`）：每行是「勾选框 + 头像 + 账号名
  + `N 门 · fn / all 任务点` + 执行状态小圆点」，选中行 `.chosen` 加墨蓝底与左侧 2px 竖条；
  列宽 238px 并 `position: sticky` 跟随滚动。标题即各账号，用户不必再从卡片标题里找账号。
- **右侧只渲染选中账号的详情**：账号头（头像 / 账号名 / 手机号与登录状态 / 状态徽标 /
  创建任务·暂停·继续·停止·学习通·同步）+ 五格数字 + 实时任务卡 + 最近结果 + 课程表。
  一次只展开一个账号，纵向信息密度反而更高。
- **课程表从卡片网格改成行式表格**：`.course-row-head` 四列「课程 / 平台任务点 / 本轮任务 / 完成度」
  + `article.workspace-course` 四列 `minmax(0,1.5fr) 132px minmax(0,1.15fr) 168px`。
  同一门课以前是一小块卡片，里面并列「课程名 / 作者 / 状态 / 功能 / 本轮 X / Y 项 / 查看」六段，
  现在是四个对齐的列位。
- **「已完成」撞词修法**：新增 `missionNumbers(course)` 只返回 `{all, fn, pending, percent}`，
  模板里第二列显示 `fn / all` 与 `待完成 N`，状态文字只出现在第三列的状态徽标里。
- **删掉「紧凑展开 / 卡片展开」**：二级菜单已经固定为「竖列 + 单账号详情」，
  原来的 268px 紧凑布局没有对应形态，`compact` ref、`toggleLayout()` 与 localStorage 键
  `account-layout` 一并删除（旧键残留不会报错，只是不再读取）。
- 1080px 以下：`.account-workspaces` 转单列、`.account-menu` 变横向可滚动条、
  课程表隐藏表头并折成两行（课程名 + 完成度在上，任务点与任务在下）。

### 三、验证

- `npm run build` 通过：`index.html` 0.49 kB、`index-*.css` 76 kB（gzip 12 kB）、
  `index-*.js` 245 kB（gzip 86 kB）。`npm test` 7 files / 47 tests 通过（逻辑模块未改）。
- `tools/vue_check.py` 从 54 项扩到 **57 项全部通过**：
  - 三视口页面清单加「课程进度」（1920 / 1440 / 390 各一张截图 + 无横向溢出断言）；
  - 学习任务段落改写为二级菜单断言：`.account-menu-item` 6 个、`.workspace-account` 只 1 个、
    `.workspace-course` 随选中账号变 2 → 4 条、选中行 `.chosen .pick-copy b` 文本为「账号 03」、
    搜索「账号 02」后菜单只剩 1 项、切页往返后勾选数与选中行都保留；
  - 删掉旧的「紧凑展开」与 `.account-workspaces.compact` 断言，改断言 `.account-menu-item.chosen`
    只有 1 个，截图改名 `desktop-account-menu.png`。
- 截图产物：`docs/vue-validation/{wide,desktop,mobile}-课程进度.png`、`desktop-account-menu.png`。

### 改动文件（课程进度页与二级菜单，摘要）

| 领域 | 文件 |
|---|---|
| 新增页面 | `frontend/src/views/ProgressView.vue` **新增** |
| 共用口径 | `frontend/src/course.ts` **新增** |
| 学习任务页 | `frontend/src/components/AccountWorkspace.vue`（二级菜单重写） |
| 导航与骨架 | `frontend/src/router.ts`、`frontend/src/App.vue`、`frontend/src/types.ts`（`View` 加 `progress`） |
| 验收 | `tools/vue_check.py`（页面清单 + 学习任务段落断言改写） |

---


## v2.5.0 · 界面重做

> 本轮只改前端表现层：数据层（`store.ts` / `api.ts` / `types.ts` / `format.ts` / `overview.ts` /
> `mission.ts` / `live.ts` / `windows/*`）与后端接口、数据库 Schema 全部未动，旧数据无需迁移。
> 目标是让界面承担「多账号 + 多任务 + 长时间运行」的实际信息密度，而不是把每块内容都做成等大的卡片。

### 一、视觉体系重建

- **样式拆成四层**：`frontend/src/style.css` 从 4698 行（v2.3 之后又叠了 T9/T14 若干段）收缩为
  四行 `@import`，实际样式落在 `frontend/src/styles/`：
  - `tokens.css`：冷灰纸面 `--paper #edf0f3` + 仪器墨蓝 `--navy #123a5e` + 交通灯语义色
    （`--ok #1a7a52` / `--warn #96620f` / `--danger #b23a2f` / `--info #2a5f9e`）；
    字体三个角色（正文 Microsoft YaHei UI、数字 Bahnschrift、等宽 Consolas）；
    并把 v2.3 的旧变量名（`--fg/--fg-muted/--bg/--card/--accent/--border` 等）映射到新 token，
    模板里的内联 SVG 因此不需要改。
  - `base.css`：按钮（28px 高、4px 圆角）、表单（30px 高、focus 环）、`.status/.pill/.tag` 胶囊
    （12 种任务状态映射到绿/蓝/黄/红/灰）、进度条、`.tabs`、`.filterbar`、`.pagination`、
    `.section-heading`、`.avatar`、`.metrics`、`.panel`、`.overlay/.modal`、`.toast`、`details.advanced`。
  - `shell.css`：`.shell` 网格（侧栏 216px + 内容）、白底侧栏、52px 顶栏、`.page-content`；
    断点 1080px（侧栏折成横向条）与 760px（隐藏计数、单列表单、全屏弹窗）。
  - `windows.css`：进度 / 逐题 / 告警三个浮层小窗的固定定位、最小化条与列表行。
- **顶栏承载页面身份**：删除「工作空间 / 页名」面包屑与 40px 巨标题，标题与一句说明移入顶栏
  `.top-title`（h1 15px），右侧依次是新建学习任务、账号/课程/运行中三项计数、浮层开关、刷新。
  页面层级改由「区块标题 + 行」承担，不再靠字号制造层级。

### 二、六个页面

- **工作总览**：删掉四张等大指标卡、环形仪表、三条阶段比例条与三段重复叙述（它们都在说同一件事），
  改为「续跑提示条 → 单块执行摘要（本轮已确认 / 总数 + 进度条 + 三枚阶段 chip）→ 调度队列表格
  （课程与任务 / 状态 / 说明 / 进度 / 创建，整行可点开任务）→ 正在执行的账号两卡（平台任务点缓存、
  已确认进度、媒体行、暂停/停止）→ 最近完成四行」。
- **学习任务**：六张账号卡两列（420px 起），卡内分四段：账号头（勾选 / 头像 / 名称 / 状态 / 同步）、
  四格数字（课程 / 平台任务点 / 执行排队 / 需处理）、绿色实时卡（进度、答题与提交、媒体行）、
  课程网格（勾选态整块变墨蓝淡底）与底部操作行（创建任务 / 暂停 / 继续 / 停止 / 学习通 / 缓存时间）。
  `.compact` 模式改为左 268px 头部（两行 grid）+ 右侧内容的左右分栏。
- **账号与课程**：从大卡片改为「账号 / 课程 / 登录 / 操作」四列行式表；同一事实只说一次
  （课程列只说同步结果，登录列只说登录缓存）；「登录状态与缓存」从大胶囊折叠改成一行细链接。
- **已完成**：五列表格（结果 / 课程与任务 / 逐题概要 / 耗时与时间 / 详情），逐题概要与考试信息
  作为展开行挂在第二列下方；窄屏时改为上下堆叠。
- **答题缓存**：三列统计（缓存题目 / 命中次数 / 命中率）+ 四列行（题型 / 题干 / 答案 / 删除）。
  `lookups = 0` 时命中率显示「—」而不是 0%——后端 `hit_rate = hits / lookups`，0 次查询必然算出 0%，
  显示 0% 会被误读成「缓存完全没用」。
- **偏好设置**：168px 侧栏 6 个分组 + 面板（参数两列网格、布尔项走开关行）+ 底部保存栏 +
  「配置备份与迁移」折叠。
- **新建任务向导 / 任务详情抽屉 / 三个浮层小窗 / 迷你监控**：步骤条、课程与考试列表、逐题卡、
  事件列表全部重排；逐题卡默认收起选项（`展开题干与选项`），避免一屏只看得到 4 题。

### 三、修掉的真实缺陷

- **`RouterView` 上的 `@select` 会透传**：`App.vue` 原来写 `<RouterView @select="selected = $event" />`，
  监听器被透传到页面组件，`$event` 是原生 `Event` 而不是 `Task`，任务抽屉会以空任务挂载；
  `ModalShell` 给 `.workspace/.sidebar` 加 `inert` 后子模板读 `task.course_name` 抛错，
  渲染不出 DOM 又不卸载，整页点击被拦截。改为 `v-slot="{ Component }"` + `<component :is>` 显式绑定，
  并加 `pick(task)` 守卫只接受带 `id` 的任务。
- **`ModalShell` 的 inert / overflow 锁改为引用计数**（模块级 `locks`），多弹窗叠加或任一实例异常卸载
  都不会把整页锁死；改用 `?.setAttribute` 避免 `.workspace` 缺失时抛错。
- **迷你窗**：`#/mini` 路由不再套侧栏与顶栏（Electron 以 340×220 无框窗加载，套壳会挤成残片）；
  已用时改用 `live.ts` 的 `elapsedSeconds`（会优先用 `task.live.elapsed_seconds`），
  修掉此前显示的 `497823:05:24`。
- **总览队列进度**：`/api/overview` 的 `stats.work` 只回传 `units` 与 `sealed`，不带汇总数字，
  `overview.ts` 的 `summarizeWork` 改为按 `units` 的 status 现算 completed/total/failed/blocked，
  队列不再显示 `0/—`。
- 390px 宽下导航条从三行收到两行（只留品牌图标 + 更紧凑的导航项）；`select` 不再在工具条里撑满整行；
  账号页/缓存页的图标按钮补齐描边，不再像空按钮。

### 四、验证

- `frontend`：`npm run build` 通过（`vue-tsc --noEmit` + `vite build`，产物约 236 kB JS / 70 kB CSS）；
  `npm test` 7 files / 47 tests 通过（逻辑模块未改，测试未动）。
- `tools/vue_check.py`：断言随新结构同步（`.execution-account` 由「固定 520px」改为「两卡等高且
  240–560px」、`.workspace-account` 由「等高」改为「等宽」），共 54 项全部通过，
  产物截图与报告写到 `docs/vue-validation/`（1920 / 1440 / 390 三视口 × 六页 + 向导、抽屉、
  考试、续跑、浮窗、迷你窗）。

### 改动文件（界面重做，摘要）

| 领域 | 文件 |
|---|---|
| 样式 | `frontend/src/style.css`（改为 `@import` 入口）、`frontend/src/styles/{tokens,base,shell,windows}.css` **新增** |
| 骨架 | `frontend/src/App.vue`（顶栏 / 迷你窗路由 / `pick` 守卫） |
| 页面 | `frontend/src/components/{OverviewDashboard,AccountWorkspace,AccountsView,TaskList,CompletedView,BankView,SettingsView}.vue` |
| 浮层与弹窗 | `frontend/src/components/{NewTask,TaskDrawer,ModalShell,ProgressWindow,AnswerFeedWindow,AlertWindow}.vue`、`frontend/src/views/MiniView.vue` |
| 逻辑 | `frontend/src/overview.ts`（`summarizeWork` 按 units 现算） |
| 验收 | `tools/vue_check.py`（两处断言按新布局改写，其余文案断言保持） |
| 文档 | `docs/architecture.md`「界面分区与布局」章节重写 |

---


## v2.4.0
> 本版是**工程质量版**：CLI 移植遗留清理（配置单源 / 状态机 / N+1 / 存储与日志通道）、
> 页面按实际信息重排（总览真值 + 调度队列 + 服务端筛选）、日志系统完善（单通道结构化）、
> Electron 桌面壳双端可用（多实例小窗注册表）。无破坏性 API 变更；数据库 Schema 不变，
> 旧数据全部兼容，无需迁移。

### 一、CLI 移植遗留重构（worker 公共基座 + 配置单源 + 状态机）

- **worker 公共基座**（`worker/common.py` 新增）：`build_base_config()` 统一四类 runner
  （视频 / 会话同步 / 目录 / 课程）的配置组装，`session.rotate_ua=False` 必须保留的隐式约定
  显式化；`terminate_gracefully()` 阶梯终止（taskkill 无 /F → CTRL_BREAK → kill）替代各处
  手写的进程收尾；`EventSink` 失败上限 3 次 → `StopRequested`，防止日志通道坏死后无限重试。
- **配置单源**（`courseark/config.py` 重写）：纯内存 schema，删除 `load()` / `save()` /
  `_config_path()` 与 YAML 依赖——CLI 不再读写磁盘配置文件，一切以 API 传入为准；
  `set_defaults` → `_normalize_config` 统一钳制与枚举校验；删除 `account.phone/password` 与
  `advanced.log_level/log_file` 死键；`video.max_workers` 默认 8。
- **状态机观察模式**（`app/task_model.py`）：`TRANSITIONS` 扩表覆盖中间态直达终态的合法迁移；
  `_EVENT_HANDLERS` 查表化 16 类事件；`_guard_status` 对非法迁移仅告警（
  `TASK_STATE_GUARD_STRICT=1` 可切严格模式，为后续收紧预留）；`_SLOT_EXEMPT_STATUSES`
  修复暂停任务占槽导致的调度饿死。
- **N+1 查询消灭**（`app/database.py` / `app/main.py`）：新增 `work_plans_batch` /
  `events_after_batch`（ROW_NUMBER 窗口取每任务最新）/ `answers_batch` 批量方法；任务列表、
  待续跑单元、逐题明细四处端点改批量预取——120 任务压测下列表页 SQL 从 142 条降到 4 条。
- **存储加固**（`app/database.py`）：`add_event` 缓冲（8 条或 2 秒）+ `executemany` 批量落库；
  超长 payload 截断（>4000 字符）；任务状态 CAS 更新（`COALESCE` 防覆盖）；仪表盘统计补齐
  12 种任务状态口径；设置深合并丢弃坏节点、导出脱敏（`REDACTED_PLACEHOLDER`）、
  `api_key: null` 显式清除；SSE 游标改为预分配 `_next_event_id()`（表 MAX 与缓冲尾取大 +1），
  消除并发下的事件 id 回退。
- **事件保留策略**（`tests/test_events_prune.py` 14 用例锁定）：任务事件按量保留清理；
  SSE 断线增量重连（`Last-Event-ID` 游标）；`worker_exit` / `worker_crash` 可见化。

### 二、页面按实际信息重排（前端接真值）

- **总览接 `/api/overview`**（新端点）：账号/任务计数、今日完成、调度队列（最多 60 条，
  含队列原因推断）、题库命中统计、最近事件一次取全；总览指标卡从「估算值」改为真实聚合，
  新增「调度队列」区块展示排队中的任务及原因。
- **已完成页服务端筛选**：状态筛选从客户端过滤改为 `GET /api/history?status=…`（上限 200），
  大任务量下不再整页拉取；行内备注提供回退展示。
- **答题缓存页接真值**：`/question-bank/stats?days=30` 三卡（总量 / 命中 / 命中率）替换静态
  占位；增删后自动刷新。
- **账号页补真实状态**：同步时间 `last_sync_at` 防字符串直显、会话最近结果、账号卡第 5 格
  成功计数；任务列表显示批次号（`run_id` 前 8 位短码）。
- **任务详情增强**：日志检索分页（关键词 / 级别 / 游标加载更多）、逐题明细补显（旧版本任务
  给出未记录说明）、参数结构化表格、续跑链 chips（断点续跑的来源/去向一目了然）。
- **vue-router@4 迁移**：手写 hash 路由改 `createWebHashHistory`（URL 形态不变，锚点零改动）；
  `/mini` 独立懒加载 chunk。

### 三、日志系统完善（单通道结构化）

- CLI 18 个文件的 `loguru` 直接调用全部改经 `core.runtime` 单通道：
  `_ModuleLogger` → `emit("log", …, stage="log")` 结构化事件，前端「诊断日志」按
  级别 / 关键词检索、分页加载。
- 死代码清理：`parse_index_list` / `clear_console` / `CookieExpiredException` /
  `VideoException` / `PauseAwareSleep` / 三处未用 `run()`；`tiku` 死分支全删
  （answer mode 只剩 `ai` / `manual`）；`TaskProgress.record_exam_result` 收敛为 6 参。
- 事件呈现重写（`app/presentation.py`）：`LOG_CATEGORIES`（关键词→分类）+
  `EVENT_CATEGORIES` + `HIDDEN_EVENTS`（`log` / `task_progress` / `media_progress` /
  `worker_exit` 不再进活动流），`describe()` 纯叙事驱动。

### 四、Electron 桌面壳：双端可用 + 多实例小窗

- **通用多窗注册表**（`desktop/src/main.cjs`）：`windows:open(route, preset)` /
  `windows:close(route)` IPC——渲染进程可按前端 hash 片段开通任意小窗；内置
  `WINDOW_PRESETS`（迷你监控保留 v2.2.4 形态）+ 未知 route 的 `FALLBACK_PRESET`；
  渲染端仅可覆盖白名单 8 字段（title / 宽高 / min / frame / alwaysOnTop / skipTaskbar），
  尺寸钳制下限防 0 尺寸窗口；同 route 单实例复用，关闭=隐藏（可随时复现）。
- **preload 桥扩展**：`coursearkDesktop.openWindow(route, preset)` / `closeWindow(route)`；
  前端 `desktop.ts` 对应封装，浏览器端静默降级（返回 false，不报错）。
- **迷你监控小窗**：`/#/mini` 紧凑视图（当前任务 / 进度 / 已用时，2.5s 自刷新），
  学习任务页「浮出迷你监控」按钮直达；无边框置顶、不占任务栏。
- **语义修正**：`window-all-closed` 仅主窗销毁才退出（子窗隐藏不算退出信号）；
  `before-quit` 连带销毁注册表全部子窗并停后端；`second-instance` 聚焦主窗与全部可见子窗。
- 推迟至 v2.4.1：dev 模式接 Vite dev server 热更新、托盘图标与崩溃自动恢复。

### 改动文件（v2.4.0，摘要）

| 领域 | 文件 |
|---|---|
| worker | `worker/common.py` **新增**（build_base_config / terminate_gracefully / EventSink）；四 runner 接入 |
| CLI | `courseark/config.py` 重写（纯内存 schema）；18 文件日志改单通道；死代码删除 |
| 后端 | `app/database.py`（批量方法 / 事件缓冲 / CAS / SSE 游标）、`app/main.py`（`/api/overview` 新端点 / 批量预取）、`app/task_model.py`（状态机查表）、`app/presentation.py`（呈现重写） |
| 前端 | `frontend/src/overview.ts` **新增**；store / App / 总览 / 已完成 / 题库 / 账号 / 任务列表 / 任务详情接真值；`frontend/src/router.ts` **新增**（vue-router@4）；`frontend/src/windows/manager.ts` **新增**（多实例小窗窗口管理）；`views/MiniView.vue` **新增** |
| 桌面 | `desktop/src/main.cjs`（多窗注册表 / IPC / 生命周期语义）、`preload.cjs`（openWindow / closeWindow） |
| 测试 | `tests/test_state_machine.py`(15) / `test_nplus1.py` / `test_database_extra.py`(22) / `test_events_prune.py`(14)；`frontend` vitest 47（含 window.test.ts 7）；全量 pytest 539 |

### 兼容性与迁移（v2.4.0）

- **无破坏性变更**：API 端点只增不改（`/api/overview` 新增；既有端点响应字段只增不减）；
  数据库 Schema 版本不变（`SCHEMA_VERSION = 1`），旧数据无需迁移。
- CLI 不再读写磁盘配置文件（`旧版引擎` 删除 YAML 配置加载）——此前直接编辑 CLI 配置文件的
  用法失效，一切配置从应用「偏好设置」下发；`account.phone/password`、
  `advanced.log_level/log_file` 死键被忽略。
- Electron 小窗 API（`windows:open`）仅桌面端可用；网页端调用 `desktop.ts` 封装会静默降级，
  无需特性检测。
- 数据目录与安装方式见文末通用说明（仍适用）。

---

## v2.3.0

> 本版做两件事：**删掉一整套「通知」子系统**（它一直在重复任务事件里的信息，却要求用户再去一个
> 独立页面处理一遍），以及**按单一职责重做界面分区与布局**——总览只讲状态，学习任务只管课程与任务，
> 账号页只管账号与登录。这是一个**破坏性变更**：`/api/notifications*` 三个端点、`notifications`
> 数据表与 `notification` 设置组被移除，旧配置里该组会被自动丢弃（不影响其余设置）。

### 一、移除：通知子系统（站内问题中心 + 外部推送）

- 现象：同一个失败原因会同时出现在三处——任务详情的事件、总览的「待处理通知」、顶栏铃铛的
  未读计数。用户点进「问题中心」看到的是一条条已经读过的事件副本，还要手动「标记已处理」。
- 判断：这是**信息重复而不是功能**。失败与告警已经作为任务事件落库（`sync_failed` /
  `task_failed` / `login_failed` / `interrupted` …），`presentation.describe` 已能归类并给出
  处置建议，前端在任务详情「诊断日志」与总览指标里直接消费即可。
- 删除范围（后端）：`app/notifications.py` 整个文件（`classify()` 关键词表与
  `NotificationCenter`）；`app/database.py` 的 `notifications` 表、两个索引与 7 个方法
  （`repair_notification_labels` / `upsert_notification` / `list_notifications` /
  `count_notifications` / `notification_counts_by_level` / `mark_notifications_read` /
  `clear_notifications`）；`app/main.py` 的三个 `/api/notifications*` 端点、`_notification_view`
  与总览返回体的 `problems` 字段；`app/task_manager.py` 与 `app/sync_service.py` 里的
  `NotificationCenter` 引用；`app/settings.py` 的整个 `notification` 组
  （`enabled` / `server_chan` / `bark` / `telegram`）——`SECRET_PATHS` 现在只剩 `llm.api_key`。
- 删除范围（CLI 与 Worker）：`courseark/utils/notification.py`（ServerChan / Bark / Telegram
  推送）、`courseark/config.py` 的 `notification` 组、`worker/runner.py`、
  `worker/sync_runner.py`、`worker/session_runner.py`、`worker/catalog_runner.py` 里注入给 CLI
  的 `"notification": {"enabled": False}`。
- 删除范围（前端）：`NoticeBar.vue`（顶栏铃铛与站内通知栏）、`ProblemsView.vue`（问题中心页）、
  `store.ts` 的 `problems` / `unreadProblems` 与第四个 `GET /notifications` 请求（刷新从 4 个请求
  降到 3 个）、`types.ts` 的 `Problem` 接口与 `View` 的 `"problems"`、`SettingsView.vue` 的
  「通知提醒」页签与全部 `notification.*` 字段。
- 替代方案：`app/presentation.py` 重写——保留 `CATEGORIES` / `ACTIONS`，新增
  `LOG_CATEGORIES`（关键词→分类，先按关键词细化再回退事件映射，避免「登录凭据无效」被归成
  `task` 而不是 `login`）、`EVENT_CATEGORIES`、`HIDDEN_EVENTS`（`log` / `task_progress` /
  `media_progress` / `worker_exit`）与 `_categorize()`，`describe()` 的 `visible` 由事件类型与
  级别推导。总览第 4 张指标卡从「站内待处理通知」改为「待处理内容」，取
  `progress.failed + progress.blocked`。
- 迁移：无需迁移数据。旧 `settings` 里的 `notification` 组在读取时被 `normalize()` 丢弃；
  已存在的 `notifications` 表不会再被读写（新库不再创建它），不影响其它表。

### 二、重做：界面分区与布局（单一职责）

导航从 7 项减到 6 项，并按职责分成三组（工作台：工作总览 / 学习任务；档案：账号与课程 /
已完成 / 答题缓存；系统：偏好设置）。侧栏底部原「状态点 + 一句话」改为**引擎心跳**：后台服务
运行状态、运行中/暂停任务数、端口号，把原先藏在浮层里的信息变成常驻的一行。

- **统一口径**：新增 `frontend/src/stats.ts` 的 `workspaceStats(workspaces, tasks)`，顶栏
  `.top-stats`（账号 / 课程 / 运行中）、总览指标卡、学习任务页三处取同一份聚合数字。此前
  「总览说 2 门课程、学习任务页列出 18 门」的口径冲突由此消除——`courses` 现在按
  `workspaces.reduce((n, w) => n + w.courses.length, 0)` 计算，与学习任务页列出的课程条数一致。
- **学习任务页去掉卡内滚动**：`.workspace-account` 不再写死 `height:620px` / `overflow:hidden`，
  `.workspace-courses` 不再 `max-height:370px; overflow:auto`；改为 `.account-workspaces`
  的 `grid-auto-rows:1fr` 让同一行卡片等高、内容自然撑开。参考的三个同类项目里没有一个把
  滚动条塞进卡片内部。
- **进度小窗默认最小化**：`ProgressWindow.vue` 的 `minimized` 初值改为 `true`，任务开始时只留
  一条标题栏贴在右下角（任务结束后下一轮重新显示、仍是最小化），配合 `.page-content` 底部
  预留 `132px`，不再长期压住第二列卡片。展开仍可看到当前动作、已用时与预计剩余。
- **账号页只管账号**：账号卡只保留身份（头像 / 备注 / 学号 / 启用状态）、已同步课程数与
  「查看课程」（弹窗）、同步与打开学习通、编辑与删除、`<details>登录状态与缓存`。课程列表与
  任务列表不再在账号页重复出现（那是学习任务页的职责）。
- **总览补「最近完成」**：在运行中任务之外补一段 `.overview-recent`，按终态任务取最近 6 条，
  显示课程、结果与进度，点击直接打开任务详情；空态给出「去创建任务」。
- **空态成对化**：`AccountsView.vue` 的两处裸文案空态（无账号、账号无课程）改为标题 + 说明 +
  动作按钮。
- 清理通知遗留的死规则：`.notification-dot`、`.nav-count`、`.problem-card` / `.problem-icon` /
  `.problem-list` / `.problem-tags` / `.problem-actions` 全部删除（`Select-String` 复核 0 命中）。
- 验收锚点全部保留：`.execution-account`（含总览卡的 520px 等高约束）、`.execution-course`、
  `.media-live li`、`.execution-dashboard`、`.progress-window`、`.workspace-account`（同行等高）、
  `.workspace-course`（种子下 18 条）、`.resume-banner` / `.resume-action` / `.resume-dismiss`、
  `.completed-row`、`.task-row` 等类名与语义均未改动。

### 改动文件（v2.3.0）

| 文件 | 改动 |
|---|---|
| `app/notifications.py` | **删除**（关键词分类表与 `NotificationCenter` 整体移除） |
| `app/database.py` | 删 `notifications` 表、两个索引与 7 个通知方法 |
| `app/main.py` | 删 3 个 `/api/notifications*` 端点与 `_notification_view`；总览返回体去掉 `problems`；启动自动同步失败改为写 `sync_failed` 事件 |
| `app/presentation.py` | 全文重写：`LOG_CATEGORIES` / `EVENT_CATEGORIES` / `HIDDEN_EVENTS` / `_categorize()`，`describe()` 改为纯叙事驱动 |
| `app/settings.py` | 删 `notification` 组与对应 `_SOURCE_MAPPING`；`SECRET_PATHS` 只剩 `llm.api_key` |
| `app/task_manager.py`、`app/sync_service.py` | 去掉 `NotificationCenter` 引用，失败只写事件 |
| `courseark/utils/notification.py` | **删除**（外部推送整体移除） |
| `courseark/config.py` | 删 `notification` 配置组 |
| `worker/runner.py`、`worker/sync_runner.py`、`worker/session_runner.py`、`worker/catalog_runner.py` | 删注入的 `"notification": {"enabled": False}` |
| `frontend/src/components/NoticeBar.vue`、`ProblemsView.vue` | **删除** |
| `frontend/src/App.vue` | 导航 7→6 项并按三组分区；侧栏引擎心跳；顶栏 `.top-stats` 统一口径；删 `.eyebrow`；6 条页副标题按单一职责重写 |
| `frontend/src/stats.ts` | **新增** `workspaceStats()`，三处共用聚合数字 |
| `frontend/src/store.ts` | 删 `problems` / `unreadProblems` 与 `/notifications` 请求（刷新 4→3 个请求） |
| `frontend/src/types.ts` | 删 `Problem` 接口与 `View` 的 `"problems"` |
| `frontend/src/components/OverviewDashboard.vue` | 第 4 张指标卡改「待处理内容」；新增「最近完成」区块 |
| `frontend/src/components/AccountsView.vue` | 空态成对化；只保留账号职责 |
| `frontend/src/components/ProgressWindow.vue` | 默认最小化 |
| `frontend/src/components/SettingsView.vue` | 删「通知提醒」页签与全部 `notification.*` 字段 |
| `frontend/src/style.css` | `.nav-group` 分组、`.engine` 心跳、`.top-stats`、`.recent-row`；去掉账号卡死高度与卡内滚动；`.page-content` 底部预留 132px；删通知遗留死规则 |
| `tools/vue_check.py` | 删站内通知栏与问题中心分页验收；导航遍历列表改为 6 项；进度小窗验收改为「默认最小化 → 展开 → 收回」 |
| `tools/ui_check.py`、`tools/smoke_test.py` | 删通知种子与「8.6 问题中心」冒烟段 |
| `tests/` | 通知相关测试删除或改写为事件断言；新增 `tests/test_narrative_and_settings.py` |
| `docs/architecture.md`、`README.md`、`docs/layout-research.md` | 同步更新；新增布局调研文档 |

### 兼容性与迁移（v2.3.0）

- **破坏性**：`/api/notifications*` 三个端点与 `notification` 设置组已不存在，直接调用会 404；
  旧的 `notification` 配置在读取时被丢弃，其余设置不受影响。
- 数据库：新库不再创建 `notifications` 表；旧库里已存在的该表不再被读写，**不需要迁移**，
  也可手动 `DROP TABLE notifications` 释放空间。
- 任务数据、答题缓存、已完成记录、界面偏好（`ui.dismissed_resume_tasks` /
  `ui.completed_page_size`）均保持原格式，无需迁移。
- 数据目录与安装方式见文末通用说明（仍适用）。

---

## v2.2.4

> 相对 v2.2.3 的**纯前端修复版**：后端无任何改动，不新增端点、不改协议、不改数据格式。

本版修两处前端正确性问题，并把对应的浏览器验收补上：

### 一、修复：提示条（toast）计时器泄漏，新提示被提前清除

- 现象：连续出现两条提示时，**后出现的提示会被前一条的计时器提前清掉**，
  表现是提示一闪而过或干脆不显示。
- 根因：`frontend/src/App.vue` 的 `watch(() => state.toast)` 每次提示变更都新建一个
  **未登记**的 `setTimeout`，旧计时器到点后清掉的是**新**提示。
- 修复：改为 `let toastTimer`，重建前先 `clearTimeout(toastTimer)`，并在 `onUnmounted` 中清理。

### 二、修复：「已完成」页状态筛选的正确性与空状态

`frontend/src/components/CompletedView.vue`：

- 状态筛选时按接口上限 **100** 取最新一批，再在本地过滤
  （新增 `requestLimit` / `requestOffset` computed），避免「只过滤当前一页」造成的误导；
- 状态筛选时隐藏分页（`paginable`）；
- 结果被 100 条上限截断时给出 `.completed-scope` 提示条；
- 空状态按 `hasFilters` 区分两种语义：
  「筛选无结果」→ 按钮「清空筛选条件」；
  「确实还没有数据」→ 按钮「去新建学习任务」。

### 三、浏览器验收断言扩充

`tools/vue_check.py` 新增「不再提醒」持久化与「已完成」页筛选/分页/搜索断言，
浏览器验收从 **51 项增至 59 项**。

### 改动文件（v2.2.4）

| 文件 | 改动 |
|---|---|
| `frontend/src/App.vue` | 提示条计时器改为 `toastTimer` + `clearTimeout` 重建 + `onUnmounted` 清理 |
| `frontend/src/components/CompletedView.vue` | 状态筛选按 100 条上限取批后本地过滤、状态筛选隐藏分页、`.completed-scope` 截断提示、`hasFilters` 空状态分流 |
| `tools/vue_check.py` | 新增「不再提醒」持久化与「已完成」页筛选/分页/搜索断言（51 → 59 项） |

### 兼容性与迁移（v2.2.4）

- 纯前端修复，后端与数据格式不变；数据目录与安装方式见文末通用说明（仍适用）。
- 无需迁移任何配置或任务数据。

---

## v2.2.3

> 本版回答三件事：**「已完成」到底做了什么、要能看得见」**、**「完成的记录要有一个专门的地方集中看」**、
> **「不想再被同一条提醒打扰」**，并按「简约白黑大圆角」重做了整套界面。

### 一、修复：独立考试显示「已完成」，但看不到任何具体信息

#### 问题

任务列表显示该场考试「已完成」，但点进任务详情，逐题明细是空的、统计全是 0：

```text
questions: 0   llm_calls: 0   submit_ok: 0
work.units: { "exam:11021171": { status: "succeeded" } }
事件流: work_plan → work_result → task_progress → task_succeeded（没有一条 answer_result）
```

#### 根因

`courseark/execution/exam_page.py` 的「已交卷」分支：打开答题页时若平台已经显示交卷成功
（上一次运行已交、或用户自己在浏览器里交了），程序会**直接判定完成并返回**——
这是对的（不该重复交卷），但它只 emit 了一句「该场考试已交卷完成」+ `status=succeeded`，
既没有逐题明细，也没有说明「为什么没有明细」，于是用户看到的就是一个空洞的「已完成」。

#### 修复

1. **把原因写进事件**：该分支现在 emit `work_result`（带 `already_done: true` 与
   `detail`）与 `exam_stats{already_done:1, questions:0, note}`，
   文案是「平台显示该场考试已交卷（可能由上一次运行或你在浏览器里手动交卷完成）；
   考试结束后平台不再提供逐题回顾，因此这场考试没有可展示的逐题明细。」
2. **事件叙述可读**：`app/presentation.py` 对带 `already_done` 的 `work_result`
   输出标题「此前已完成」+ 原因详情，不再只显示一句「已确认完成」。
3. **历史任务同样可解释**（关键）：早于本次修复完成的考试任务没有 `already_done` 标记，
   因此 `GET /api/completed` 的 `outcome.reason` 增加了回退链：
   `task.error` → 考试已交卷说明 → `_answers_note` 的逐题解释。
   用真实数据目录复核，三条历史「已完成」考试任务的 reason 现在都是
   「考试已交卷，但平台在考后不提供逐题回顾，本场考试没有可展示的逐题明细。」
4. **`GET /api/tasks/{id}` 新增 `answers_note`**：明细为空时给出可读解释，覆盖三种情况——
   旧版本任务（`stats.questions>0` 但无事件）、考试任务（考后无逐题回顾）、
   纯视频任务（完成时没有产生逐题作答）。有明细时为 `""`。

> 诚实性说明：考后平台不提供逐题回顾是平台行为，不是程序缺陷；本版做的是
> **把这件事明确写出来**，而不是继续显示一个没有解释的「已完成」。

### 二、新增：「已完成」专页

#### 后端 `GET /api/completed`

```text
GET /api/completed?feature=&account_id=&q=&since=&until=&limit=30&offset=0
→ { "total": int, "items": [CompletedTask] }
```

- `status` 固定为 `succeeded,failed,stopped,interrupted`（已结束的任务）；
- 每条任务在既有任务视图之上追加：
  - `answers_summary`：逐题汇总（answered/skipped/total/ai/cache/random/failed/submit_ok/submit_fail）；
  - `answers_count`：实际记录的逐题条数；
  - `duration_seconds`：`finished_at - started_at`（缺一为 `null`）；
  - `outcome{status, reason}`：结果与**可读原因**（见上一节的回退链）；
  - `exam{title, exam_id, url, already_done, detail} | null`：考试任务才有，
    `url` 可能为空串（列表入口任务没有答题页地址）。
- 明细按任务各查一次 `answer_result`（`latest=True`），**不在循环里拉全量事件**。

#### 前端「已完成」页面

左侧导航新增「已完成」入口，页面提供：

- 关键词搜索（防抖）、账号筛选、功能筛选（课程任务点/独立作业/独立考试）、状态筛选、每页条数；
- 每行：状态徽标、课程与功能、账号、起止时间、耗时、逐题概要、结果说明（`outcome.reason`）；
- 考试行额外显示试卷名与「考后无逐题回顾」说明；
- 点「查看详情」复用任务详情抽屉（含「AI 做题」逐题卡片与 `answers_note` 提示条）；
- 分页与行动邀请式空状态。

### 三、新增：黄色续跑提示支持「不再提醒」

- 设置新增 `ui` 分组：`{dismissed_resume_tasks: string[], completed_page_size: int}`；
- `dismissed_resume_tasks` 归一为去重后的字符串列表（最多 100 条），
  `completed_page_size` 收敛到 10..100；
- 语义：**只对列表内的任务 id 隐藏黄色续跑提示**，出现新的中断任务仍会照常提醒
  （不做全局开关，避免用户错过真正的新问题）；
- 持久化复用既有 `PATCH /api/settings`，没有新增端点。

### 四、界面重做：简约白黑大圆角

- 页面底色纯白、次级面浅灰、1px hairline 分隔线；侧栏改为纯黑；
- 圆角统一走 token（`--r-sm 10px / --r-md 14px / --r-lg 20px / --r-xl 28px / --r-pill 999px`），
  卡片、弹窗、输入框、进度条一律大圆角；
- 强调色只用于状态语义（成功/警告/危险/信息），且只做小面积；主按钮改为近黑底白字；
- **移除所有纯装饰圆点/状态小点的可见图形**（`.dot` 置为透明，`.live-dot`、`.status i`、
  `.notification-dot` 置为 `display:none`）；选择器锚点保留以兼容既有 DOM，状态一律用文字表达；
- 阴影克制，hover/focus 只做轻微反馈，不加夸张动效。

### 五、改动文件（v2.2.3）

| 文件 | 改动 |
|---|---|
| `courseark/execution/exam_page.py` | 已交卷分支补充 `already_done`/`detail` 与考试统计说明 |
| `courseark/content/exam_answer_page.py` | `parse_answer_page` 尽力提取试卷标题（`.exam-title`/`h1`/`<title>`） |
| `app/main.py` | `GET /api/completed`、`_completed_view`、`_answers_note`、`answers_note` 字段 |
| `app/settings.py` | `ui` 分组（`dismissed_resume_tasks`、`completed_page_size`）与归一 |
| `app/presentation.py` | 「此前已完成」叙述与原因详情 |
| `frontend/src/style.css` | 全量重写为「简约白黑大圆角」设计语言 |
| `frontend/src/components/CompletedView.vue` | 新增「已完成」专页 |
| `frontend/src/App.vue`、`types.ts`、`store.ts`、`mission.ts`、`OverviewDashboard.vue`、`TaskList.vue`、`SettingsView.vue` | 新页面接线、不再提醒、设置项完善；收尾轮修正提示条（toast）计时器泄漏 |
| `frontend/src/components/*.vue` | 跟随 token 的视觉重做与装饰标记清除 |
| `tests/test_completed_and_ui_settings.py` | 新增 21 例（completed 契约、ui 设置、answers_note、叙述） |
| `tests/test_exam_answer_page.py` | 新增 4 例（交卷页标题提取） |
| `frontend/src/mission.test.ts` | 新增 4 例（不再提醒过滤、新任务仍提醒、损坏设置、去重与 100 条上限） |
| `tools/ui_seed.py` | 新增已完成考试任务种子，供「已完成」页文案验收 |
| `tools/vue_check.py` | 「已完成」页纳入三档视口无溢出断言，并新增「不再提醒」持久化与已完成页筛选/分页/搜索断言（51 → 59 项） |
| `tests/test_v223_audit.py` | 独立审计 22 例（不修改产品代码） |

### 六、兼容性与迁移（v2.2.3）

- 数据目录与安装方式不变（见文末通用说明，仍适用）；
- 新增的 `ui` 分组对旧设置文件是**向后兼容**的：缺失时按默认值补全，不会清空既有配置；
- 历史任务无需迁移：`/api/completed` 的解释逻辑对旧数据同样生效（见本节第一点第 3 条）；
- 考试作答协议未改动（v2.2.2 的「粘贴答题页地址」流程保持一致）。

### 七、验证（v2.2.3）

| 项目 | 结果 |
|---|---|
| `python -m pytest tests -q` | 453 passed（含独立审计 22 例；功能新增 28 例：completed 契约 21 + 交卷页标题 4 + 考试链路 3） |
| `python tools/smoke_test.py --mock` | 56 通过 / 0 失败 |
| `npm --prefix frontend test`（vitest） | 6 个文件 / 29 例通过（含「不再提醒」过滤 4 例） |
| `npm --prefix frontend run build` | `vue-tsc --noEmit` + vite 构建通过 |
| `python tools/vue_check.py` | 59 项通过 / 0 错误（含「已完成」页在 wide/desktop/mobile 三档无横向溢出；截图见 `docs/vue-validation/`） |
| `python tools/ui_check.py` | 51 项通过 / 0 错误 |
| `npm --prefix desktop run dist:win` | 产出 `CourseArk-2.2.3-Setup.exe` / `CourseArk-2.2.3-Portable.exe` |
| `npm --prefix desktop run smoke:packaged` | 解包版与便携版都能加载新界面并正常停掉 Python 后端（需先清掉环境变量 `ELECTRON_RUN_AS_NODE`） |
| 真实数据复核（只读） | 历史 3 条 succeeded 考试任务的 `outcome.reason` 均非空且说明「考后无逐题回顾」 |

> 独立验证任务（task-12）已完成：真实数据只读复核、`/api/completed` 契约与边界（limit 0/101/-1 → 422）、
> `settings.ui` 归一与持久化、「不再提醒」只隐藏列表内 id（新中断任务仍提醒）、4 个反例场景，
> 结论为**未发现需要修复的产品缺陷**。独立审计新增 `tests/test_v223_audit.py`（22 例）。
>
> 收尾轮修正：`vue_check.py` 曾出现的 locator 超时并非并发构建抖动，而是 `frontend/src/App.vue`
> 提示条（toast）计时器的真实缺陷——每次提示变更都新建一个未登记的 `setTimeout`，旧计时器会提前
> 清掉**新**提示。现改为在 `watch` 中 `clearTimeout` 后重建，并在 `onUnmounted` 清理，连续 3 次
> `vue_check.py` 均 59/59、0 错误。（该修复作为 v2.2.4 的前端修复正式发布，见本文 v2.2.4 第一节。）

---

## v2.2.2

> 本版把「独立考试」从「只能提示平台安全验证」变成**真正能交卷**：
> 在浏览器里进入考试后，把地址栏的答题页地址粘贴进来，程序即可逐题 AI 作答并自动交卷。
> 该流程已在真实考试中跑通并完成交卷（10/10 题，平台显示「已完成」）。

### 一、为什么需要粘贴地址

学习通进入考试前有一道**平台侧安全验证**（考试说明页 `examCheck=1` / `captchaCheck=1`，
需人机验证）。验证凭证绑定在浏览器会话上，程序的 HTTP 会话既拿不到、也不应尝试绕过，
因此 v2.2.1 只能安全中止并提示用户。

v2.2.2 改用「用户验证、程序作答」的分工：

1. 用户在浏览器里完成平台验证，正常进入考试答题页；
2. 复制地址栏里带 `enc=` 的答题页地址（`/exam-ans/exam/test/reVersionTestStartNew?...`）；
3. 在 CourseArk 新建「独立考试」任务时粘贴该地址，程序直接在该页面上作答。

带 `enc` 的地址本身就是平台发给本次考试的授权凭证，程序只做「打开已授权的答题页 → 读题 →
填答案 → 保存 → 下一题 → 交卷」，**不触碰验证码、不伪造验证结果、不重复开始考试**。

### 二、实现

#### 1. 新增纯解析模块 `courseark/content/exam_answer_page.py`

无网络请求、可单测，负责把答题页 HTML 转成结构化数据，并构造提交报文：

- `parse_exam_url(url)`：校验并解析粘贴地址（`courseId/classId/tId/id/enc/cpi/openc`），
  非答题页地址给出中文可操作提示；
- `parse_answer_page(html)`：解析当前题（`qid`、题型、题干、选项、第几题/总题数、剩余时间、
  试卷名、`#submitTest` 隐藏字段、表单 action），并识别「已交卷」「被平台拦截」页面；
- `question_from_page(page)`：转成 `LLMClient.answer_single` 需要的题目结构；
- `submit_query/submit_url/build_submit_data`：按真实页面协议构造提交请求。关键细节：
  - 提交 query 只保留 `classId/courseId/testPaperId/testUserRelationId`，
    再补 `cpi`、`tempSave`、`version=1`；**多带 `keyboardDisplayRequiresUserAction=1`
    会被服务端判「提交失败：无效操作」**；
  - 表单 action 里的 `&amp;` 必须 `html.unescape`，否则 query 键会变成 `amp;classId`；
  - 答案写入隐藏字段 `answer<qid>`（选择题写字母、判断题写 `true`/`false`），
    并设 `isAnswered=true`；
  - 服务端接受**不带 `pos` 签名**的提交（`pos` 来自平台混淆脚本，普通浏览器同样不签）。
- `build_next_url(entry, data, start)`：用提交响应里的
  `data="lastUpdateTime|remainTime|enc"` 拼「下一题」地址（与页面 `getTheNextQuestion` 一致）；
- `normalize_answer(type_code, answer)`：单选/多选规范化字母、判断题映射 true/false、
  其它题型清理「答案：」前缀。

#### 2. 新增执行器 `courseark/execution/exam_page.py`

`ExamRoomByUrl(user, course, log, ui)` 复用 `WorkService` 的 LLM、答题缓存与逐题上报：

- 校验粘贴地址的 `courseId` 与任务课程一致，不一致直接给出可读错误；
- 逐题：AI 作答 → `tempSave=true` 保存 → 用响应前进到下一题；
- 最后一题保存后以 `tempSave=false` 交卷，响应 `status=submitted/forceSubmitted` 视为交卷成功；
- 每题 emit `answer_result`（题目/选项/AI 答案/来源）与 `work_progress`（当前/总数），
  进度小窗因此有真实进度与剩余时间预估；
- 安全护栏：同一题重复出现（页面没前进）→ 中止并提示刷新考试页后重新粘贴；
  最多 200 题；保存被拒/交卷被拒都抛出服务器原文；已交卷页面则记录「已完成」不再作答；
  **整卷交卷成功后才把 AI 答案写入答题缓存**（避免半途失败污染缓存）；
- `worker/runner.py`：`exam` 任务若带 `params.exam.url` 走本执行器，否则保持 v2.2.1 的
  「按考试列表处理」（仍会在平台验证处安全中止）。

#### 3. 参数与界面

- `app/task_model.py` 新增 `ExamParams{url}`，仅 `exam` 功能携带；URL 非空时校验必须是
  学习通答题页地址，否则提示「请粘贴学习通考试答题页地址（含 reVersionTestStartNew 与 enc 参数）」；
- 新建任务选「独立考试」时出现「考试答题页地址（推荐）」输入框，留空则仍按考试列表处理；
- 任务详情沿用 v2.2.1 的「AI 做题」逐题卡片，考试同样适用。

#### 4. 自检工具

`tools/check_work_page.py --exam-url "<答题页地址>"`：只读打开该页并打印题目、选项、
表单字段与提交 URL，不发答案、不提交，用于排查「粘贴后没反应」。

### 三、改动文件（v2.2.2）

| 文件 | 改动 |
|---|---|
| `courseark/content/exam_answer_page.py` | 新增：答题页解析、提交报文与下一题地址构造 |
| `courseark/execution/exam_page.py` | 新增：URL 直连逐题作答与交卷 |
| `worker/runner.py` | `exam` 任务分发到 URL 执行器 |
| `app/task_model.py` | `ExamParams.url`、URL 校验、exam 参数快照 |
| `frontend/src/components/NewTask.vue` | 考试答题页地址输入框与校验 |
| `tools/check_work_page.py` | `--exam-url` 只读自检；修复 `--help` 中 `%APPDATA%` 转义 |
| `tests/test_exam_answer_page.py` | 新增 31 例（URL/页面/提交报文/答案规范化） |
| `tests/test_exam_room_url.py` | 新增 11 例（完整两题作答交卷、各类中止路径、无答案/越界答案/手动模式拦截） |
| `tests/test_storage_and_model.py`、`tests/test_catalog_and_live.py` | 参数快照与校验用例更新 |

### 四、兼容性与迁移（v2.2.2）

- 数据目录与安装方式不变（见文末通用说明，仍适用）；
- 旧考试任务（不带 URL）行为与 v2.2.1 一致：仍会在平台安全验证处中止并提示，不会自动开始考试；
- 粘贴地址带有时效（`enc` 由平台按考试会话签发）；过期后重新进入考试再复制一次即可。

### 五、验证（v2.2.2）

| 项目 | 结果 |
|---|---|
| `python -m pytest tests -q` | 406 passed |
| `python tools/smoke_test.py --mock` | 56 通过 / 0 失败 |
| `python tools/vue_check.py` | 48/48 通过（含考试地址输入与提交参数） |
| `python tools/ui_check.py` | 47/47 通过（浏览器错误 0） |
| `npm --prefix frontend run build` | 通过（`vue-tsc` + vite） |
| `npm --prefix frontend test` | 25 passed |
| `npm --prefix desktop test` | 8 passed |
| 真实考试（`vue3第一章测试题`，10 题） | 粘地址 → 逐题作答 → 自动交卷：`{"msg":"提交成功","status":"success"}`，平台考试状态「已完成」，用时 21 分钟 |
| `npm --prefix desktop run dist:win` | 产出 `CourseArk-2.2.2-Setup.exe` / `-Portable.exe` |

本版特有未验证项：不同题型的考试（多选、填空、简答）已按页面协议实现并有单测，
但尚未在真实考试中逐类验证。

### 六、使用与边界（v2.2.2）

- 平台安全验证、考试码仍需用户在浏览器完成；本工具不会绕过，也不会代为开始考试
  （通用边界见文末通用说明）；
- 考试是有时限、可能影响成绩的操作：请确认允许 AI 作答后使用；程序在交卷前会逐题保存，
  中途退出可在考试页面继续（平台已保存的临时答案仍在）；
- 若粘贴后提示「答题页没有前进」：刷新考试页重新复制地址，通常是页面已过期或平台限制了并发作答。

---

## v2.2.1

> 本版修复三个真实使用问题：任务点进度一直显示 `0/0`、任务中断后重开直接显示「已完成」、
> 独立考试总是失败（现定位为平台安全验证）。此外补上了启动自动同步与「继续执行」。

### 一、问题与根因

#### 1. 课程任务点全部显示 `0 / 0`

- 现象：桌面版「××的课程」弹窗里，每门课都是 `0 / 0 个任务点`，手动点同步也一样。
- 根因有两处：
  1. `worker/sync_runner.py` 在生成课程快照时把 `mission_fn` / `mission_all` 写死为 `0`，
     完全没有去读任务点进度——同步只同步了课程名与教师。
  2. `models/course.py::get_chapter()` 解析任务点只用
     `./div[1]/h2/span/text()`。现代课程页把「已完成任务点: 109/125」放在 `h2` 的文本节点里、
     只把 `109` 放进 `span`，因此即使读到了也得到 `109/0`。
- 修复：
  - 新增 `Course.parse_mission_progress()` / `Course.get_mission_progress()`：依次尝试
    「已完成任务点 N/M」标签、`chapter_head` 文本、整页文本兜底，要求文本含「任务点」才接受比例；
  - `sync_runner.py` 逐课读取任务点进度，边同步边发 `sync_progress`
    （`{done,total,course,mission_fn,mission_all}`），单课失败不中断整体同步，
    连续 5 门失败才中止；`sync_result` 增加 `course_errors`；
  - 启动时自动同步：`scheduler.sync_on_start`（默认 `true`）。只同步 `login_state=ok` 的账号，
    后台串行执行，失败写站内通知、不阻塞启动；设置页可关闭。

#### 2. 任务点做到一半退出程序，重开后直接显示「已完成」

- 现象：任务执行中退出应用，重新打开再做，任务几秒就成功结束，不再继续处理。
- 根因有三层：
  1. 发现阶段一个任务点都没识别出来时，`CourseExecution.run()` 会静默 `succeeded`，
     事件流里只有空 `work_plan`，看不出「其实没做」；
  2. 旧任务点解析把 `109/125` 读成 `109/0`，丢失了「还有 16 个待完成」这一事实；
  3. 中断任务只能重新建任务，没有「按原参数继续」的入口。
- 修复：
  - `CourseExecution._finish_without_jobs()`：0 个任务点时按平台数字判断——
    还有未完成 → 抛 `RequestException`「平台显示还有 N 个任务点未完成（a/b），但未能识别具体任务」；
    确实全部完成 → 明确提示「平台显示课程任务点已完成（a/b），本次没有需要处理的任务」；
  - `POST /api/tasks/{id}/resume`：`interrupted` / `stopped` / `failed` 任务按原 `params_json`
    重新排队（返回 `resumed_from`、`new_task_id`），`paused/pausing` 仍走原「继续」语义；
  - 任务列表对上述状态显示「继续执行」；任务详情返回 `unfinished_units`
    （`running/failed/blocked/skipped` 的 work 单元数），便于判断上次做到哪。
  - 已完成的部分由平台状态自动跳过，不会重复提交作业答案。

#### 3. 独立考试总是失败

- 现象：考试任务创建后立即 `blocked`，日志「无法进入考试: 无权限访问」。
- 根因：
  1. 进入考试的 URL 用错了参数：把 `paper_id` 当成 `tId`，实际 `tId` 必须是**考试 ID**，
     且新版考试入口在 `/exam-ans/...` 下、还带 `newMooc=true`；
  2. 学习通对进入考试有平台侧安全校验（考试说明页 `captchaCheck=1` / `examCheck=1`），
     必须先过人机验证；手机端接口同样要求（`captchaCheck=1` + `captchaCaptchaId`）。
- 修复：
  - `Course.exam_notes_url()` / `Course.parse_exam_notes()`：先读考试说明页，取真实入口
    （`#startBtn[data]`、`enc=?` 占位）与风控开关；`Course.exam_start_url()` 改为 `tId=<考试ID>`、
    `newMooc=true`、`/exam-ans` 主机，重考才用旧 `/exam` 路径；
  - `ExamTasks.answer_exam()`：`needCode` → 明确提示需要考试码；`captchaCheck`/`examCheck`
    → 先调用只读的 `examcheck` 查询验证状态：已通过则用返回的 `enc` 补齐入口地址继续；
    仍未通过则明确提示需要平台安全验证，并在**启动考试之前**中止（不开始计时、不提交答案）；
  - 手动验证后的复跑：在浏览器里完成验证后重新执行同一考试任务，`examcheck` 若返回
    `status=true`+`enc` 即自动继续（这一步只发 GET，不会重复开始考试）；
  - `tools/check_work_page.py --kind exam` 同时打印入口页、风控开关与构造地址，便于只读核对。
- 边界：平台人机验证/考试码无法自动通过，本工具不会尝试绕过。可在考试列表点
  「在浏览器中打开」手动完成验证；验证后平台可能仍要求逐题进入，属平台策略限制。

> **后续版本已解决（v2.2.2）**：本版对考试只能「安全中止并提示」；v2.2.2 新增「粘贴考试答题页
> 地址」直连作答，已在真实考试中完成交卷（10/10 题）。见本文 v2.2.2 节。

### 二、改动文件（v2.2.1）

| 文件 | 改动 |
|---|---|
| `courseark/platform/course.py` | 任务点进度解析、考试说明页解析、进入考试 URL 修正 |
| `courseark/execution/course.py` | 0 任务点时的显式失败/成功语义 |
| `courseark/execution/exams.py` | 考试入口改用说明页，命中风控时安全中止 |
| `worker/sync_runner.py` | 逐课任务点进度、`sync_progress`、错误容忍 |
| `app/settings.py` | `scheduler.sync_on_start` |
| `app/main.py` | 启动自动同步、`POST /api/tasks/{id}/resume`、`unfinished_units` |
| `frontend/**` | 任务点进度与未同步提示、继续执行、自动同步开关、考试「在浏览器中打开」、页面细节 |
| `tools/check_work_page.py` | 考试只读核对扩展 |
| `tests/` | `test_mission_progress.py`、`test_course_execution.py`、`test_exam_notes.py`、`test_auto_sync_and_resume.py` 等 |

### 三、兼容性与迁移（v2.2.1）

- 数据目录与安装方式不变（见文末通用说明，仍适用）；
- 旧任务（含 `interrupted` / `failed`）在任务列表可直接「继续执行」；
- 新增设置项 `scheduler.sync_on_start` 默认开启；可用环境变量
  `AUTOCXWEBUI_DISABLE_AUTO_SYNC=1` 临时关闭（测试/自动化场景）。

### 四、验证（v2.2.1）

| 项目 | 结果 |
|---|---|
| `python -m pytest tests -q` | 362 passed |
| `python tools/smoke_test.py --mock` | 56 通过 / 0 失败 |
| 真实账号只读同步（23 门课） | 9 门读到任务点进度，如 `109/125`、`27/27`、`148/149`、`248/248`；无 course_errors |
| 真实账号只读考试核对 | 入口页 `examCheck=1`、`captchaCheck=1`，程序按设计安全中止并给出提示 |
| `python tools/vue_check.py` | 47/47 通过，浏览器错误 0（含任务点、续跑提示条、自动同步开关、考试验证入口） |
| `python tools/ui_check.py` | 47/47 通过 |
| `npm --prefix frontend test` | 25 passed |
| `npm --prefix desktop test` | 8 passed |
| `npm --prefix desktop run dist:win` | 产出 `CourseArk-2.2.1-Setup.exe` / `-Portable.exe` |

本版特有未验证项：真实考试交卷流程未执行（该考试被平台安全验证拦截，属已知限制，
已由 v2.2.2 解决）。

---

## v2.2.0

> 本轮目标：让 AI 答得更准、把「考试」接进同一条答题链路、让作业/考试可以挑着做、
> 运行中能看见「正在做什么、还要多久」。

### 一、AI 做题正确率：提示词 v2

改动集中在 `courseark/answers/llm_client.py`：

- **上下文注入**：请求里带上「课程：<课程名>」与「作答内容：独立作业/考试《<标题>》」，
  并要求模型「结合该课程的知识范围作答」。此前 prompt 里只有题干，模型不知道这是哪门课。
- **不允许空答**：v1 提示词允许「信息不足时返回空字符串」，结果是模型大量返回空答案，
  再被兜底成随机选项。v2 改为「即使不确定也必须给出最可能答案」，空串会被判为无效并
  **用严格模式重试一次**（`STRICT_PROMPT`：只输出 JSON、不要思考过程、答案非空）。
- **答案清洗**：新增 `_clean_value`，把 `答案：B.`、`(B)`、`**D**`、反引号等常见装饰
  统一清洗成纯字母/文本，减少「模型答对了但解析不出来」的浪费。
- **解析忽略 `reason`**：新提示词要求模型额外给一句依据（`reason`），用于让模型自我核对，
  解析层丢弃该字段，不影响兼容性。
- **校验不变**：答案仍要过 `core/answer_validation.py`（判断题归一 true/false；
  选择题必须落在选项字母集内，多选按序拼接）。

已知边界：正确率天花板由模型本身决定，提示词只能消除「空答/格式错」这类浪费，
不能保证知识性题目答对；需要更高正确率时，请在设置里换成更强的模型。

### 二、独立考试（新功能）

新增任务类型「独立考试」（`feature=exam`），与独立作业同一套作答链路：

1. **列出考试**：`GET https://mooc1.chaoxing.com/exam/test?courseId&classId&ut=s&cpi&openc&enc`，
   解析 `goTest(courseId, examId, relationId, endTime, paperId, isRetest, examEnc)` 七个参数，
   以及状态、考试窗口、`TestRelationInfo[examId].limitTime` 限时。
2. **开始考试**：`GET /exam/test/reVersionTestStartNew?courseId&classId&tId=paperId&id=relationId&p=1&tag=1&enc&examsystem=0&cpi&openc`。
3. **作答**：`core/exam_form.py` 解析答题页（与作业页同构时复用 `work_form`），
   逐题走「答题缓存 → AI → 兜底」链路，并逐题发 `answer_result` 事件，
   任务详情「AI 做题」页签实时可见。
4. **交卷**：优先回放页面里的真实 `<form>`；没有表单时只从页面内联脚本探测提交端点；
   探测不到就中止并记录原因（**不猜端点**）。
5. **安全中止**（命中任一即不提交）：
   - 识别为「一页一题」考试（页面出现「下一题」/逐题保存脚本）；
   - 页面里出现「无权限访问 / 长时间没有操作 / 请重新登录 / 验证码 / 人脸识别 /
     不在考试时间 / 考试已结束」等拦截文案；
   - 解析出的题目数为 0。

**已知限制（重要）**：PC 端考试的交卷端点没有公开可靠证据，且多数 PC 考试是「一页一题」，
本版本会识别出来并**安全中止**（不提交半份答案）；已验证的手机端协议
（`reVersionSubmitTestNew` + 签名参数）只做了调研记录，见
[`docs/research-exam.md`](https://github.com/Xinghe-0203/CourseArk/blob/v3.0.1/docs/research-exam.md)，尚未实现。因此在浏览器里只能一页一题作答的考试，
本版本会提示你在网页端手动完成。

> **后续版本已解决（v2.2.2）**：上面这条限制不再成立。v2.2.2 新增「粘贴考试答题页地址」直连：
> 用户在浏览器里进入答题页后把带 `enc=` 的地址交给程序，程序按 `reVersionSubmitTestNew`
> 逐题 `tempSave=true` 保存、末题 `tempSave=false` 交卷，并已用真实考试验证（10 题全部作答并成功交卷）。
> 实现与验证数据见本文 v2.2.2 节。
> 另：本节第 2 条「开始考试」写的 `tId=paperId` 是当时的错误猜测，v2.2.1 起已修正为 `tId=考试ID`。

### 三、挑选作业/考试

- 新增课程目录接口 `GET /api/accounts/{id}/courses/{course_id}/catalog?kind=work|exam&refresh=false`：
  由 `app/catalog_service.py` 拉起 `worker/catalog_runner.py` 子进程登录并只读拉取列表，
  结果写入 SQLite 表 `course_catalog` 缓存 600 秒；失败时有旧缓存则降级返回并带 `error`。
- 新建任务时，选好课程后可「加载列表」，勾选要处理的作业/考试（默认全选，可全选/取消全选），
  提交为 `params.selection = {mode: "selected", ids: [...]}`；不勾选任何项时为 `mode: "all"`。
- 任务执行端（`worker/runner.py`）按 `selection.ids` 过滤；`deal_homework` / `deal_exam_room`
  会把「勾选的项不在待处理范围」等原因为写进日志，避免出现「0 个待处理」而无解释。

### 四、运行中的进度小窗

- `GET /api/tasks/{id}` 新增 `live` 快照：当前动作、动作时间、已用时、
  当前处理项的 `current/total`，以及预计剩余 `eta_seconds` + `eta_source`。
  预计剩余优先用「当前项速率」推算（视频/下载这类有明确总量的项更准），
  其次退化为「任务级速率」，老任务返回 null。
- 前端右下角浮动小窗显示「正在做什么 / 已用时 / 预计剩余 / 当前项百分比」，
  可最小化或关闭；任务列表里运行中的行也显示一行摘要。

### 五、改动文件（v2.2.0）

后端与答题链路：

- 新增 `courseark/content/exam_form.py`、`courseark/execution/exams.py`、`worker/catalog_runner.py`；
- `courseark/platform/course.py`（`get_exam_list` / `exam_start_url`）、
  `courseark/answers/llm_client.py`（提示词 v2 / context / strict / `_clean_value`）、
  `courseark/execution/work.py`（上下文注入 + 严格重试）、
  `courseark/execution/homework.py`（selection 过滤）、`worker/runner.py`（exam 分发）；
- 新增 `tests/test_exam_form.py`；扩充 `tests/engine/test_core_behaviors.py`、`tests/test_worker_features.py`；
- `tools/check_work_page.py` 支持 `--kind exam`（默认只读列出考试，不发起「开始考试」）。

服务端：`app/task_model.py`、`app/database.py`、`app/catalog_service.py`（新）、
`app/main.py`、`app/narrative.py`、`app/presentation.py`、`tests/test_catalog_and_live.py`（新）等。

前端：新增 `frontend/src/catalog.ts`、`live.ts`、`components/ProgressWindow.vue` 及测试；
`NewTask.vue`（独立考试 + 列表勾选）、`TaskList.vue`（运行摘要）、`TaskDrawer.vue`（考试文案）等。

### 六、验证（v2.2.0）

| 项目 | 结果 |
| --- | --- |
| `python -m pytest tests -q` | **324 passed** |
| `npm --prefix frontend test` | **18 passed**（7 文件） |
| `npm --prefix frontend run build` | 成功（`index-CWgiPDO_.js` 174.6kB / `index-BtSmST93.css` 46.7kB） |
| `python tools/smoke_test.py --mock` | **56 通过 / 0 失败** |
| `python tools/vue_check.py` | **40/40 通过**，0 浏览器错误 |
| `python tools/ui_check.py` | **40/40 通过** |
| `npm --prefix desktop test` | 8 passed |
| `npm --prefix desktop run dist:win` | 成功产出 `CourseArk-2.2.0-Setup.exe` / `-Portable.exe` |
| 真实账号只读核对（作业） | 第4章组件 10 题解析正确；`work/validate` 可提交 |
| 真实账号只读核对（考试） | 列出「vue3第一章测试题」（状态待做、限时 100 分钟、考试窗口 2026-10-18 20:00 至 10-31 20:00） |
| 真实账号只读核对（目录接口） | `catalog?kind=work` 3 项、`kind=exam` 1 项，字段与前端契约一致 |

本版特有边界：考试链路**没有**用真实考试验证（开始考试会占用考试机会且不可逆），
只做了只读列表核对与合成页面单测。

### 七、升级说明（v2.2.0）

- 直接覆盖安装即可，数据目录与安装方式见文末通用说明（仍适用）；
- 旧配置自动兼容：`tiku` 组与 `answer.fallback_to_tiku` 在读取时丢弃，
  `answer.mode: tiku` 归一为 `ai`；
- 关闭程序后安装新版；安装包与便携版文件名带版本号，便于回滚。

---

## v2.1

> v2.1 的主线是**把「独立作业」修到真的能交上**，并按需求**删除在线题库，只保留 AI 做题**，
> 同时把「AI 在做什么题」实时呈现在界面上。本文记录根因、改动与验证口径，便于以后回归。

### 1. 事故复盘：独立作业为什么失败

2026-10-18 桌面版一次独立作业任务的状态是 `failed`，统计为「共 2 题 | 缓存=0 | 在线题库=0 |
LLM=0 | 随机=1 | 提交成功=0 | 失败=2」。日志显示两道题的 LLM 输入只有约 180 字符、输出 13 tokens，
结果落到「随机 C」，随后提交返回 `无效的参数：code-2！`。

四个根因（都已修复）：

1. **题目容器选择器完全过时**。旧代码用 `div.TiMu` 找题，而在现行作业页里 `TiMu` 命中的是整页外壳
   `div.fanyaMarking.TiMu#fanyaMarking`，于是「举报」链接和课程标题被当成了题干，10 道题被解析成 1 道，
   LLM 拿到的是一个没有题目信息的 prompt，按提示词返回空答案字符串，代码再退回随机作答。
2. **提交端点与参数和浏览器不一致**。页面真实表单是
   `<form action="/mooc-ans/work/addStudentWorkNewWeb?_classId=…&courseid=…&token=<enc_work>&totalQuestionNum=<令牌>">`，
   提交前 JS 还会追加 `ua/formType/saveStatus/version`，并把 `answerwqbid` 填成「全部题号 + 尾逗号」。
   旧实现改打无查询串的 `addStudentWorkNew`、把参数全塞进表单体，服务端因此返回 `code-2`。
3. **本地缓存永远为空**。保存逻辑只在 `item.get("verified_correct")` 为真时才落库，而答题流程从不设置该键，
   于是缓存命中率恒为 0，每题都要重新问 AI。
4. **界面看不到 AI 在做什么**。答题过程只上报聚合统计（`exam_stats`），没有逐题事件；任务列表接口还按
   `feature` 过滤，部分任务根本不在列表里，用户看到的是「做题失效、页面不更新」。

### 2. 改动

#### 2.1 新增 `courseark/content/work_form.py`

作业页面解析与提交报文构造集中到一处，`deal_exam` 不再手工拼表单：

- `parse_questions(html)`：容器 `div.singleQuesId[data]`（回退 `.questionLi` / `.mark_item`），
  题号 `data` → `id` 数字 → 题内控件名 `answertype<qid>`；题型取 `input[name=answertype<qid>]`；
  题干兼容 `h3.mark_name` 与 `.Zy_TItle > .fontLabel` 两代结构，剥离题号与「（单选题）」标记；
  选项支持 `.answerBg` 与 `ul.Zy_ulTop > li`；填空数取 `tiankongsize<qid>` 或 `answerEditor<qid>N` 数量；
  字体未解码或选择题缺选项时标记 `unreadable` 并给原因。
- `parse_form(html)`：提取 `action`、`method` 与全部具名控件（跳过 disabled，选中的 radio/checkbox 才收）。
- `build_submit_url(action)`：按页面 `version()` 语义追加 `va/formType/saveStatus/version`。
- `build_submission(form, answered)`：页面隐藏域打底，写 `answer<qid>` / `answerEditor<qid>N` / `answertype<qid>`，
  `answerwqbid` 为「逗号拼接 + 尾逗号」，保留页面下发的 `totalQuestionNum` 令牌。
- `split_blanks`：填空按 `;；` 优先、再 `,，、` 拆分并补齐空位。

> 提交参数细节：`token` 来自 `enc_work`，与 `standardEnc`、列表页 `enc` 三者不同，不可互替；
> `totalQuestionNum` 是平台下发的 32 位十六进制令牌，**不是题目数量**；
> 字体解密覆盖 `font-cxsecret` 加密文字（`courseark/content/font_decoder.py`），
> 用「字形特征哈希 → 汉字」离线反查（参考数据 `courseark/resources/font_ref_cx.bin`），
> 未解码时不下发乱码，直接标记 `unreadable`。

#### 2.2 `courseark/execution/work.py`

- 解析：优先新解析器，旧 `TiMu`/正则路径仅作兜底；`_extract_independent_page` 与 API 兜底路径统一返回
  `(题目, 隐藏字段, 表单)` 三元组。
- 提交：有页面表单时 `work_form.build_submission` 回放；无表单时走 `_legacy_submission` 兼容旧页面。
  新增 `_check_submit_ready()`：POST 前 GET `work/validate`，`1`（状态异常）与 `2`（需要验证码）直接拦截并写明原因。
- 缓存：只有 `source == "llm"` 的答案写入缓存，随机答案不落库。
- 逐题事件：新增 `_emit_answer_result()`，每题 emit `answer_result`（题干/选项/答案/来源/状态/原因）。
- 在线题库：删除 `TikuProvider` 依赖与分支，历史配置 `answer.mode == "tiku"` 归一为 `ai`。

#### 2.3 删除在线题库

- 删除 `courseark/utils/tiku_provider.py`；`core/config.py` 引入 `REMOVED_KEYS`，读写两侧丢弃 `tiku` 组与
  `answer.fallback_to_tiku`；`answer.mode` 只允许 `ai` / `manual`。
- `app/settings.py`（掩码、默认值、导入映射）、`app/task_model.py`、`app/task_manager.py` 同步删除；
  旧配置/旧预设里的相关字段在读取时忽略、写回时不带（不会报错）。
- 前端删除「题库来源」设置组、`fallback_to_tiku`、`tiku_hits` 展示；「我的题库」改为「答题缓存」。
- `exam_stats` 保留 `tiku_hits` 键（恒 0）以兼容旧事件与旧前端，不再解释为在线题库。

#### 2.4 答题缓存与「AI 做题」页签

- `DELETE /api/question-bank` 新增，用于一键清空缓存（界面二次确认）。
- `GET /api/tasks/{id}` 新增 `answers[]` 与 `answers_summary`；答案按 `(media,index)` 去重取最新，
  经 `redact_data` 脱敏，旧任务的这两个字段为空数组/零值。
- 任务详情新增「AI 做题」页签：按作业分组、逐题卡片（题干、选项、答案、来源、失败原因），
  运行中 1.5s 轮询 + SSE 300ms 防抖；摘要展示 AI / 缓存 / 随机 / 未识别分布。
- 侧栏、任务列表、总览里的「题库」字样统一改为「答题缓存」；任务列表去掉 `feature` 过滤，
  所有任务都能在历史里看到。

#### 2.5 只读自检工具

`tools/check_work_page.py`：按数据目录读账号，登录后只发 GET，打印解析到的题目、提交 URL、将提交的
全部表单字段，以及 `work/validate` 的提交前置校验结果。用于平台再次改版时快速定位是解析问题还是提交问题。

### 3. 兼容性与迁移（v2.1）

- 设置：旧 `tiku` 组、`fallback_to_tiku`、`mode: tiku` 在读取/导入时被丢弃或归一为 `ai`，不报错。
- 任务：旧任务的 `params_json` 里残留字段在生成任务参数时被忽略；旧事件流仍可展示。
- 数据目录与安装方式见文末通用说明（这是该说明首次出现的版本）。
- 旧版 `question_bank.db` 直接作为答题缓存使用，无需迁移。

### 4. 验证（v2.1）

| 项目 | 结果 |
| --- | --- |
| `python -m pytest tests -q` | 271 passed |
| `python -m pytest tests/engine -q` | 24 passed |
| `python tools/smoke_test.py --mock` | 56 项通过 |
| `npm --prefix frontend test` | 8 passed |
| `npm --prefix frontend run build` | 成功，产物已更新 `webui_static/vue` |
| `npm --prefix desktop test` | 8 passed |
| `npm --prefix desktop run dist:win` | 成功，生成 `desktop/dist/CourseArk-2.1.0-Setup.exe` 与 `CourseArk-2.1.0-Portable.exe` |
| `npm --prefix desktop run smoke:packaged` | 当前自动化会话无交互桌面，Electron 无法创建窗口（已安装的 2.0.0 表现相同），需在真实桌面会话手动确认 |
| `python tools/vue_check.py` | 35/35 通过，无浏览器错误 |
| `python tools/ui_check.py` | 35/35 通过 |
| 真实账号只读核对（`tools/check_work_page.py`） | 「第4章组件」解析出 10 题（5 单选 + 5 简答）、题干与选项正确、表单 action 带 `token`/`totalQuestionNum`、35 个提交字段、`work/validate` 返回可提交 |

新增/更新的单测：`tests/test_work_form.py`（12 例：两代页面结构、整页外壳不误判、表单解析、
URL 版本参数、填空拆分、报文构造、旧版兜底）、`tests/engine/test_core_behaviors.py`
（提交回放页面表单 / 无表单时回退旧端点）、`tests/test_ai_only_backend.py`（AI-only 后端行为）。

### 5. 尚未验证与已知风险（v2.1）

- **真实提交**：自动测试与自检脚本都不会提交答案，`addStudentWorkNewWeb` 的成功响应只在浏览器里验证过
  协议一致。请用桌面版跑一次真实独立作业确认；若仍失败，任务详情「AI 做题」和诊断日志会给出提交 URL 与响应。
- **验证码**：`work/validate` 返回「需要验证码」时会中止并提示，目前不自动识别验证码。
- **页面变体**：已覆盖现行内嵌题目页与导出页两代结构；其它课程若出现第三种结构，先跑自检脚本再补选择器。
- **简答题**：现行页面把部分判断题以「简答题（answertype=4）」形式下发，AI 返回的「正确/错误」会按文本写入，
  答案质量依赖模型；如需更严格，可在此处加题型启发式（见 [`docs/research-github.md`](https://github.com/Xinghe-0203/CourseArk/blob/v3.0.1/docs/research-github.md)）。

### 6. 下一版候选（来自 GitHub 调研）

[`docs/research-github.md`](https://github.com/Xinghe-0203/CourseArk/blob/v3.0.1/docs/research-github.md) 汇总了同类项目的做法与 14 项功能候选。与本项目方向最贴近的顺序建议：

1. 失败题汇总与「异常率阈值中止」（参考 uh 的 `cover_rate`），避免大面积随机作答；
2. 任务断点续跑（保存已完成题目索引，重跑只补未完成部分）；
3. 图片题干 OCR / 多模态答题（仅允许 `chaoxing.com` HTTPS 图片）；
4. 答案校验更严（简答题关键词、判断题启发式），并允许用户自定义兜底策略；
5. 桌面端打包流程固化（本地已验证的构建/冒烟命令写进 CI）。

---

## 跨版本通用说明

以下约定自首次出现的版本起**持续适用**，各版本小节不再重复：

### 数据目录与安装（首次出现于 v2.1）

- 数据目录不变：网页版为项目 `data/`，桌面版为 `%APPDATA%\AutoCxWebUI`（该目录名为兼容既有安装而保留）。
- 升级方式：直接**覆盖安装**即可，无需迁移；关闭程序后再安装新版。
- 安装包与便携版文件名带版本号，便于回滚。

### 平台风控边界（首次出现于 v2.2.0）

- 平台安全验证（`captchaCheck` / `examCheck`）、考试码、验证码与人脸识别均需用户自行在浏览器完成；
  本工具**不会尝试绕过**，命中即记录原因并安全中止（不启动考试计时、不提交任何答案）。
- v2.2.2 起的分工是「用户验证、程序作答」：用户在浏览器完成验证后，把带 `enc=` 的授权答题页地址
  粘贴给程序；`enc` 由平台按考试会话签发，带时效，过期后重新进入考试再复制一次即可。

### 验证环境（首次出现于 v2.1）

- 自动化会话**没有可交互桌面**：Electron 安装包可以构建，但窗口无法在该环境手动确认，
  `smoke:packaged` 需在真实桌面会话运行；各版本验证表中的「未验证项」按当时口径记录。
- 在 Electron 相关终端运行打包烟测前，先清掉 `ELECTRON_RUN_AS_NODE` 环境变量
  （`Remove-Item Env:ELECTRON_RUN_AS_NODE`），否则打包应用会被当成纯 Node 进程启动并立刻退出。
- 打包烟测用独立的 `--user-data-dir` 启动打包应用，因此**已打开的 CourseArk（安装版/便携版）不会
  干扰烟测**，无需先退出。若仍出现 `READY http://127.0.0.1:<port>` 断言失败
  （`The input did not match the regular expression /^READY http:\/\/127\.0\.0\.1:\d+\s*$/`），
  先确认 `ELECTRON_RUN_AS_NODE` 已清掉，再用 `Get-Process CourseArk -ErrorAction SilentlyContinue`
  检查残留进程后重跑。
