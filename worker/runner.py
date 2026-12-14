"""
WebUI Worker 运行器

单个子任务一个进程：
1. 读取任务文件（任务快照：账号凭据、课程、功能、参数）
2. 把 cli_copy 加入 sys.path，初始化本进程独有的 RequestClient 与 Session
3. 登录并获取课程，校验课程 ID / 班级 ID / CPI
4. 调用无 TUI 处理器完成指定功能
5. 全过程把阶段、统计、日志以 JSON Lines 写到标准输出

控制：轮询控制文件，在章节/媒体/题目/提交/等待边界响应 pause / stop。
统计：复用 CLI 原有的 ui 钩子（record_exam_result / record_course_result），
      因此答题来源计数、提交结果等口径与 CLI 完全一致。
"""

import json
import os
import signal
import sys
import threading
import time
import traceback

# ============================================================
# 路径与导入
# ============================================================

WEBUI_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLI_COPY = os.path.join(WEBUI_ROOT, "cli_copy")
for path in (CLI_COPY, WEBUI_ROOT):
    if path not in sys.path:
        sys.path.insert(0, path)

from core import runtime  # noqa: E402
from core.exceptions import is_network_error, network_error_message  # noqa: E402
from app import paths as webui_paths  # noqa: E402
from worker import common  # noqa: E402


def humanize_error(exc) -> str:
    """DNS/连接类错误只给用户可执行的结论；其它异常保持原样。"""
    text = str(exc or "").strip()
    if is_network_error(text):
        return network_error_message(text)
    return text or exc.__class__.__name__

FEATURE_LABELS = {
    "course_all": "一键完成课程任务",
    "chapter_exam": "章节测验答题",
    "independent_homework": "独立作业答题",
    "exam": "独立考试答题",
    "video": "刷取视频时长",
    "learn_count": "刷取学习次数",
    "download": "下载课程资源",
}


class TaskAborted(Exception):
    """任务主动中止（停止或严重错误）"""


# ============================================================
# 统计收集（实现 CLI 的 ui 接口）
# ============================================================

class TaskStatsUI:
    """把 CLI 的 ui 回调转换为任务统计与进度事件。

    计数按「完成一个任务点就上报一次」：任务运行过程中，总览的今日统计与任务
    详情的「任务点完成」持续增加，不再等整门课跑完才一次性落库（长课程会在
    几小时里一直显示 0，看起来像不会计数）。视频批量在 as_completed 循环里
    计数（单线程），其它回调可能来自并发线程，统一用锁保护并保证快照顺序。
    """

    def __init__(self, sink: "runtime.EventSink"):
        self.sink = sink
        self.stats = {
            "success": 0, "failed": 0, "skipped": 0, "already_done": 0,
            "questions": 0, "cache_hits": 0, "llm_calls": 0,
            "random_answers": 0, "submit_ok": 0, "submit_fail": 0,
        }
        self._lock = threading.Lock()
        self._chapter_total = 0

    # --- 课程/章节进度 ---
    def start_course(self, course_name, index=1, total=1):
        self.sink.emit("course_started", f"[{index}/{total}] 处理课程: {course_name}",
                       stage="course", payload={"course_name": course_name})

    def start_section(self, section_name, index=1, total=1):
        self._chapter_total = max(self._chapter_total, int(total or 0))
        self.sink.emit("chapter_started", f"  [{index}/{total}] {section_name}",
                       stage="chapter", payload={"chapter": section_name,
                                                 "current": index, "total": total})
        self._flush_progress()

    def task_already_done(self, task_name, task_type=""):
        self._bump(already_done=1)

    # --- 计数 ---
    def count_success(self, n=1):
        self._bump(success=n)

    def count_failed(self, n=1):
        self._bump(failed=n)

    def count_skipped(self, n=1):
        self._bump(skipped=n)

    def record_course_result(self, success, failed, already_done=0):
        self._bump(success=int(success or 0), failed=int(failed or 0),
                   already_done=int(already_done or 0))

    def record_exam_result(self, questions, cache, llm, random_answers,
                           submit_ok, submit_fail):
        self._bump(questions=int(questions or 0), cache_hits=int(cache or 0),
                   llm_calls=int(llm or 0), random_answers=int(random_answers or 0),
                   submit_ok=int(submit_ok or 0), submit_fail=int(submit_fail or 0))

    def _bump(self, **deltas):
        with self._lock:
            for key, delta in deltas.items():
                self.stats[key] = int(self.stats.get(key, 0) or 0) + int(delta or 0)
            # 快照在锁内发出：并发回调时事件顺序与计数顺序一致，前端不会看到倒退
            self.sink.emit("task_progress", "任务统计更新", stage="progress",
                           payload=dict(self.stats))

    def _flush_progress(self):
        with self._lock:
            self.sink.emit("task_progress", "任务统计更新", stage="progress",
                           payload=dict(self.stats))


# ============================================================
# 工具
# ============================================================

def load_task(task_path: str) -> dict:
    with open(task_path, "r", encoding="utf-8") as f:
        return json.load(f)


def setup_logging(sink: "runtime.EventSink", task: dict = None):
    """
    日志接管（v2.4.0 T1 统一桥 / T11 级别参数化）：
    - loguru 全部输出转为 log 事件（JSON Lines），由 Web 进程解析
    - 级别读任务快照 params.advanced.log_level（默认 INFO），
      WARNING 以上抑制 DEBUG 噪声、控制 JSON Lines 体积
    - DEBUG 级 + module:function:line payload（与三个小 runner 口径一致）
    """
    level = "INFO"
    if isinstance(task, dict):
        raw = (task.get("params", {}) or {}).get("advanced", {}) or {}
        raw = str(raw.get("log_level", "")).strip().upper()
        if raw in ("DEBUG", "INFO", "WARNING", "ERROR"):
            level = raw
    common.setup_common_logging(
        sink, level=level,
        # 「快速完成」探测期间：loguru 与 runtime.logger 的日志都不产出
        extra_filter=lambda record: (
            not record['extra'].get('instant_probe')
            and not runtime.in_log_context('instant_probe')
        ),
    )


def prune_task_logs(log_dir: str, retention_days=None) -> None:
    """启动新任务时顺手清理超过保留期的旧任务日志（与设置 log_retention_days 一致）。"""
    if not log_dir:
        return
    try:
        days = int(retention_days) if retention_days is not None else 7
    except (TypeError, ValueError):
        days = 7
    if days <= 0:
        return
    cutoff = time.time() - days * 86400
    try:
        names = os.listdir(log_dir)
    except OSError:
        return
    for name in names:
        if not (name.endswith(".log") or name.endswith(".log.1")):
            continue
        path = os.path.join(log_dir, name)
        try:
            if os.path.getmtime(path) < cutoff:
                os.remove(path)
        except OSError:
            continue


def build_config(task: dict) -> dict:
    """把任务快照转换为 CLI 副本使用的配置字典（v2.4.0 T1 合一到 worker/common.py）"""
    return common.build_base_config(task, profile="task")


# ============================================================
# 登录与课程
# ============================================================

def login_and_load(task: dict, sink: "runtime.EventSink"):
    from core.config import Config
    from core.request_client import init_client
    from models.user import User

    sink.emit("login_started", f"正在登录账号 {task.get('account_label') or task['username']}",
              stage="login")

    config = build_config(task)
    Config._data = config
    init_client(config)

    user = User(task["username"], task["password"])
    sink.emit("login_succeeded", f"登录成功: {user.name}", stage="login",
              payload={"display_name": user.name, "uid": user.uid})
    runtime.checkpoint()

    user.get_courses()
    sink.emit("courses_loaded", f"课程读取成功，共 {len(user.course_list)} 门",
              stage="course", payload={"courses": len(user.course_list)})
    return user


def locate_course(user, task: dict):
    """按课程 ID + 班级 ID 精确匹配，避免不同账号同名课程误匹配"""
    target_course_id = str(task.get("course_id", ""))
    target_class_id = str(task.get("class_id", ""))
    for course in user.course_list:
        if str(course.course_id) != target_course_id:
            continue
        if target_class_id and str(course.class_id) != target_class_id:
            continue
        return course
    return None


# ============================================================
# 功能分发
# ============================================================

def run_feature(user, course, task: dict, ui: TaskStatsUI, sink) -> dict:
    feature = task["feature"]
    params = task.get("params", {})

    if feature == "course_all":
        # 只完成章节任务点；独立作业是独立功能，需单独创建任务，
        # 避免一次点击同时提交作业（用户明确要求分开）
        from functions.deal_course import DealCourse
        DealCourse(user, course, sink, ui).do_finish()
        return {}

    if feature == "chapter_exam":
        from functions.deal_exam import DealExam
        DealExam(user, course, sink, ui).do_finish()
        return {}

    if feature == "independent_homework":
        from functions.deal_homework import DealHomework
        DealHomework(user, course, sink, ui).do_finish(selection=params.get("selection"))
        return {}

    if feature == "exam":
        exam_params = params.get("exam") or {}
        exam_url = str(exam_params.get("url") or "").strip()
        if exam_url:
            from functions.exam_room_url import ExamRoomByUrl
            ExamRoomByUrl(user, course, sink, ui).do_finish(exam_url)
        else:
            from functions.deal_exam_room import DealExamRoom
            DealExamRoom(user, course, sink, ui).do_finish(selection=params.get("selection"))
        return {}

    if feature == "video":
        from functions.deal_video import DealVideo
        # ui 传进视频批量：每个视频完成就计数（不再等整批跑完才上报一次）
        dv = DealVideo(user, course, sink, ui)
        videos = dv.get_videos()
        if not videos:
            sink.info(f"课程'{course.course_name}'没有待刷取的视频")
            return {}
        video_params = params.get("video", {})
        runtime.emit('work_plan', '视频范围已读取', stage='video', payload={
            'sealed': True})
        tasks = [{"video": v, "mode": video_params.get("mode", "hybrid")} for v in videos]
        dv.batch_run_videos(tasks, int(video_params.get("max_workers", 8)))
        return {}

    if feature == "learn_count":
        from functions.deal_time import run as run_time
        learn = params.get("learn_count", {})
        wanted = int(learn.get('times', 10))
        runtime.emit('work_plan', '访问范围已确定', stage='progress', payload={
            'units': [{'id': 'visit:'+str(i), 'name': f'学习访问 {i+1}', 'kind': 'progress'} for i in range(wanted)], 'sealed': True})
        added = run_time(
            user, course, sink, ui,
            times=int(learn.get("times", 10)),
            params={
                "dwell": learn.get("dwell", 30),
                "request_delay": params.get("advanced", {}).get("request_delay", 1.0),
            },
        )
        ui.record_course_result(int(added or 0), 0, 0)
        for i in range(wanted):
            runtime.emit('work_result', '学习访问已记录' if i < int(added or 0) else '学习访问未完成', stage='progress',
                         payload={'id': 'visit:'+str(i), 'status': 'succeeded' if i < int(added or 0) else 'failed'})
        ui.stats['failed'] += max(0, wanted-int(added or 0))
        return {}

    if feature == "download":
        from functions.deal_media import MediaDownload
        download = params.get("download", {})
        if download.get("scope") == "chapters" and not download.get("chapters"):
            raise TaskAborted("指定章节下载时必须填写章节 ID，任务未执行")
        md = MediaDownload(user, course, sink)
        md.deal_course()
        if not md.chapter_all:
            return {}
        save_path = webui_paths.resolve_download_path(download.get("path"))
        if download.get("scope") == "chapters" and download.get("chapters"):
            from core.chapter_parser import work_id
            wanted = {str(item) for item in download["chapters"]}
            stats = {"ok": 0, "fail": 0, "skipped": 0}
            found = {str(c.get('knowledge_id')) for c in md.chapter_all}
            missing = wanted - found
            stats['fail'] += len(missing)
            queue = []
            seen = set()
            for chapter in md.chapter_all:
                if str(chapter.get("knowledge_id")) not in wanted:
                    continue
                runtime.checkpoint()
                for attach_item in md.deal_chapter(chapter):
                    for media in attach_item.get("attachments", []):
                        if not md._is_downloadable(media):
                            stats["skipped"] += 1
                            continue
                        key = 'download:'+work_id(media)
                        if key not in seen:
                            queue.append(media)
                            seen.add(key)
            runtime.emit('work_plan', '下载范围已读取', stage='download', payload={
                'units': [{'id': 'download:'+work_id(m), 'name': (m.get('property') or {}).get('name'), 'kind': 'download'} for m in queue]
                    + [{'id': 'missing:'+chapter, 'name': '章节 '+chapter, 'kind': 'chapter'} for chapter in sorted(missing)], 'sealed': True})
            for chapter in sorted(missing):
                runtime.emit('work_result', '指定章节不在课程中，请核对章节 ID', stage='chapter', level='warning',
                             payload={'id': 'missing:'+chapter, 'status': 'blocked', 'name': '章节 '+chapter})
            for media in queue:
                runtime.checkpoint()
                if md.do_download(save_path, media):
                    stats['ok'] += 1
                else:
                    stats['fail'] += 1
        else:
            stats = md.download_all(save_path)
        ui.stats["download_ok"] = stats["ok"]
        ui.stats["download_fail"] = stats["fail"]
        # 下载跳过的是“不可下载的附件”，与任务点“已完成”不是同一口径
        ui.stats["skipped"] += int(stats.get("skipped", 0) or 0)
        ui.record_course_result(stats["ok"], stats["fail"], 0)
        return {}

    raise TaskAborted(f"未知功能类型: {feature}")


# ============================================================
# 主流程
# ============================================================

def main() -> int:
    if len(sys.argv) < 2:
        print("用法: runner.py <task_file.json>", file=sys.stderr)
        return 2

    task = load_task(sys.argv[1])
    log_dir = str(task.get("log_dir") or "")
    log_path = os.path.join(log_dir, f"{task['task_id']}.log") if log_dir else ""
    # 文件日志跟着事件通道写（EventSink），不再依赖没人调用的 loguru 文件 sink
    sink = runtime.EventSink(task_id=task["task_id"], file_path=log_path)
    runtime.set_sink(sink)
    runtime.set_control(runtime.ControlState(task["control_path"], sink=sink))

    setup_logging(sink, task)
    prune_task_logs(log_dir, task.get("log_retention_days"))

    ui = TaskStatsUI(sink)

    from loguru import logger
    from core.exceptions import AntispiderException, LoginException, NetworkException, QuizStopped

    sink.emit("worker_started",
              f"Worker 启动 | 功能: {FEATURE_LABELS.get(task['feature'], task['feature'])}",
              stage="boot", payload={"pid": os.getpid(), "feature": task["feature"]})

    def _sigterm(_signum, _frame):
        runtime.emit("stop_requested", "收到系统终止信号", stage="control")
        # 与手动停止走同一条路径，避免被网络读取阶段的异常处理当成失败并重试。
        raise runtime.StopRequested("收到终止信号")

    try:
        signal.signal(signal.SIGTERM, _sigterm)
    except (ValueError, AttributeError, OSError):
        pass

    try:
        user = login_and_load(task, sink)
        runtime.checkpoint()

        sink.emit("stage_changed", "校验课程参数", stage="course")
        course = locate_course(user, task)
        if course is None:
            message = (f"账号 {task.get('account_label') or task['username']} 中未找到课程 "
                       f"{task.get('course_name') or task.get('course_id')}"
                       f" (classId={task.get('class_id')})")
            sink.emit("task_failed", message, level="error", stage="course")
            return 1

        sink.emit("course_started", f"开始处理课程: {course.course_name}", stage="course",
                  payload={"course_name": course.course_name})
        run_feature(user, course, task, ui, sink)
        runtime.checkpoint()
        if any(int(ui.stats.get(key, 0) or 0) > 0 for key in ('failed', 'submit_fail', 'download_fail')):
            sink.emit('task_failed', '部分内容未完成，请在任务详情查看具体问题', level='warning', stage='finish',
                      payload={'stats': dict(ui.stats)})
            return 1
        sink.emit("task_succeeded", "任务完成", stage="finish",
                  payload={"stats": dict(ui.stats)})
        return 0

    except runtime.StopRequested:
        sink.emit("task_stopped", "任务已按指令停止", level="warning", stage="finish",
                  payload={"stats": dict(ui.stats)})
        return 3
    except TaskAborted as exc:
        sink.emit("task_stopped", f"任务中止: {exc}", level="warning", stage="finish",
                  payload={"stats": dict(ui.stats)})
        return 3
    except QuizStopped as exc:
        sink.emit("task_failed", str(exc), level="error", stage="finish",
                  payload={"stats": {**ui.stats, "quiz_failure": exc.info}})
        return 1
    except AntispiderException as exc:
        sink.emit("task_failed", f"触发反爬虫验证: {exc}", level="error", stage="finish",
                  payload={"stats": dict(ui.stats)})
        return 1
    except NetworkException as exc:
        sink.emit("task_failed", humanize_error(exc), level="error", stage="finish",
                  payload={"stats": dict(ui.stats)})
        return 1
    except LoginException as exc:
        message = humanize_error(exc)
        sink.emit("login_failed", f"登录失败: {message}", level="error", stage="login")
        sink.emit("task_failed", f"登录失败: {message}", level="error", stage="finish")
        return 1
    except KeyboardInterrupt:
        sink.emit("task_stopped", "任务被中断", level="warning", stage="finish")
        return 3
    except Exception as exc:
        detail = traceback.format_exc()
        message = humanize_error(exc)
        try:
            logger.error(f"任务异常退出: {message}\n{detail}")
        except Exception:
            pass
        sink.emit("task_failed", f"任务异常: {message}", level="error", stage="finish",
                  payload={"traceback": detail[-2000:]})
        return 1
    finally:
        try:
            from core.request_client import get_client
            client = get_client()
            if client is not None:
                client.session.close()
        except Exception:
            pass
        sink.emit("worker_exit", "Worker 进程退出", stage="finish")
        sink.close()


if __name__ == "__main__":
    sys.exit(main())
