"""任务事件、协作式控制与诊断日志。执行上下文由 Worker 入口管理。"""
import contextlib
import json
import os
import sys
import threading
import time

from .context import current
from .redaction import redact, redact_data

# ============================================================
# 控制信号
# ============================================================


class StopRequested(BaseException):
    """协作式停止信号，由控制检查点抛出"""


CONTROL_RUN = "run"
CONTROL_PAUSE = "pause"
CONTROL_STOP = "stop"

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
        self._notification_lock = threading.Lock()
        self._pause_version = None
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
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if not isinstance(data, dict):
                    return False
                command = str(data.get("command", "")).lower()
                version = int(data.get("version", 0))
            except (OSError, ValueError, TypeError, OverflowError):
                return False
            if command not in (CONTROL_RUN, CONTROL_PAUSE, CONTROL_STOP):
                return False
            # 读取失败后允许重新读取同一版本，过期指令不能使任务复活。
            if version < self._version or self._command == CONTROL_STOP:
                return False
            self._stamp = signature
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
        """各线程都等待恢复，每次状态变化只发一个事件。"""
        while True:
            _check_channel()
            self._refresh()
            with self._notification_lock:
                with self._lock:
                    command, version = self._command, self._version
                if command == CONTROL_STOP:
                    self._raise_stop()
                if command != CONTROL_PAUSE:
                    if self._pause_version is not None:
                        self._pause_version = None
                        self._emit("resumed", "任务已继续运行", version)
                    return
                # 连续暂停、继续、再暂停可能跨过一次轮询。按当前版本确认，不能漏掉最新暂停。
                if self._pause_version != version:
                    self._pause_version = version
                    self._emit("paused", "任务已暂停，等待继续指令", version)
            time.sleep(self.poll_interval)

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
            self._emit("stop_requested", "任务收到停止指令，正在安全退出", self._version)
        raise StopRequested("任务被停止")

    def _emit(self, event: str, message: str, version: int):
        if self._sink is not None:
            self._sink.emit(event, message, level="info", stage="control",
                            payload={"control_version": version})


# ============================================================
# 事件上报
# ============================================================

_LEVELS = {"debug": 10, "info": 20, "success": 25, "warning": 30, "error": 40, "critical": 50}
# 这三类结果仅在私有进程管道传递，不允许落入诊断文件或广播给浏览器。
_PRIVATE_RESULTS = frozenset({"session_result", "sync_roster", "sync_identity", "sync_result", "catalog_result"})


class EventSink:
    """事件出口：把结构化事件写成一行 JSON 到标准输出，可选同时写任务日志文件。

    文件日志跟着事件通道走：worker 的业务日志全部经 runtime.logger / EventSink
    上抛，以前另外挂的 loguru 文件 sink 收不到任何记录（任务日志长期是 0 字节）。
    """

    # 写失败兜底（v2.4.0 T1.5）：连续 3 次写失败（通道关闭/父进程死亡）
    # 置位当前作业的 stopped，Worker 在下一个 checkpoint/sleep 边界
    # 协作退出，不再静默傻跑。成功后计数清零（计数按 sink 实例隔离）。
    FAIL_LIMIT = 3
    # 单个任务日志文件上限；超过后滚动为 .1（只保留一份旧文件）
    FILE_MAX_BYTES = 10 * 1024 * 1024

    def __init__(self, task_id: str = "", stream=None, file_path: str = "", *, level: str = "debug"):
        self.task_id = task_id
        self._stream = stream if stream is not None else sys.stdout
        self._lock = threading.Lock()
        self._fail_count = 0
        self.set_level(level)
        self._file_path = file_path or ""
        self._file = None

    def set_level(self, level: str):
        self._min_level = _LEVELS.get(str(level).lower(), _LEVELS["info"])

    def emit(self, event: str, message: str = "", level: str = "info",
             stage: str = "", payload: dict = None):
        if event == "log" and _LEVELS.get(str(level).lower(), 20) < self._min_level:
            return
        private = event in _PRIVATE_RESULTS
        record = {
            "event": event,
            "task_id": self.task_id,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime()),
            "level": level,
            "stage": stage,
            "message": redact(message),
            "payload": (payload or {}) if private else redact_data(payload or {}),
        }
        line = json.dumps(record, ensure_ascii=False)
        with self._lock:
            try:
                self._stream.write(line + "\n")
                self._stream.flush()
                self._fail_count = 0
            except (ValueError, OSError):
                # 通道已关闭（例如 Web 进程退出）：计数，连续超限置位协作退出
                self._fail_count += 1
                if self._fail_count >= self.FAIL_LIMIT:
                    current().stopped.set()
            if not private:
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
            message = record["message"]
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
        self.emit("log", _format_args(message, args), level="debug", stage="log")

    def info(self, message, *args, **kwargs):
        self.emit("log", _format_args(message, args), level="info", stage="log")

    def success(self, message, *args, **kwargs):
        self.emit("log", _format_args(message, args), level="success", stage="log")

    def warning(self, message, *args, **kwargs):
        self.emit("log", _format_args(message, args), level="warning", stage="log")

    def error(self, message, *args, **kwargs):
        self.emit("log", _format_args(message, args), level="error", stage="log")

    def exception(self, message, *args, **kwargs):
        self.emit("log", _format_args(message, args), level="error", stage="log")

    def log(self, level, message, *args, **kwargs):
        self.emit("log", _format_args(message, args), level=str(level).lower(), stage="log")



def get_sink() -> EventSink | None:
    return current().sink


# 单元结果说明的最大长度：它会随 stats.work.units 长期留在任务记录与列表里
DETAIL_MAX = 300


def emit(event: str, message: str = "", level: str = "info",
         stage: str = "", payload: dict = None):
    sink = get_sink()
    if sink is not None:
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
        sink.emit(event, message, level=level, stage=stage, payload=payload)


def _caller_payload(depth: int = 2) -> dict:
    """取调用方的 module:function:line（v2.4.0 T11.3）。

    depth 语义（sys._getframe）：0=_caller_payload 自身，1=直接调用者
    （logger 方法），2=logger 方法的调用者（业务代码）。默认 2。
    """
    frame = sys._getframe(depth)
    return {"module": f"{os.path.basename(frame.f_code.co_filename)}:{frame.f_code.co_name}:{frame.f_lineno}"}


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
    """在当前任务上记录模块、函数和行号。"""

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


def _check_channel():
    if current().stopped.is_set():
        raise StopRequested("事件通道已断开，协作退出")


def checkpoint():
    _check_channel()
    control = current().control
    if control is not None:
        control.check()


def sleep(seconds: float):
    _check_channel()
    execution = current()
    if execution.control is not None:
        execution.control.sleep(seconds)
    elif execution.stopped.wait(max(0, seconds)):
        _check_channel()
