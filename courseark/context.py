"""单次任务的资源作用域。线程池由调用方显式复制上下文。"""
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from threading import Event, Lock
from typing import TYPE_CHECKING

from .config import options

if TYPE_CHECKING:
    from .platform.http import RequestClient
    from .runtime import ControlState, EventSink


@dataclass(slots=True)
class Execution:
    settings: dict = field(default_factory=options, repr=False)
    sink: "EventSink | None" = None
    control: "ControlState | None" = None
    client: "RequestClient | None" = field(default=None, repr=False)
    client_lock: Lock = field(default_factory=Lock, repr=False)
    stopped: Event = field(default_factory=Event)
    resources: ExitStack = field(default_factory=ExitStack, repr=False)


_active: ContextVar[Execution | None] = ContextVar("execution", default=None)


def current() -> Execution:
    execution = _active.get()
    if execution is None:
        execution = Execution()
        _active.set(execution)
    return execution


@contextmanager
def execution_scope(settings: dict | None = None, *, sink=None, control=None):
    """绑定资源，在正常退出、异常、暂停后停止等路径上都反向释放。"""
    execution = Execution(settings=options(settings), sink=sink, control=control)
    token = _active.set(execution)
    try:
        with execution.resources:
            if sink is not None:
                execution.resources.callback(sink.close)
            yield execution
    finally:
        _active.reset(token)
