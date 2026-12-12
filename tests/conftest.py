"""测试夹具：把数据目录指向临时目录，避免污染真实 data/"""

import os
import shutil
import subprocess
import sys
import tempfile

import pytest

WEBUI_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if WEBUI_ROOT not in sys.path:
    sys.path.insert(0, WEBUI_ROOT)
CLI_COPY = os.path.join(WEBUI_ROOT, "cli_copy")
if CLI_COPY not in sys.path:
    sys.path.insert(0, CLI_COPY)

# app/ 会拉起的四类子进程脚本：它们都会带着账号密码去连接学习通
_WORKER_SCRIPTS = {"runner.py", "sync_runner.py", "session_runner.py", "catalog_runner.py"}
_REAL_POPEN = subprocess.Popen


def _guard_worker_popen(args, *more_args, **kwargs):
    """sandbox 夹具内的 subprocess.Popen：只拦截 Worker 启动，其它子进程照常放行。

    args 就是命令本身（列表或字符串）：Popen([python, 脚本, 参数...]) 的第一个位置参数。
    """
    command = args if args is not None else kwargs.get("args")
    if isinstance(command, (list, tuple)) and len(command) > 1:
        script = str(command[1]).replace("\\", "/").lower()
        if "/worker/" in script and script.rsplit("/", 1)[-1] in _WORKER_SCRIPTS:
            raise RuntimeError("测试环境禁止启动会联网的 Worker 子进程（请 mock subprocess.Popen）")
    return _REAL_POPEN(args, *more_args, **kwargs)


@pytest.fixture(scope="session", autouse=True)
def _isolate_cli_data_dir():
    """会话级兜底：测试与它们派生的子进程都不得把运行期文件写进 cli_copy。

    cli_copy 副本目录约定只读；未设置 AUTOCXWEBUI_DATA_DIR 时其默认数据目录就是
    副本目录本身，一旦有测试（或子进程）走到默认路径就会留下 config.yml。
    """
    default_dir = tempfile.mkdtemp(prefix="autocxwebui-session-")
    previous = os.environ.get("AUTOCXWEBUI_DATA_DIR")
    if not previous:
        os.environ["AUTOCXWEBUI_DATA_DIR"] = default_dir
    try:
        yield default_dir
    finally:
        if not previous:
            os.environ.pop("AUTOCXWEBUI_DATA_DIR", None)
        shutil.rmtree(default_dir, ignore_errors=True)


@pytest.fixture()
def sandbox(monkeypatch):
    """隔离的 WebUI 数据目录"""
    tmp = tempfile.mkdtemp(prefix="autocxwebui-test-")
    # 测试期间禁止启动自动同步，避免派生真实同步子进程污染沙箱；需要验证同步逻辑的
    # 用例自行 delenv 后直接调用 app.main 的辅助函数。
    monkeypatch.setenv("AUTOCXWEBUI_DISABLE_AUTO_SYNC", "1")
    from app import paths

    for name, value in {
        "DATA_DIR": os.path.join(tmp, "data"),
        "CONTROL_DIR": os.path.join(tmp, "data", "control"),
        "TASK_DIR": os.path.join(tmp, "data", "tasks"),
        "LOG_DIR": os.path.join(tmp, "data", "logs"),
        "EXPORT_DIR": os.path.join(tmp, "data", "exports"),
        "DOWNLOAD_DIR": os.path.join(tmp, "data", "downloads"),
        "ACCOUNTS_FILE": os.path.join(tmp, "data", "accounts.json"),
        "SETTINGS_FILE": os.path.join(tmp, "data", "settings.json"),
        "SETTINGS_BACKUP_FILE": os.path.join(tmp, "data", "settings.backup.json"),
        "DATABASE_FILE": os.path.join(tmp, "data", "webui.db"),
        "QUESTION_BANK_FILE": os.path.join(tmp, "data", "question_bank.db"),
        "SOURCE_QUESTION_BANK": os.path.join(tmp, "nonexistent-source.db"),
        "SOURCE_CONFIG": os.path.join(tmp, "nonexistent-config.yml"),
    }.items():
        monkeypatch.setattr(paths, name, value)
    paths.ensure_dirs()

    # 重置设置缓存与存储单例：它们绑定的是上一个测试的数据库文件，
    # 不重置会让后续测试继续读写已删除的临时库（表现为 SQLite 报错）
    from app import settings as settings_module

    def _reset_settings():
        if getattr(settings_module, "_storage", None) is not None:
            try:
                settings_module._storage.close()
            except Exception:
                pass
        settings_module._cache = None
        settings_module._storage = None

    _reset_settings()
    monkeypatch.setattr(settings_module, "paths", paths)

    from app import question_bank_manager as bank_module
    monkeypatch.setattr(bank_module, "paths", paths)

    # 会话服务持有数据库连接，同样需要按测试隔离
    from app import session_service as session_module
    monkeypatch.setattr(session_module, "paths", paths)

    # main 的惰性资源必须整体重建：上轮实例可能绑定在已删除的临时数据库上。
    # 直接重新构造 _Lazy 而不是调 reset()，因为测试可能已把属性替换成真实实例。
    from app import main as main_module

    def _rebuild_resources():
        closeables = [main_module.db, main_module.hub,
                      main_module.manager, main_module.sessions]
        for item in closeables:
            instance = getattr(item, "_instance", None)
            if instance is not None and hasattr(instance, "close"):
                try:
                    instance.close()
                except Exception:
                    pass
        main_module.db = main_module._Lazy(main_module.Database, "db")
        main_module.hub = main_module._Lazy(main_module.events.EventHub, "hub")
        main_module.manager = main_module._Lazy(
            lambda: main_module.TaskManager(main_module.db, main_module.hub), "manager")
        main_module.sessions = main_module._Lazy(
            main_module.session_service.SessionService, "sessions")

    _rebuild_resources()

    # 测试默认不得启动会连接学习通的 Worker 子进程（任务 / 会话 / 同步 / 目录四类 runner）。
    # 此前只靠「调度线程 1 秒一拍、用例跑得够快」：pending 任务存在期间用例一旦停留超过
    # 一拍，调度器就会真的拉起 Worker 去登录假账号。需要验证启动参数的用例自行 patch
    # subprocess.Popen（后应用的 patch 先生效，撤销时自动回到这里的守卫）。
    monkeypatch.setattr(subprocess, "Popen", _guard_worker_popen)

    yield tmp
    _rebuild_resources()
    _reset_settings()
    shutil.rmtree(tmp, ignore_errors=True)


@pytest.fixture()
def app_client(sandbox):
    """独立的应用实例（每个测试一个数据库与数据目录）"""
    from fastapi.testclient import TestClient

    from app import events, main as main_module
    from app.database import Database
    from app.task_manager import TaskManager

    db = Database()
    hub = events.EventHub()
    manager = TaskManager(db, hub)
    main_module.db = db
    main_module.hub = hub
    main_module.manager = manager
    client = TestClient(main_module.create_app())
    with client:
        yield client
    db.close()
