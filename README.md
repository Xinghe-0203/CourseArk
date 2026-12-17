<h1 align="center">课舟 · CourseArk</h1>

<p align="center">在自己的电脑上管理学习通账号、同步课程进度、安排任务，查清哪一项没完成。</p>

<p align="center">
  <strong><a href="https://github.com/Xinghe-0203/CourseArk/releases/download/v3.1.1/CourseArk-3.1.1-Setup.exe">下载 Windows 安装版</a></strong>
  · <strong><a href="https://github.com/Xinghe-0203/CourseArk/releases/download/v3.1.1/CourseArk-3.1.1-Portable.exe">下载便携版</a></strong>
  · <a href="https://github.com/Xinghe-0203/CourseArk/releases/download/v3.1.1/SHA256SUMS.txt">SHA-256 校验值</a>
  · <a href="https://github.com/Xinghe-0203/CourseArk/releases/tag/v3.1.1">v3.1.1 发布说明</a>
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/overview-dark.png">
  <img src="docs/screenshots/overview.png" alt="课舟总览，左侧显示运行进度和排队任务，右侧列出需要处理的问题与操作入口" width="100%">
</picture>

**第一次使用？** 从下方选择运行方式。已经装好了，可以直接看[从账号到任务](#从账号到任务)或[排查未完成的任务](#排查未完成的任务)。截图使用隔离环境中的演示账号和课程。

## 选择运行方式

| 运行方式 | 准备工作 | 数据保存位置 |
| --- | --- | --- |
| Windows x64 安装版 | 运行 `Setup.exe`，按提示安装 | `%APPDATA%\AutoCxWebUI` |
| Windows x64 便携版 | 直接运行 `Portable.exe`，无需安装 | 与安装版共用数据，移动程序不会带走数据 |
| 本地网页版 | 下载[源码](https://github.com/Xinghe-0203/CourseArk/archive/refs/tags/v3.1.1.zip)，安装 Python 3.10 或更高版本 | 项目下的 `data/` |

两个桌面版本均内置 Python。安装包和便携包未做代码签名。下载后可在 PowerShell 运行 `Get-FileHash .\CourseArk-3.1.1-Portable.exe -Algorithm SHA256`，与上方校验文件中的同名条目比对。

> [!IMPORTANT]
> **从旧版升级前，请退出所有课舟进程，复制整个数据目录作为备份。** 从 v3.1.0 之前的版本升级时，首次启动会更新本地数据库。需要回退时，请配合原版本恢复整份备份。

<details>
<summary><strong>运行本地网页版</strong></summary>

Windows 可双击项目根目录的 `start.bat`。第一次运行会创建虚拟环境并安装依赖。端口被占用时可运行 `.\start.bat --port 8850`。

也可以在项目根目录用已激活的 Python 虚拟环境启动。仓库包含编译好的网页资源，直接运行无需 Node.js。

```sh
python -m pip install -r requirements.txt
python run.py --open
```

默认地址为 [http://127.0.0.1:8848](http://127.0.0.1:8848)。服务只监听本机回环地址。用浏览器打开本机页面后，保留启动服务的终端窗口。

</details>

## 从账号到任务

1. **添加账号**　在「账号」添加自己有权使用的账号。启用后，课舟会自动验证登录、获取学习通昵称并同步课程，保留手填备注。
2. **核对课程**　在「课程」选择账号，确认课程和班级。名单先显示，任务点进度随查询逐门更新。已关闭的课程仍可查看历史任务。
3. **创建任务**　点击课程旁的「创建任务」，选择课程任务点、独立作业或独立考试。核对处理范围、提交选项和开始时间后再创建。右上角「新建任务」也支持批量选择课程。
4. **跟踪进度**　在「任务 → 进行中」查看定时开始时间、队列位置和暂停状态。离开任务页后，仍可通过底部运行条打开详情。

| 按账号核对课程与班级 | 在深色模式下查看任务队列 |
| :---: | :---: |
| [![课程页显示各班级的任务点进度与最近任务](docs/screenshots/courses.png)](docs/screenshots/courses.png) | [![任务列表显示定时、排队、暂停和运行状态](docs/screenshots/tasks-dark.png)](docs/screenshots/tasks-dark.png) |

<details>
<summary>查看自动同步课程的过程</summary>

每次打开应用时，课舟都会刷新已启用账号的课程名单。最近 15 分钟内未发生变化的课程可以沿用已有进度。要立即获取全部开放课程的最新进度，请点击「同步课程」。

![课程名单已显示，部分课程正在同步进度，已关闭的课程单独标出](docs/screenshots/sync-preview.png)

</details>

<details>
<summary>查看新建任务和任务点明细</summary>

| 选择任务类型、课程和时间 | 逐项核对完成、失败和受阻状态 |
| :---: | :---: |
| [![新建任务对话框，已选一个账号的一门课程](docs/screenshots/create-task.png)](docs/screenshots/create-task.png) | [![任务点明细，显示失败原因和各项进度](docs/screenshots/task-units.png)](docs/screenshots/task-units.png) |

</details>

**只看课程和进度无需配置 AI。** 如需使用模型，在「设置 → AI 服务」填写接口地址、模型名称和密钥。使用前请核对「学习方式」中的提交选项。调用外部模型时，题目和选项等内容会发送至你指定的服务。

## 排查未完成的任务

在「任务 → 需处理」打开一条记录，先看失败原因，再到「任务点」查看未完成项。确认可以重试后，点击「重新执行」。**新版保留原记录**，可以在新任务详情点击「查看原任务日志」，按阶段或关键词过滤，下载日志后再返回重试任务。

| 重试任务保留来源 | 原任务日志可以搜索、筛选和下载 |
| :---: | :---: |
| [![重新执行后，详情中显示原任务编号和查看原任务日志按钮](docs/screenshots/retry.png)](docs/screenshots/retry.png) | [![原任务的日志和返回重试任务按钮](docs/screenshots/original-log.png)](docs/screenshots/original-log.png) |

| 遇到的情况 | 可以怎么做 |
| --- | --- |
| 一直排队或无法继续 | 查看开始时间、并发名额和同账号任务。显示「已暂停」后才释放名额。 |
| 已有相同课程的任务 | 参数相同时，重试会打开已有任务。范围不同则先核对两次选择，等待已有任务结束或手动停止。 |
| 登录失效、HTTP 403 或需要验证 | 核对账号和课程权限。平台要求验证码、人脸或考试码时，请本人在学习通完成验证。 |
| HTTP 429 或提示冷却 | 在「设置 → 环境自检」查看等待时间，避免连续重试。 |
| 提交后断网或超时 | 请先在学习通确认提交记录。课舟不会因一次超时自动重复提交。 |

## 数据与隐私

- 账号文件、数据库和本机备份可能含有明文密码、密钥、Cookie 或签名链接。请限制数据目录的访问权限，勿将其上传到仓库或问题反馈中。
- 文件日志默认保留 7 天，任务历史默认不自动清理。使用源码时，可运行 `python tools/audit_logs.py` 生成不含日志原文和文件名的统计摘要。
- 本项目与学习通官方无关联。请遵守学校与平台规定，仅在获得授权的范围内使用。

## 开发与反馈

[架构与开发指南](docs/architecture.md) · [完整更新日志](docs/CHANGELOG.md) · [提交问题](https://github.com/Xinghe-0203/CourseArk/issues)

反馈时请提供版本号、运行方式、复现步骤和脱敏后的错误提示。请勿附上真实账号、原始数据库或带签名的网址。

课舟使用 [MIT 许可证](LICENSE)。平台协议和解析逻辑源自同一维护者的 AutoChaoxingCLI，现由 `courseark/` 独立维护。感谢 [Samueli924/chaoxing](https://github.com/Samueli924/chaoxing) 和 [sweetcornna/chaoxing-fanya](https://github.com/sweetcornna/chaoxing-fanya) 提供技术参考。字体参考数据与许可见[来源说明](courseark/resources/font-reference-NOTICE.md)、[OCS MIT 许可](courseark/resources/OCS-MIT-LICENSE.txt)和 [SIL OFL 1.1](courseark/resources/SourceHanSans-OFL-LICENSE.txt)。
