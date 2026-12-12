# DEV_DOC — 项目开发文档

> 本文件是本项目**唯一事实来源**（single source of truth）。
> 使用规则：新会话或切换模型后必须先通读本文件；**任何修改必须经用户明确批准**。
> 生成日期：2026-12-12（v3.0.0 重构动工前建立）；最后更新：2026-12-12（实施完成状态，经用户批准）
>
> 阅读顺序建议：本文件 → `docs/architecture.md`（协议与链路细节）→ `docs/CHANGELOG.md`（逐版变更）。

## 1. 项目概述

| 项 | 内容 |
|---|---|
| 项目名称 | 课舟 CourseArk |
| 一句话目标 | 超星学习通多账号本机学习工作台：集中管理账号、课程与学习任务，清楚展示进度与失败原因 |
| 目标用户 / 使用场景 | 在自己的 Windows 电脑上管理多个学习通账号的学生；长时间挂机执行任务，需要随时知道「在跑什么、卡在哪、为什么失败、下一步做什么」 |
| 仓库 | <https://github.com/Xinghe-0203/CourseArk>（本地 `D:\MyCode\CourseArk`） |
| 成功标准（v3.0.0） | ① 界面重新设计：同一信息只出现一次，课程/账号/任务的操作不再互相牵连，取消页面内浮动小窗；② 每个失败都能在界面看到**具体原因与下一步建议**；③ 后端不再有「静默吞异常」「纯文本 500」「数据被静默覆盖」；④ 补齐任务管理必需功能（定时开始、批量控制、历史清理、AI 连接测试、环境自检、完成通知、未完成项明细）；⑤ 全部测试与界面验收通过 |

**不做的事（平台风控边界，沿用既有约定）**：验证码、`captchaCheck`/`examCheck`、考试码、人脸校验一律不绕过；命中即记录原因并安全中止。同类项目中的「识别/绕过验证码」「绕过人脸」做法不引入。

## 2. 技术栈与运行环境

- **语言 / 框架 / 关键版本**：
  - 前端 Vue 3.5 + TypeScript 5.9 + vue-router 4（hash 模式）+ Vite 7 + Vitest 3；图标 `lucide-vue-next`；**不引入 UI 组件库**（样式全部自写，令牌驱动）。
  - 后端 Python ≥3.10（开发机 3.14）+ FastAPI + pydantic v2 + Uvicorn；SQLite（WAL）。
  - 桌面壳 Electron 44（`desktop/`），复用同一套前端与后端。
  - 业务实现 `cli_copy/`（AutoChaoxingCLI 副本）：requests + lxml + loguru + fonttools + Pillow + pyDes。
- **包管理 / 依赖来源**：`frontend/package.json`（npm）、`requirements.txt` / `requirements-dev.txt`（pip）、`desktop/package.json`。
- **运行与构建命令**：

  ```bash
  # 开发环境（仓库根目录）
  python -m venv .venv && .venv/Scripts/python.exe -m pip install -r requirements-dev.txt
  npm --prefix frontend ci

  .venv/Scripts/python.exe -m pytest tests cli_copy/tests -q     # 后端 + CLI 副本
  npm --prefix frontend test                                     # 前端单测
  npm --prefix frontend run build                                # vue-tsc --noEmit + vite build → webui_static/vue
  node tools/audit_api_paths.mjs                                 # 前后端接口形状比对
  .venv/Scripts/python.exe tools/ui_check.py --serve --port 8899 # 隔离数据 + 停用调度的预览服务（不连接学习通）
  .venv/Scripts/python.exe tools/vue_check.py                    # 无头浏览器界面断言 + 截图（不连接学习通）
  .venv/Scripts/python.exe tools/smoke_test.py --mock            # 真启服务与 Worker（mock，不访问学习通）
  npm --prefix desktop test                                      # 桌面壳单元测试
  ```

- **外部服务 / API（只记录来源与用途）**：
  - 超星学习通（`*.chaoxing.com`）：登录、课程/章节/任务点、作业/考试页面 —— 仅由 Worker 子进程访问。
  - OpenAI 兼容大模型接口（默认 DeepSeek）：AI 作答；地址/密钥/模型在「设置 → AI 服务」配置，密钥只存本机 SQLite。
- **本机开发环境备注**：Playwright 的 Chromium 需可用，或本机装有 Edge/Chrome（`tools/ui_check.launch_browser` 会依次尝试）。`.venv/`、`.tmp-*/` 已被 git 忽略。

## 3. 架构与目录结构

- **整体架构**：

  ```text
  Vue 3 / TS ──HTTP + SSE── FastAPI (app/)
                              ├─ SQLite data/webui.db（设置、账号会话、课程、批次、任务、事件）
                              ├─ data/accounts.json（账号凭据，原子写）
                              ├─ 子进程 worker/*.py ── cli_copy/（业务实现）
                              └─ data/antispider_state.json（跨进程共享的反爬冷却状态）
  Electron (desktop/) ── 启动随包 Python ── 加载同一套 Vue 页面
  ```

- **核心模块与职责**：

| 模块 | 职责 | 关键文件 |
|---|---|---|
| 服务入口与视图序列化 | 惰性单例 `db/hub/manager/sessions`、请求模型、`_task_view`/`_completed_view`/`_live_view`/`_event_view`、静态托管 | `app/main.py` |
| 路由（按域） | system / overview / accounts / workspace / tasks / settings / bank；一律 `from .. import main` 在**调用时**取单例 | `app/routes/*.py` |
| 统一错误处理 | `ApiError`、全局异常处理器（未捕获异常 → JSON 500 + 错误引用号）、422 友好化 | `app/errors.py` |
| 设置 | 默认值、规范化/校验、密钥脱敏、导入导出、`adjustments`（被自动调整的字段回执） | `app/settings.py` |
| 调度与状态机 | 批次/任务落库、同账号串行 + 全局并发上限、公平调度、控制命令、续跑幂等、重启恢复、保留期清理 | `app/task_manager.py`、`app/task_model.py`、`app/control.py` |
| 持久化 | 单连接 + 线程锁 + WAL；事件批量缓冲；批量预取 | `app/database.py`、`app/store.py` |
| 账号 | `accounts.json` 读写、登录/同步状态、损坏文件保护 | `app/accounts.py` |
| 子进程服务 | 会话获取、课程同步、作业/考试目录（各自一个 runner 子进程） | `app/session_service.py`、`app/sync_service.py`、`app/catalog_service.py`、`app/subprocess_runner.py` |
| 诊断与自检 | 运行环境检查（依赖、AI 配置、账号文件、反爬状态、调度、存储、日志）与建议 | `app/diagnostics.py` |
| AI 连通性测试 | 用当前地址/密钥/模型发最小请求，失败分类（认证/地址/网络/限流）且不回传密钥 | `app/llm_check.py` |
| 答题缓存 | 统计、搜索、导入导出、异常记录清理 | `app/question_bank_manager.py` |
| 事件叙事 | 事件 → 人话（`narrative`）与分类/处置建议（`presentation`） | `app/narrative.py`、`app/presentation.py` |
| Worker | 任务/会话/同步/目录四类 runner；`EventSink` JSON Lines 上报；控制文件轮询 | `worker/runner.py`、`worker/common.py`、`cli_copy/core/runtime.py` |
| 前端基础层 | 请求、类型、根状态、纯逻辑模块（均有单测） | `frontend/src/{api,types,store}.ts`、`{format,live,mission,course,catalog,answers,overview,settingsSchema}.ts` |
| 前端服务层 | 提示条、确认框、弹窗栈、SSE 客户端、主题、系统通知 | `frontend/src/services/{toast,confirm,modal,events,theme,notify}.ts` |
| 前端界面 | 外壳（侧栏/顶栏/运行条）+ 六个页面 + 任务对话框/详情抽屉 + UI 基础件 + 账号/题库对话框 | `frontend/src/App.vue`、`views/*`、`components/{ui,task,account,bank}/*` |
| 样式 | 令牌（含深色主题）→ 基础 → 组件 → 外壳 | `frontend/src/styles/{tokens,base,components,shell}.css` |
| 验收工具 | 隔离数据种子 + 无头浏览器断言/截图；接口形状审计 | `tools/ui_check.py`、`tools/ui_seed.py`、`tools/vue_check.py`、`tools/audit_api_paths.mjs` |

- **前端页面与信息架构（v3.0.0）**：

  | 页面 | 路由 | 只负责 |
  |---|---|---|
  | 总览 | `#/overview` | 一眼看清：状态条、**需要处理**（带下一步动作）、正在进行的任务、今日统计、最近结束 |
  | 课程 | `#/courses` | 账号 × 课程的唯一入口：任务点进度、当前任务状态、为所选课程**创建任务**、同步课程 |
  | 任务 | `#/tasks` | 所有任务的唯一列表（进行中 / 需处理 / 已结束 / 全部），批量暂停/继续/停止/续跑/删除，清理历史，打开详情 |
  | 账号 | `#/accounts` | 账号增删改、登录状态与原因、验证登录、同步、登录缓存 |
  | 答题缓存 | `#/bank` | 搜索、导入导出、清理异常缓存 |
  | 设置 | `#/settings` | AI 服务（含连接测试）、学习方式、调度与运行、存储、界面与通知、备份迁移、环境自检 |

  旧路由 `#/progress` 重定向到 `#/courses`；`#/mini` 仍是桌面迷你监控子窗视图。

## 4. 约定与规范

- **代码风格**：Python 遵循现有风格（中文注释、模块级 docstring）；前端 TypeScript `strict` + `noUnusedLocals/Parameters`，`vue-tsc --noEmit` 即类型门禁；无 lint 脚本。
- **命名约定**：后端 snake_case；前端组件 PascalCase 文件名（`TaskDetail.vue`），CSS 类 kebab-case；状态类名与后端 status 字符串一致（`.status.running` 等）。
- **分支 / 提交规范**：中文 Conventional Commits（`feat(ui):`、`fix(api):` …），正文写根因、改动与验收结果。**未经用户要求不提交、不推送**。
- **测试策略**：
  - `tests/`（后端）与 `cli_copy/tests/` 使用临时数据目录（`tests/conftest.py::sandbox`），不连接学习通；
  - 前端纯逻辑模块配 `*.test.ts`（Vitest）；
  - `tools/ui_check.py` 用隔离种子数据 + 无头浏览器做界面验收并出截图；`tools/smoke_test.py --mock` 走真实进程链路；
  - 改前端必须 `npm --prefix frontend run build` 并随改动一起保留 `webui_static/vue/`（入库的构建产物）。
- **特殊注意事项（坑、禁忌）**：
  - 路由模块**禁止**顶层 `from ..main import db`（测试会整体替换单例）；`sync_service`/`session_service`/`catalog_service` 必须保留模块级 `import subprocess`（测试的 patch 锚点）。
  - `_register_routes` 直接并入 `APIRoute`（`include_router` 在本机会被包成惰性 `_IncludedRouter`，测试按 path 找 SSE endpoint）。
  - `PATCH /api/settings` 的响应被 `tools/smoke_test.py` 直接当设置字典读取：只能在**顶层**追加附加键（如 `adjustments`），不得改变既有键。
  - `/api/overview` 的七个顶层键、`/api/settings` 的 `storage.{backend,table,host_mode}` 被冒烟测试断言。
  - 平台风控边界见第 1 节；作业/考试协议细节见 `docs/architecture.md`（`token`/`totalQuestionNum`/`enc` 不可互替等）。
  - 反爬冷却状态是**全局单文件**（不分账号）：任一 Worker 的请求成功即清零。
  - 界面验收工具必须保持「不连接学习通」：`tools/ui_check.prepare()` 需关闭启动自动同步并屏蔽会话/同步/目录子进程。
  - **不使用子代理**：分析、实现与验证全部在主会话内完成（用户 2026-12-11 明确要求）。
  - 界面原则：同一信息只出现一次；破坏性操作必须二次确认；禁用的主按钮必须说明原因；错误就地显示并提供重试；不做页面内浮动小窗（实时进度用贴底「运行条」，不遮挡内容）。
  - **弹窗必须用 `components/ui/ModalShell.vue`**：它 Teleport 到 `body`，且注册到 `services/modal.ts` 的栈（Esc 只关最上层）。外壳在弹窗打开时给 `.shell` 加 `inert`；任何「在页面组件里自己渲染」的弹窗会被一起冻住（按钮看得见、点不动——用户反馈过）。
  - **表单主按钮不要静默禁用**：点击时校验、把原因写到字段下方并聚焦第一个无效字段（保存中/权限未就绪等确有文字说明的场景除外）。
  - `GET /api/tasks?include_live=` 传**整数** `1`；前端 `TaskQuery.include_live` 也是 number。
  - `tests/conftest.py::sandbox` 会拦截四类 Worker 子进程（`runner/sync_runner/session_runner/catalog_runner`），防止用例停留超过调度一拍时真实登录假账号；验证启动参数的用例自行 patch `subprocess.Popen`。

## 5. 当前状态

> 本节是**实施结果快照**（2026-12-12，经用户批准更新）。日常进度以 `docs/CHANGELOG.md` 的 v3.0.0 条目与工作区代码为准；更新本节仍需用户批准。

- **当前阶段**：v3.0.0 实施完成，等待用户验收与是否提交的决定；改动全部保留在工作区 `refactor/v3` 分支（**未提交、未推送**）。
- **已完成**：
  - **界面**：6 页 + 迷你子窗的信息架构；唯一的新建任务对话框（多账号多课程/条目勾选/粘贴考试地址/定时/备注/预设）；右侧任务详情抽屉（概览/任务点/答题/日志/参数）；贴底运行条；深色主题；带级别的 toast、promise 确认框、栈式弹窗、本机系统通知；旧的三个浮动小窗、`windows/` 模块与重复的课程表/任务表全部删除。
  - **任务管理**：失败原因具体到任务点（`detail` → `issues`/`units`，旧任务读取时补全）；定时开始 `not_before`；排队位次与等待原因；批量暂停/继续/停止/重新执行/删除；历史清理（预览、按状态/时间/保留最近 N 条）与保留期自动清理；批次备注；任务文件（含明文密码）退出即删。
  - **后端加固**：统一错误处理（`app/errors.py`，422 人话 + JSON 500 引用号）；设置严格校验与 `adjustments` 回执、只读键剔除；账号文件损坏保护与备份恢复；调度公平（分页扫描，不再饿死其它账号）；重启不再误伤排队任务；续跑幂等精确查询（不受 100 条窗口限制）；事件 id 水位（删除历史后 SSE 不再丢新事件）；题库开关生效、统计轻量模式、预览分块；AI 连接测试（`app/llm_check.py`）；环境自检（`app/diagnostics.py`）；总览 `attention` 聚合；Worker 退出码翻译。
  - **测试与验收**：pytest **669 passed / 2 skipped**（基线 598；新增 71 用例：`tests/test_v3_backend.py`、`tests/test_v3_tasks.py`）；vitest **41 passed**；`vue-tsc --noEmit` 与 `vite build` 通过；`tools/vue_check.py` **21/21**；`tools/smoke_test.py --mock` **53/53**；`node tools/audit_api_paths.mjs` 全部匹配；`npm --prefix desktop test` 8/8。
  - **工具链修正**：`tests/conftest.py::sandbox` 拦截四类 Worker 子进程（用例不会再真实登录假账号）；`tools/ui_check.prepare()` 关闭启动自动同步并替换会话/同步/目录/打开浏览器入口（界面验收不再联网）。
  - **用户反馈修复（2026-12-12）**：① 页内渲染的弹窗被外壳 `inert` 冻住（「添加账号」等看得见、点不动）→ `ModalShell` Teleport 到 `body`；② 添加账号按钮空表单时静默禁用 → 改为点击校验 + 字段级原因 + 聚焦第一个无效字段。
  - **版本与文档**：版本号统一 **3.0.0**（`app/__init__.py`、frontend/desktop 的 `package.json` 与 lock）；README、`docs/CHANGELOG.md`（v3.0.0 完整条目）、`docs/architecture.md`、`CLAUDE.md`、`docs/research-github.md` 已同步。
- **进行中**：无。
- **待确认**：是否提交/推送；用户实际点验后的反馈（按 `docs/CHANGELOG.md` 继续记录）。
- **验收产物 / 遗留**：截图与 `report.json` 在 `docs/vue-validation/`（被 git 忽略）；临时目录 `.tmp-ui-audit/` 已删除；正式 `data/` 未被测试写入。

## 6. 决策记录（ADR-lite）

| 日期 | 决策 | 备选方案 | 理由 |
|---|---|---|---|
| 2026-12-12 | 前端整体重写，不引入 UI 组件库 | 在旧组件上修补；引入 Element Plus / Naive UI | 旧界面经多轮叠加已结构性重复（同一批运行任务出现 6 处、课程表 4 份、3 个浮动小窗 + 开关）；自写令牌化样式体积小、可完全掌控深色主题与信息密度 |
| 2026-12-12 | 「课程进度」与「学习任务（按账号）」合并为「课程」页；「已完成」并入「任务」页的状态页签 | 保留 7 个页面 | 两处课程表内容相同；已完成/任务历史/最近完成是同一数据的三种呈现 |
| 2026-12-12 | 取消账号级勾选与页面内三个浮动小窗；实时进度改为贴底「运行条」 | 保留浮窗但重排 | 「账号勾选 → 课程勾选 → 两种建任务按钮」语义互相牵连；浮窗遮挡内容且有独立的开关/最小化状态 |
| 2026-12-12 | 新建任务只有一个对话框、一个模型（账号 → 课程 → 内容 → 选项）；入口有三处但语义相同（顶栏按钮、课程行快捷、选择条） | 保留向导 + 选择条两套入口 | 消除「为所选账号新建任务 / 创建所选 N 门课程任务」两个含义不明的按钮 |
| 2026-12-12 | 全局异常处理器返回 JSON（含错误引用号），不改变既有 4xx 语义与状态码 | 只逐个路由 try/except | 任何未捕获异常都不应变成纯文本 500；集中处理可统一日志与前端展示 |
| 2026-12-12 | 设置校验采用「规范化 + `adjustments` 回执」而非直接报错拒绝 | 非法值一律 422 | 与既有行为（静默钳制）兼容，同时把「被调整了什么」告诉用户 |
| 2026-12-12 | 定时开始存为任务字段 `not_before`，调度器跳过未到期的 pending 任务 | 独立调度表/定时任务系统 | 实现面最小；停止/删除等控制语义复用 |
| 2026-12-12 | 任务失败原因在 Web 进程由 `stats.work.units` 汇总（单元带 `detail`） | 在 Worker 里拼文案 | 单元数据本就在 Web 进程聚合，可同时服务列表、详情与「需要处理」 |
| 2026-12-12 | 完成通知用浏览器/系统通知（`Notification` API），默认开启、可关闭 | 恢复外部推送（Server酱/Bark/Telegram） | v2.3.0 已移除外部推送；本地通知零依赖、无隐私外发 |
| 2026-12-12 | 版本号升到 3.0.0 | 2.6.0 | 界面与路由为不兼容重构 |
| 2026-12-12 | 不提交、不推送，改动留在工作区的 `refactor/v3` 分支 | 直接提交到 main | 用户未要求提交；按约定默认分支上先开分支 |

## 7. 变更记录

| 日期 | 变更内容 | 批准人 |
|---|---|---|
| 2026-12-12 | 初版建立：项目概述、技术栈、架构与 v3.0.0 信息架构、约定、状态、决策记录 | （创建无需批准；已向用户说明） |
| 2026-12-12 | 状态更新：v3.0.0 实施完成（界面/任务管理/后端加固/测试验收数字/用户反馈修复）；修正命令、模块清单与约定（弹窗 Teleport、按钮禁用说明、include_live 整数、测试守卫） | 用户（“修改 DEV_DOC.md”） |
