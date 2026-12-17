"""
学习通会话服务

两条能力：
1. 用账号密码换取登录 Cookie 并保存在数据库里（会话缓存）
2. 把缓存或新取的 Cookie 注入真实浏览器，打开学习通课程页面，
   实现"一键登录已登录状态的学习通"

普通状态查询只返回数量与时间。桌面端有单独的本地会话导入导出入口。
"""

import threading
import time
import uuid

from . import accounts
from courseark.platform.profile import nickname
from courseark.redaction import redact
from courseark.platform.urls import platform_url
from .store import SettingsStore
from .subprocess_runner import account_job, iter_lines, parse_record, spawn, wait_exit

SESSION_KEY = "chaoxing_sessions"

# 学习通入口：i.chaoxing.com 是个人主页，登录态下直接展示自己的课程
CHAOXING_HOME = "https://i.chaoxing.com/"
CHAOXING_COURSES = "https://mooc2-ans.chaoxing.com/mooc2-ans/visit/courses/list"

_lock = threading.RLock()
_running = {}  # account_id -> {"process": Popen, "started_at": float}


class SessionService:
    """
    会话缓存与会话获取

    store 惰性创建：数据库路径由 paths.DATABASE_FILE 决定，
    不能在导入时绑定（那时路径可能还没被配置好，测试也会隔离失败）。
    """

    def __init__(self, store=None):
        self._store = store
        self._owns_store = store is None
        self._last_result = {}
        self._revisions = {}
        self._browser_states = {}
        self._browser_stop_events = {}
        self._browser_threads = {}
        self._shutting_down = False

    @property
    def store(self) -> SettingsStore:
        with _lock:
            if self._store is None:
                self._store = SettingsStore()
            return self._store

    # --------------------------------------------------------
    # 会话缓存
    # --------------------------------------------------------

    def _all(self) -> dict:
        data = self.store.get(SESSION_KEY, {})
        return data if isinstance(data, dict) else {}

    def get(self, account_id: str) -> dict:
        entry = self._all().get(account_id)
        if not isinstance(entry, dict) or not isinstance(entry.get("cookies"), list):
            return {}
        cookies = self.normalize_cookies(entry["cookies"])
        return {**entry, "cookies": cookies, "count": len(cookies)}

    def save(self, account_id: str, cookies: list, display_name: str = "", uid: str = ""):
        with _lock:
            data = self._all()
            data[account_id] = {
                "cookies": cookies,
                "count": len(cookies),
                "display_name": display_name,
                "uid": uid,
                "saved_at": time.time(),
            }
            self.store.set(SESSION_KEY, data)
            self._revisions[account_id] = uuid.uuid4().hex
            return self._revisions[account_id]

    def _revision(self, account_id):
        if account_id not in self._revisions:
            self._revisions[account_id] = uuid.uuid4().hex
        return self._revisions[account_id]

    def browser_snapshot(self, account_id):
        with _lock:
            entry = self.get(account_id)
            return {"items": entry.get("cookies", []), "revision": self._revision(account_id)}

    def save_browser_cookies(self, account_id, cookies, revision):
        """验证窗口只允许更新打开时的登录会话，避免清除或换号后旧窗口写回。"""
        with _lock:
            entry = self.get(account_id)
            if revision != self._revision(account_id):
                raise ValueError("登录会话已变化，请关闭旧验证窗并重新打开")
            account = accounts.get_account(account_id, public=False)
            if not account:
                raise KeyError("账号不存在")
            if not account.get("enabled", True):
                raise ValueError("账号已停用，验证结果未保存")
            previous_uid = str(entry.get("uid") or "")
            uids = {cookie["value"] for cookie in cookies if cookie["name"] == "_uid"}
            if not previous_uid or not entry.get("cookies") or not uids:
                raise ValueError("无法核对验证窗口的登录账号，请先重新验证登录")
            if uids != {previous_uid}:
                raise ValueError("验证窗口的登录账号与原账号不一致，请重新登录")
            name = entry.get("display_name", "")
            with accounts.current_credentials(account) as current:
                if not current:
                    raise ValueError("账号已发生变化，请重新打开验证窗")
                current_revision = self.save(account_id, cookies, name, previous_uid)
                accounts.mark_login(account_id, True, display_name=name)
                return current_revision

    def drop(self, account_id: str):
        with _lock:
            reservation = _running.pop(account_id, None)
            self._revisions.pop(account_id, None)
            self._last_result.pop(account_id, None)
            self._browser_states.pop(account_id, None)
            stop = self._browser_stop_events.pop(account_id, None)
            if stop:
                stop.set()
            data = self._all()
            if account_id in data:
                data.pop(account_id)
                self.store.set(SESSION_KEY, data)
        if reservation and reservation.get("process") is not None:
            self._stop_process(reservation["process"], 0.5)

    def status(self, account_id: str) -> dict:
        """对外状态：只暴露是否存在、时间与数量，不泄露 Cookie 内容"""
        with _lock:
            return self._public_state(account_id, self.get(account_id))

    def statuses(self, account_ids) -> dict:
        """一次读取全部会话。查询账号列表时避免逐个解码整份 Cookie 缓存。"""
        with _lock:
            data = self._all()
            return {key: self._public_state(key, data.get(key)) for key in account_ids}

    def _public_state(self, account_id, entry):
        common = {
            "revision": self._revision(account_id), "browser": self._browser_states.get(account_id, {}),
            "fetching": account_id in _running, "last_result": self._last_result.get(account_id, {}),
        }
        if not isinstance(entry, dict) or not isinstance(entry.get("cookies"), list):
            return {**common, "has_session": False}
        cookies = self.normalize_cookies(entry["cookies"])
        try:
            saved_at = float(entry.get("saved_at") or 0)
            if not 0 < saved_at <= time.time() + 60:
                saved_at = 0
        except (ValueError, TypeError, OverflowError):
            saved_at = 0
        return {
            **common,
            "has_session": bool(cookies),
            "cookie_count": len(cookies),
            "saved_at": saved_at,
            "display_name": nickname(entry.get("display_name"), uid=entry.get("uid")),
            "fresh": bool(cookies) and time.time() - saved_at < 6 * 3600,
        }

    def is_fetching(self, account_id: str) -> bool:
        with _lock:
            return account_id in _running

    def shutdown(self, grace: float = 3.0) -> None:
        """Close Playwright browsers and stop session subprocesses before API exit."""
        deadline = time.monotonic() + max(0.0, grace)
        with _lock:
            self._shutting_down = True
            browser_events = list(self._browser_stop_events.items())
            browser_threads = list(self._browser_threads.items())
            for _, stop_event in browser_events:
                stop_event.set()
        for _, thread in browser_threads:
            if thread is not threading.current_thread():
                thread.join(timeout=max(0.0, deadline - time.monotonic()))

        with _lock:
            running = list(_running.items())
        for account_id, reservation in running:
            process = reservation.get("process")
            if process is not None:
                self._stop_process(process, max(0.1, deadline - time.monotonic()))
            with _lock:
                if _running.get(account_id) is reservation:
                    _running.pop(account_id, None)

        self.close()

    def close(self):
        with _lock:
            if self._owns_store and self._store is not None:
                self._store.close()
                self._store = None

    @staticmethod
    def _stop_process(process, grace: float) -> None:
        from .subprocess_runner import stop_process

        stop_process(process, grace)

    # --------------------------------------------------------
    # 获取会话（子进程登录）
    # --------------------------------------------------------

    def fetch(self, account_id: str, blocking: bool = False, *, on_verified=None) -> dict:
        account = accounts.get_account(account_id, public=False)
        if not account:
            raise KeyError("账号不存在")
        with _lock:
            if self._shutting_down:
                raise RuntimeError("本机服务正在关闭")
            if self.is_fetching(account_id):
                return {"started": False, "reason": "该账号正在获取会话"}
            # 预留覆盖整个创建和消费过程，撤销后的旧作业不能覆盖新登录态。
            reservation = {"process": None, "started_at": time.time()}
            _running[account_id] = reservation
            self._last_result.pop(account_id, None)

        try:
            process = spawn("session", account_job(account))
        except Exception as exc:
            with _lock:
                if _running.get(account_id) is reservation:
                    _running.pop(account_id, None)
            raise RuntimeError("无法启动会话获取进程") from exc
        with _lock:
            cancelled = self._shutting_down or _running.get(account_id) is not reservation
            if not cancelled:
                reservation["process"] = process
        if cancelled:
            self._stop_process(process, 1.0)
            wait_exit(process, timeout=1)
            raise RuntimeError("会话获取已取消")

        def _consume():
            failure = None
            result = None
            code = -1
            try:
                for text in iter_lines(process):
                    if not text:
                        continue
                    record = parse_record(text)
                    if record is None:
                        continue
                    event = record.get("event", "")
                    payload = record.get("payload") or {}
                    if not isinstance(payload, dict):
                        continue
                    if event == "session_result":
                        result = payload
                    elif event == "session_failed":
                        failure = redact(record.get("message", "会话获取失败"))
            except Exception:
                failure = "读取会话结果失败，请重试"
            finally:
                code = wait_exit(process, kill_on_timeout=True)
                verified = None
                with _lock:
                    if _running.get(account_id) is reservation:
                        try:
                            with accounts.current_credentials(account) as current:
                                if current and not self._shutting_down:
                                    verified = self._finish_login(account_id, result, failure, code)
                        finally:
                            _running.pop(account_id, None)
                # 释放账号和会话锁后再启动只读同步。同一份登录结果只消费一次。
                if verified and on_verified and not self._shutting_down:
                    on_verified(account, verified)

        if blocking:
            _consume()
        else:
            threading.Thread(target=_consume, name=f"session-{account_id[:8]}", daemon=True).start()
        return {"started": True, "reason": ""}

    def _finish_login(self, account_id, result, failure, code):
        try:
            cookies = self.normalize_cookies((result or {}).get("cookies") or [])
            if not failure and (code != 0 or not cookies):
                failure = "会话获取未返回有效登录信息，请检查账号密码后重试"
            if failure:
                accounts.mark_login(account_id, False, error=failure)
            else:
                name = result.get("display_name", "")
                self.save(account_id, cookies, name, result.get("uid", ""))
                accounts.mark_login(account_id, True, display_name=name)
        except Exception:
            failure = "保存登录会话失败，请重试"
        self._last_result[account_id] = {
            "ok": not bool(failure), "message": failure or "会话已保存", "at": time.time(),
        }

        if not failure:
            return {"cookies": cookies, "uid": result.get("uid", ""), "name": name}
        return None

    def last_result(self, account_id: str) -> dict:
        with _lock:
            return self._last_result.get(account_id, {})

    # --------------------------------------------------------
    # 用会话打开浏览器
    # --------------------------------------------------------

    def open_browser(self, account_id: str, url: str = "") -> dict:
        """
        带着已保存的 Cookie 打开真实浏览器

        使用 Playwright 启动独立浏览器上下文，把 Cookie 注入后再跳转，
        因此打开时就已经是登录状态，不需要再次输入账号密码。
        """
        snapshot = self.browser_snapshot(account_id)
        cookies = snapshot["items"]
        if not cookies:
            raise ValueError("该账号还没有可用会话，请先获取会话")
        try:
            from playwright.sync_api import Error, sync_playwright
        except ImportError:
            raise RuntimeError("未安装 Playwright，无法打开浏览器。请执行 pip install playwright")

        target = platform_url(url or CHAOXING_HOME)
        ready = threading.Event()
        stop_event = threading.Event()
        outcome = {}

        def _launch():
            browser = None
            try:
                with sync_playwright() as playwright:
                    try:
                        browser = self._launch_browser(playwright)
                        if stop_event.is_set():
                            return
                        context = browser.new_context(locale="zh-CN")
                        try:
                            context.add_cookies(cookies)
                        except Error:
                            accepted = 0
                            for cookie in cookies:
                                try:
                                    context.add_cookies([cookie])
                                    accepted += 1
                                except Error:
                                    continue
                            if not accepted:
                                raise ValueError("浏览器未接受登录会话，请先重新验证登录") from None
                        if stop_event.is_set():
                            return
                        page = context.new_page()
                        page.goto(target, wait_until="domcontentloaded", timeout=30000)
                        with _lock:
                            if stop_event.is_set() or self._browser_stop_events.get(account_id) is not stop_event:
                                return
                            outcome["opened"] = True
                            self._browser_states[account_id] = {
                                "state": "opened", "message": "学习通已打开",
                            }
                        ready.set()
                        # 轮询只发生在创建 Playwright 的同一线程；退出时关闭 browser 以结束其 Node/Chromium 子进程。
                        while not stop_event.wait(0.25):
                            try:
                                if not browser.is_connected():
                                    break
                            except Error:
                                break
                    finally:
                        if browser is not None:
                            try:
                                browser.close()
                            except Error:
                                pass
            except Exception as exc:
                outcome["error"] = redact(str(exc))
                with _lock:
                    if self._browser_stop_events.get(account_id) is stop_event:
                        self._browser_states[account_id] = {
                            "state": "failed", "message": "浏览器启动失败，请重试",
                        }
            finally:
                ready.set()
                with _lock:
                    if (outcome.get("opened")
                            and self._browser_stop_events.get(account_id) is stop_event):
                        self._browser_states[account_id] = {
                            "state": "closed", "message": "浏览器已关闭",
                        }
                    if self._browser_stop_events.get(account_id) is stop_event:
                        self._browser_stop_events.pop(account_id, None)
                    if self._browser_threads.get(account_id) is threading.current_thread():
                        self._browser_threads.pop(account_id, None)

        thread = threading.Thread(target=_launch, name=f"browser-{account_id[:8]}", daemon=True)
        with _lock:
            if self._shutting_down:
                raise RuntimeError("本机服务正在关闭")
            if snapshot["revision"] != self._revision(account_id):
                raise ValueError("登录会话已变化，请重新打开浏览器")
            previous_event = self._browser_stop_events.get(account_id)
            previous_thread = self._browser_threads.get(account_id)
            if previous_event is not None:
                previous_event.set()
            self._browser_states[account_id] = {"state": "starting", "message": "正在打开浏览器"}
            self._browser_stop_events[account_id] = stop_event
            self._browser_threads[account_id] = thread
            thread.start()
        if previous_thread and previous_thread is not threading.current_thread():
            previous_thread.join(timeout=1.0)
        if not ready.wait(timeout=40):
            stop_event.set()
            thread.join(timeout=1.0)
            raise RuntimeError("打开浏览器超时，请检查网络或本机浏览器")
        if not outcome.get("opened"):
            raise RuntimeError(outcome.get("error") or "打开浏览器失败")
        return {
            "opened": True,
            "url": target,
            "cookie_count": len(cookies),
            "note": "已在本机浏览器中打开学习通（登录态）。关闭该浏览器窗口即可退出。",
        }

    @staticmethod
    def normalize_cookies(raw_cookies: list) -> list:
        """把保存的 Cookie 转成 Playwright 需要的格式"""
        cookies = []
        for item in raw_cookies or []:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            value = item.get("value")
            if (not isinstance(name, str) or not name.strip() or not isinstance(value, str)
                    or any(ord(char) < 32 or ord(char) == 127 for char in name + value)):
                continue
            domain = str(item.get("domain") or ".chaoxing.com").lower()
            host = domain.removeprefix(".")
            path = item.get("path") or "/"
            if not isinstance(path, str) or not path.startswith("/") or not all(
                part and part.isascii() and part.replace("-", "").isalnum() for part in host.split(".")
            ) or not (host == "chaoxing.com" or host.endswith(".chaoxing.com")):
                continue
            cookie = {
                "name": name,
                "value": value,
                "domain": domain,
                "path": path,
            }
            try:
                expires = int(item.get("expires") or 0)
            except (ValueError, TypeError, OverflowError):
                continue
            if expires > 0:
                if expires < time.time():
                    continue
                cookie["expires"] = expires
            for flag in ("secure", "httpOnly"):
                if isinstance(item.get(flag), bool):
                    cookie[flag] = item[flag]
            if item.get("sameSite") in ("Strict", "Lax", "None"):
                cookie["sameSite"] = item["sameSite"]
            cookies.append(cookie)
        return cookies

    @staticmethod
    def _launch_browser(playwright):
        """
        启动浏览器

        优先使用 Playwright 自带 Chromium；本机未下载时回退到系统安装的
        Chrome / Edge（channel 方式），避免因缺少浏览器而完全不可用。
        """
        errors = []
        try:
            return playwright.chromium.launch(headless=False)
        except Exception as exc:
            errors.append(f"chromium: {exc}")
        for channel in ("chrome", "msedge"):
            try:
                return playwright.chromium.launch(headless=False, channel=channel)
            except Exception as exc:
                errors.append(f"{channel}: {exc}")
        raise RuntimeError("无法启动浏览器（已尝试 Chromium/Chrome/Edge）：" + "; ".join(errors))
