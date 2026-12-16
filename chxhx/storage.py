"""chxhx 的统一存储布局。

Android / Termux 默认：
    /storage/emulated/0/1503Dev/ChxHx/
        app/          # 已安装的程序文件
        config.json
        workspace/    # 默认工作区
        materials/    # 发送给 DeepSeek 的素材
        logs/         # 会话日志、错误日志
        sessions/     # 可恢复的对话
        cache/        # 下载缓存
        state/        # 备份、锁、索引
        legacy/       # 旧 ChxHx 归档
"""

import json
import os
import shutil
import time
from pathlib import Path

from .errors import ConfigError
from .utils import ensure_dir, now_iso, read_json, slugify, write_json

ANDROID_HOME = Path("/storage/emulated/0/1503Dev/ChxHx")
AUTHOR = "1503Dev 开发组"
STORAGE_VERSION = 1


def is_termux():
    prefix = os.environ.get("PREFIX", "")
    return "com.termux" in prefix or Path("/data/data/com.termux/files/usr").exists()


def home():
    override = os.environ.get("CHXHX_HOME")
    if override:
        return Path(override).expanduser().resolve()
    if is_termux():
        return ANDROID_HOME
    return (Path.home() / "1503Dev" / "ChxHx").resolve()


def app_dir():
    return home() / "app"


def config_path():
    override = os.environ.get("CHXHX_CONFIG")
    if override:
        return Path(override).expanduser().resolve()
    return home() / "config.json"


def workspace_dir():
    override = os.environ.get("CHXHX_WORKSPACE")
    if override:
        return Path(override).expanduser().resolve()
    return home() / "workspace"


def projects_dir():
    override = os.environ.get("CHXHX_PROJECTS_DIR")
    if override:
        return Path(override).expanduser().resolve()
    return home() / "apps"


def default_projects_dir():
    return projects_dir()


def allowed_workspace_roots():
    """Agent 只能在这些根目录内读写，默认都在 1503Dev/ChxHx 下。"""
    return [workspace_dir(), projects_dir()]


def ensure_allowed_workspace(path):
    target = Path(path).expanduser().resolve()
    roots = [root.resolve() for root in allowed_workspace_roots()]
    for root in roots:
        try:
            target.relative_to(root)
            return target
        except ValueError:
            continue
    raise ConfigError(
        "工作区被限制在 ChxHx 的 1503Dev 目录内：%s\n"
        "可用目录：%s" % (target, "、".join(str(root) for root in roots))
    )


def storage_root():
    return home()


def keystore_path():
    override = os.environ.get("CHXHX_KEYSTORE")
    if override:
        return Path(override).expanduser().resolve()
    return home() / "debug.keystore"


def log_dir():
    return logs_dir()


def config_dir():
    return config_path().parent


def materials_dir():
    override = os.environ.get("CHXHX_MATERIALS")
    if override:
        return Path(override).expanduser().resolve()
    return home() / "materials"


def logs_dir():
    override = os.environ.get("CHXHX_LOGS")
    if override:
        return Path(override).expanduser().resolve()
    return home() / "logs"


def sessions_dir():
    return home() / "sessions"


def cache_dir():
    override = os.environ.get("CHXHX_CACHE")
    if override:
        return Path(override).expanduser().resolve()
    return home() / "cache"


def state_dir():
    return home() / "state"


def snapshots_dir():
    """工作区快照根目录（与 config/sessions/logs 同级，模型不可读）。"""
    return home() / "state" / "snapshots"


def legacy_dir():
    return home() / "legacy"


def ensure_layout():
    dirs = {
        "home": home(),
        "app": app_dir(),
        "workspace": workspace_dir(),
        "projects": projects_dir(),
        "materials": materials_dir(),
        "logs": logs_dir(),
        "sessions": sessions_dir(),
        "cache": cache_dir(),
        "state": state_dir(),
        "backups": state_dir() / "backups",
        "snapshots": snapshots_dir(),
        "legacy": legacy_dir(),
        "config_parent": config_path().parent,
    }
    for label, path in dirs.items():
        try:
            ensure_dir(path)
        except OSError as exc:
            hint = ""
            if is_termux():
                hint = (
                    "\n请在 Termux 运行 `termux-setup-storage` 并允许存储权限；"
                    "\n或设置 CHXHX_HOME 到可写目录，例如："
                    "\nexport CHXHX_HOME=\"$HOME/1503Dev/chxhx\""
                )
            raise ConfigError("无法创建 chxhx 目录（%s）：%s%s" % (label, path, hint))
    return dirs


def log_error(message):
    try:
        ensure_dir(logs_dir())
        path = logs_dir() / "errors.log"
        with path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write("%s %s\n" % (now_iso(), message))
    except OSError:
        pass


def backup_file(path):
    path = Path(path)
    if not path.exists() or not path.is_file():
        return None
    try:
        if path.stat().st_size > 5 * 1024 * 1024:
            return None
        backup_dir = backups_dir()
        ensure_dir(backup_dir)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        name = path.name
        dest = backup_dir / ("%s-%s" % (stamp, name))
        shutil.copy2(str(path), str(dest))
        backups = sorted(backup_dir.glob("*"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in backups[80:]:
            try:
                old.unlink()
            except OSError:
                pass
        return dest
    except OSError:
        return None


def session_path(session_id):
    return sessions_dir() / ("%s.json" % slugify(session_id, "session"))


def backups_dir():
    """文件备份目录（写文件前的自动备份）。"""
    return state_dir() / "backups"


def list_backups():
    """列出 backups 目录里的备份文件，按时间倒序。"""
    base = backups_dir()
    if not base.exists():
        return []
    rows = []
    for child in base.iterdir():
        if not child.is_file():
            continue
        try:
            stat = child.stat()
        except OSError:
            continue
        rows.append({"name": child.name, "path": child, "size": stat.st_size, "mtime": stat.st_mtime})
    rows.sort(key=lambda row: (row["mtime"], row["name"]), reverse=True)
    return rows


def clear_backups():
    """一键清除 backups 里的全部文件备份，返回 (删除数量, 释放字节数)。"""
    base = backups_dir()
    if not base.exists():
        return 0, 0
    count = 0
    freed = 0
    for child in base.iterdir():
        try:
            if child.is_dir():
                shutil.rmtree(str(child))
            else:
                freed += child.stat().st_size
                child.unlink()
            count += 1
        except OSError:
            continue
    return count, freed


def default_workspace():
    return workspace_dir()


def legacy_chxhx_paths():
    """安装器/导入器参考：旧 ChxHx 的常见位置。"""
    user_home = Path.home()
    return {
        "storage": Path("/storage/emulated/0/1503Dev/chxhx"),
        "config_dir": user_home / ".config" / "chxhx",
        "projects": user_home / "chxhx" / "apps",
        "cache": user_home / ".cache" / "chxhx",
        "program": user_home / ".local" / "share" / "chxhx",
    }


def save_state(name, data):
    ensure_dir(state_dir())
    return write_json(state_dir() / name, data)


def load_state(name, default=None):
    return read_json(state_dir() / name, default)
