"""四类作业的单一启动入口。只接受从父进程管道传入的作业。"""
import sys
from pathlib import Path

# Windows 嵌入式 Python 使用隔离的 ._pth，直接执行本文件时只加入应用根目录。
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from courseark.protocol import JOB_KINDS, read_job


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in JOB_KINDS:
        print("用法：python -m worker <task|sync|session|catalog>", file=sys.stderr)
        return 2
    profile = sys.argv[1]
    try:
        job = read_job(sys.stdin.buffer)
        required = ["username"]
        if profile != "sync" or not isinstance(job.get("verified_session"), dict):
            required.append("password")
        if profile == "task":
            required.extend(["task_id", "feature", "control_path"])
        else:
            required.append("account_id")
        if profile == "catalog" and job.get("kind") not in ("work", "exam"):
            raise ValueError("目录类型无效")
        if not all(isinstance(job.get(key), str) and job[key] for key in required):
            raise ValueError("作业缺少必要参数")
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if profile == "task":
        from worker.runner import run_task
        return run_task(job)
    from worker.queries import run_query
    return run_query(profile, job)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    sys.exit(main())
