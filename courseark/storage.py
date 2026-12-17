"""本地文件写入。暂存文件与目标同目录，替换失败时保留上一版。"""

import json
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path


def atomic_write(path: str | Path, content: bytes, *, durable=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            if durable:
                stream.flush()
                os.fsync(stream.fileno())
        # Windows 上目标文件可能正被读取。只对短暂的共享冲突做有限重试。
        for delay in (0.01, 0.04, 0.1, None):
            try:
                os.replace(temp, path)
                return
            except PermissionError:
                if delay is None:
                    raise
                time.sleep(delay)
    finally:
        try:
            os.unlink(temp)
        except FileNotFoundError:
            pass


def write_json(path: str | Path, value, *, durable=False):
    data = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
    atomic_write(path, data, durable=durable)


@contextmanager
def file_lock(path: str | Path):
    """使用稳定的旁路文件，目标 JSON 原子替换期间不同进程仍锁定同一个文件。"""
    lock_path = Path(str(path) + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as stream:
        fd = stream.fileno()
        if os.name == "nt":
            import msvcrt

            stream.seek(0)
            deadline = time.monotonic() + 2
            while True:
                try:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.02)
            try:
                yield
            finally:
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
