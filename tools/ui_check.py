"""在临时数据和停用调度器的服务中验收界面，不连接学习通。

`prepare()` 做三件事，缺一不可：
1. 数据目录换成临时目录（种子数据不污染正式 data/）；
2. 调度器停用——演示任务只落库，不会启动 Worker；
3. 把所有会带着账号密码去连接学习通的入口全部屏蔽：启动自动同步、课程同步、
   验证登录（获取会话）、作业/考试目录、打开学习通浏览器。
   此前只做了前两件：服务一启动，后台自动同步就会拿种子账号去真实登录，
   种子里的「登录正常」账号几秒后全部变成「登录失败」。
"""

import argparse
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tools'))

REFUSAL = '界面验收环境不连接学习通'


def block_network_services():
    """把会连接学习通的服务入口全部替换成明确拒绝（内存补丁，只影响本进程）。"""
    from app import catalog_service, sync_service
    from app.session_service import SessionService

    def refuse(*args, **kwargs):
        return {'started': False, 'reason': REFUSAL}

    def refuse_raise(*args, **kwargs):
        raise RuntimeError(REFUSAL)

    sync_service.sync_account = refuse
    SessionService.fetch = refuse
    catalog_service.fetch_catalog = refuse_raise
    SessionService.open_browser = refuse_raise


def prepare():
    sandbox = tempfile.mkdtemp(prefix='autocx-ui-')
    os.environ['UI_SEED_DIR'] = sandbox
    os.environ.pop('UI_SEED_RESET', None)
    # 必须在创建应用之前设置：lifespan 启动时会读取它决定是否开启后台自动同步
    os.environ['AUTOCXWEBUI_DISABLE_AUTO_SYNC'] = '1'
    import ui_seed
    from app import paths
    paths.SOURCE_CONFIG = os.path.join(sandbox, 'no-source.yml')
    paths.SOURCE_QUESTION_BANK = os.path.join(sandbox, 'no-source.db')
    from app.task_manager import TaskManager
    # 演示任务仅落库，任何课程任务都不会启动 Worker。
    TaskManager.start = lambda self: None
    block_network_services()
    ui_seed.seed()
    from app import main
    return main.create_app(), sandbox


def launch_browser(playwright):
    for channel in (None, 'msedge', 'chrome'):
        try:
            return playwright.chromium.launch(headless=True, **({'channel': channel} if channel else {}))
        except Exception:
            continue
    raise RuntimeError('未找到可用于验收的 Chromium、Edge 或 Chrome')


def serve(app, port: int = 0):
    """在后台线程里启动服务，返回 (server, url)。"""
    import uvicorn
    if not port:
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_level='warning'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started and time.monotonic() < deadline:
        time.sleep(.05)
    assert server.started, '验收服务器启动超时'
    return server, f'http://127.0.0.1:{port}'


def stop(server):
    server.should_exit = True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--serve', action='store_true', help='保留隔离预览服务')
    parser.add_argument('--port', type=int, default=8899)
    parser.add_argument('--output', default=str(ROOT / 'docs' / 'vue-validation'))
    args = parser.parse_args()
    app, sandbox = prepare()
    if args.serve:
        print(f'隔离预览: http://127.0.0.1:{args.port}，数据位于 {sandbox}，任务不会执行，也不连接学习通')
        import uvicorn
        uvicorn.run(app, host='127.0.0.1', port=args.port, log_level='warning')
        return
    server, url = serve(app)
    try:
        from vue_check import check
        output = Path(args.output)
        output.mkdir(parents=True, exist_ok=True)
        assert check(url, output), 'Vue 浏览器验收未通过'
    finally:
        stop(server)
        server.server_state = getattr(server, 'server_state', None)


if __name__ == '__main__':
    main()
