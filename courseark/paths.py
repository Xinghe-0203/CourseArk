"""打包资源和用户数据使用不同的根目录。"""
import os
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
DATA_DIR_ENV = "AUTOCXWEBUI_DATA_DIR"


def get_base_dir() -> str:
    """桌面版使用注入的数据目录，源码运行默认使用项目下的 data。"""
    return os.path.abspath(os.environ.get(DATA_DIR_ENV) or PACKAGE_DIR.parent / "data")


def get_resource_path(name: str) -> str:
    return str(PACKAGE_DIR / "resources" / name)


def get_user_data_path(relative_path: str) -> str:
    return os.path.join(get_base_dir(), relative_path)
