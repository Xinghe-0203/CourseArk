"""
WebUI 运行时桥（仅 WebUI 副本使用）

为无 TUI 的 Worker 提供两个能力：
1. 事件上报：把日志与进度写成 JSON Lines 到标准输出，供 Web 进程解析
2. 协作式控制：读取控制文件，在网络请求、进度上报、长等待等安全边界响应暂停/停止

设计约束：
- 不改变原有业务逻辑，只提供可选的钩子
- 未初始化时所有函数退化为无操作，保证副本仍可在纯 CLI 场景下导入
"""

import contextlib
import json
import os
import sys
import threading
import time

# ============================================================
# 控制信号
# ============================================================


class StopRequested(BaseException):
    """协作式停止信号，由控制检查点抛出"""


CONTROL_RUN = "run"
CONTROL_PAUSE = "pause"
CONTROL_STOP = "stop"

# v2.4.0 T1.5：协作退出信号。EventSink 连续写失败（父进程死亡/通道关闭）
# 时置位；Worker 主循环在 checkpoint/sleep 边界检查并安全退出。
graceful_exit = threading.Event()

_POLL_INTERVAL = 0.3


class ControlState:
    """
    任务控制状态

    控制文件为 JSON: {"command": "run|pause|stop", "version": int}
    Web 进程每次下达命令都会递增 version，Worker 按 mtime/size 变化重新读取。
    """

    def __init__(self, control_path: str, poll_interval: float = _POLL_INTERVAL,
                 sink: "EventSink" = None):
        self.path = control_path
        self.poll_interval = max(0.05, float(poll_interval))
        self._sink = sink
        self._command = CONTROL_RUN
        self._version = 0
        self._stamp = None
        self._lock = threading.Lock()
        self._pause_notified = False
        self._stop_notified = False
        self._refresh(force=True)

    # --------------------------------------------------------
    # 读取
    # --------------------------------------------------------

    def _signature(self):
        try:
            stat = os.stat(self.path)
        except OSError:
            return None
        return (stat.st_mtime_ns, stat.st_size)

    def _refresh(self, force: bool = False) -> bool:
        """重新读取控制文件，返回命令是否发生变化"""
        signature = self._signature()
        if not force and signature is not None and signature == self._stamp:
            return False
        with self._lock:
            if not force and signature is not None and signature == self._stamp:
                return False
            self._stamp = signature
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, ValueError):
                return False
            command = str(data.get("command", CONTROL_RUN)).lower()
            version = int(data.get("version", 0) or 0)
            changed = command != self._command or version != self._version
            self._command = command
            self._version = version
            return changed

    @property
    def command(self) -> str:
        self._refresh()
        return self._command

    # --------------------------------------------------------
    # 检查点
    # --------------------------------------------------------

    def check(self):
        """
        控制检查点

        - stop：抛出 StopRequested
        - pause：阻塞直到恢复运行或收到停止命令（期间上报 paused/resumed 事件）
        """
        self._refresh()
        if self._command == CONTROL_STOP:
            self._raise_stop()
        if self._command != CONTROL_PAUSE:
            if self._pause_notified:
                self._pause_notified = False
                self._emit("resumed", "任务已继续运行")
            return

        if not self._pause_notified:
            self._pause_notified = True
            self._emit("paused", "任务已暂停，等待继续指令")

        while True:
            time.sleep(self.poll_interval)
            self._refresh(force=False)
            if self._command == CONTROL_STOP:
                self._pause_notified = False
                self._raise_stop()
            if self._command != CONTROL_PAUSE:
                self._pause_notified = False
                self._emit("resumed", "任务已继续运行")
                return

    def sleep(self, seconds: float):
        """可暂停、可停止的分段等待"""
        remaining = float(seconds)
        if remaining <= 0:
            self.check()
            return
        while True:
            # check() 可能阻塞等待恢复，暂停时间不能消耗实际等待量。
            self.check()
            if remaining <= 0:
                return
            started = time.monotonic()
            time.sleep(min(self.poll_interval, remaining))
            remaining -= max(0, time.monotonic() - started)

    def _raise_stop(self):
        if not self._stop_notified:
            self._stop_notified = True
            self._emit("stop_requested", "任务收到停止指令，正在安全退出")
        raise StopRequested("任务被停止")

    def _emit(self, event: str, message: str):
        if self._sink is not None:
            self._sink.emit(event, message, level="info", stage="control")


# ============================================================
# 事件上报
# ============================================================

_REDACT = None


def _redact_message(text: str) -> str:
    """文件日志同样脱敏：懒加载 app.log_redaction（纯 CLI 场景下退化为原文）。"""
    global _REDACT
    if _REDACT is None:
        try:
            from app.log_redaction import redact as fn
        except Exception:
            fn = None
        _REDACT = fn or (lambda value: value)
    try:
        return _REDACT(str(text))
    except Exception:
        return str(text)



class EventSink:
    """事件出口：把结构化事件写成一行 JSON 到标准输出，可选同时写任务日志文件。

    文件日志跟着事件通道走：worker 的业务日志全部经 runtime.logger / EventSink
    上抛，以前另外挂的 loguru 文件 sink 收不到任何记录（任务日志长期是 0 字节）。
    """

    # 写失败兜底（v2.4.0 T1.5）：连续 3 次写失败（通道关闭/父进程死亡）
    # 置位 runtime.graceful_exit，Worker 在下一个 checkpoint/sleep 边界
    # 协作退出，不再静默傻跑。成功后计数清零（计数按 sink 实例隔离）。
    FAIL_LIMIT = 3
    # 单个任务日志文件上限；超过后滚动为 .1（只保留一份旧文件）
    FILE_MAX_BYTES = 10 * 1024 * 1024

    def __init__(self, task_id: str = "", stream=None, file_path: str = ""):
        self.task_id = task_id
        self._stream = stream if stream is not None else sys.stdout
        self._lock = threading.Lock()
        self._fail_count = 0
        self._fail_lock = threading.Lock()
        self._file_path = file_path or ""
        self._file = None

    def emit(self, event: str, message: str = "", level: str = "info",
             stage: str = "", payload: dict = None):
        record = {
            "event": event,
            "task_id": self.task_id,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime()),
            "level": level,
            "stage": stage,
            "message": message,
            "payload": payload or {},
        }
        line = json.dumps(record, ensure_ascii=False)
        with self._lock:
            try:
                self._stream.write(line + "\n")
                self._stream.flush()
                with self._fail_lock:
                    self._fail_count = 0
            except (ValueError, OSError):
                # 通道已关闭（例如 Web 进程退出）：计数，连续超限置位协作退出
                with self._fail_lock:
                    self._fail_count += 1
                    if self._fail_count >= EventSink.FAIL_LIMIT:
                        graceful_exit.set()
            self._write_file(record)

    def _write_file(self, record: dict):
        """把一条事件追加到任务日志文件；任何失败只关闭文件通道，不影响任务。"""
        if not self._file_path:
            return
        try:
            if self._file is None:
                os.makedirs(os.path.dirname(self._file_path) or ".", exist_ok=True)
                self._file = open(self._file_path, "a", encoding="utf-8", buffering=1)
            if self._file.tell() >= EventSink.FILE_MAX_BYTES:
                self._file.close()
                os.replace(self._file_path, self._file_path + ".1")
                self._file = open(self._file_path, "a", encoding="utf-8", buffering=1)
            stamp = time.strftime("%Y-%m-%d %H:%M:%S",
                                  time.localtime(record.get("ts") or time.time()))
            level = str(record.get("level") or "info").upper()
            stage = str(record.get("stage") or "-") or "-"
            message = _redact_message(str(record.get("message") or ""))
            self._file.write(f"{stamp} | {level:<8} | {stage:<10} | {message}\n")
        except (OSError, ValueError, TypeError):
            self._file_path = ""
            try:
                if self._file is not None:
                    self._file.close()
            except (OSError, ValueError):
                pass
            self._file = None

    def close(self):
        with self._lock:
            if self._file is not None:
                try:
                    self._file.close()
                except (OSError, ValueError):
                    pass
                self._file = None

    # 与 loguru logger 兼容的最小接口，便于直接替换 log 对象
    def debug(self, message, *args, **kwargs):
        self.emit("log", self._format(message, args), level="debug", stage="log")

    def info(self, message, *args, **kwargs):
        self.emit("log", self._format(message, args), level="info", stage="log")

    def success(self, message, *args, **kwargs):
        self.emit("log", self._format(message, args), level="success", stage="log")

    def warning(self, message, *args, **kwargs):
        self.emit("log", self._format(message, args), level="warning", stage="log")

    def error(self, message, *args, **kwargs):
        self.emit("log", self._format(message, args), level="error", stage="log")

    def exception(self, message, *args, **kwargs):
        self.emit("log", self._format(message, args), level="error", stage="log")

    def log(self, level, message, *args, **kwargs):
        self.emit("log", self._format(message, args), level=str(level).lower(), stage="log")

    @staticmethod
    def _format(message, args) -> str:
        text = str(message)
        for arg in args or ():
            text = text.replace("{}", str(arg), 1)
        return text


# ============================================================
# 全局钩子
# ============================================================

_sink: EventSink = None
_control: ControlState = None


def set_sink(sink: EventSink):
    global _sink
    _sink = sink


def get_sink() -> EventSink:
    return _sink


def set_control(control: ControlState):
    global _control
    _control = control


def get_control() -> ControlState:
    return _control


# 单元结果说明的最大长度：它会随 stats.work.units 长期留在任务记录与列表里
DETAIL_MAX = 300


def emit(event: str, message: str = "", level: str = "info",
         stage: str = "", payload: dict = None):
    if _sink is not None:
        if event == "work_result" and isinstance(payload, dict):
            # 单元结果必须自带「说明」(detail)：Web 进程只把 payload 合并进
            # stats.work.units，事件 message 不进单元数据。此前失败原因只存在于
            # 事件流里，任务列表、详情与「需要处理」都只能显示笼统的
            # 「部分内容未完成」。调用方没写 detail 时用事件文案兜底——
            # 事件文案本来就是这条结果的人话描述。
            payload = dict(payload)
            detail = payload.get("detail")
            if not (isinstance(detail, str) and detail.strip()):
                detail = message if detail is None else ""
            payload["detail"] = str(detail).strip()[:DETAIL_MAX]
        _sink.emit(event, message, level=level, stage=stage, payload=payload)


def _caller_payload(depth: int = 2) -> dict:
    """取调用方的 module:function:line（v2.4.0 T11.3）。

    depth 语义（sys._getframe）：0=_caller_payload 自身，1=直接调用者
    （logger 方法），2=logger 方法的调用者（业务代码）。默认 2。
    """
    frame = sys._getframe(depth)
    return {"module": f"{frame.f_code.co_filename}:{frame.f_code.co_name}:{frame.f_lineno}"}


_log_context = threading.local()


@contextlib.contextmanager
def contextualize(**kwargs):
    """线程本地的日志上下文（loguru 风格）。

    目前用于 instant_probe：包住「快速完成」探测，期间不产出日志
    （探测失败会自动回退真实播放，探测过程本身对用户没有意义）。
    """
    previous = getattr(_log_context, "flags", None)
    _log_context.flags = {**(previous or {}), **kwargs}
    try:
        yield
    finally:
        _log_context.flags = previous


def in_log_context(flag: str) -> bool:
    return bool((getattr(_log_context, "flags", None) or {}).get(flag))


class _ModuleLogger:
    """模块级兼容 logger（v2.4.0 T3 日志单通道）：把 loguru 风格调用
    （logger.info/debug/success/warning/error/exception）转发到当前
    EventSink 的 "log" 事件。无 sink 时静默丢弃（子进程必有 sink）。

    cli_copy 内禁止再 import loguru；文件日志由 EventSink 的事件通道统一写
    （worker/runner.py 传入 file_path）。
    """

    def contextualize(self, **kwargs):
        """兼容 loguru 的 contextualize（线程本地上下文）。"""
        return contextualize(**kwargs)

    @staticmethod
    def _suppressed() -> bool:
        return bool((getattr(_log_context, "flags", None) or {}).get("instant_probe"))

    def _emit_log(self, level: str, message, args):
        if self._suppressed():
            return
        # 深一层：_emit_log 自身不是业务调用点，payload 要指向真正打日志的代码
        emit("log", _format_args(message, args), level=str(level).lower(),
             stage="log", payload=_caller_payload(3))

    def debug(self, message, *args, **kwargs):
        self._emit_log("debug", message, args)

    def info(self, message, *args, **kwargs):
        self._emit_log("info", message, args)

    def success(self, message, *args, **kwargs):
        self._emit_log("success", message, args)

    def warning(self, message, *args, **kwargs):
        self._emit_log("warning", message, args)

    def error(self, message, *args, **kwargs):
        self._emit_log("error", message, args)

    def exception(self, message, *args, **kwargs):
        self._emit_log("error", message, args)

    def log(self, level, message, *args, **kwargs):
        self._emit_log(str(level).lower(), message, args)


def _format_args(message, args) -> str:
    text = str(message)
    for arg in args or ():
        text = text.replace("{}", str(arg), 1)
    return text


logger = _ModuleLogger()


def checkpoint():
    """控制检查点：无控制时为空操作（但 graceful_exit 置位时抛 StopRequested）"""
    if graceful_exit.is_set():
        raise StopRequested("事件通道已断开，协作退出")
    if _control is not None:
        _control.check()


def sleep(seconds: float):
    """可暂停/可停止的等待：无控制时等价于 time.sleep（graceful_exit 时中断）"""
    if graceful_exit.is_set():
        raise StopRequested("事件通道已断开，协作退出")
    if _control is not None:
        _control.sleep(seconds)
    else:
        time.sleep(seconds)
