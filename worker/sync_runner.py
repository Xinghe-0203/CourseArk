"""
账号同步 Worker

单独进程执行登录 + 课程列表拉取，避免 Web 进程持有超星 Session：
1. 读取同步任务文件（账号凭据 + 外部服务配置）
2. 登录并获取课程列表
3. 把课程列表以 JSON Lines 事件写到标准输出
4. 同时刷新章节进度快照（失败不影响课程列表返回）
"""

import json
import os
import sys
import threading
import traceback

WEBUI_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLI_COPY = os.path.join(WEBUI_ROOT, "cli_copy")
for path in (CLI_COPY, WEBUI_ROOT):
    if path not in sys.path:
        sys.path.insert(0, path)

from core import runtime  # noqa: E402
from worker import common  # noqa: E402


def setup_logging(sink):
    # 统一日志桥（v2.4.0 T1）：DEBUG 级 + module:function:line payload
    common.setup_common_logging(sink, level="DEBUG")


def build_config(job: dict) -> dict:
    return common.build_base_config(job, profile="sync")


def main() -> int:
    if len(sys.argv) < 2:
        print("用法: sync_runner.py <job_file.json>", file=sys.stderr)
        return 2

    with open(sys.argv[1], "r", encoding="utf-8") as f:
        job = json.load(f)

    sink = runtime.EventSink(task_id=f"sync-{job.get('account_id', '')}")
    runtime.set_sink(sink)
    setup_logging(sink)

    from core.config import Config
    from core.exceptions import LoginException, AntispiderException
    from core.request_client import init_client
    from models.user import User

    sink.emit("login_started", f"正在登录账号 {job.get('account_label') or job['username']}",
              stage="login")
    try:
        config = build_config(job)
        Config._data = config
        init_client(config)

        user = User(job["username"], job["password"])
        sink.emit("login_succeeded", f"登录成功: {user.name}", stage="login",
                  payload={"display_name": user.name, "uid": user.uid})

        user.get_courses()
        sink.emit("courses_loaded", f"课程读取成功，共 {len(user.course_list)} 门",
                  stage="course", payload={"courses": len(user.course_list)})

        courses = []
        course_errors = []
        total = len(user.course_list)
        consecutive_errors = 0
        for index, course in enumerate(user.course_list, 1):
            mission_fn, mission_all = 0, 0
            try:
                mission_fn, mission_all = course.get_mission_progress()
                consecutive_errors = 0
            except Exception as exc:  # noqa: BLE001 - 单课失败不中断整体同步
                consecutive_errors += 1
                course_errors.append({
                    "course_id": str(course.course_id),
                    "name": course.course_name,
                    "error": str(exc)[:300],
                })
                sink.emit("sync_progress",
                          f"课程任务点读取失败: {course.course_name}",
                          level="warning", stage="course",
                          payload={"done": index, "total": total, "course": course.course_name,
                                   "mission_fn": 0, "mission_all": 0, "error": str(exc)[:200]})
            courses.append({
                "course_id": str(course.course_id),
                "class_id": str(course.class_id),
                "cpi": str(course.cpi),
                "name": course.course_name,
                "author": course.course_author,
                "if_open": bool(course.if_open),
                "mission_fn": mission_fn,
                "mission_all": mission_all,
            })
            if consecutive_errors == 0:
                sink.emit("sync_progress",
                          f"任务点进度 {index}/{total}: {course.course_name} {mission_fn}/{mission_all}",
                          stage="course",
                          payload={"done": index, "total": total, "course": course.course_name,
                                   "mission_fn": mission_fn, "mission_all": mission_all})
            # 连续反爬达到阈值（平台要人工验证）或连续 5 门课读取失败时提前收尾：
            # 继续对每门课发请求只会把账号/IP 推得更远，而且会拖长同步时长。
            from core.request_client import get_client as _get_client
            needs_verify = _get_client().needs_manual_verification
            if needs_verify or consecutive_errors >= 5:
                reason = ("连续触发平台反爬验证，需要人工验证" if needs_verify
                          else "连续多门课程任务点读取失败")
                sink.emit("sync_progress",
                          f"{reason}，提前结束本次同步（课程列表已保存）",
                          level="error" if needs_verify else "warning", stage="course",
                          payload={"done": index, "total": total, "course": "",
                                   "mission_fn": 0, "mission_all": 0})
                sink.emit("antispider_required", reason, level="error", stage="antispider",
                          payload={"done": index, "total": total})
                break
            if index < total:
                threading.Event().wait(0.25)
        sink.emit("sync_result", f"同步完成，共 {len(courses)} 门课程", stage="finish",
                  payload={"courses": courses, "display_name": user.name, "uid": user.uid,
                           "course_errors": course_errors[:20]})
        return 0

    except LoginException as exc:
        sink.emit("sync_failed", f"登录失败: {exc}", level="error", stage="login")
        return 1
    except AntispiderException as exc:
        sink.emit("sync_failed", f"触发反爬虫验证，请稍后重试: {exc}", level="error", stage="login")
        return 1
    except Exception as exc:
        detail = traceback.format_exc()
        sink.emit("sync_failed", f"同步异常: {exc}", level="error", stage="finish",
                  payload={"traceback": detail[-1500:]})
        return 1
    finally:
        try:
            from core.request_client import get_client
            client = get_client()
            if client is not None:
                client.session.close()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
