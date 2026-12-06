"""可恢复会话：/chxhx/sessions/*.json。"""

import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from .storage import ensure_layout, session_path, sessions_dir
from .utils import now_iso, read_json, slugify, write_json


@dataclass
class Session:
    id: str
    title: str
    workspace: str
    mode: str = "code"
    created: str = field(default_factory=now_iso)
    updated: str = field(default_factory=now_iso)
    messages: list = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    summary: str = ""

    def to_dict(self):
        return {
            "id": self.id,
            "title": self.title,
            "workspace": self.workspace,
            "mode": self.mode,
            "created": self.created,
            "updated": self.updated,
            "messages": self.messages,
            "usage": self.usage,
            "summary": self.summary,
        }


def new_session(workspace, mode="code", title=None):
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return Session(
        id="s-%s-%s" % (stamp, slugify(Path(workspace).name or "workspace", "ws")),
        title=(title or "未命名会话")[:80],
        workspace=str(Path(workspace).resolve()),
        mode=mode,
    )


def save_session(session):
    ensure_layout()
    session.updated = now_iso()
    write_json(session_path(session.id), session.to_dict())
    return session_path(session.id)


def load_session(session_id):
    path = session_path(session_id)
    data = read_json(path, default=None)
    if not isinstance(data, dict):
        return None
    return Session(
        id=str(data.get("id") or session_id),
        title=str(data.get("title") or "会话"),
        workspace=str(data.get("workspace") or "."),
        mode=str(data.get("mode") or "code"),
        created=str(data.get("created") or ""),
        updated=str(data.get("updated") or ""),
        messages=list(data.get("messages") or []),
        usage=dict(data.get("usage") or {}),
        summary=str(data.get("summary") or ""),
    )


def list_sessions(limit=20):
    ensure_layout()
    rows = []
    for path in sorted(sessions_dir().glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        data = read_json(path, default={})
        if not isinstance(data, dict):
            continue
        rows.append({
            "id": path.stem,
            "title": data.get("title") or path.stem,
            "workspace": data.get("workspace") or "",
            "updated": data.get("updated") or "",
            "mode": data.get("mode") or "code",
        })
        if len(rows) >= limit:
            break
    return rows


def latest_session():
    rows = list_sessions(limit=1)
    return load_session(rows[0]["id"]) if rows else None


def sanitize_messages(messages):
    """会话落盘前去掉图片 base64，避免会话文件巨大。"""
    cleaned = []
    for message in messages:
        item = dict(message)
        content = item.get("content")
        if isinstance(content, list):
            text_parts = []
            for part in content:
                if isinstance(part, dict) and part.get("type") == "text":
                    text_parts.append(part.get("text", ""))
            item["content"] = "".join(text_parts) + "\n（图片附件未保存到会话）"
        cleaned.append(item)
    return cleaned
