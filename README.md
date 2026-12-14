<h1 align="center">课舟 · CourseArk</h1>

<p align="center">在本机管理多个学习通账号，查看课程进度、安排任务，追踪每一个未完成项。</p>

<p align="center">
  <strong><a href="https://github.com/Xinghe-0203/CourseArk/releases/download/v3.0.1/CourseArk-3.0.1-Setup.exe">下载 Windows 安装版</a></strong>
  · <a href="https://github.com/Xinghe-0203/CourseArk/releases/download/v3.0.1/CourseArk-3.0.1-Portable.exe">下载便携版</a>
  · <a href="https://github.com/Xinghe-0203/CourseArk/releases/download/v3.0.1/SHA256SUMS.txt">SHA-256 校验值</a>
  · <a href="https://github.com/Xinghe-0203/CourseArk/releases/tag/v3.0.1">v3.0.1 发布说明</a>
  · <a href="docs/CHANGELOG.md">更新日志</a>
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/home-dark.png">
  <img alt="课舟总览，展示账号验证率、今日任务点、并发占用、答题缓存、运行进度与待处理事项" src="docs/screenshots/home-light.png" width="100%">
</picture>

**从「总览」开始。** 左侧显示每门课正在做什么、还需要多久，右侧列出登录失败、任务中断等需要处理的问题。切换页面后，底部运行条仍可查看进度和暂停任务。

## 第一次使用

Windows x64 用户可以直接安装，也可以下载便携版运行。两个版本都内置 Python，使用同一份桌面端数据。升级前请先退出旧版，并备份数据目录。

安装包尚未进行代码签名，Windows 首次运行时可能显示 SmartScreen 提示。下载后可用上方 SHA-256 校验值核对文件。

1. **添加账号**　打开「账号」，添加自己有权使用的账号，依次点击「验证登录」和「同步课程」。
2. **选择课程**　在「课程」切换账号，核对课程名称、已完成的任务点和最近一次任务。
3. **安排任务**　在课程旁点击「创建任务」，选择处理范围、开始时间和备注。也可以在「新建任务」中一次选择多门课程。
4. **复查结果**　在「任务 → 需处理」打开详情，查看没有完成的条目和具体原因。需要排查时，可以按阶段、级别或关键词检索日志。

| 按账号查看课程 | 在深色模式下管理队列 |
| :---: | :---: |
| [![课程列表，显示各门课程的任务点进度和最近任务](docs/screenshots/courses.png)](docs/screenshots/courses.png) | [![任务列表，显示排队顺序、定时开始时间、暂停状态和实时进度](docs/screenshots/queue-dark.png)](docs/screenshots/queue-dark.png) |

<details>
<summary>查看任务详情截图 · 如何找到没有完成的任务点</summary>

打开「任务点」页签，选择「未完成」即可缩小排查范围。顶部摘要会区分失败、受阻和执行中断，下面列出每个条目的处理结果。

![任务详情抽屉，列出未完成原因和各任务点的状态](docs/screenshots/task-drawer-units.png)

</details>

## 视频结束后，章节测验如何继续？

从 v3.0.1 起，视频阶段结束后，课舟会重新读取当前课程和班级的章节目录，逐章核对原计划中的测验。平台已确认完成的测验会自动跳过。

| 任务提示 | 接下来会怎样 |
| --- | --- |
| 等待重试测验 | 任务动态显示原因和预计重试时间。读取超时或短暂断网时，通常等待 2 秒再试一次。 |
| HTTP 403，平台拒绝访问 | 若允许重试，同一任务的整批测验最多等待一次平台冷却，通常为 120–180 秒。再次被拒绝就停止，保留已完成的进度。 |
| 登录失效或需要安全验证 | 任务停止。登录失效时在「账号」重新验证登录，安全验证请本人在学习通完成。 |
| 提交响应超时 | 课舟不会因这次超时自动重交。请先在学习通核对提交状态，再决定是否重新执行。 |

打开「任务 → 需处理」查看中断原因。下图中，第一章测验重试后仍被拒绝，后面 18 个测验尚未开始。点击「查看日志」可以核对重试经过。

![章节测验中断提示，显示 HTTP 403、自动重试次数、未开始的测验数和保留的进度](docs/screenshots/quiz-detail.png)

以上截图来自隔离环境中的界面测试。账号、课程和统计数字均为演示数据。

## 在浏览器里使用

需要 Python 3.10 或更高版本。仓库已包含构建好的前端，直接运行网页版无需安装 Node.js。

**Windows** 下双击 `start.bat`。首次启动会在用户目录创建虚拟环境并安装依赖。默认地址为 [127.0.0.1:8848](http://127.0.0.1:8848)。如果端口被占用，可在项目目录运行 `.\start.bat --port 8850`。

**手动启动** 时，在项目目录和已激活的 Python 虚拟环境中运行以下命令。

```sh
python -m pip install -r requirements.txt
python run.py
```

仅想预览界面时，可按下方开发说明启动演示环境，无需添加真实账号。

## 数据与隐私

| 运行方式 | 默认数据目录 |
| --- | --- |
| Windows 安装版、便携版 | `%APPDATA%\AutoCxWebUI` |
| 网页版 | 项目下的 `data/` |

- 本机服务仅监听回环地址。账号、登录缓存、设置、答题缓存、任务记录和日志保存在本机。备份时请先退出应用，再复制整个数据目录。
- 登录和同步课程需要访问学习通。启用外部 AI 服务后，处理题目时会向你配置的服务发送相关内容。使用前请确认课程规则与服务的数据处理方式。
- 请遵守学校和平台要求。遇到验证码或安全验证时，请本人在平台完成验证。提交问题反馈前，移除密码、Cookie、密钥、完整登录链接和个人信息。

## 常见问题

**课程显示 0/0，或者进度和学习通不一致？**

先在「课程」点击「同步课程」，再与学习通课程页核对。课程列表展示最近同步的进度，任务详情记录当次执行结果。部分课程只安排考试，没有章节任务点。

**任务一直排队或停止更新？**

先查看「任务 → 进行中」的排队原因。定时开始、同一账号已有任务、并发已满都会让任务等待。若进度长时间不变，在「设置 → 环境自检」检查运行环境和网络，再查看该任务的日志。

**需要保留故障现场？**

在任务详情里先下载日志或导出事件。选择「重新执行」后，应用会在新任务创建成功时清理被替换的旧记录和日志。

**只想管理课程，需要配置 AI 吗？**

账号同步、课程列表和进度查看无需 AI 密钥。需要使用 AI 时，可在「设置 → AI 服务」中填写服务地址、模型和密钥，再测试连接。

## 本地开发

前端使用 Vue 3 和 TypeScript，通过 HTTP 和 SSE 连接 FastAPI。后端用 SQLite 存储任务与事件，由独立进程执行任务。Electron 桌面端复用同一套前端与本机服务。

<details>
<summary>安装开发依赖、运行测试和预览演示数据</summary>

建议使用 Node.js 22.12 或更新版本。在项目根目录运行以下命令，Python 部分使用已激活的虚拟环境。

```sh
python -m pip install -r requirements-dev.txt
python -m playwright install chromium
npm --prefix frontend ci
npm --prefix frontend run build
npm --prefix frontend test
python -m pytest tests cli_copy/tests -q
python tools/smoke_test.py --mock
python tools/ui_check.py
```

修改前端后，重新执行 `npm --prefix frontend run build` 更新 `webui_static/vue/`。界面测试使用临时数据目录，停用调度器和真实平台连接。运行以下命令可在 [本机 8899 端口](http://127.0.0.1:8899) 打开演示环境。

```sh
python tools/ui_check.py --serve --port 8899
```

</details>

<details>
<summary>构建 Windows x64 安装版与便携版</summary>

在 Windows x64 上安装 CPython 3.13 x64、Node.js 22.12 或更新版本。首次打包需要联网获取 Electron、嵌入式 Python 和依赖。

```powershell
npm --prefix frontend ci
npm --prefix desktop ci
npm --prefix desktop exec -- install-electron
npm --prefix desktop test
$env:AUTOCXWEBUI_BUILD_PYTHON = py -3.13 -c "import sys; print(sys.executable)"
npm --prefix desktop run dist:win
npm --prefix desktop run smoke:runtime
npm --prefix desktop run smoke:packaged
```

构建产物位于 `desktop/dist/`。开发时可使用 `npm --prefix desktop run dev`，默认优先使用项目的 `.venv`，也可通过 `AUTOCXWEBUI_PYTHON` 指定解释器。运行打包测试前，请确保当前终端没有设置 `ELECTRON_RUN_AS_NODE`。

推送与桌面版本号匹配的标签（如 `v3.0.1`）会触发 [Windows 发布工作流](.github/workflows/release-desktop.yml)。GitHub Actions 运行前端、后端和桌面端测试，验证打包后的应用和便携版能正常启动、退出，再将安装版、便携版和 `SHA256SUMS.txt` 上传到 GitHub Releases。发布说明取自[更新日志](docs/CHANGELOG.md)中对应版本的条目。

</details>

## 文档与许可

[架构说明](docs/architecture.md) · [版本变更](docs/CHANGELOG.md) · [平台协议调研](docs/research-exam.md) · [相关项目调研](docs/research-github.md) · [反馈问题](https://github.com/Xinghe-0203/CourseArk/issues)

课舟采用 [MIT 许可证](LICENSE)。`cli_copy/` 包含同一维护者的 AutoChaoxingCLI 源码副本及适配代码。第三方依赖沿用各自的许可。

- 字体参考数据来自 [OCS CDN](https://cdn.ocsjs.com/resources/font/font_ref_cx.bin)，实现参考 [ocsjs](https://github.com/ocsjs/ocsjs/tree/main/packages/scripts/src/utils/font-decrypt)。详见[来源说明](cli_copy/resource/font-reference-NOTICE.md)与 [OCS MIT 许可](cli_copy/resource/OCS-MIT-LICENSE.txt)。
- 字形匹配特征基于 [思源黑体](https://github.com/adobe-fonts/source-han-sans)，仅包含特征数据。参见 [SIL OFL 1.1](cli_copy/resource/SourceHanSans-OFL-LICENSE.txt)。
- 感谢 [Samueli924/chaoxing](https://github.com/Samueli924/chaoxing) 和 [sweetcornna/chaoxing-fanya](https://github.com/sweetcornna/chaoxing-fanya) 提供技术参考。
