"""测试临时目录：放在工作区内，避免系统临时目录的权限限制。"""

import shutil
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / ".test-tmp"


def make_temp(prefix="appforge-test-"):
    BASE.mkdir(parents=True, exist_ok=True)
    path = BASE / (prefix + uuid.uuid4().hex[:10])
    path.mkdir()
    return path


def cleanup(path):
    shutil.rmtree(str(path), ignore_errors=True)
