"""任务 Worker 生命周期。控制、会话、日志和缓存随作业结束释放。"""
import os
import signal
import time
import traceback

from courseark import runtime
from courseark.config import job_options
from courseark.context import current, execution_scope
from courseark.errors import (AntispiderException, LoginException, NetworkException,
                              QuizStopped, humanize_error, is_network_error)
from . import common
from .features import TaskAborted, run_feature
from .login import login, locate_course
from .progress import TaskProgress


FEATURE_LABELS = {
    "course_all": "一键完成课程任务",
    "chapter_exam": "章节测验答题",
    "independent_homework": "独立作业答题",
    "exam": "独立考试答题",
    "video": "刷取视频时长",
    "learn_count": "刷取学习次数",
    "download": "下载课程资源",
}


def setup_logging(sink: "runtime.EventSink", task: dict = None):
    """从任务快照读取日志级别，进程日志与文件日志共用同一个事件出口。"""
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


def run_task(task: dict) -> int:
    log_dir = str(task.get("log_dir") or "")
    log_path = os.path.join(log_dir, f"{task['task_id']}.log") if log_dir else ""
    sink = runtime.EventSink(task_id=task["task_id"], file_path=log_path)
    control = runtime.ControlState(task["control_path"], sink=sink)
    with execution_scope(job_options(task, "task"), sink=sink, control=control):
        setup_logging(sink, task)
        prune_task_logs(log_dir, task.get("log_retention_days"))
        return _execute(task, sink)


def _execute(task, sink):
    ui = TaskProgress(sink)

    sink.emit("worker_started",
              f"Worker 启动 | 功能: {FEATURE_LABELS.get(task['feature'], task['feature'])}",
              stage="boot", payload={"pid": os.getpid(), "feature": task["feature"]})

    def _sigterm(_signum, _frame):
        # 与手动停止走同一条路径，避免被网络读取阶段的异常处理当成失败并重试。
        current().stopped.set()

    previous = None
    try:
        previous = signal.signal(signal.SIGTERM, _sigterm)
    except (ValueError, AttributeError, OSError):
        pass

    try:
        user = login(task, sink, load_courses=True)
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
    except (AntispiderException, NetworkException) as exc:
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
        message = humanize_error(exc)
        if not is_network_error(exc):
            runtime.logger.error("任务异常退出：{}\n{}", message, traceback.format_exc()[-2000:])
        sink.emit("task_failed", message, level="error", stage="finish",
                  payload={"stats": dict(ui.stats)})
        return 1
    finally:
        if previous is not None:
            signal.signal(signal.SIGTERM, previous)
        sink.emit("worker_exit", "Worker 进程退出", stage="finish")
