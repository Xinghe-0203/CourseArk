"""Worker 过程日志与子进程终止。"""
import subprocess

from courseark.redaction import patch_record


def setup_common_logging(sink, level: str = "DEBUG", task_id: str = "",
                         extra_filter=None) -> None:
    """将任务及查询的日志统一脱敏后写入事件流，可按执行阶段过滤。"""
    from loguru import logger

    logger.remove()
    logger.configure(patcher=patch_record)
    if hasattr(sink, "set_level"):
        sink.set_level(level)

    def _loguru_sink(message):
        record = message.record
        sink.emit(
            "log",
            record["message"],
            level=record["level"].name.lower(),
            stage="log",
            payload={
                "module": f"{record['name']}:{record['function']}:{record['line']}",
                "raw_level": record["level"].name,
            },
        )

    logger.add(_loguru_sink, level=level, format="{message}", filter=extra_filter)


def terminate_gracefully(proc, timeout_s: float = 5.0) -> None:
    """只操作当前持有的子进程句柄。任务停止命令由调度器提前发送。

    任务已经收到协作停止指令并获得宽限时间。超时后由进程句柄终止，
    避免重复等待和误操作已复用同一 PID 的其它程序。
    """
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=max(0.0, timeout_s))
        return
    except subprocess.TimeoutExpired:
        pass
    if proc.poll() is None:
        try:
            proc.kill()
        except ProcessLookupError:
            return
    proc.wait(timeout=2)
