"""
环境自检：把「任务跑不起来 / 跑到一半停了」的常见原因一次查清楚。

每一项返回 {key, label, level, message, action}：
- level：ok（正常）/ info（说明性）/ warning（建议处理）/ error（会导致任务失败）
- action：用户下一步该做什么；没有可做的就不写

约束：只读本地状态。不访问学习通、不调用 AI 接口（连通性由「测试连接」负责），
单项检查抛异常时记为该项 error，不影响其余检查。
"""

import importlib.util
import os
import shutil
import sys
import time
from urllib.parse import urlsplit

from courseark.platform.cooldown import STATE_FILE, read_state

from . import __version__, accounts, paths, question_bank_manager, settings

LEVELS = ("ok", "info", "warning", "error")

# Worker 运行必需的第三方库：模块名 → 安装名
REQUIRED_MODULES = {
    "requests": "requests",
    "lxml": "lxml",
    "loguru": "loguru",
    "fontTools": "fonttools",
    "PIL": "Pillow",
    "pyDes": "pyDes",
}

def _item(key: str, label: str, level: str, message: str, action: str = "") -> dict:
    return {"key": key, "label": label, "level": level, "message": message, "action": action}


def _dir_writable(path: str) -> bool:
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, f".write-test-{os.getpid()}")
        with open(probe, "w", encoding="utf-8") as handle:
            handle.write("ok")
        os.remove(probe)
        return True
    except OSError:
        return False


def _size_text(size: float) -> str:
    size = float(size or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def _tree_size(path: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                continue
    return total


def _http_url(value: str) -> bool:
    try:
        parts = urlsplit(str(value or ""))
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.netloc)


# ------------------------------------------------------------
# 各项检查
# ------------------------------------------------------------

def check_runtime() -> dict:
    return _item(
        "runtime", "运行环境", "info",
        f"CourseArk {__version__}，Python {sys.version.split()[0]}（{sys.platform}）")


def check_data_dir() -> dict:
    path = paths.DATA_DIR
    if not _dir_writable(path):
        return _item("data_dir", "数据目录", "error",
                     f"数据目录不可写：{path}",
                     "请把程序放到有写入权限的目录（例如不要放在 C 盘 Program Files 下）")
    return _item("data_dir", "数据目录", "ok", f"数据目录可读写：{path}")


def check_disk() -> dict:
    try:
        usage = shutil.disk_usage(paths.DATA_DIR)
    except (OSError, AttributeError):
        return _item("disk", "磁盘空间", "info", "无法获取磁盘剩余空间")
    free_gb = usage.free / 1024 ** 3
    if usage.free < 200 * 1024 ** 2:
        return _item("disk", "磁盘空间", "error",
                     f"数据盘剩余空间不足 {_size_text(usage.free)}",
                     "请清理磁盘空间；下载课程资源与日志都需要空间")
    if free_gb < 1:
        return _item("disk", "磁盘空间", "warning",
                     f"数据盘剩余 {free_gb:.1f} GB，空间偏少",
                     "建议保留 1 GB 以上，避免下载资源或写日志时失败")
    return _item("disk", "磁盘空间", "ok", f"数据盘剩余 {free_gb:.1f} GB")


def check_worker() -> dict:
    required = (
        "worker/__main__.py", "worker/runner.py", "worker/login.py", "worker/queries.py",
        "worker/features.py", "worker/progress.py", "worker/common.py",
        "courseark/config.py", "courseark/context.py", "courseark/runtime.py", "courseark/protocol.py",
        "courseark/storage.py", "courseark/platform/http.py", "courseark/platform/cooldown.py",
        "courseark/platform/responses.py", "courseark/platform/course.py", "courseark/execution/course.py",
        "courseark/execution/quizzes.py", "courseark/answers/cache.py", "courseark/answers/schema.py",
        "courseark/execution/work.py", "courseark/execution/video.py", "courseark/answers/llm_client.py",
    )
    missing = [name for name in required if not os.path.isfile(os.path.join(paths.ROOT_DIR, name))]
    if missing:
        return _item("worker", "后台执行程序", "error",
                     f"缺少 Worker 文件：{'、'.join(missing)}",
                     "程序文件不完整，请重新下载并解压完整安装包")
    return _item("worker", "后台执行程序", "ok", "后台执行程序文件齐全")


def check_dependencies() -> dict:
    missing = []
    for module, package in REQUIRED_MODULES.items():
        try:
            found = importlib.util.find_spec(module) is not None
        except (ImportError, ValueError):
            found = False
        if not found:
            missing.append(package)
    if missing:
        return _item("dependencies", "运行依赖", "error",
                     f"缺少依赖库：{'、'.join(missing)}",
                     "请在程序目录执行 pip install -r requirements.txt")
    from courseark.paths import get_resource_path
    for relative in ("font_map_table.json", "font_ref_cx.bin"):
        if not os.path.exists(get_resource_path(relative)):
            return _item("dependencies", "运行依赖", "error",
                         f"缺少字体映射资源：{relative}（题目乱码将无法还原）",
                         "程序文件不完整，请重新下载并解压完整安装包")
    return _item("dependencies", "运行依赖", "ok", "依赖库与字体映射资源齐全")


def check_llm() -> dict:
    answer_mode = str(settings.resolve("defaults.answer.mode", "ai") or "ai")
    if answer_mode != "ai":
        return _item("llm", "AI 服务", "info",
                     f"答题方式为「手动」，任务不调用 AI。需要 AI 作答时请在设置里改为「AI」")
    base_url = str(settings.resolve("llm.base_url", "") or "").strip()
    model = str(settings.resolve("llm.model", "") or "").strip()
    api_key = str(settings.resolve("llm.api_key", "") or "").strip()
    if not api_key:
        bank_total = _bank_total()
        suffix = (f"当前本机答题缓存有 {bank_total} 道题，命中缓存的题目仍可作答。"
                  if bank_total else "")
        return _item("llm", "AI 服务", "error",
                     "答题方式为「AI」，但还没有填写 API Key：遇到缓存里没有的题目将无法作答。"
                     + suffix,
                     "请在「AI 服务」里填写接口地址、API Key 与模型，或把答题方式改为「手动」")
    if not _http_url(base_url):
        return _item("llm", "AI 服务", "error",
                     f"AI 接口地址不正确：{base_url or '（空）'}",
                     "地址应以 http:// 或 https:// 开头，例如 https://api.deepseek.com/v1")
    if not model:
        return _item("llm", "AI 服务", "error", "还没有填写模型名称",
                     "例如 deepseek-chat，按服务商提供的名称填写")
    return _item("llm", "AI 服务", "ok",
                 f"已配置：{model}（{base_url}）", "可点击「测试连接」确认接口可用")


def check_accounts() -> dict:
    status = accounts.storage_status()
    if not status["ok"]:
        return _item(
            "accounts_file", "账号文件", "error", status["problem"],
            ("请在「账号」页点击「从备份恢复」（备份时间 "
             f"{status.get('backup_at') or '未知'}，含 {status.get('backup_accounts', 0)} 个账号）")
            if status.get("backup_available") else
            "没有可用备份：请手动修复 data/accounts.json 后重启本机服务")
    items = accounts.list_accounts(public=False)
    total = len(items)
    if total == 0:
        return _item("accounts", "账号", "warning", "还没有添加任何学习通账号",
                     "请到「账号」页添加账号")
    disabled = [str(item.get("label") or item.get("username") or "") for item in items
                if not item.get("enabled", True)]
    failed = [str(item.get("label") or item.get("username") or "") for item in items
              if item.get("login_state") == "failed"]
    if failed:
        return _item("accounts", "账号", "error",
                     f"{total} 个账号，其中 {len(failed)} 个登录失败：{'、'.join(failed[:5])}"
                     + (f" 等" if len(failed) > 5 else ""),
                     "请在「账号」页核对密码后点「验证登录」；登录失败的任务无法执行")
    if disabled:
        return _item("accounts", "账号", "info",
                     f"{total} 个账号（{len(disabled)} 个已停用），登录状态正常")
    return _item("accounts", "账号", "ok", f"{total} 个账号，登录状态正常")


def check_antispider() -> dict:
    state = read_state(os.path.join(paths.DATA_DIR, STATE_FILE))
    if state is None:
        return _item("antispider", "平台风控", "warning", "本机冷却记录无法读取",
                     "请检查数据目录权限和文件完整性，必要时先在平台核对账号状态")
    until, now = state.until, time.time()
    if state.rate_until > now:
        return _item("antispider", "平台风控", "warning",
                     f"HTTP 429，平台限制请求频率，剩余约 {int(state.rate_until - now) + 1} 秒",
                     "等待平台限流结束后再执行，避免重复操作")
    if state.needs_verification:
        return _item(
            "antispider", "平台风控", "error",
            f"学习通已连续 {state.streak} 次限制访问，请核对登录状态、课程权限和验证提示。",
            "请本人在学习通完成验证，待冷却结束后重新检查登录。本程序不绕过人机验证")
    if until > now:
        end = time.strftime("%H:%M:%S", time.localtime(until))
        return _item("antispider", "平台风控", "warning",
                     f"平台限流冷却中，本机暂停访问至 {end}",
                     "频繁触发时请核对平台提示，适当调大请求间隔或减少并发任务")
    return _item("antispider", "平台风控", "ok", "没有进行中的风控冷却或人机验证要求")


def check_scheduler() -> dict:
    from . import main
    snapshot = main.manager.snapshot()
    pending = main.db.count_tasks({"status": "pending"})
    scheduled = sum(1 for row in main.db.pending_queue() if float(row.get("not_before") or 0) > time.time())
    message = (f"同时执行上限 {snapshot['limit']} 个，当前占用 {snapshot['busy']} 个，"
               f"排队 {pending} 个" + (f"（其中 {scheduled} 个等待定时开始）" if scheduled else ""))
    if pending and snapshot["busy"] == 0 and not scheduled:
        return _item("scheduler", "任务调度", "warning", message + "，但没有任务在执行",
                     "排队任务应在一秒内自动开始；持续如此请重启本机服务后查看日志")
    return _item("scheduler", "任务调度", "ok" if pending == 0 else "info", message)


def check_stuck_tasks() -> dict:
    """显示为进行中、却早就没有对应后台进程的任务。"""
    from . import main
    stale = main.db.stale_active_count(time.time() - 120)
    if stale:
        return _item("stuck_tasks", "任务状态", "warning",
                     f"有 {stale} 个任务显示为进行中，但已经没有对应的后台进程",
                     "它们不会自己恢复：请在「任务」页停止后重新执行")
    return _item("stuck_tasks", "任务状态", "ok", "没有卡住的任务")


def check_storage() -> dict:
    from . import main
    tasks = main.db.count_tasks({})
    terminal = main.db.count_tasks({"status": "succeeded,failed,stopped,interrupted"})
    log_days = int(settings.resolve("storage.log_retention_days", 7) or 0)
    task_days = int(settings.resolve("storage.task_retention_days", 0) or 0)
    try:
        size = os.path.getsize(paths.DATABASE_FILE)
    except OSError:
        size = 0
    keep = (f"已结束任务保留 {task_days} 天" if task_days else "已结束任务不自动清理")
    return _item(
        "storage", "任务记录", "info",
        f"共 {tasks} 个任务（已结束 {terminal} 个），数据库 {_size_text(size)}；"
        f"日志保留 {log_days} 天，{keep}")


def check_question_bank() -> dict:
    enabled = bool(settings.resolve("question_bank.enabled", True))
    total = _bank_total()
    if not enabled:
        return _item("question_bank", "答题缓存", "info",
                     f"答题缓存已关闭（本机仍有 {total} 道题的缓存）",
                     "开启后，做过的题可以直接复用，减少 AI 调用")
    return _item("question_bank", "答题缓存", "ok" if total else "info",
                 f"本机答题缓存 {total} 道题" if total else "本机答题缓存还是空的：作答并提交成功后会自动积累")


def check_downloads() -> dict:
    try:
        target = paths.resolve_download_path(settings.resolve("defaults.download.path", ""))
    except ValueError as exc:
        return _item("downloads", "资源保存目录", "error", f"资源保存目录不可用：{exc}",
                     "请在「设置 → 存储位置」里改用一个数据目录内的路径或绝对路径")
    if not _dir_writable(target):
        return _item("downloads", "资源保存目录", "error", f"资源保存目录不可写：{target}",
                     "请换一个有写入权限的目录")
    return _item("downloads", "资源保存目录", "ok", f"课程资源保存到：{target}")


def check_logs() -> dict:
    try:
        files = [name for name in os.listdir(paths.LOG_DIR) if os.path.isfile(
            os.path.join(paths.LOG_DIR, name))]
    except OSError:
        files = []
    size = _tree_size(paths.LOG_DIR)
    if size > 500 * 1024 ** 2:
        return _item("logs", "运行日志", "warning",
                     f"日志目录有 {len(files)} 个文件，共 {_size_text(size)}",
                     f"日志会按保留期自动删除（当前 {settings.resolve('storage.log_retention_days', 7)} 天）；"
                     "如需立即释放空间可缩短保留天数")
    return _item("logs", "运行日志", "info",
                 f"日志目录有 {len(files)} 个文件，共 {_size_text(size)}：{paths.LOG_DIR}")


def check_optional() -> dict:
    notes = []
    try:
        playwright = importlib.util.find_spec("playwright") is not None
    except (ImportError, ValueError):
        playwright = False
    if playwright:
        notes.append("已安装 Playwright（「在学习通中打开」可用）")
    else:
        notes.append("未安装 Playwright：不影响任务执行，只有「在学习通中打开」功能不可用")
    if os.path.exists(paths.SOURCE_CONFIG) or os.path.exists(paths.SOURCE_QUESTION_BANK):
        notes.append("检测到旧版数据，可在设置或答题缓存中按需导入")
    return _item("optional", "可选项", "info", "；".join(notes))


def _bank_total() -> int:
    try:
        return int(question_bank_manager.counters().get("total", 0) or 0)
    except Exception:
        return 0


CHECKS = (
    check_runtime, check_data_dir, check_disk, check_worker, check_dependencies,
    check_llm, check_accounts, check_antispider, check_scheduler, check_stuck_tasks,
    check_storage, check_question_bank, check_downloads, check_logs, check_optional,
)

# 只有问题项（warning / error）才进「需要处理」；其余是说明
PROBLEM_LEVELS = ("warning", "error")


def run() -> dict:
    """执行全部检查。单项异常只影响该项，不影响整体。"""
    items = []
    for check in CHECKS:
        try:
            items.append(check())
        except Exception as exc:
            items.append(_item(check.__name__.replace("check_", "", 1), "检查项", "error",
                               f"这项检查没有完成：{exc}", "请刷新重试；持续出现请查看日志"))
    problems = [item for item in items if item["level"] in PROBLEM_LEVELS]
    worst = "ok"
    for level in PROBLEM_LEVELS:
        if any(item["level"] == level for item in items):
            worst = level
    return {
        "version": __version__,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()),
        # overall：ok / warning / error，界面据此决定顶部横幅的颜色
        "overall": worst,
        "errors": sum(1 for item in items if item["level"] == "error"),
        "warnings": sum(1 for item in items if item["level"] == "warning"),
        "problems": problems,
        "items": items,
    }
