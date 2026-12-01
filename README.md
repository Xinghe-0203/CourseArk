# 课舟 CourseArk

> 超星学习通多账号本机学习工作台

课舟集中管理多个学习通账号的课程和学习任务。网页端与 Windows 桌面端共用本机 FastAPI 服务；独立 Worker 执行任务，并在工作台展示进度、近期结果和需要处理的问题。

## 功能

- 多账号课程工作台：查看账号状态、课程、执行中的任务和最近结果。
- 课程任务点：处理章节内的视频、音频、阅读、文档、图书、测验，以及平台已有的投票和讨论任务点。
  任务点进度来自平台「已完成任务点 N/M」，每次打开程序会自动同步各账号课程；平台显示还有
  未完成任务点、但页面里识别不到具体任务时，任务会明确失败并写清原因，不再静默显示「已完成」。
- 中断续跑：中断、停止或失败的任务可在任务记录里点「继续执行」，按原参数重新排队（已完成的部分
  会按平台状态自动跳过，不会重复提交）。
- 独立作业：单独创建并处理课程“作业”页中待处理且未过期的作业；按作业页面里真实的
  `<form>` 回放提交（token、`totalQuestionNum`、`answerwqbid` 等字段与浏览器 `serialize()` 一致），
  提交前先调用平台的 `work/validate` 校验作业是否可提交。新建任务时可先「加载列表」，
  勾选要处理的作业（默认全选）。
- 独立考试（v2.2）：读取课程的考试列表（状态、考试窗口、限时），可勾选要作答的考试；
  进入考试页后用同一套 AI 作答链路逐题作答，并优先按页面真实表单回放交卷。
  「一页一题」的考试会被识别并安全中止（不会提交半份答案）。若平台要求在进入考试前完成
  人机校验（验证码）或输入考试码，程序会明确提示并**不会启动考试、也不会尝试绕过**；
  可在考试列表点「在浏览器中打开」手动完成验证。
  **桌面版应用内验证窗（v2.5.0）**：考试条目的「打开考试页」会在应用内打开一个
  带本机登录态的 Chromium 窗口，你手动完成平台安全验证后，程序自动捕获答题页地址
  （带 `enc=`）并填进新建考试任务，无需再手动复制；验证后的会话同时回写，
  保证后续逐题作答与验证在同一登录态上进行。
  **粘贴答题页地址（v2.2.2 起，真实考试已验证）**：在浏览器里进入考试后，把地址栏里带
  `enc=` 的答题页地址粘贴到新建考试任务里，程序即可逐题 AI 作答、自动下一题并交卷。
  说明见 [`docs/CHANGELOG.md`](docs/CHANGELOG.md)。
- AI 做题：只保留 AI 作答链路，逐题实时展示题干、选项、答案与来源（AI / 答题缓存 / 随机 / 未识别），
  答案先过题型校验（判断题归一为 true/false，选择题必须落在选项字母内）；无法可靠作答时按策略跳过。
  提示词会带上课程与作答内容（作业/考试名称）的上下文，并要求模型给出最可能答案而不是留空。
- 进度小窗：任务运行时右下角浮动小窗显示「正在做什么、已用时、预计剩余」，任务列表同步显示一行摘要。
- 答题缓存：AI 答对的题会存进本机 SQLite 缓存，下次遇到相同题目直接复用，不再重复调用 AI；
  缓存可在「答题缓存」页搜索、导入、导出、单条删除或一键清空。
- 任务控制：按账号或跨账号暂停、继续、停止；查看任务进度、逐题明细与历史。
- 诊断日志便于定位问题：任务详情里可按分类与级别筛选，也可下载完整日志。
- 题干乱码修复（v2.5.2）：用户反馈「提交的答题内容是乱码字」，回放日志后确认**答案本身没问题**，
  乱码在**题干与选项**——学习通的加密字体把真实汉字换成部首字形，轮廓反查只能查到部首码位，
  于是出现 `⽤`（U+2F64）、`⻚`（U+2EDA）、`⻅`（U+2EC5）这类「看着像字、其实是部首」的字符。
  参考表 `font_map_table.json` 里这些部首码位**没有汉字孪生**（`uni7528`「用」根本不在表里），
  所以必须做码位归一。新增 `cli_copy/core/text_norm.py`：康熙部首与兼容表意区走 Unicode NFKC
  （实测覆盖 214/224），部首补充区 `U+2E80–U+2EFF` 用 114 条内置表（NFKC 只覆盖 2 条，简体优先）；
  在 `font_decoder` 的轮廓映射与位图兜底两处**解码源头**归位，题干、选项、答题缓存 key 一并干净。
  旧题库缓存会因题干变化 miss 一次，不影响正确性。详见
  [`docs/CHANGELOG.md`](docs/CHANGELOG.md) 的「题干里的部首字符归位（v2.5.2）」一节。
- 填空答案乱码拦截（v2.5.3）：字体轮廓反查失败时还会留下「能显示但不是原字」的
  生僻字（`忑速忝忔忞忟…`），模型照抄就会提交乱码答案。新增 `cli_copy/core/answer_quality.py`，
  在题干解析、作答、答案缓存三层拦截；答题缓存页会提示旧版/疑似乱码记录，并可二次确认后
  一键清理（旧缓存题干里的部首码位在 v2.5.2 归一后已无法命中）。
- 反爬冷却跨进程共享（v2.5.5）：你指出「同一个账号用原版 CLI 能完整刷 Photoshop，
  课舟却刷不动」——这个对照直接定位了根因。原版 CLI 是单进程、`RequestClient` 单例，
  反爬冷却天然全局唯一（三个日志里 202 为 **0** 次）；课舟每个任务一个 Worker 子进程，
  冷却只存在各自进程内存里，A 在冷却时 B 照常请求，平台看到「永远有人在请求」，
  202 被无限续期（实测 145 次）。现在冷却时间与连续计数写到
  `data/antispider_state.json`，所有 Worker 共享；同时修掉「继续执行」不幂等
  （实测同一课程 9 秒内被建了 26 个任务，20 个 Worker 同时抓同一门课）。
- 反爬处理重构（v2.5.4）：解决「刷 Photoshop 这类长章节课程总是不成功」。取证发现
  一门 121 章的课程抓到第 48~60 章必触发 202，此后每页都死在同一次冷却里（单章实测
  空转 49 分钟）。三个根因都已修掉：① UA 改为进程内固定（此前每个请求都随机换 UA，
  同一 Cookie 在几十种浏览器间跳变，是最明显的脚本指纹）；② 连续反爬改为指数退避，
  达到 3 次即判定「需要人工验证」并立即收手，不再无限冷却重试；③ 同账号改为串行调度
  （同一 Cookie 同时跑 3 个任务会把请求速率叠到 ~2.5 req/s）。撞墙时任务详情会直接给出
  「请在学习通完成人机验证」的警示条，而不是耗时间后继续撞下一章。
- 界面信息与操作补齐（v2.5.3）：总览加「今日」统计条（任务点/答题/缓存/AI/提交/并发/
  缓存命中率）与「最近异常」条（按文案归并 + 次数）；调度队列每行可直接暂停/继续/停止单项任务；
  账号列表显示登录三态徽标、失败原因与打码手机号；课程弹窗给出任务点合计；学习任务页把
  「查找/全选」与「批量操作/创建任务」分成工具条和选择条；答题缓存导出收成一个下拉；
  偏好设置删除与「学习方式」重复的 tab。
- 提交失败修复（v2.5.1）：按实机日志修掉四类「科目提交失败」。① `answerwqbid`
  只写已作答题号，而页面 `ready2Submit()` 填的是**全部题号**——只要少答一题，
  平台就回「无效的参数：code-2」（全库统计：全题成功 25 次、全失败 35 次、
  部分成功 0 次）。现改为从页面控件反推全部题号。② 主观题被页面标成「单选题」
  且无选项时曾被判不可读而整题丢弃（题干「液压系统由哪几部分组成？」就是），
  现按 `textarea` / 填空数改判为填空或简答。③ `api/work` 只回空壳时（日志里
  「共 0 道题」）回退到 `doHomeWorkNew` 详情页再解析。④ 直播心跳 `saveTimePc`
  缺 Referer 一律回 `@fail`，未开播的直播也不再记成失败而是 `skipped`。
  任务详情的失败说明同时从统一的「部分内容未完成」改为具体原因。详见
  [`docs/CHANGELOG.md`](docs/CHANGELOG.md) 的「提交失败排查与修复（v2.5.1）」一节。
- 留白与行高修正（v2.5.0）：实机截图里账号竖列「刘畅」与「23 门 · 1071 / 1206 任务点」、
  课程行「5 / 24」与「待完成 19」字面压在一起。根因是按钮基类的 `line-height:1` 被内部多行文本
  继承（汉字字身约 1.15em 超出 1em 行盒），已补全局兜底 `button b/strong/small { line-height:1.45 }`
  并给每处标题/说明写显式行高；全站表头 28→34px、行内 padding 提到 11~15px、账号竖列每项约 52px、
  进度小窗 300px、浮窗 340px。另修两处缺陷：课程表「完成度」末列百分比与「查看」贴边（改
  `minmax(0,1fr) 40px auto` + 右对齐）、新建任务弹窗底部按钮被裁（`.modal-body` 补
  `flex:1 1 auto; min-height:0`，`.wizard-foot` 用负 margin 吃掉 padding-bottom）。详见
  [`docs/CHANGELOG.md`](docs/CHANGELOG.md) 的「留白与行高修正（v2.5.0）」一节。
- 课程进度页与学习任务二级菜单（v2.5.0）：新增 `#/progress`「课程进度」主页面，按账号分组把
  「账号 × 课程 × 平台任务点」一次摊平（页头总进度条 + 三格事实条 + 搜索/范围筛选，每段四列
  「课程 / 平台任务点 / 本轮任务 / 完成度」）；学习任务页改为竖向二级菜单——左侧 238px 账号竖列
  （勾选框 + 账号名 + `N 门 · fn / all 任务点` + 执行状态点，sticky 跟随），右侧只渲染选中账号的详情，
  课程区从卡片网格改为四列行式表格；任务点进度只显示数字（`fn / all` + `待完成 N`），
  不再和状态徽标里的「已完成」撞词。共用口径抽到 `frontend/src/course.ts`（`courseKey` /
  `taskForCourse` / `courseRows`）。`tools/vue_check.py` 57 项全过。详见
  [`docs/CHANGELOG.md`](docs/CHANGELOG.md) 的「课程进度页与学习任务二级菜单（v2.5.0）」一节。
- 界面重做（v2.5.0）：样式拆成 `frontend/src/styles/` 的 tokens / base / shell / windows 四层
  （冷灰纸面 + 仪器墨蓝 + 交通灯语义色），顶栏承载页面标题；总览删掉重复的四张指标卡、环形仪表
  与三条比例条，改为「续跑条 → 单块执行摘要 → 调度队列表格 → 执行中账号 → 最近完成」；账号与课程、
  已完成、答题缓存、任务记录改为行式表格；学习任务卡不再卡内滚动（后续一轮又改为竖向二级菜单）。
  同时修掉三处真实缺陷：`RouterView` 上的 `@select` 把原生 Event 当任务传给抽屉导致整页被 `inert` 锁死、
  迷你窗被套上侧栏与顶栏、迷你窗已用时算出 `497823:05:24`。详见
  [`docs/CHANGELOG.md`](docs/CHANGELOG.md) 的「界面重做（v2.5.0）」一节。
- 检查、清理与界面打磨（v2.5.0）：删除 `.tmp-gate/`、`.tmp-ui/`、重复技能包等约 26 MB 本地垃圾，
  并修掉 `tests/test_nplus1.py` 把临时目录写到**仓库外**的缺陷；清除 v2.3.0 遗留的最后几处通知痕迹；
  修一批真实交互缺陷——进度小窗开关是死按钮、两个浮窗完全重叠、Esc 一次关掉两层弹窗、
  「已完成」页筛选时不能翻页且丢字段、停止类操作无确认、搜索无结果误报「暂无账号」、
  空状态是死胡同、新建任务主按钮灰着不说原因；`tokens.css` 补齐 `--r-pill` 等被引用却未定义
  的令牌并真正用到按钮/输入/弹窗/状态胶囊上。详见
  [`docs/CHANGELOG.md`](docs/CHANGELOG.md) 的「检查、清理与界面打磨（v2.5.0）」一节。
- v2.4.0 工程质量版：CLI 移植遗留清理（配置单源、任务状态机、N+1 查询消灭、存储与日志通道
  加固——120 任务下列表页 SQL 142→4 条）；页面按实际信息重排（总览接 `/api/overview` 真值、
  调度队列可见、已完成页服务端筛选、题库统计接真值、任务详情日志检索分页与续跑链）；
  Electron 桌面壳通用多窗（`windows:open` 注册表，迷你监控之外可开任意前端路由小窗，
  网页端静默降级）；任务事件按量保留 + SSE 断线增量重连。
- v2.3.0 起移除「通知」子系统（站内问题中心、顶栏铃铛、Server酱 / Bark / Telegram 外部推送
  与对应设置项一并删除），失败原因改为直接写入任务事件，在任务详情与总览里查看。
- v2.3.0 界面分区重做：导航按「工作台 / 档案 / 系统」三组划分——**总览只讲状态摘要与运行中任务、
  学习任务是唯一管理课程与任务的地方、账号页只管账号与登录**。顶栏统一显示「账号 / 课程 /
  运行中」三个数字（与各页取同一份聚合数据，不再出现「总览 2 门课程、学习任务页 18 门」的
  口径冲突）；侧栏底部常驻引擎心跳（服务状态、运行中/暂停数量、端口）；学习任务页去掉卡片内
  滚动条并让同行卡片等高；进度小窗默认最小化成一条贴边标题栏，不再长期压住页面卡片；总览补
  「最近完成」摘要。
- v2.2.4 前端修复：提示条（toast）不再被上一条的计时器提前清除；「已完成」页的状态筛选按接口
  上限 100 取最新一批后再本地过滤，截断时有提示条，空状态区分「筛选无结果」与「确实还没有数据」。

> v2.1 起**移除了在线题库**（enncy / icodef / datam 及其 token 配置），旧配置里的 `tiku` 组
> 与 `answer.fallback_to_tiku` 会在读取时自动丢弃，旧 `answer.mode: tiku` 归一化为 `ai`。
> 变更与根因说明见 [`docs/CHANGELOG.md`](docs/CHANGELOG.md)。

## 使用

### 网页版

Windows 双击 `start.bat`，或在项目目录执行：

```powershell
.\start.bat
.\start.bat --port 8850
.\start.bat --check
```

默认地址为 <http://127.0.0.1:8848>。需要 Python 3.10 或更新版本；启动器会在用户目录建立独立虚拟环境并准备依赖。服务仅监听本机回环地址。

也可手动运行：

```powershell
python -m pip install -r requirements.txt
python run.py
```

### Windows 桌面版

在 [GitHub Releases](https://github.com/Xinghe-0203/CourseArk/releases) 下载：

- `CourseArk-2.5.3-Setup.exe`：Windows x64 安装版（v2.5.5 建议重新打包）。
- `CourseArk-2.5.3-Portable.exe`：Windows x64 便携版。

桌面版内置 Python 运行时，不要求最终用户安装 Python 或 Node.js。关闭应用时会停止本机服务和 Worker。为兼容现有安装，桌面数据目录继续使用 `%APPDATA%\AutoCxWebUI`；安装包不包含账号、配置、答题缓存或任务数据库。

### 独立作业失败怎么排查

作业页面的结构和提交参数会随平台更新而变化。遇到「提交失败」「题干识别成课程标题」「题目数明显偏少」
这类问题时，先用只读自检脚本核对解析与提交报文：

```powershell
python tools/check_work_page.py --list                              # 列出账号下的课程
python tools/check_work_page.py --course-id 244694077 --limit 1      # 检查一个待处理作业
python tools/check_work_page.py --course-id 244694077 --kind exam    # 只读列出可作答考试
python tools/check_work_page.py --exam-url "<答题页地址>"            # 只读核对粘进来的考试页
```

脚本只发送 GET 请求读取作业页面，**不会提交答案、不会调用 AI**，也不打印任何密钥。输出包含：

- 解析到的题目数、题型、题干与选项（以及无法识别的原因）；
- 提交 URL 与将要提交的全部表单字段（可与浏览器 `$("#submitForm").serialize()` 对照）；
- 提交前置校验结果（平台 `work/validate` 返回「可提交 / 需要验证码 / 状态异常」）。

考试默认只列出列表与将要请求的「开始考试」地址，**不会真的发起该请求**（发起即开始计时）；
只有显式加 `--fetch-start` 才会去读答题页，请自行确认后果。

### 课程任务点显示 0/0、或「没做完就显示已完成」怎么排查

- 任务点数量来自平台课程页的「已完成任务点 N/M」。每次启动应用会自动同步一次；也可在
  「账号与课程」点「同步」立即刷新。设置 → 运行与存储 里有「启动时自动同步课程」开关。
- 如果同步后仍是 0/0，说明该课程平台侧确实没有任务点（例如纯考试课），可以在该课程的
  学习通页面确认「已完成任务点」字样是否存在。
- 如果任务执行完立刻结束、但平台其实还有任务点：v2.2.1 起会直接报错
  「平台显示还有 N 个任务点未完成（a/b），但未能识别具体任务」，并写进诊断日志，
  不会再静默显示已完成。把该日志连同课程名反馈即可。

### 考试进不去 / 提示「需要安全验证」

学习通对进入考试做了平台侧校验，考试说明页里的 `captchaCheck` / `examCheck` 为 1 时，
必须先通过人机验证（或考试码）才会跳到答题页。这类校验与账号绑定，程序**不会**尝试绕过，
遇到时只会记录原因并安全中止（不启动考试计时、不提交任何答案）。

**推荐做法（桌面版应用内验证窗，v2.5.0）**：

1. 在 CourseArk 新建「独立考试」任务，点考试条目的「打开考试页」；
2. 应用内验证窗会用本机已保存的登录态打开考试说明页（提示先「获取会话」则先在
   「账号与课程」里获取一次），你手动完成平台安全验证并进入答题页；
3. 程序自动捕获地址栏里带 `enc=` 的答题页地址并填进「考试答题页地址」，确认后执行：
   程序逐题 AI 作答、保存、自动进入下一题，最后一题后交卷；任务详情「AI 做题」可见每题答案。

网页版仍走复制粘贴：在浏览器里打开该考试，完成验证并进入答题页后，复制地址栏里
形如 `https://mooc1.chaoxing.com/exam-ans/exam/test/reVersionTestStartNew?...&enc=...`
的完整地址（必须带 `reVersionTestStartNew` 与 `enc` 参数），粘贴到
「考试答题页地址（推荐）」后执行。

地址里的 `enc` 有时效，过期后重新进入考试再复制一次即可。若提示「答题页没有前进」，
刷新考试页并重新复制地址。

仍按考试列表处理（不粘贴地址）时：可以在考试列表点「在浏览器中打开」手动完成验证，
验证后重新执行考试任务，程序会先只读查询验证状态，通过才继续进入考试。
若只想核对解析结果，可用
`python tools/check_work_page.py --exam-url "<答题页地址>"`（只读，不提交答案），
或 `python tools/check_work_page.py --kind exam --course-id <课程ID>`（只读，不请求开始考试地址）。

任务执行过程中的逐题记录在任务详情「AI 做题」页签，逐题显示题干、选项、答案来源与失败原因。

### 考试显示「已完成」但看不到逐题明细

平台在**交卷后不再提供逐题回顾**，所以已交卷的考试本来就没有逐题记录可展示。
v2.2.3 起不再只显示一个空洞的「已完成」：

- 任务详情的「AI 做题」页签会显示一条说明（`answers_note`），例如
  「考试已交卷，但平台在考后不提供逐题回顾，本场考试没有可展示的逐题明细。」
- 「已完成」页面每一行都有「结果说明」（`outcome.reason`）写明原因；
  若任务真的失败，这里显示的是失败原因原文（例如平台安全验证不通过）。
- 若该场考试是程序逐题作答完成的（v2.2.2 的粘贴地址流程），逐题明细会正常出现。

历史任务同样适用：旧版本完成、没有留下明细的任务也会显示这条说明，不需要迁移数据。

### 「上次任务未完成」的黄色提示怎么不再提醒

黄色续跑提示上新增「不再提醒」：点击后该任务被记入设置里的 `ui.dismissed_resume_tasks`，
之后不再出现。这个开关**只针对被点过的那几条任务**——出现新的中断任务仍会照常提醒，
避免把真正的新问题一起静音。想恢复提醒可在「偏好设置」里查看并调整该列表。

### 从源码构建桌面版

构建环境需要 Windows x64、Node.js 22.12 或更新版本、CPython 3.13 x64 和网络连接。首次构建会下载 Electron、Python 运行时及依赖。

```powershell
npm --prefix frontend ci
npm --prefix desktop ci
npm --prefix desktop run dev
npm --prefix desktop run dist:win
npm --prefix desktop run smoke:runtime
npm --prefix desktop run smoke:packaged
```

`dist:win` 在 `desktop/dist/` 生成安装版和便携版。若构建机有多个 Python 版本，可通过 `AUTOCXWEBUI_BUILD_PYTHON` 指定 CPython 3.13 x64 的 `python.exe`；开发模式可通过 `AUTOCXWEBUI_PYTHON` 指定 Python。

## 数据与隐私

- 网页版运行数据保存在项目的 `data/` 目录；桌面版保存在当前 Windows 用户的 `%APPDATA%\AutoCxWebUI`。
- 账号、Cookie、配置、答题缓存、任务数据库和日志均为本机运行数据，不应提交到 GitHub。
- 作业页面内容只在本机解析，不会落盘保存；自检脚本也不写入任何页面内容。
- `data/`、`cli_copy/config.yml`、本地密钥和构建目录已加入 Git 忽略规则。
- 服务仅绑定 `127.0.0.1`；桌面窗口通过本机服务访问界面。
- 写操作校验请求来源：跨站网页对本机接口的调用会被拒绝。

## 架构

```text
Vue 3 / TypeScript ── HTTP / SSE ── FastAPI
                                      ├─ SQLite：账号设置、任务、事件、课程缓存、答题缓存
                                      └─ Worker：课程任务、作业、同步和会话子进程

Electron ── 启动本机 Python/FastAPI ── 加载同一套 Vue 页面
```

更多结构说明见 [`docs/architecture.md`](docs/architecture.md)。

## 开发与测试

```powershell
npm --prefix frontend ci
npm --prefix frontend test
npm --prefix frontend run build
npm --prefix desktop ci
npm --prefix desktop test
npm --prefix desktop run smoke:packaged
python -m pip install -r requirements-dev.txt
python -m pytest tests -q
python -m pytest cli_copy/tests -q
python tools/smoke_test.py --mock
python tools/vue_check.py
python tools/ui_check.py --serve --port 8899
```

> 运行依赖在 `requirements.txt`；`pytest` / `httpx` / `playwright` 属开发测试依赖，
> 已拆到 `requirements-dev.txt`，终端用户无需安装。

`smoke:packaged` 会启动 `desktop/dist` 里的打包应用，需要先构建安装包（`npm --prefix desktop run dist:win`）。
若你在 Electron 相关的终端里运行它，先清掉 `ELECTRON_RUN_AS_NODE` 环境变量
（`Remove-Item Env:ELECTRON_RUN_AS_NODE`），否则打包应用会被当成纯 Node 进程启动并立刻退出，
烟测会失败但并不是产品问题。

烟测会用一个独立的 Electron 用户数据目录启动打包应用，所以**已打开的 CourseArk 不会干扰它**，
也不用先退出安装版或便携版。如果仍看到
`The input did not match the regular expression /^READY http:\/\/127\.0\.0\.1:\d+\s*$/`，
先确认 `ELECTRON_RUN_AS_NODE` 已清掉，再检查是否有残留进程（`Get-Process CourseArk -ErrorAction SilentlyContinue`）。

浏览器检查使用临时数据并停用调度器，不连接学习通，也不执行真实学习任务。需要连接真实账号核对
作业解析时，使用上面的 `tools/check_work_page.py`（只读）。

## 文档索引

| 文档 | 内容 |
| --- | --- |
| [`docs/architecture.md`](docs/architecture.md) | 组件划分、作业/考试/同步链路、事件、前端结构与浮层规则 |
| [`docs/CHANGELOG.md`](docs/CHANGELOG.md) | v2.1 起完整变更历史（最新 v2.5.3） |
| [`docs/research-exam.md`](docs/research-exam.md) | 考试协议调研（手机端 / PC 端端点、逐题提交、风控） |
| [`docs/research-github.md`](docs/research-github.md) | 同类开源项目调研与作业协议结论 |

历史版本各自独立的 `release-*.md` 与实施方案 `next-version-*.md` 均已删除，
结论全部合并进 [`docs/CHANGELOG.md`](docs/CHANGELOG.md)。

## 来源与致谢

- `cli_copy/` 包含同一维护者的 **AutoChaoxingCLI** 源码副本及本项目的 WebUI 适配。该源码目录目前没有公开远端地址；源项目 README 声明采用 MIT 许可，CourseArk 在仓库根目录保留 MIT `LICENSE`。
- `cli_copy/resource/font_ref_cx.bin` 来自 [OCS CDN](https://cdn.ocsjs.com/resources/font/font_ref_cx.bin)；字体参考数据与协议参考 [ocsjs 的字体解码实现](https://github.com/ocsjs/ocsjs/tree/main/packages/scripts/src/utils/font-decrypt)。OCS MIT 许可保存在 [`cli_copy/resource/OCS-MIT-LICENSE.txt`](cli_copy/resource/OCS-MIT-LICENSE.txt)，来源说明见 [`font-reference-NOTICE.md`](cli_copy/resource/font-reference-NOTICE.md)。
- 字体匹配参考特征以 [Adobe Source Han Sans（思源黑体）](https://github.com/adobe-fonts/source-han-sans) 字形为基础；仅包含匹配特征数据，不捆绑完整字体。SIL OFL 1.1 许可保存在 [`cli_copy/resource/SourceHanSans-OFL-LICENSE.txt`](cli_copy/resource/SourceHanSans-OFL-LICENSE.txt)。
- [Samueli924/chaoxing](https://github.com/Samueli924/chaoxing) 与 [sweetcornna/chaoxing-fanya](https://github.com/sweetcornna/chaoxing-fanya) 是播放确认、题目解析和字体协议的只读技术参考，不作为随项目分发的源码副本。
- Vue、FastAPI、Electron 及 Python 依赖由 `frontend/package.json`、`desktop/package.json` 和 `requirements.txt` 管理；各依赖遵循其上游许可。

## 许可证

项目许可见仓库根目录 [`LICENSE`](LICENSE)。第三方数据和代码的许可与来源说明保留在相应资源目录中。
