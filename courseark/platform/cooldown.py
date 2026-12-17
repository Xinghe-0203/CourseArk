"""跨进程共享访问暂停时间。锁住整个读、合并、替换过程，正常请求只读。"""
import json
import math
import random
import threading
import time
from dataclasses import asdict, dataclass

from courseark.storage import file_lock, write_json

STATE_FILE = "antispider_state.json"
BASE_SECONDS = 120
JITTER_SECONDS = 60
MANUAL_THRESHOLD = 3


@dataclass(frozen=True, slots=True)
class State:
    until: float = 0
    streak: int = 0
    updated: float = 0
    rate_until: float = 0

    @property
    def needs_verification(self):
        return self.streak >= MANUAL_THRESHOLD


def read_state(path):
    """兼容旧版没有 updated 的文件。无法解析时由调用者决定如何展示或回退。"""
    try:
        with open(path, "r", encoding="utf-8") as stream:
            data = json.load(stream)
        rate_until = float(data.get("rate_until") or 0)
        state = State(max(float(data.get("until") or 0), rate_until), int(data.get("streak") or 0),
                      float(data.get("updated") or 0), rate_until)
        if state.streak < 0 or not all(math.isfinite(n) and 0 <= n < 253402214400
                                       for n in (state.until, state.updated, state.rate_until)):
            return None
        return state
    except FileNotFoundError:
        return State()
    except (OSError, TypeError, ValueError, AttributeError, OverflowError):
        return None


class Cooldown:
    def __init__(self, path):
        self.path = path
        self._lock = threading.RLock()
        self._last = State()
        self._unsaved = False

    def read(self):
        with self._lock:
            state = read_state(self.path)
            if state is not None:
                if self._unsaved:
                    # 无法保存的暂停时间仍须在当前进程内生效。
                    state = State(max(state.until, self._last.until), max(state.streak, self._last.streak),
                                  max(state.updated, self._last.updated),
                                  max(state.rate_until, self._last.rate_until))
                self._last = state
            return self._last

    def _change(self, transform):
        with self._lock:
            changed = False
            try:
                with file_lock(self.path):
                    previous = self.read()
                    updated = transform(previous)
                    if updated == previous:
                        return previous
                    self._last = updated
                    changed = True
                    write_json(self.path, asdict(updated))
                    self._unsaved = False
            except OSError:
                if not changed:
                    self._last = transform(self._last)
                self._unsaved = True
                from courseark.runtime import logger
                logger.warning("共享冷却记录不可写，已保留本进程的冷却状态")
            return self._last

    def refused(self):
        def extend(previous):
            now = time.time()
            pause = BASE_SECONDS * 2 ** min(previous.streak, 3) + random.uniform(0, JITTER_SECONDS)
            return State(max(previous.until, now + pause), previous.streak + 1, now, previous.rate_until)

        return self._change(extend)

    def rate_limited(self, seconds):
        """限流与人工验证分开记录。并发响应只能延长现有暂停时间。"""
        def extend(previous):
            now = time.time()
            until = max(previous.rate_until, now + (seconds or BASE_SECONDS))
            return State(max(previous.until, until), previous.streak, now, until)

        return self._change(extend)

    def succeeded(self, started_at):
        """只接受冷却结束后发起的成功请求，迟到的旧响应不能清除新限制。"""
        with self._lock:
            if not self._last.streak and not self._last.rate_until:
                return
        self._change(lambda state: State() if started_at >= max(state.until, state.updated) else state)
