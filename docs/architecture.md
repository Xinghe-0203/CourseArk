# 架构概览

CourseArk 由网页前端、本机 API 服务和独立 Worker 组成。网页端与 Electron 桌面端共用 Vue 页面和 FastAPI 后端；桌面端负责启动随包 Python 服务，并通过回环地址加载本机页面。

```text
Vue 3 / TypeScript ── HTTP + SSE ── FastAPI
                                      ├─ SQLite：设置、账号、任务、课程缓存、事件和答题缓存
                                      ├─ Worker：任务执行及课程/会话同步
                                      └─ 控制状态：运行、暂停和停止

Electron ── Python runtime ── FastAPI ── Vue 页面
```

## 组件

- `frontend/`：Vue 组件、类型、请求和状态管理。
- `webui_static/vue/`：由前端生产构建生成，随服务提供。
- `app/`：FastAPI 路由、持久化、任务调度、会话、课程同步。
  路由按域拆在 `app/routes/`（`system` / `overview` / `accounts` / `workspace` /
  `tasks` / `settings` / `bank`），`app/main.py` 保留惰性资源单例、请求模型、
  视图序列化辅助与鉴权守卫；路由模块经 `from .. import main` 在调用时动态取
  `db/hub/manager/sessions`（测试会整体替换这些单例，禁止 import 时绑定）。
  四处 Worker 子进程的启动/读取/终止样板在 `app/subprocess_runner.py`。
- `worker/`：任务、同步与会话子进程入口。
- `cli_copy/`：复用的 AutoChaoxingCLI 业务代码及 WebUI 适配；资源来源与许可见其 `resource/`。
- `desktop/`：Electron 桌面壳、Windows 构建和打包冒烟检查。
- `cli_copy/core/answer_quality.py`：题干/答案的字体加密残留检测（私用区、部首码位、mojibake、GB2312 之外的生僻字占比），供解析、作答与答题缓存共用。
- `tools/check_work_page.py`：只读自检脚本，核对作业/考试页面解析与提交报文（不提交、不调用 AI）。
- `app/catalog_service.py` + `worker/catalog_runner.py`：新建任务时按需读取课程作业/考试列表（子进程登录、只读 GET、SQLite 缓存 600 秒）。
- `app/errors.py`：统一异常处理（`ApiError`、422 人话翻译、未捕获异常 → JSON 500 + 引用号）。
- `app/diagnostics.py`：环境自检（运行环境/依赖/AI/账号文件/风控/调度/存储/日志/可选项），`GET /api/system/diagnostics`。
- `app/llm_check.py`：AI 接口连通性测试（`POST /api/settings/llm/test`，失败分类且不回传密钥）。

每项任务按账号、课程和模块隔离执行；数据库保存任务状态、事件、设置和答题缓存。Worker 通过本机数据目录与服务共享运行状态。桌面版的 FastAPI 仅监听 `127.0.0.1`。

## 章节测验刷新与重试（v3.0.1）

`CourseExecution.run` 在视频批次结束后使用 `QuizReader` 读取原计划中的章节测验。仅执行章节测验时，首次读取沿用本轮刚发现的任务点。独立作业和考试有各自的入口。

1. **核对课程和任务。** `QuizReader._refresh` 重新读取课程列表，精确匹配课程 ID 和班级 ID，更新课程参数和章节目录。按需读取含待做测验的章节，按章节 ID 与 `work_id` 匹配原任务点。再次刷新时清空章节卡片缓存。平台已确认完成的任务点直接计入「此前已完成」。
2. **限制读取重试。** `single_attempt_reads()` 和 `deal_chapter(strict=True)` 将读取重试交给 `QuizReader.read` 统一处理。每个测验遇到可恢复的读取错误时最多重试一次，重试从刷新课程开始。普通网络故障等待 2 秒。允许重试的 HTTP 403 遵守共享冷却时间，整批测验最多等待一次。登录失效、需要人工验证或冷却被延长时停止。等待使用 `runtime.sleep`，用户可以暂停或停止。
3. **区分读取与提交。** `DealExam.read_work` 只读取题目和页面表单，成功后才调用 `answer_prepared`。读取重试不会重复作答或提交。`_post_submission` 仅在建立连接超时或提交端点直接返回 404 时再试一次。响应超时或跳转后返回 404 时，交卷结果可能已生效，因此不自动重交。
4. **记录进度。** 等待前发送 `quiz_retry` 事件，包含测验名和预计重试时间 `retry_at`。读取最终失败时，当前任务点收到一次 `work_result`（`blocked`），后续测验保持 `pending`。Worker 捕获 `QuizStopped` 后通过 `task_failed` 保存 `stats.quiz_failure`，其中 `name`、`reason`、`retried`、`remaining` 分别表示测验名称、可展示的原因、是否重试过读取及后续未开始的测验数。

回归测试见 [测验刷新与提交边界](../tests/test_quiz_refresh.py) 和 [任务事件与界面数据](../tests/test_v3_tasks.py)。

## 答题链路（v2.1）

```text
作业/测验页面 GET（带登录态）
   └─ cli_copy/core/work_form.py
        ├─ parse_questions：div.singleQuesId[data] 等容器 → 题干/选项/题型/题号/填空数
        └─ parse_form：<form action=…addStudentWorkNewWeb?token=…&totalQuestionNum=…> 及全部具名控件
   └─ functions/deal_exam.py
        ├─ _answer_question：本地答题缓存 → AI（llm_client）→ 兜底（跳过/随机）
        ├─ answer_validation.normalize_answer：题型归一与选项字母校验
        ├─ 逐题 emit answer_result 事件（题干、选项、答案、来源、失败原因）
        └─ _submit_answers：work_form.build_submission 回放页面表单
             ├─ build_submit_url：按页面 version() 追加 ua/formType/saveStatus/version
             ├─ _check_submit_ready：GET work/validate，拦截验证码/异常状态
             └─ POST 表单（Referer 为作业页面）
```

关键约束（与浏览器行为对齐，改动前请先跑 `tools/check_work_page.py` 对照）：

- 提交端点是表单 `action` 里的 `addStudentWorkNewWeb` 且 **token/totalQuestionNum 在查询串**；
  `token` 来自 `enc_work`，与 `standardEnc`、列表页 `enc` 三者不同，不可互替。
- `totalQuestionNum` 是平台下发的 32 位十六进制令牌，**不是题目数量**，缺失时不能自行填题数。
- `answerwqbid` 由页面脚本在提交前填成「全部题号 + 尾部逗号」。
- 题目容器不能用 `div.TiMu`（命中的是整页外壳，会把「举报」和课程标题当成题干）。
- 题干兼容两代结构：`h3.mark_name` 与 `.Zy_TItle > .fontLabel`，需剥离题号与题型标记。

### 提交失败的四类成因（v2.5.1 实机排查）

```text
答不全 → answerwqbid 只写已作答题号 → 平台「无效的参数：code-2」
   ├─ 主观题被页面标成单选题且无 li.option → 曾直接判 unreadable（已按 textarea/填空数改判）
   └─ 0 题可答时整段跳过提交 → 任务 blocked
api/work 只回空壳 → 解析 0 题 → 回退 doHomeWorkNew 详情页再解析
直播 saveTimePc 回 @fail → Media 基类只保留 UA，心跳缺 Referer
liveinfo 无时长 → 未开播/已结束，记 skipped 而不是 failed
```

- `answerwqbid` 必须是**页面全部题号**（`page_question_ids` 从 `answertype*/tiankongsize*`
  控件名反推，退而 `answer*`），只写已作答题号会被判 code-2；题号正则用 `\d+`，
  不能假设最少位数（`answerEditor<qid><n>` 末尾还有空序号）。
- 判「选择题未解析出选项」之前先看作答控件：有 `textarea` / `contenteditable`
  就按填空题（有 `tiankongsize`）或简答题处理，否则整道题会被丢掉。
- `api/work` 无题时 `_fetch_questions_from_page` 再取一次 `mooc-ans/work/doHomeWorkNew`。
- `Media` 基类只保留 `User-Agent`，需要 Referer 的接口必须自己补
  （`_do_simple_job_finish`、`Live.do_finish` 都是这个惯例）。
- 未开播/已结束的直播记 `skipped`：`Live.skipped` 用 `is True` 判断
  （Mock 对象会凭空长出属性，`bool()` 会误判成跳过）。

### 题干里的部首码位（v2.5.2 实机排查）

```text
加密字体把真实汉字换成部首字形
   └─ font_map_table.json 只有部首码位（uni2F64 ⽤），没有汉字孪生（uni7528 用 不在表里）
        └─ 轮廓反查必然解出部首 → 题干/选项出现 ⽤ ⻚ ⻅ ⻮
             ├─ 模型读起来像乱码
             └─ 答题缓存 key（md5(题干+选项)）与正常题目对不上
```

- 归位集中在 `cli_copy/core/text_norm.py` 的 `normalize_radicals`，**幂等**：
  `U+2F00–U+2FDF`（康熙部首）与 `U+F900–U+FAD9`（兼容表意）走 `unicodedata.normalize("NFKC", ch)`；
  `U+2E80–U+2EFF`（部首补充）走内置 `_SUPPLEMENTAL` 表（NFKC 只覆盖 2/128，必须手工给目标字，简体优先）。
- 归一发生在**解码源头**：`font_decoder._build_mapping_via_contour` 命中参考表后先归位，
  位图兜底 `font_bitmap.decode_characters` 的返回值同样逐条归位；`work_form.norm_text`
  保留同一函数的二次兜底（`_normalize_radicals = normalize_radicals`）。
- 位图参考数据 `resource/font_ref_cx.bin`（7,027 条码位）里康熙部首 0、部首补充 0，
  所以部首只可能来自 `font_map_table.json` 的轮廓比对，不是位图兜底。
- `U+2F3E ⼾` 的 NFKC 结果是 `U+6236 戶`（繁体）而非简体「户」，按 Unicode 标准行为保留。
- 题干归一后题库缓存 hash 会变，旧缓存 miss 一次即可重新积累，不影响正确性。

### 字体加密残留的答案拦截（v2.5.3 实机排查）

```text
字体轮廓反查失败 / 字体数据缺失
   └─ 文本里留下「能正常显示的生僻汉字」：忑速忝忔忞忟…
        ├─ 模型照着乱码作答 → 提交后学习通页面显示乱码答案
        └─ 旧版本把乱码答案写进 question_cache → 后续命中一直复现
```

- `answer_quality.encoding_issues()` 识别四类风险：私用区/替换符/康熙部首/兼容表意、
  控制字符、常见 mojibake，以及「一句里混进一批 GB2312 之外的生僻字」
  （≥3 个且占全句汉字 ≥30%，且至少一个是 GB2312 与 Big5 都装不下的强证据）。
  纯繁体文本两套字符集都能覆盖、`饕餮`/`魑魅魍魉` 本身在 GB2312 内，都不会误判。
- 三层拦截：`work_form.parse_questions` 把含残留的题标记 `unreadable`；
  `deal_exam._answerable` 再做一次闸；`answer_validation.normalize_answer` 对
  填空题/简答题答案返回空；`utils/question_bank.py` 的 `lookup/save` 跳过异常记录。
- WebUI 侧 `app/question_bank_manager.py` 复用同一检测：`stats` 返回 `suspicious`，
  `search` 返回每行 `quality`，`DELETE /api/question-bank/anomalies` 批量清理
  旧版题干（部首码位已失效）与乱码答案。清理是显式操作，Worker 命中前已会跳过，
  不会把乱码提交到平台。
- 题号兜底必须用 `\d+`：真实 qid 可能只有 3 位；`answerEditor<qid><n>` 末尾还有空序号，
  不能作为题号来源。
- 多空填空以页面 `tiankongsize<qid>` 为准；值为 `0`/空时回退到解析出的空数，
  否则 `build_submission` 只会填第 1 空，其余留空会被平台判为未作答。

## 考试链路（v2.2）

```text
考试列表 GET /exam/test?courseId&classId&ut=s&cpi&openc&enc
   └─ models/course.py::get_exam_list：解析 goTest(courseId, examId, relationId, endTime, paperId, isRetest, examEnc)
   └─ models/course.py::exam_notes_url：GET /exam/test/examcode/examnotes?courseId&classId&examId&cpi
        └─ parse_exam_notes：取 #startBtn[data] 的真实入口 + examCheck/captchaCheck/needCode
             ├─ needCode=1 → 提示需要考试码，中止（不启动考试）
             ├─ captchaCheck=1 或 examCheck=1 → 提示需要平台安全验证，中止（不启动考试）
             └─ 无风控 → 请求 #startBtn[data]（/exam-ans…&newMooc=true）
   └─ models/course.py::exam_start_url（回退）：tId=考试ID、id=relationId、newMooc=true；重考才走 /exam 旧路径
   └─ functions/deal_exam_room.py
        ├─ exam_form.parse_questions / parse_form / detect_submit_endpoints
        ├─ 一页一题（is_single_question_mode）→ 安全中止，不提交任何答案
        └─ 整卷页面 → 复用 deal_exam 的作答链路 → 表单回放交卷
```

- 考试列表里的 `examEnc` 是「这场考试」自己的 enc，与课程 `enc`、作业 `enc_work` 均不可互换。
- `tId` 必须是**考试 ID**（列表页 `goTest` 的第 2 个参数），不是 `paperId`；新版入口主机是
  `mooc1.chaoxing.com/exam-ans/...`，且带 `newMooc=true`。
- 学习通对进入考试有人机校验（`captchaCheck` / `examCheck`，手机端同样如此）。这是账号级的平台策略，
  程序不尝试绕过：命中即记录原因并中止，**不会开始考试计时**，也不会替用户交白卷。
  浏览器验证完成后可用下面的「答题页直连」继续（v2.2.2）。

## 考试答题页直连（v2.2.2）

```text
用户浏览器完成平台验证 → 复制带 enc 的答题页地址
   └─ app/task_model.py::ExamParams.url（校验 reVersionTestStartNew + chaoxing.com）
        └─ worker/runner.py：exam 且 url 非空 → functions/exam_room_url.py::ExamRoomByUrl
             ├─ core/exam_answer_page.parse_exam_url：courseId/classId/tId/id/enc/cpi/openc
             ├─ GET 该答题页（Referer=考试列表）
             │    ├─ finished（交卷成功页）→ emit work_result{already_done,detail}
             │    │     + exam_stats{already_done,note}，不再作答（v2.2.3 起带原因）
             │    └─ blocked（无权限/已结束/需验证）→ 中止，不绕过
             ├─ 循环：parse_answer_page（当前题/题型/选项/题量/剩余时间/隐藏字段）
             │    ├─ DealExam._answer_question（AI/缓存，复用作业链路）→ normalize_answer
             │    ├─ POST reVersionSubmitTestNew（tempSave=true，answer<qid>=答案）
             │    ├─ 响应 data=lastUpdateTime|remainTime|enc → build_next_url 取下一题
             │    └─ 末题（index>=total-1）→ 再 POST tempSave=false 交卷
             └─ 交卷成功后写答题缓存 + emit answer_result/work_progress/exam_stats
```

- 提交 query 只保留 `classId/courseId/testPaperId/testUserRelationId` + `cpi/tempSave/version=1`；
  多带 `keyboardDisplayRequiresUserAction=1` 会被服务端判「无效操作」。表单 action 的 `&amp;`
  必须 `html.unescape`。服务端接受不带 `pos` 签名的提交。
- 进度与统计沿用作业事件：每题 `answer_result` + `work_progress{current,total}`，
  整卷成功才有 `work_result`，失败抛出服务器原文，不伪造成功。
- 旧路径（不带 URL）保持不变：仍按考试列表处理，在平台验证处安全中止。
- 协议调研（逐题提交、`data` 滚动令牌、`tempSave`、超时自动交卷、`pos` 签名）见
  [`docs/research-exam.md`](research-exam.md)，本版本按真实 PC 页面行为实现并已真机验证。

## 课程同步与续跑（v2.2.1）

```text
启动 → app/main.py lifespan
   └─ scheduler.sync_on_start（默认 true）→ sync_service.sync_account(blocking=True)
        └─ worker/sync_runner.py（子进程）
             ├─ User.get_courses()
             ├─ 逐课 Course.get_mission_progress()：平台「已完成任务点 N/M」
             ├─ 逐课 emit sync_progress {done,total,course,mission_fn,mission_all}
             └─ emit sync_result {courses[...], course_errors[...]} → app 写 courses 表
```

- 任务点数量只能来自平台页面；解析失败不编造数字，宁可保留旧快照并写 `course_errors`。
- 发现阶段 0 个任务点时，`CourseExecution._finish_without_jobs()` 用 `mission_fn/mission_all`
  判断：还有未完成 → 直接失败并说明；确实全完成 → 明确成功并说明「没有需要处理的任务」。
- 续跑：`POST /api/tasks/{id}/resume` 对 `interrupted/stopped/failed` 用原 `params_json`
  重新排队（`retry_task` 语义），已完成部分由平台状态跳过；`paused/pausing` 仍是暂停恢复。
  前端在拿到新任务后会删除被替换的旧任务（`DELETE /api/tasks/{id}` 或按 `task_ids` 清理），
  避免失败原因与未完成项继续占着「需处理」列表；`retry_task` 本身仍保持幂等、不删原任务。


## 已完成记录与界面偏好（v2.2.3）

```text
GET /api/completed?feature&account_id&q&since&until&limit&offset
   └─ db.list_tasks(status=succeeded,failed,stopped,interrupted)
        └─ _completed_view = _task_view + answers_summary + answers_count
             + duration_seconds + outcome{status,reason} + exam{...}|null
             └─ reason 回退链：task.error → 考试已交卷说明 → _answers_note
```

- `_task_answers` 每任务查一次 `answer_result`（`latest=True`、按 `(media,index)` 去重），
  `_completed_view` 在循环里复用同一结果，**不再逐任务拉全量事件**。
- `GET /api/tasks/{id}` 的 `answers_note`：明细为空时给出可读解释（旧版本任务 / 考试考后无回顾 /
  纯视频任务），有明细时为 `""`；「AI 做题」页签据此显示提示条。
- 设置 `ui = {dismissed_resume_tasks: [...], completed_page_size: 30}`：
  前者是「不再提醒」的任务 id（去重、最多 100 条），**只隐藏列表内的任务**，
  新的中断任务仍会提醒；后者是「已完成」专页每页条数（10..100）。
  两者都通过既有 `PATCH /api/settings` 持久化，没有新增端点。

## 事件与前端

Worker 通过 `runtime.emit` 写事件，`app/database.py` 落库，`app/narrative.py` /
`app/presentation.py` 生成人话叙述与处置建议，前端经 SSE（`/api/events/stream`）收到后刷新。

- `answer_result`（逐题）：`index/total/media/question_type/question/options/answer/source/status/note`；
  `source` 为 `ai|cache|random|failed`，`status` 为 `answered|skipped|unreadable`。
- `GET /api/tasks/{id}` 返回 `answers[]`（按 `(media,index)` 去重取最新）与 `answers_summary`
  （answered/skipped/total/ai/cache/random/failed/submit_ok/submit_fail），任务详情「AI 做题」页签消费该结构。
- `exam_stats` 仍兼容旧字段 `tiku_hits`（v2.1 起恒为 0），不再展示「在线题库」。
- `GET /api/tasks/{id}` 另有 `live`：`activity/activity_at/elapsed_seconds/unit/eta_seconds/eta_source`。
  `eta` 优先用当前项速率推算（`(total-current)/(current/age)`），退化为任务级速率，老任务返回 null；
  前端浮动进度小窗与任务列表摘要消费该结构。
- 带 `already_done` 的 `work_result` 由 `presentation` 输出为「此前已完成」+ 原因详情，
  避免「已完成」看起来像是程序真的作答过。
- v2.3.0 起不再有通知子系统：失败与告警只作为任务事件落库（`sync_failed` / `task_failed` /
  `login_failed` 等），由 `presentation.describe` 归类（`login/llm/antispider/network/media/...`）
  并给出处置建议，前端在任务详情「诊断日志」与总览指标里消费，不再有独立的站内问题中心。

## 界面信息架构与交互（v3.0.0 重构）

前端按**单一职责**分页；同一信息只出现一次（详见 `DEV_DOC.md` 与 `docs/CHANGELOG.md` 的 v3.0.0 一节）：

| 页面 | 路由 | 职责 |
|---|---|---|
| 总览 | `#/overview` | 需要处理（带下一步动作）、正在执行、今日统计、最近结束、需要注意的动态 |
| 课程 | `#/courses` | 账号 × 课程的唯一入口：任务点进度、最近任务、创建任务、同步课程 |
| 任务 | `#/tasks` | 所有任务的唯一列表（进行中 / 需处理 / 已结束 / 全部），批量控制与历史清理 |
| 账号 | `#/accounts` | 增删改、验证登录、同步课程、登录缓存、账号文件损坏恢复 |
| 答题缓存 | `#/bank` | 搜索、导入、导出、清理异常与清空 |
| 设置 | `#/settings` | AI（含连接测试）、学习方式、调度、存储、界面与通知、备份、环境自检 |
| 迷你监控 | `#/mini` | Electron 小窗：运行中任务与暂停/停止 |

- **样式四层**：`frontend/src/styles/tokens.css`（浅色 + `[data-theme="dark"]` 两套令牌）→ `base.css` → `components.css` → `shell.css`；`style.css` 只做四行 `@import`。组件样式不写死颜色，只引用令牌。
- **基础件**：`components/ui/`（StatusPill / ProgressBar / Callout / EmptyState / ModalShell / Pagination / ToastHost / ConfirmHost）；任务相关在 `components/task/`（TaskTable / TaskActions / TaskCreateDialog / TaskDetail / LogViewer / UnitList / AnswerPanel / RunningBar / ScheduleDialog / CleanHistoryDialog）。
- **状态与数据**（`store.ts`）：
  - `refresh()` 只拉「账号列表 + 总览聚合」（轻量），`state.revision` 自增；页面用 `useLiveRefresh(fn)` 在 revision 变化时重新对账自己的接口，避免全局一次拉 4 个大列表。SSE 事件合并 500ms 后刷新，另有 10 秒心跳。
  - `act(key, fn, success)` 统一忙碌标记、成功/失败 toast 与刷新；失败不再写一个全局 `state.error`（那是旧版在多个弹窗里重复显示同一条错误的根源）。
  - `state.detailTaskId` 打开右侧详情抽屉（按 id 重新拉详情）；`state.createPrefill` 打开唯一的新建任务对话框；`state.capturedExamUrl` 存桌面验证窗捕获的答题页地址（一次性消费）。
  - `api.ts` 的 `ApiError` 带 `status / code / action / field / errors`；`describeError()` 把「做什么」拼进提示。`include_live` 是整数 `1`（后端参数是 int）。
- **SSE**（`services/events.ts`）：游标存 sessionStorage（`last_event_id=` 增量续传）；重复 id 丢弃；页面隐藏时断开事件流，回前台重建并全量对账；**补发的历史事件（>2 分钟）不发通知/提示**，避免每次打开页面把昨晚的失败重新弹一遍。
- **提示与确认**：toast 带级别（info/success/warning/error）与可选操作按钮（错误保留 8 秒）；`confirm()` 是 promise 形态，破坏性操作二次确认，清空类操作可用 `requireText` 要求输入「清空」。
- **弹窗栈**（`services/modal.ts`）：`ModalShell` 注册到模块级栈，`Esc` 只关闭最上层（此前 `stack/locks` 在每个实例各一份，Esc 会一次关掉两层且提前释放 `inert`）；外壳 `App.vue` 统一监听 Esc，主内容加 `inert`。
- **主题与通知**：`services/theme.ts`（light/dark/auto + localStorage）；`services/notify.ts`（任务结束发本机通知，页面在前台时不打扰；权限由设置页按钮申请）。
- **运行条**：贴底、不遮挡内容，替代旧版三个页面内浮动小窗（进度 / 逐题 / 告警）与顶栏小窗开关；折叠状态存 localStorage；总览页自身有执行面板时不再显示。
- **任务详情**：右侧抽屉，五个页签（概览 / 任务点 / 答题 / 日志 / 参数）；打开期间按 `eventRevision` 与 `revision` 合并刷新（500ms 防抖），日志页只在默认筛选时自动刷新，避免打断正在翻日志的人。
- **失败原因展示**　章节测验中断时，列表和详情优先展示 `stats.quiz_failure` 中的原因、重试记录及后续未开始的数量。其他任务沿用 `error`、`issues.summary` 与 `issues.items`。任务点页签用 `units` 展示计划顺序、`status_label` 和 `detail`。
- **执行记录**：`GET /api/tasks/{id}` 的 `unit_timeline` 从 `work_started/work_result` 事件恢复每个任务点的执行过程（`name/kind/status/detail/ts`）；「此前已完成」单列为 `already_done`，不与本次成功混淆。前端按任务点取最新一条，并用 `units` 补齐旧任务/事件已清理的记录；运行中的任务额外显示「执行中」及其实时说明。
- **目录读取阶段**：`work_plan` 之前任务点范围未知，概览用 `stats.activity`（`chapter_started` 的 `current/total`）显示「读取课程目录」进度；该阶段被停止时明确说明尚未处理任务点，避免 0/0 看起来像卡死。
- **视频网络中断**：`core.exceptions.is_network_error` 统一识别 DNS/连接/TLS/超时；网络失败先等 5 秒重试一次，重试后仍连续 3 个失败才取消后续视频并抛 `NetworkException`，已完成的计数保留；Worker 顶层把网络异常翻译成可执行提示。
- **列表与 live 快照一次取回**：`GET /api/tasks?include_live=1` 对非终态任务随行补 `live`；**不要**「拿完列表再对每个运行中任务各打一次 `/tasks/{id}`」——详情接口要查多次事件表 + 逐题明细，8 个任务就是 8 次往返。
- **同一账号串行调度**：`TaskManager._tick` 用 `_busy_accounts()` 跳过「该账号已有非暂停任务」的 pending 行；不同账号之间仍并行。同一 Cookie 同时开多个任务会把请求速率叠到 ~2.5 req/s，是实测触发 202 的主因之一。v3.0.0 起排队任务改为**分页扫描**（每页 200），队首属于忙碌账号时不会再饿死其它账号。
- **续跑必须幂等**：`TaskManager.retry_task` 在「同账号 + 同课程 + 同班级 + 同功能」已有在途任务时返回它而不新建（按条件精确查询，不受「最近 100 条」窗口限制；`stopping` 不算在途）。`retry` 只新建、不改原任务状态，而总览横幅按原任务判断，不幂等就会被连点放大（实测 9 秒内建了 26 个同课程任务）。
- **反爬判定（v2.5.4）**：`RequestClient` 的 UA 在**进程内固定**（同一 Cookie 不再在几十种浏览器之间跳变）；连续反爬计数在 200 正常返回时清零，第 2 次起冷却翻倍，达到 `ANTISPIDER_GIVE_UP_AFTER=3` 时 `needs_manual_verification=True`。所有抓取入口都必须检查该标志：判定需要人工验证时立即放弃并上报 `antispider_required` 事件，不得继续在冷却里重试。
- **反爬冷却跨进程共享（v2.5.5）**：冷却时间与连续计数写在 `<数据目录>/antispider_state.json`（原子替换 + 0.5s 读取缓存），时间基准用 `time.time()` 而非 `monotonic()`。改这部分务必保持跨进程可比性。
- **前后端路径一致性**：`node tools/audit_api_paths.mjs` 会把 `@router` 注册路径与前端 `request()/fetch()` 字面量做形状比对（参数段折叠成 `:x`），改接口名后跑一次，避免前端静默 404。
- **验收锚点（`tools/vue_check.py`）**：`.attention-card`（需要处理分级）、`.active-row`（正在执行）、`.rail-item`（账号/设置分组栏）、`.task-chip`（课程最近任务）、`.bulkbar`（批量操作条）、`.drawer`（任务详情）、`.diag-row`（环境自检）、`.feature-card`（新建任务的功能卡）、`.mini-task`（迷你监控）。改布局先跑 `python tools/vue_check.py`。

## 弹窗、抽屉与运行条（v3.0.0）

- **弹窗**：`components/ui/ModalShell.vue` 统一两种形态（居中 `modal` / 右侧 `drawer`），打开时注册到 `services/modal.ts` 的栈并聚焦第一个可操作元素；`Tab` 在最上层内循环，`Esc` 由 `App.vue` 调 `handleEscape()` 关闭最上层。外壳主内容在存在弹窗时加 `inert`，键盘与指针都到不了背景。
- **提示条**：`components/ui/ToastHost.vue` 固定在右上角，最多同时 4 条；相同文案同级别只保留最新一条；错误带操作按钮（如「查看详情」）。
- **确认框**：`components/ui/ConfirmHost.vue` 通过 `confirm()` 以 promise 返回；需要输入文字的破坏性操作在确认框内校验。
- **运行条**：`components/task/RunningBar.vue` 贴底显示运行/暂停/排队数量与最多 3 条任务卡（当前动作、进度、预计剩余），提供「全部暂停 / 全部停止 / 任务页」与折叠开关；不再有页面内浮动小窗。
- **层级**：`--z-runningbar`（30）/ `--z-sidebar`、`--z-topbar`（40）/ `--z-modal`（80）/ `--z-toast`（90），不写字面量。

## 「已完成」筛选（v2.5）

`GET /api/completed` 新增 `status` 参数（`succeeded,failed,stopped,interrupted`，逗号分隔），
筛选在 SQL 侧完成，返回的仍是带 `answers_summary` / `outcome` / `duration_seconds` / `exam`
的完整视图，`total` 与 `offset` 分页语义同时成立。

此前前端在状态筛选时改打 `/api/history` 取前 200 条本地过滤：分页被隐藏、逐题汇总与结果说明
也不在该接口的返回结构里，筛选后的行只能提示「点详情补齐」。`/api/history` 仍保留给
`tools/smoke_test.py` 与测试使用，职责是轻量列表。

## Worker 公共基座与进程治理（v2.4.0）

`worker/common.py` 是四类 runner（视频 / 会话同步 / 目录 / 课程）的公共基座：

- `build_base_config()` 统一配置组装——`session.rotate_ua=False`（会话同步不轮换 UA 的风控
  约定）在此显式化，runner 不再各自手写 dict。
- `terminate_gracefully()` 阶梯终止子进程：`taskkill`（无 /F，请求体面退出）→
  `CTRL_BREAK` 信号 → 强杀；替代各 runner 手写的收尾逻辑。
- `EventSink` 包装 stdout 事件通道：写入失败计满 3 次抛 `StopRequested`，防止主进程日志
  通道坏死后 worker 无限重试空转。

CLI 配置单源（`cli_copy/core/config.py`）：纯内存 schema，`_normalize_config` 统一钳制与
枚举校验；不再读写磁盘 YAML——一切配置由 API 从「偏好设置」下发。任务状态迁移由
`app/task_model.py` 的 `TRANSITIONS` 表驱动（`_EVENT_HANDLERS` 查表 16 类事件），
`_guard_status` 观察模式下非法迁移仅告警（`TASK_STATE_GUARD_STRICT=1` 切严格）。

## 日志系统（v2.4.0；v3.0.0 文件日志修复）

单通道结构化：CLI 侧 18 个文件的 `loguru` 直接调用全部收敛到 `core.runtime` 的
`_ModuleLogger`，以 `emit("log", …, stage="log")` 落为任务事件；前端任务详情「诊断日志」
按级别 / 关键词检索、游标分页。事件呈现由 `app/presentation.py` 集中分类：
`LOG_CATEGORIES`（关键词→分类）→ `EVENT_CATEGORIES`（事件映射兜底），
`HIDDEN_EVENTS`（`log` / `task_progress` / `media_progress`）不进活动流；`worker_exit` /
`worker_crash` 自 v2.4.0 T10 起可见。

- **文件日志跟着事件通道走**：`runtime.EventSink(file_path=…)` 在写 stdout 的同一把锁里
  追加 `data/logs/<task_id>.log`（带凭据/签名脱敏、10 MB 滚动为 `.log.1`、进程退出 `close()`）。
  以前另外挂的 loguru 文件 sink 收不到任何记录（CLI 侧日志不再经过 loguru），任务日志长期 0 字节。
  新任务启动时 `prune_task_logs()` 清理超过 `storage.log_retention_days` 的旧文件。
- **探测日志抑制**：`runtime.contextualize(instant_probe=True)` 是线程本地上下文，
  `_ModuleLogger` 在该上下文里不产出日志，worker 的 loguru 桥接 filter 也按同一上下文过滤。
  它同时修掉一个真实缺陷：`deal_video` 的「快速完成」探测以前因为 `_ModuleLogger` 没有
  `contextualize` 方法而抛出 AttributeError，被当成探测失败 → instant/hybrid 一律回退真实播放。

存储侧配套：`add_event` 缓冲（8 条或 2 秒）+ `executemany` 批量落库；超长 payload 截断；
SSE 游标预分配 `_next_event_id()`（表 MAX 与缓冲尾取大 +1），断线用 `Last-Event-ID`
增量重连不丢事件；任务事件按量保留清理（`tests/test_events_prune.py`）。

## 桌面壳与多窗（v2.4.0）

`desktop/src/main.cjs` 以**注册表模式**管理子窗：`childWindows: Map<route, BrowserWindow>`，
同 route 单实例复用、关闭=隐藏（可复现）。

- IPC：`windows:open(route, preset)` / `windows:close(route)`；`mini:open` / `mini:close`
  保留为迷你监控的语义别名。内置 `WINDOW_PRESETS`（迷你监控 340×220 无边框置顶）+
  未知 route 的 `FALLBACK_PRESET`（360×420）；渲染端仅可覆盖白名单 8 字段
  （title / width / height / minWidth / minHeight / frame / alwaysOnTop / skipTaskbar），
  其余 BrowserWindow 选项不透传；尺寸钳制下限（width≥200 / height≥140 /
  minWidth≥120 / minHeight≥100）。
- preload 桥：`coursearkDesktop.openWindow(route, preset)` / `closeWindow(route)`；
  前端 `frontend/src/desktop.ts` 封装并在浏览器端静默降级（返回 false）。
- 子窗加载 `${baseUrl}/#/${route}`（如 `/#/mini` 紧凑监控视图，2.5s 自刷新），
  与主窗共用同一后端与 `configureNavigation` 导航策略（内部放行、外链交系统浏览器）。
- 生命周期：`window-all-closed` 仅主窗销毁才退出（子窗隐藏不算退出信号）；`before-quit`
  连带销毁注册表全部子窗并 `stopBackend`；`second-instance` 聚焦主窗与全部可见子窗。
- 推迟 v2.4.1：dev 模式接 Vite dev server、托盘图标、崩溃自动恢复。

## 应用内安全验证窗（T16）

学习通对进入考试/作业有平台侧人机验证（滑块、考试码、人脸）。程序不绕过这些校验；
桌面端提供一条「验证在应用内完成、地址自动带回」的流程，替代 v2.2.2 的纯手动粘贴：

1. **导出登录态**：`GET /api/accounts/{id}/session/cookies` 返回已保存会话的 Cookie
   （无会话 409）。服务只监听回环，Cookie 不出本机。
2. **验证窗**：桌面壳新 IPC `verify:open`——按账号开 `persist:cx-<id>` 持久分区
   `BrowserWindow`，`session.setCookie` 注入登录态，UA 与 Worker 对齐；窗口不挂
   preload、不注脚本（验证由用户手动完成）；学习通域名留在窗内，其余链接交系统浏览器。
3. **被动捕获**：`webRequest.onBeforeRedirect/onCompleted`（filter `*://*.chaoxing.com/*`）
   监听带 `enc=` 的 `reVersionTestStartNew` / `doHomeWorkNew` / `selectWorkQuestion`
   与考试 start 跳转；命中后把地址 + 窗口 Cookie 经 `verify:captured` 发给主窗。
4. **回写与预填**：主窗渲染端 `POST /api/accounts/{id}/session/cookies` 把窗口会话
   Cookie 写回会话缓存（白名单字段 name/value/domain/path/expires/secure/httpOnly/
   sameSite），并把地址预填进新建考试任务的「考试答题页地址」（一次性消费）。
5. **防串扰**：验证窗期间不要对同账号并发创建任务——考试 `enc` 是滚动令牌，
   双端并发会互相作废（同类项目踩过的坑，见 research-github 调研增量）。

## 本机数据

网页版默认在项目 `data/` 中保存账号、配置、SQLite 数据库、日志和任务数据。桌面版使用 `%APPDATA%\AutoCxWebUI`，该目录名为兼容既有安装而保留。运行数据不随源码或安装包分发。

服务仅监听 `127.0.0.1`，并校验写请求来源；跨站网页无法调用本机接口。
