"""新界面（v3.0.0）浏览器验收：临时数据 + 停用调度 + 屏蔽全部联网入口。

断言覆盖新的信息架构与关键交互：
- 总览：需要处理清单、正在执行、今日统计、最近结束
- 课程：账号栏 + 课程表 + 任务点进度 + 最近任务 + 创建入口
- 任务：四个页签、失败原因、排队位次、批量选择、详情抽屉（含任务点/答题/日志/参数）
- 账号：登录三态、打码手机号、失败原因、添加账号对话框
- 答题缓存：统计、异常缓存提示、导入对话框
- 设置：分组导航、AI 服务、环境自检逐项结果、主题切换
- 新建任务对话框：三类功能、账号与课程多选、提交校验

任何一步失败都会抛 AssertionError；report.json 与整页截图写入 output 目录。
"""

import argparse
import json
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

from ui_check import launch_browser, prepare, serve, stop

ROOT = Path(__file__).resolve().parents[1]


def check(url: str, output: Path) -> bool:
    checks, errors = [], []

    def passed(name: str):
        checks.append({"name": name, "ok": True})
        print("  ✓", name)

    def nav_button(page, label: str):
        return page.get_by_role("navigation", name="主要导航").get_by_role(
            "button", name=re.compile(label)
        ).first

    def shoot(page, name: str, full: bool = True):
        page.screenshot(path=str(output / f"{name}.png"))
        if full:
            page.screenshot(path=str(output / f"{name}-full.png"), full_page=True)

    with sync_playwright() as p:
        browser = launch_browser(p)
        page = browser.new_page(viewport={"width": 1600, "height": 1000}, locale="zh-CN")
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(url)
        page.wait_for_function("document.querySelectorAll('.nav-item').length >= 6", timeout=20000)
        page.wait_for_timeout(800)

        # ---------------- 总览 ----------------
        nav_button(page, "总览").click()
        page.wait_for_function(
            "document.querySelectorAll('.attention-card').length >= 3", timeout=15000
        )
        attention = page.locator(".attention-card").all_inner_texts()
        assert any("API Key" in text for text in attention), attention
        assert page.locator(".attention-card.lvl-error").count() >= 1
        assert page.locator(".attention-card.lvl-warning").count() >= 1
        # 每条需要处理都带下一步动作
        assert page.locator(".attention-card .btn").count() >= 3
        passed("总览「需要处理」按严重程度列出问题，且每条都有下一步动作")

        page.locator(".active-row").first.wait_for()
        assert page.locator(".active-row").count() >= 4, page.locator(".active-row").count()
        assert page.locator(".active-row .progress").count() >= 2
        assert page.get_by_text(re.compile("个任务在排队")).count() >= 1
        passed("总览「正在执行」显示运行/暂停任务与排队提示")

        # 打开运行中任务的详情抽屉，再按 Esc 关闭（验证栈式弹窗）
        page.locator(".active-row .btn", has_text="详情").first.click()
        page.locator(".drawer").wait_for(timeout=10000)
        page.wait_for_timeout(600)
        drawer = page.locator(".drawer")
        assert drawer.get_by_role("tab", name=re.compile("任务点")).count() == 1
        assert "批次备注" in drawer.inner_text()
        # 运行中的任务：动态里必须有「现在」这一行（播放进度随刷新更新）
        assert drawer.locator(".timeline-row.live").count() == 1
        assert "已用时" in drawer.locator(".timeline-row.live").inner_text()
        # 运行中也要能看出哪些任务点正在执行、哪些已经完成
        assert drawer.locator(".exec-row").count() >= 6, drawer.locator(".exec-row").count()
        assert "执行中" in drawer.locator(".exec-row").first.inner_text()
        assert "正在处理这个任务点" in drawer.locator(".exec-row").first.inner_text()
        assert "第二讲" in drawer.locator(".exec-list").inner_text()
        shoot(page, "overview-task-drawer", full=False)
        page.keyboard.press("Escape")
        page.locator(".drawer").wait_for(state="detached", timeout=10000)
        page.wait_for_timeout(300)
        passed("总览可直接打开任务详情抽屉，Esc 关闭且不阻塞页面")

        assert page.locator(".stat-tile").count() >= 4
        assert page.get_by_text("今日统计").count() == 1
        assert page.get_by_text("最近结束").count() == 1
        passed("总览指标块、今日统计与最近结束齐全")
        shoot(page, "overview")

        # 需要处理的动作按钮可以跳到对应页面
        page.locator(".attention-card .btn").first.click()
        page.wait_for_timeout(800)
        assert "/#/" in page.url
        passed("需要处理的动作按钮可以跳转到处理页面")

        # ---------------- 课程 ----------------
        nav_button(page, "课程").click()
        page.locator(".rail-item").first.wait_for()
        assert page.locator(".rail-item").count() == 6, page.locator(".rail-item").count()
        course_rows = page.locator("table.table tbody tr")
        course_rows.first.wait_for()
        assert course_rows.count() == 2, course_rows.count()  # 种子：账号 01 两门课程
        assert page.locator(".task-chip").count() >= 3
        assert page.get_by_role("button", name=re.compile("同步课程")).count() == 1
        assert page.get_by_role("button", name=re.compile("验证登录")).count() == 1
        page.locator(".rail-item").nth(1).click()
        page.wait_for_timeout(600)
        assert page.locator("table.table tbody tr").count() == 3
        passed("课程页按账号切换课程列表，任务点/最近任务/同步入口齐全")
        shoot(page, "courses")

        # 课程行的「创建任务」预填该课程
        page.locator("table.table tbody tr").first.get_by_role(
            "button", name=re.compile("创建任务")
        ).click()
        page.locator(".modal").wait_for(timeout=15000)
        page.wait_for_timeout(900)
        modal_text = page.locator(".modal").inner_text()
        assert "要做什么" in modal_text and "为哪些课程" in modal_text
        page.keyboard.press("Escape")
        page.locator(".modal").wait_for(state="detached", timeout=10000)
        passed("课程页可直接为某门课程打开新建任务对话框（账号与课程已预选）")

        # ---------------- 任务 ----------------
        nav_button(page, "任务").click()
        page.wait_for_function(
            "document.querySelectorAll('table.table tbody tr').length >= 5", timeout=15000
        )
        assert page.get_by_role("tab", name=re.compile("进行中")).count() == 1
        assert page.get_by_role("tab", name=re.compile("需处理")).count() == 1
        assert page.get_by_role("tab", name=re.compile("已结束")).count() == 1
        rows = page.locator("table.table tbody tr")
        assert rows.count() >= 5, rows.count()
        assert page.get_by_text(re.compile("第 1 位|自动开始")).count() >= 1
        passed("任务页「进行中」显示排队位次与定时开始信息")

        # 批量选择出现操作条
        page.locator('thead input[type="checkbox"]').check()
        page.locator(".bulkbar").wait_for()
        bulk = page.locator(".bulkbar")
        assert bulk.get_by_role("button", name=re.compile("暂停")).count() == 1
        assert bulk.get_by_role("button", name=re.compile("停止")).count() == 1
        assert bulk.get_by_role("button", name=re.compile("删除")).count() == 1
        page.get_by_role("button", name=re.compile("取消选择")).click()
        page.wait_for_function("document.querySelectorAll('.bulkbar').length === 0")
        passed("任务页支持全选与批量暂停/停止/删除操作条")

        # 需处理页签：失败原因直接可见
        page.get_by_role("tab", name=re.compile("需处理")).click()
        page.wait_for_timeout(900)
        issues_text = page.locator("table.table").inner_text()
        assert "未完成" in issues_text or "失败" in issues_text
        assert "登录失败" in issues_text or "重启" in issues_text or "任务点" in issues_text
        passed("「需处理」列表直接展示失败原因与未完成项数")
        shoot(page, "tasks-issues")

        # 已结束页签：分页存在（种子 60 条）
        page.get_by_role("tab", name=re.compile("已结束")).click()
        page.wait_for_timeout(900)
        assert page.get_by_text(re.compile("共 \\d+ 条记录")).count() == 1
        assert page.get_by_role("button", name="下一页").count() == 1
        passed("「已结束」页签服务端分页可用")
        shoot(page, "tasks-done")

        # 失败任务详情：原因列表 + 任务点/日志页签
        page.get_by_role("tab", name=re.compile("需处理")).click()
        page.wait_for_timeout(800)
        page.locator("table.table tbody tr").first.click()
        page.locator(".drawer").wait_for(timeout=10000)
        page.wait_for_timeout(700)
        drawer = page.locator(".drawer")
        assert "为什么失败" in drawer.inner_text() or "任务未完成的部分" in drawer.inner_text()
        # 「执行记录」逐条列出任务点名与成功/失败（种子任务有 4 条成功结果）
        assert drawer.locator(".exec-row").count() >= 6, drawer.locator(".exec-row").count()
        records = drawer.locator(".exec-row").all_inner_texts()
        assert any("成功" in text for text in records), records
        assert any("失败" in text for text in records), records
        assert any("未完成" in text for text in records), records
        assert any("第一章" in text for text in records), records
        assert drawer.get_by_text(re.compile("每个任务点显示最新一次结果")).count() == 1
        passed("任务详情「执行记录」逐条写清执行过哪些任务点、成功还是失败")
        shoot(page, "task-drawer-failed", full=False)
        # 任务点页签默认列出全部（含已成功），而不是只看未完成
        page.get_by_role("tab", name=re.compile("任务点")).click()
        page.wait_for_timeout(500)
        assert drawer.locator(".unit-row").count() == 8, drawer.locator(".unit-row").count()
        unit_text = drawer.locator(".unit-list").inner_text()
        assert "第一章" in unit_text and "未完成" in unit_text and "受阻" in unit_text
        shoot(page, "task-drawer-units", full=False)
        passed("任务点页签逐项列出名称、类型与成功/失败状态")
        page.get_by_role("tab", name=re.compile("日志")).click()
        page.wait_for_timeout(800)
        assert (
            drawer.locator(".log-row").count() >= 1
            or drawer.get_by_text("没有匹配的日志").count() == 1
        )
        passed("失败任务详情给出具体原因，并可在抽屉内查看日志")
        # 重试保留原任务及日志，详情切到后继，原任务从待处理队列退出。
        page.get_by_role("tab", name=re.compile("概览")).click()
        page.wait_for_timeout(400)
        old_task_id = drawer.locator(".kv-table dd").first.inner_text().strip()
        assert re.fullmatch(r"[0-9a-zA-Z_-]+", old_task_id), old_task_id
        drawer.get_by_role("button", name=re.compile("重新执行")).first.click()
        page.wait_for_timeout(1500)
        drawer = page.locator(".drawer")
        drawer.wait_for(timeout=10000)
        text = drawer.inner_text()
        assert "排队中" in text or "已定时" in text, text[:300]
        assert "任务未完成的部分" not in text and "为什么失败" not in text
        new_task_id = drawer.locator(".kv-table dd").first.inner_text().strip()
        assert new_task_id != old_task_id
        original = page.request.get(f"{url}/api/tasks/{old_task_id}").json()
        assert original["status"] in ("failed", "interrupted") and original["events"]
        assert page.request.get(f"{url}/api/tasks/{old_task_id}/logs").text().strip()
        replacement = page.request.get(f"{url}/api/tasks/{new_task_id}").json()
        assert replacement["retry_of"] == old_task_id
        assert replacement["status"] == "pending"
        actionable = page.request.get(f"{url}/api/tasks?actionable=true").json()
        assert all(item["id"] != old_task_id for item in actionable["items"])
        passed("重试保留历史与日志，原记录退出需处理列表，详情切到新任务")
        shoot(page, "task-drawer-retried", full=False)
        assert replacement["retry_source_available"] is True
        drawer.get_by_role("button", name="查看原任务日志").click()
        drawer.locator(".log-row").first.wait_for(timeout=10000)
        assert old_task_id in drawer.inner_text()
        assert drawer.locator(f'a[href="/api/tasks/{old_task_id}/logs"]').count() == 1
        assert drawer.get_by_role("button", name="停止", exact=True).count() == 0
        shoot(page, "task-drawer-source-logs", full=False)
        drawer.get_by_role("button", name="返回重试任务").click()
        assert drawer.locator(".kv-table dd").first.inner_text().strip() == new_task_id
        assert drawer.locator(".log-row").count() == 0
        passed("从重试详情打开原任务日志，下载指向原记录，返回后恢复重试任务")
        page.keyboard.press("Escape")
        page.locator(".drawer").wait_for(state="detached", timeout=10000)
        page.get_by_role("tab", name=re.compile("进行中")).click()
        page.wait_for_timeout(700)
        # 页内打开的弹窗（清理历史）必须可交互：改筛选后预览会重新统计
        page.get_by_role("button", name=re.compile("清理历史")).click()
        page.locator(".modal").wait_for(timeout=10000)
        page.wait_for_timeout(600)
        preview_before = page.locator(".modal").inner_text()
        assert "将删除" in preview_before
        page.locator(".modal .check-chip", has_text="失败").locator("input").click()
        page.wait_for_timeout(700)
        assert "将删除" in page.locator(".modal").inner_text()
        page.keyboard.press("Escape")
        page.locator(".modal").wait_for(state="detached", timeout=10000)
        # 定时开始对话框（从任务行菜单打开，同样是页内弹窗）
        page.locator("table.table tbody tr").first.locator(".menu > .icon-btn").click()
        page.wait_for_timeout(300)
        page.locator(".menu-pop").get_by_role(
            "button", name=re.compile("定时开始|修改开始时间")
        ).click()
        page.locator(".modal").wait_for(timeout=10000)
        assert page.locator("#schedule-time").count() == 1
        page.keyboard.press("Escape")
        page.locator(".modal").wait_for(state="detached", timeout=10000)
        shoot(page, "tasks")

        # ---------------- 账号 ----------------
        nav_button(page, "账号").click()
        page.wait_for_function(
            "document.querySelectorAll('table.table tbody tr').length === 6", timeout=15000
        )
        accounts_text = page.locator("table.table").inner_text()
        assert "已验证" in accounts_text and "登录失败" in accounts_text and "待验证" in accounts_text
        assert "138****0001" in accounts_text
        assert "登录失败: 密码错误" in accounts_text
        assert page.get_by_role("button", name=re.compile("添加账号")).count() == 1
        page.get_by_role("button", name=re.compile("添加账号")).click()
        page.locator(".modal").wait_for(timeout=10000)
        assert "学习通手机号" in page.locator(".modal").inner_text()
        # 空表单点「添加」：必须给出字段级原因，而不是禁用按钮后毫无反应
        page.locator(".modal-foot").get_by_role("button", name="添加").click()
        page.wait_for_timeout(400)
        assert page.locator(".modal").count() == 1
        field_texts = page.locator(".modal .field .error-text").all_inner_texts()
        assert any("手机号" in item for item in field_texts), field_texts
        assert any("密码" in item for item in field_texts), field_texts
        # 填好后必须真的能创建（此前弹窗被外壳的 inert 冻住，点击全部无效）
        page.locator(".modal").get_by_label("学习通手机号").fill("13800000099")
        page.locator(".modal").get_by_label("密码").fill("probe-pass")
        page.locator(".modal").get_by_label("备注名").fill("验收新增账号")
        page.locator(".modal-foot").get_by_role("button", name="添加").click()
        page.locator(".modal").wait_for(state="detached", timeout=15000)
        page.wait_for_timeout(800)
        assert "账号已添加" in page.locator(".toast-item").all_inner_texts()
        assert page.locator("table.table tbody tr").count() == 7
        passed("账号页显示登录三态；添加账号校验给出字段原因且能真正创建")
        shoot(page, "accounts")

        # ---------------- 答题缓存 ----------------
        nav_button(page, "答题缓存").click()
        page.wait_for_function(
            "document.querySelectorAll('table.table tbody tr').length >= 5", timeout=15000
        )
        assert page.get_by_text("疑似乱码").count() >= 1
        assert page.get_by_role("button", name=re.compile("导入题库")).count() == 1
        page.get_by_role("button", name=re.compile("导入题库")).click()
        page.locator(".modal").wait_for(timeout=10000)
        upload_tab = page.get_by_role("tab", name=re.compile("上传"))
        assert upload_tab.count() == 1
        upload_tab.click()
        page.wait_for_timeout(300)
        assert page.locator(".drop-zone").count() == 1
        page.get_by_role("tab", name=re.compile("粘贴 JSON")).click()
        sample = {"question_text": "界面验收重复题目", "answer": "A"}
        textbox = page.locator("#bank-content")
        textbox.fill(json.dumps([sample, sample], ensure_ascii=False))
        preview_button = page.locator(".modal-foot").get_by_role("button", name="预览")
        commit_button = page.locator(".modal-foot").get_by_role("button", name="确认导入")
        preview_button.click()
        page.locator(".modal").get_by_text(re.compile(r"新增\s*1.*重复\s*1")).first.wait_for()
        assert commit_button.is_enabled()
        textbox.fill(json.dumps([sample], ensure_ascii=False))
        assert commit_button.is_disabled()
        preview_button.click()
        page.locator(".modal").get_by_text(re.compile(r"新增\s*1.*重复\s*0")).first.wait_for()
        commit_button.click()
        page.locator(".modal").get_by_text("导入完成", exact=True).wait_for()
        passed("导入预览按题目去重，编辑后需要重新预览，确认后只写入一次")
        page.keyboard.press("Escape")
        page.locator(".modal").wait_for(state="detached", timeout=10000)
        # 清空的二次确认要求输入指定文字，取消后数据不动
        page.get_by_role("button", name=re.compile("清空")).first.click()
        page.locator(".modal").wait_for(timeout=10000)
        assert page.locator("#confirm-echo").count() == 1
        page.locator(".modal-foot").get_by_role("button", name=re.compile("取消")).click()
        page.locator(".modal").wait_for(state="detached", timeout=10000)
        page.get_by_placeholder(re.compile("搜索题干")).fill("极限")
        page.wait_for_timeout(800)
        assert page.locator("table.table tbody tr").count() >= 1
        page.get_by_placeholder(re.compile("搜索题干")).fill("")
        page.wait_for_timeout(600)
        passed("答题缓存页展示统计与异常缓存提示，导入对话框与搜索可用")
        shoot(page, "bank")

        # ---------------- 设置 ----------------
        nav_button(page, "设置").click()
        page.wait_for_function("document.querySelectorAll('.rail-item').length >= 7", timeout=15000)
        assert page.get_by_label("接口地址").input_value().startswith("https://api.deepseek.com")
        assert page.get_by_label("模型名称").input_value() == "deepseek-chat"
        assert page.get_by_role("button", name=re.compile("测试连接")).count() == 1
        passed("设置·AI 服务读取到已保存的接口地址/模型，并提供测试连接")

        page.get_by_role("button", name=re.compile("学习方式")).click()
        page.wait_for_timeout(600)
        assert page.get_by_label("视频播放方式").count() == 1
        assert page.get_by_label("答题方式").count() == 1
        passed("设置·学习方式提供视频/答题等默认值")

        page.get_by_role("button", name=re.compile("环境自检")).click()
        page.wait_for_function(
            "document.querySelectorAll('.diag-row').length >= 10", timeout=20000
        )
        diag = page.locator(".diag-row").all_inner_texts()
        assert any("运行环境" in item for item in diag), diag[:3]
        assert any("AI 服务" in item for item in diag), diag[:3]
        assert page.locator(".diag-row.lvl-error").count() >= 1  # 种子没配 API Key
        shoot(page, "settings-diagnostics")
        passed("设置·环境自检逐项列出运行环境/AI/账号/风控与建议")
        shoot(page, "settings")

        # 主题切换：浅色 → 深色 → 跟随系统 循环，data-theme 与 localStorage 同步变化
        before = page.evaluate("document.documentElement.dataset.theme")
        modes, after = [], before
        for _ in range(3):
            page.get_by_role("button", name="切换主题").click()
            page.wait_for_timeout(400)
            modes.append(page.evaluate("localStorage.getItem('courseark.theme')"))
            after = page.evaluate("document.documentElement.dataset.theme")
            if after != before:
                break
        assert after != before, (before, after, modes)
        assert {"light", "dark"} <= set(modes), modes
        passed("主题按钮在浅色/深色/跟随系统间循环并持久化")

        # ---------------- 新建任务对话框 ----------------
        nav_button(page, "总览").click()
        page.wait_for_timeout(500)
        page.get_by_role("button", name=re.compile("新建任务")).first.click()
        page.locator(".modal").wait_for(timeout=15000)
        page.wait_for_timeout(1000)
        modal = page.locator(".modal")
        assert page.locator(".feature-card").count() == 3
        assert modal.get_by_role("button", name=re.compile("创建任务")).is_disabled()
        page.locator(".modal .account-chip").first.click()
        page.wait_for_timeout(700)
        assert page.locator(".modal .course-row").count() >= 2
        page.locator(".modal .course-row").first.locator("input").check()
        page.wait_for_timeout(500)
        assert "1 个任务" in modal.inner_text()
        assert modal.get_by_role("button", name=re.compile("创建任务")).is_enabled()
        shoot(page, "create-dialog", full=False)
        page.keyboard.press("Escape")
        page.locator(".modal").wait_for(state="detached", timeout=10000)
        passed("新建任务对话框：三类功能、账号课程多选、未选课程时禁止提交")

        # 迷你监控视图
        page.goto(f"{url}/#/mini")
        page.wait_for_timeout(1500)
        assert page.locator(".mini-task").count() >= 1
        shoot(page, "mini", full=False)
        passed("迷你监控视图显示运行中的任务")

        browser.close()

    checks.append({"name": "浏览器没有运行错误", "ok": not errors})
    report = {
        "checks": checks,
        "errors": errors,
        "passed": sum(1 for item in checks if item["ok"]),
        "total": len(checks),
    }
    output.mkdir(parents=True, exist_ok=True)
    (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return all(item["ok"] for item in checks)


def main() -> None:
    parser = argparse.ArgumentParser(description="使用临时数据验收 Vue 页面并保存截图")
    parser.add_argument("--output", type=Path, default=ROOT / "docs" / "vue-validation")
    args = parser.parse_args()
    app, sandbox = prepare()
    server, url = serve(app)
    try:
        ok = check(url, args.output)
    finally:
        stop(server)
    print("数据目录：", sandbox)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
