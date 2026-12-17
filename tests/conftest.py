"""测试夹具：把数据目录指向临时目录，避免污染真实 data/"""

import os
import shutil
import subprocess
import tempfile

import pytest

# 避免测试中的调度线程接触真实平台。独立的协议测试只用模拟数据和离线入口。
_REAL_POPEN = subprocess.Popen


def _guard_worker_popen(args, *more_args, **kwargs):
    if isinstance(args, (list, tuple)):
        command = [str(arg).replace("\\", "/").lower() for arg in args]
        if (any(arg.endswith("worker/__main__.py") for arg in command)
                or any(pair == ("-m", "worker") for pair in zip(command, command[1:]))):
            raise RuntimeError("测试环境禁止启动会联网的 Worker 子进程（请 mock subprocess.Popen）")
    return _REAL_POPEN(args, *more_args, **kwargs)


def pytest_configure(config):
    """在收集测试、导入 app.paths 之前强制隔离数据目录，退出时还原外部配置。"""
    isolated = tempfile.TemporaryDirectory(prefix="courseark-session-", ignore_cleanup_errors=True)
    overrides = pytest.MonkeyPatch()
    overrides.setenv("AUTOCXWEBUI_DATA_DIR", isolated.name)
    overrides.setenv("AUTOCXWEBUI_DISABLE_AUTO_SYNC", "1")
    overrides.delenv("AUTOCXWEBUI_SOURCE_CLI_DIR", raising=False)
    config.add_cleanup(isolated.cleanup)
    config.add_cleanup(overrides.undo)


@pytest.fixture(autouse=True)
def execution_context():
    from courseark.context import execution_scope

    with execution_scope() as execution:
        yield execution


@pytest.fixture()
def sandbox(monkeypatch):
    """隔离的 WebUI 数据目录"""
    tmp = tempfile.mkdtemp(prefix="autocxwebui-test-")
    # 测试期间禁止启动自动同步，避免派生真实同步子进程污染沙箱；需要验证同步逻辑的
    # 用例自行 delenv 后直接调用 app.main 的辅助函数。
    monkeypatch.setenv("AUTOCXWEBUI_DISABLE_AUTO_SYNC", "1")
    monkeypatch.setenv("AUTOCXWEBUI_DATA_DIR", os.path.join(tmp, "data"))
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
    client = TestClient(main_module.create_app(), base_url="http://127.0.0.1:8848")
    with client:
        yield client
    db.close()
