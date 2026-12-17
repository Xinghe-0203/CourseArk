"""在独立子进程执行作业。命令行不包含凭据，日志与结果从输出管道读取。"""
import os
import subprocess
import sys

from courseark.protocol import JOB_KINDS, decode_object, encode_job

from . import paths, settings


def worker_env(extra: dict = None) -> dict:
    """桌面安装目录只读，所有数据定位到当前服务的数据目录。"""
    env = dict(os.environ)
    env.pop("AUTOCXWEBUI_SHUTDOWN_TOKEN", None)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    # 桌面版把 app-runtime 放在安装目录（只读）：Worker 与主服务都不得写 .pyc，
    # 否则首次运行会在 resources 下生成 __pycache__（权限不足时还会直接报错）。
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["AUTOCXWEBUI_DATA_DIR"] = paths.DATA_DIR
    if extra:
        env.update(extra)
    return env


def account_job(account: dict) -> dict:
    return {
        "account_id": account["id"],
        "account_label": account.get("label", ""),
        "username": account["username"],
        "password": account["password"],
        "advanced": settings.resolve("advanced", {}),
    }


def spawn(profile: str, job: dict, env: dict | None = None) -> subprocess.Popen:
    """先校验并序列化，再启动进程。子进程读到 EOF 才开始写结果。"""
    if profile not in JOB_KINDS:
        raise ValueError("未知作业类型")
    packet = encode_job(job)
    process = subprocess.Popen(
        [sys.executable, "-B", paths.WORKER_RUNNER, profile],
        cwd=paths.ROOT_DIR,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env if env is not None else worker_env(),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
    )
    try:
        with process.stdin as stream:
            stream.write(packet)
        # communicate() 不应再 flush 已关闭的输入流。
        process.stdin = None
        return process
    except BaseException:
        stop_process(process, 0.5)
        if process.stdout is not None:
            process.stdout.close()
        raise


def iter_lines(process: subprocess.Popen):
    """逐行读取并解码子进程 stdout（替代各处 iter(process.stdout.readline, b"") 样板）。"""
    for raw in iter(process.stdout.readline, b""):
        yield raw.decode("utf-8", errors="replace").strip()


def parse_record(text: str):
    """把一行文本解析为 JSON dict；非 JSON / 非 dict 返回 None，兜底方式由调用方定。"""
    return decode_object(text)


def wait_exit(process: subprocess.Popen, timeout: int = 10,
              kill_on_timeout: bool = True) -> int:
    """读取收尾：关 stdout、等退出并返回码；超时按需强杀（session_service 语义）。"""
    try:
        process.stdout.close()
    except Exception:
        pass
    try:
        code = process.poll()
        return code if code is not None else process.wait(timeout=timeout)
    except Exception:
        if kill_on_timeout:
            try:
                process.kill()
                process.wait(timeout=5)
            except Exception:
                pass
        return -1


def stop_process(process, grace: float) -> None:
    """在给定宽限期后，通过已持有的进程句柄终止作业。"""
    from worker import common

    try:
        common.terminate_gracefully(process, max(0.5, grace))
    except Exception:
        pass
