"""工作区快照本地覆盖回滚。

"""

import hashlib
import os
import re
import shutil
import time
import unicodedata
from pathlib import Path

from .storage import snapshots_dir
from .utils import ensure_dir, now_iso, read_json, slugify, write_json

SNAPSHOT_KEEP = 3
MAX_FILES = 4000
MAX_TOTAL_BYTES = 96 * 1024 * 1024
MAX_FILE_BYTES = 8 * 1024 * 1024

# 与 project.iter_files 保持一致：这些目录不是用户代码，进快照只会拖慢速度
IGNORE_PARTS = {
    ".git", ".hg", ".svn", ".chxhx", "node_modules", ".venv", "venv",
    "__pycache__", ".pytest_cache", ".mypy_cache", "target", "dist", "build",
    ".next", ".turbo", "coverage", ".idea", ".vscode", ".test-tmp",
}
IGNORE_FILES = {".DS_Store", "Thumbs.db"}


def _skip(path, root):
    try:
        rel = Path(path).relative_to(root)
    except ValueError:
        return True
    if any(part in IGNORE_PARTS for part in rel.parts[:-1]):
        return True
    if path.name in IGNORE_FILES:
        return True
    return path.name.endswith((".chxhx-tmp", ".pyc"))


def _walk(workspace):
    root = Path(workspace).resolve()
    if not root.exists():
        return
    for path in sorted(root.rglob("*")):
        try:
            if path.is_symlink():
                continue
            if path.is_dir() or _skip(path, root):
                continue
        except OSError:
            continue
        yield path, path.relative_to(root)


def workspace_key(workspace):
    """同一份快照目录只属于一个工作区：名字 + 路径哈希，避免同名工作区互相覆盖。

    注意：这里不能用 slugify()——纯中文（非 ASCII）目录名会被 slugify 回退成
    ``workspace-<当前时间戳>``，导致快照目录键每秒都在变，回滚找不到旧快照、
    快照目录无限堆积。这里改成“ASCII 名 + 路径哈希”，中文名直接省略前缀。
    """
    resolved = str(Path(workspace).resolve())
    digest = hashlib.sha1(resolved.encode("utf-8")).hexdigest()[:8]
    name = Path(resolved).name or "workspace"
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    ascii_name = re.sub(r"[^a-zA-Z0-9]+", "-", ascii_name).strip("-").lower()
    if not ascii_name:
        ascii_name = "workspace"
    return "%s-%s" % (ascii_name[:32], digest)


def workspace_snapshots_dir(workspace):
    return snapshots_dir() / workspace_key(workspace)


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(256 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _snapshot_dirs(workspace):
    base = workspace_snapshots_dir(workspace)
    if not base.exists():
        return []
    dirs = []
    for child in base.iterdir():
        if child.is_dir() and (child / "manifest.json").exists():
            dirs.append(child)
    dirs.sort(key=lambda p: (p.stat().st_mtime, p.name), reverse=True)
    return dirs


def _orphan_dirs(workspace):
    """没有 manifest.json 的快照目录：创建中断留下的垃圾。"""
    base = workspace_snapshots_dir(workspace)
    if not base.exists():
        return []
    orphans = []
    for child in base.iterdir():
        if not child.is_dir():
            continue
        if (child / "manifest.json").exists():
            continue
        orphans.append(child)
    return orphans


def cleanup_orphans(workspace, max_age=0):
    """删除没有 manifest.json 的孤儿快照目录，返回被删除的目录名列表。

    ``max_age`` 秒内刚创建的目录先留着（可能正在写入），默认 0 表示立刻清理。
    """
    removed = []
    now = time.time()
    for child in _orphan_dirs(workspace):
        try:
            if max_age and (now - child.stat().st_mtime) < max_age:
                continue
            shutil.rmtree(str(child))
            removed.append(child.name)
        except OSError:
            continue
    return removed


def create_snapshot(workspace, label="auto", keep=SNAPSHOT_KEEP):
    """给工作区拍一份快照，返回 manifest dict；工作区为空时也返回占位信息。

    创建过程是“先写 files/，最后写 manifest.json”。如果中途被打断（Ctrl-C、
    断电、磁盘满），会留下没有 manifest 的目录；这里用 try/except 兜底删除，
    并在每次创建前顺手清理历史孤儿目录。
    """
    workspace = Path(workspace).resolve()
    if not workspace.exists():
        return {"ok": False, "reason": "工作区不存在：%s" % workspace, "files": []}
    base = ensure_dir(workspace_snapshots_dir(workspace))
    cleanup_orphans(workspace)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    snapshot_id = "%s-%s" % (stamp, slugify(label, "snap"))
    target = base / snapshot_id
    suffix = 1
    while target.exists():
        suffix += 1
        target = base / ("%s-%02d" % (snapshot_id, suffix))
    snapshot_id = target.name
    try:
        files_dir = ensure_dir(target / "files")
        entries = []
        total = 0
        skipped = []
        for path, rel in _walk(workspace):
            try:
                size = path.stat().st_size
            except OSError:
                continue
            if size > MAX_FILE_BYTES:
                skipped.append("%s（%d 字节，超过单文件上限）" % (rel.as_posix(), size))
                continue
            if len(entries) >= MAX_FILES:
                skipped.append("文件数超过 %d，剩余文件未纳入快照" % MAX_FILES)
                break
            if total + size > MAX_TOTAL_BYTES:
                skipped.append("总量超过 %d MB，剩余文件未纳入快照" % (MAX_TOTAL_BYTES // (1024 * 1024)))
                break
            dest = files_dir / rel
            try:
                ensure_dir(dest.parent)
                shutil.copy2(str(path), str(dest))
            except OSError as exc:
                skipped.append("%s（复制失败：%s）" % (rel.as_posix(), exc))
                continue
            entries.append({"path": rel.as_posix(), "size": size, "sha256": _sha256(dest)})
            total += size
        meta = {
            "id": snapshot_id,
            "workspace": str(workspace),
            "label": str(label or "auto"),
            "created": now_iso(),
            "files": entries,
            "file_count": len(entries),
            "total_bytes": total,
            "skipped": skipped[:40],
        }
        write_json(target / "manifest.json", meta)
    except BaseException:
        # 中断/异常：删掉半成品目录，避免留下没有 manifest 的孤儿
        try:
            shutil.rmtree(str(target))
        except OSError:
            pass
        raise
    _prune(workspace, keep)
    return dict(meta, ok=True, path=str(target))


def _prune(workspace, keep=SNAPSHOT_KEEP):
    dirs = _snapshot_dirs(workspace)
    removed = []
    for old in dirs[max(1, keep):]:
        try:
            shutil.rmtree(str(old))
            removed.append(old.name)
        except OSError:
            continue
    # 顺手清掉孤儿目录（没有 manifest 的半成品）
    removed.extend(cleanup_orphans(workspace))
    return removed


def list_snapshots(workspace):
    """按时间倒序返回快照列表（最新在前）。"""
    rows = []
    for path in _snapshot_dirs(workspace):
        data = read_json(path / "manifest.json", default={}) or {}
        rows.append({
            "id": str(data.get("id") or path.name),
            "label": str(data.get("label") or ""),
            "created": str(data.get("created") or ""),
            "file_count": int(data.get("file_count") or 0),
            "total_bytes": int(data.get("total_bytes") or 0),
            "workspace": str(data.get("workspace") or ""),
            "path": path,
        })
    return rows


def resolve_snapshot(workspace, identifier=None):
    """identifier 可以是序号（1 = 最新）、快照 id 或 id 前缀；None 表示最新。"""
    rows = list_snapshots(workspace)
    if not rows:
        return None
    if identifier in (None, "", "latest", "last"):
        return rows[0]
    text = str(identifier).strip()
    if text.isdigit():
        index = int(text)
        if 1 <= index <= len(rows):
            return rows[index - 1]
        return None
    for row in rows:
        if row["id"] == text:
            return row
    for row in rows:
        if row["id"].startswith(text):
            return row
    return None


def _current_files(workspace):
    return {rel.as_posix(): path for path, rel in _walk(workspace)}


def restore_snapshot(workspace, identifier=None, keep_extra=None, extra_paths=()):
    """把工作区覆盖回指定快照的状态。

    - 快照里的文件按原路径覆盖写回；
    - 快照之后新建的文件会被删除（真正的“回到那一刻”）；
    - 快照时就在、但因为超过大小/数量上限而没进快照的文件**不会被删除**，
      否则回滚会永久丢掉这些文件（数据丢失）；
    - ``keep_extra`` 里的相对路径（例如刚生成的新文件）可以选择保留。
    返回统计 dict。
    """
    workspace = Path(workspace).resolve()
    row = resolve_snapshot(workspace, identifier)
    if not row:
        return {"ok": False, "reason": "没有可用的快照。先运行 chxhx snapshot create。"}
    base = row["path"] / "files"
    manifest = read_json(row["path"] / "manifest.json", default={}) or {}
    snapshot_paths = {entry.get("path") for entry in (manifest.get("files") or []) if entry.get("path")}
    keep_set = set(keep_extra or ())
    keep_set.update(str(item) for item in extra_paths)
    # 快照时存在但没进快照的文件（skipped 里记录了路径），回滚时必须保留
    skipped_paths = _skipped_paths(manifest)

    current = _current_files(workspace)
    removed = []
    kept = []
    for rel, path in sorted(current.items(), reverse=True):
        if rel in snapshot_paths or rel in keep_set:
            continue
        if rel in skipped_paths:
            kept.append(rel)
            continue
        try:
            path.unlink()
            removed.append(rel)
        except OSError:
            continue

    restored = 0
    failed = []
    for entry in manifest.get("files") or []:
        rel = entry.get("path")
        if not rel:
            continue
        src = base / rel
        dest = workspace / rel
        if not src.exists():
            failed.append(rel)
            continue
        try:
            ensure_dir(dest.parent)
            if dest.exists() and dest.is_file() and _sha256(dest) == entry.get("sha256"):
                continue
            tmp = dest.with_name(".chxhx-restore-" + dest.name)
            shutil.copy2(str(src), str(tmp))
            os.replace(str(tmp), str(dest))
            restored += 1
        except OSError:
            failed.append(rel)
    _drop_empty_dirs(workspace)
    return {
        "ok": True,
        "snapshot": row["id"],
        "created": row["created"],
        "restored": restored,
        "removed": removed,
        "kept": kept,
        "failed": failed,
    }


def _skipped_paths(manifest):
    """从 manifest.skipped 里还原“快照时存在但没进快照”的相对路径。"""
    paths = set()
    for item in manifest.get("skipped") or []:
        text = str(item or "")
        if not text:
            continue
        # 记录格式： "<相对路径>（<原因>）"
        head = text.split("（", 1)[0].strip()
        if head and not head.startswith("文件数超过") and not head.startswith("总量超过"):
            paths.add(head.replace("\\", "/"))
    return paths


def _drop_empty_dirs(workspace):
    workspace = Path(workspace).resolve()
    for path in sorted(workspace.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        try:
            if path.is_symlink() or not path.is_dir():
                continue
            if _skip(path, workspace):
                continue
            if not any(path.iterdir()):
                path.rmdir()
        except OSError:
            continue


def snapshot_status(workspace):
    """给 CLI / chat 用的一行摘要。"""
    rows = list_snapshots(workspace)
    if not rows:
        return "没有快照"
    parts = ["%d 份快照（最多保留 %d 份）" % (len(rows), SNAPSHOT_KEEP)]
    for index, row in enumerate(rows, 1):
        parts.append("  %d. %s · %s · %d 个文件" % (index, row["id"], row["label"] or "-", row["file_count"]))
    return "\n".join(parts)


def clear_snapshots(workspace):
    base = workspace_snapshots_dir(workspace)
    if not base.exists():
        return 0
    count = 0
    for child in base.iterdir():
        try:
            shutil.rmtree(str(child)) if child.is_dir() else child.unlink()
            count += 1
        except OSError:
            continue
    return count
