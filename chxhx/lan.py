"""手机端（Termux）局域网服务：ChxHx 的权威源。

    公开接口
      GET  /                     Web 控制台界面（电脑浏览器直接打开就能远控，无需在电脑上装任何东西）
      GET  /assets/*             控制台静态资源（styles.css / app.js）
      GET  /api/info             {"ok", "name", "version", "paired", "need_code", "mode"}
      POST /api/pair             {"code": "482913"} → {"ok", "token": "..."}
    需要鉴权（X-ChxHx-Token 头或 ?token=）
      GET  /api/state            任务队列 + 运行状态 + 工作区
      GET  /api/tasks            任务列表
      POST /api/tasks            {"prompt", "mode", "workspace"} → 入队
      GET  /api/tasks/<id>       任务详情（含日志）
      POST /api/tasks/<id>/cancel 取消排队/运行中的任务
      POST /api/questions/<qid>  {"answers": {"q1": ["A"]}} 回答 ask_question
      GET  /api/files?path=      列目录
      GET  /api/file?path=&raw=1 读文件（JSON 或原样下载）
      POST /api/file?path=&base_sha256=  上传/覆盖文件（带冲突检测，避免双主）
      GET  /api/ws               WebSocket：实时事件（任务状态、日志流、提问）
"""

import base64
import hashlib
import json
import os
import secrets
import socket
import threading
import time
from dataclasses import replace
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import APP_NAME, __version__
from .agent import run_agent
from .sessions import new_session
from .storage import allowed_workspace_roots, home
from .ui import Console
from .utils import ensure_dir, is_relative_to, now_iso, truncate
from . import wsproto

TOKEN_HEADER = "X-ChxHx-Token"
DEFAULT_PORT = 8765
MAX_UPLOAD_BYTES = 4 * 1024 * 1024
MAX_LOGS_PER_TASK = 4000
QUESTION_TIMEOUT = 300.0
MODES = ("code", "ask", "review")

# 控制台界面：手机端服务直接托管，电脑浏览器连上来就是完整远控界面
UI_DIR = Path(__file__).resolve().parent / "templates" / "console"
UI_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/assets/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/assets/app.js": ("app.js", "application/javascript; charset=utf-8"),
}
WS_IDLE_PING = 25.0


def local_ip():
    """猜一个局域网 IP；离线时退回 127.0.0.1。"""
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(0.4)
        sock.connect(("10.255.255.255", 1))
        ip = sock.getsockname()[0]
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip:
            return ip
    except OSError:
        pass
    return "127.0.0.1"


def sha256_bytes(data):
    return hashlib.sha256(data or b"").hexdigest()


def _new_code():
    """6 位配对码（去掉 0/o/1/l 之类易混字符）。"""
    alphabet = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
    return "".join(secrets.choice(alphabet) for _ in range(6))


class LanConsole:
    """把 Agent 的输出转成手机端日志 + WebSocket 事件（同时也能打到手机终端）。"""

    def __init__(self, server, task, console=None):
        self.server = server
        self.task = task
        self.console = console
        self.color = False
        self.verbose = False

    # Console 的着色函数在无颜色模式下就是原样返回
    def _plain(self, text):
        return str(text)

    bold = dim = cyan = green = yellow = red = magenta = _plain

    def _emit(self, kind, text, stream=False):
        text = str(text)
        self.server.log(self.task, kind, text, stream=stream)
        if self.console is not None:
            try:
                self.console.write(text, end="" if stream else "\n")
            except (OSError, ValueError):
                pass

    def write(self, text="", end="\n", err=False):
        text = str(text)
        if end == "":
            # 流式片段（思考过程 / 进度）合并进同一条日志
            self.server.log(self.task, "out", text, stream=True)
            return
        self.server.log(self.task, "out", text, stream=False)

    def print(self, text="", end="\n"):
        self.write(text, end=end)

    def info(self, text):
        self._emit("info", "• " + str(text))

    def ok(self, text):
        self._emit("ok", "✓ " + str(text))

    def warn(self, text):
        self._emit("warn", "! " + str(text))

    def error(self, text):
        self._emit("error", "✗ " + str(text))

    def step(self, text):
        self._emit("step", "▸ " + str(text))

    def detail(self, text, indent=2):
        self._emit("out", " " * int(indent) + str(text))

    def section(self, title):
        self._emit("step", "── %s ──" % str(title))

    def banner(self, subtitle=None):
        self._emit("step", APP_NAME + ((" · " + str(subtitle)) if subtitle else ""))

    # 无人值守：需要人工输入的地方记录一条日志，然后用默认值继续
    def ask(self, prompt, default=None):
        self.server.log(self.task, "warn", "手机端无人值守，%s 使用默认值：%s" % (prompt, default))
        return default

    def ask_secret(self, prompt, default=""):
        return self.ask(prompt, default or "")

    def confirm(self, prompt, default=False):
        self.server.log(self.task, "warn", "手机端无人值守，%s → %s" % (prompt, "同意" if default else "跳过"))
        return bool(default)


class LanServer:
    """手机端权威服务器：任务队列 + 日志 + 文件 + WebSocket 广播。"""

    def __init__(self, cfg, workspace, host="0.0.0.0", port=DEFAULT_PORT, console=None, state_dir=None):
        self.cfg = cfg
        self.workspace = Path(workspace).expanduser().resolve()
        self.host = host
        self.port = int(port)
        self.console = console
        self.state_dir = Path(state_dir) if state_dir else (home() / "state" / "lan")
        ensure_dir(self.state_dir)
        ensure_dir(self.state_dir / "logs")
        self._lock = threading.RLock()
        self._tasks = []
        self._pending = []
        self._current = ""
        self._logs = {}          # task_id → [log entry]
        self._seq = 0
        self._questions = {}     # question id → {"event": Event, "answer": None, "task": id}
        self._subscribers = []   # [WebSocket]
        self._cond = threading.Condition(self._lock)
        self._stop = threading.Event()
        self._worker = None
        self.question_timeout = QUESTION_TIMEOUT
        self.token = ""
        self.pair_code = ""
        self._load_credentials()
        self._load_state()

    # -- 凭据 ---------------------------------------------------------------
    def _cred_path(self):
        return self.state_dir / "state.json"

    def _load_credentials(self):
        path = self._cred_path()
        data = {}
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
        self.token = str(data.get("token") or "")
        self.pair_code = str(data.get("pair_code") or "")
        if not self.token:
            self.token = secrets.token_urlsafe(24)
        if not self.pair_code:
            self.pair_code = _new_code()
        self._save_credentials()

    def _save_credentials(self):
        path = self._cred_path()
        payload = json.dumps({"token": self.token, "pair_code": self.pair_code}, ensure_ascii=False)
        try:
            fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
        except OSError:
            path.write_text(payload, encoding="utf-8")
        try:
            os.chmod(str(path), 0o600)
        except OSError:
            pass

    def rotate_code(self):
        """换一个配对码（旧码立刻失效，已配对的 token 不受影响）。"""
        self.pair_code = _new_code()
        self._save_credentials()
        return self.pair_code

    def check_code(self, code):
        code = str(code or "").strip().upper()
        return bool(code) and secrets.compare_digest(code, self.pair_code.upper())

    def check_token(self, token):
        token = str(token or "").strip()
        return bool(token) and secrets.compare_digest(token, self.token)

    # -- 持久化 -------------------------------------------------------------
    def _queue_path(self):
        return self.state_dir / "queue.json"

    def _log_path(self, task_id):
        return self.state_dir / "logs" / ("%s.jsonl" % task_id)

    def _load_state(self):
        path = self._queue_path()
        if not path.exists():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        tasks = data.get("tasks") if isinstance(data, dict) else None
        if not isinstance(tasks, list):
            return
        for task in tasks[-100:]:
            if not isinstance(task, dict) or not task.get("id"):
                continue
            task.setdefault("logs", [])
            if task.get("status") in ("queued", "running"):
                # 上次退出时没跑完的任务标成中断，不会偷偷重跑
                task["status"] = "failed"
                task["error"] = task.get("error") or "手机端服务重启，任务中断。"
                task["finished"] = task.get("finished") or now_iso()
            self._tasks.append(task)
            self._logs[task["id"]] = task.get("logs") or []
        self._seq = max((entry.get("seq", 0) for logs in self._logs.values() for entry in logs), default=0)

    def _save_state(self):
        with self._lock:
            data = {"saved_at": now_iso(), "tasks": self._tasks[-100:]}
        tasks = []
        for task in data["tasks"]:
            copy = dict(task)
            logs = self._logs.get(task.get("id"), [])
            copy["logs"] = logs[-200:]
            tasks.append(copy)
        data["tasks"] = tasks
        try:
            tmp = self._queue_path().with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self._queue_path())
        except OSError:
            pass

    def _append_log_file(self, task_id, entry):
        try:
            with self._log_path(task_id).open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass

    # -- 日志与事件 ---------------------------------------------------------
    def echo(self, kind, text):
        """把服务端发起的消息同时打到手机终端：电脑端发的任务手机上立刻能看到。"""
        console = self.console
        if console is None:
            return
        writer = {
            "info": "info",
            "ok": "ok",
            "warn": "warn",
            "error": "error",
            "step": "step",
        }.get(kind)
        try:
            if writer:
                getattr(console, writer)(str(text))
            else:
                console.write("  " + str(text))
        except (AttributeError, OSError, ValueError):
            pass

    def log(self, task, kind, text, stream=False, echo=False):
        with self._lock:
            self._seq += 1
            entry = {"seq": self._seq, "kind": kind, "text": text, "ts": now_iso()}
            logs = self._logs.setdefault(task["id"], [])
            if stream:
                entry["stream"] = True
                if logs and logs[-1].get("stream") and not logs[-1].get("closed"):
                    logs[-1]["text"] += text
                else:
                    logs.append(entry)
            else:
                if logs and logs[-1].get("stream") and not logs[-1].get("closed"):
                    logs[-1]["closed"] = True
                if not text:
                    return
                logs.append(entry)
            if len(logs) > MAX_LOGS_PER_TASK:
                del logs[: len(logs) - MAX_LOGS_PER_TASK]
        self._append_log_file(task["id"], entry)
        if echo and not stream:
            self.echo(kind, text)
        if stream:
            self._broadcast({"type": "log_append", "task": task["id"], "text": text, "kind": kind})
        else:
            self._broadcast({"type": "log", "task": task["id"], "entry": entry})

    def _broadcast(self, event):
        payload = dict(event)
        payload.setdefault("ts", now_iso())
        text = json.dumps(payload, ensure_ascii=False)
        dead = []
        for ws in list(self._subscribers):
            try:
                ws.send_text(text)
            except (OSError, wsproto.WebSocketError):
                dead.append(ws)
        for ws in dead:
            self._drop_subscriber(ws)

    def _drop_subscriber(self, ws):
        try:
            self._subscribers.remove(ws)
        except ValueError:
            pass
        try:
            ws.close()
        except Exception:
            pass

    def subscribe(self, ws):
        """把一个 WebSocket 注册为事件订阅者，并推一份当前状态。"""
        with self._lock:
            self._subscribers.append(ws)
        hello = {
            "type": "hello",
            "server": {"name": APP_NAME, "version": __version__, "workspace": str(self.workspace)},
            "state": self.state_snapshot(),
        }
        try:
            ws.send_json(hello)
        except (OSError, wsproto.WebSocketError):
            self._drop_subscriber(ws)

    def unsubscribe(self, ws):
        with self._lock:
            if ws in self._subscribers:
                self._subscribers.remove(ws)

    # -- 任务队列 -----------------------------------------------------------
    def state_snapshot(self):
        with self._lock:
            return {
                "ok": True,
                "current": self._current,
                "pending": len(self._pending),
                "workspace": str(self.workspace),
                "workspaces": [str(self.workspace)],
                "server_time": now_iso(),
                "tasks": [self._task_public(task) for task in self._tasks[-50:]],
            }

    def _task_public(self, task):
        copy = {key: value for key, value in task.items() if key not in ("logs", "result")}
        copy["log_count"] = len(self._logs.get(task["id"], []))
        copy["result"] = task.get("result")
        return copy

    def list_tasks(self):
        with self._lock:
            return [self._task_public(task) for task in self._tasks]

    def task_detail(self, task_id):
        with self._lock:
            task = self._find(task_id)
            if task is None:
                return None
            detail = self._task_public(task)
            detail["logs"] = list(self._logs.get(task_id, []))
            return detail

    def _find(self, task_id):
        for task in self._tasks:
            if task.get("id") == task_id:
                return task
        return None

    def submit(self, prompt, mode="code", workspace=None, max_steps=None):
        prompt = str(prompt or "").strip()
        if not prompt:
            raise ValueError("prompt 不能为空")
        mode = mode if mode in MODES else "code"
        ws = Path(workspace).expanduser().resolve() if workspace else self.workspace
        if not self._allowed(ws):
            raise ValueError("工作区不在允许范围内：%s" % ws)
        now = datetime.now()
        task = {
            "id": "t-%s-%s" % (now.strftime("%Y%m%d-%H%M%S"), secrets.token_hex(2)),
            "prompt": prompt,
            "mode": mode,
            "workspace": str(ws),
            "max_steps": max_steps,
            "status": "queued",
            "created": now_iso(),
            "started": "",
            "finished": "",
            "steps": 0,
            "summary": "",
            "error": "",
            "origin": "web",
            "result": None,
            "questions": [],
        }
        with self._lock:
            self._tasks.append(task)
            self._logs[task["id"]] = []
            self._pending.append(task["id"])
            self._cond.notify_all()
        self.log(task, "info", "任务已入队（%s/%s）：%s" % (mode, ws, truncate(prompt, 120)), echo=True)
        self._broadcast({"type": "task", "task": self._task_public(task)})
        self._save_state()
        return self._task_public(task)

    def cancel(self, task_id):
        with self._lock:
            task = self._find(task_id)
            if task is None:
                return False
            if task_id in self._pending:
                self._pending.remove(task_id)
                task["status"] = "cancelled"
                task["finished"] = now_iso()
                task["error"] = "用户取消（排队中）。"
            elif task["status"] == "running":
                task["cancel_requested"] = True
                task["error"] = "用户请求取消，会在当前工具调用结束后停止。"
            else:
                return False
        self.log(task, "warn", task.get("error") or "任务已取消。", echo=True)
        self._broadcast({"type": "task", "task": self._task_public(task)})
        self._save_state()
        return True

    def _allowed(self, path):
        roots = [self.workspace]
        try:
            for root in allowed_workspace_roots():
                resolved = Path(root).resolve()
                if resolved not in roots:
                    roots.append(resolved)
        except Exception:
            pass
        return any(is_relative_to(path, root) for root in roots)

    # -- 提问（ask_question） -------------------------------------------------
    def _ask_handler(self, task):
        def handler(questions):
            qid = "q-%s" % secrets.token_hex(3)
            box = {"event": threading.Event(), "answer": None, "task": task["id"]}
            with self._lock:
                self._questions[qid] = box
                task.setdefault("questions", []).append({
                    "id": qid, "questions": questions, "answer": None, "status": "pending",
                })
            self.log(task, "step", "等待用户在电脑控制台回答 %d 个问题…" % len(questions), echo=True)
            self._broadcast({"type": "question", "task": task["id"], "id": qid, "questions": questions})
            answered = box["event"].wait(timeout=self.question_timeout)
            with self._lock:
                self._questions.pop(qid, None)
                for item in task.get("questions", []):
                    if item.get("id") == qid:
                        item["status"] = "answered" if (answered and box["answer"]) else "timeout"
                        item["answer"] = box["answer"]
            self._broadcast({"type": "question_closed", "task": task["id"], "id": qid})
            if not answered or box["answer"] is None:
                self.log(task, "warn", "用户未在 %d 秒内回答，按默认继续。" % int(self.question_timeout), echo=True)
                return None
            return box["answer"]

        return handler

    def answer_question(self, qid, answers):
        with self._lock:
            box = self._questions.get(qid)
        if box is None:
            return False
        if not isinstance(answers, dict):
            return False
        box["answer"] = answers
        box["event"].set()
        return True

    # -- 工作线程 -----------------------------------------------------------
    def start(self):
        if self._worker is not None and self._worker.is_alive():
            return self
        self._stop.clear()
        self._worker = threading.Thread(target=self._run_worker, name="chxhx-lan-worker", daemon=True)
        self._worker.start()
        return self

    def stop(self):
        self._stop.set()
        with self._lock:
            self._cond.notify_all()
            subscribers = list(self._subscribers)
        for ws in subscribers:
            self._broadcast({"type": "bye"})
            self._drop_subscriber(ws)
        if self._worker is not None:
            self._worker.join(timeout=2.0)

    def _run_worker(self):
        while not self._stop.is_set():
            with self._lock:
                while not self._pending and not self._stop.is_set():
                    self._cond.wait(0.5)
                if self._stop.is_set():
                    return
                task_id = self._pending.pop(0)
                task = self._find(task_id)
                if task is None or task.get("status") != "queued":
                    continue
                task["status"] = "running"
                task["started"] = now_iso()
                self._current = task_id
            self._broadcast({"type": "task", "task": self._task_public(task)})
            self._save_state()
            self.echo("step", "开始执行任务 %s（%s）" % (task_id, task.get("mode") or "code"))
            self._execute(task)
            with self._lock:
                self._current = ""
            self._save_state()

    def _execute(self, task):
        workspace = Path(task["workspace"])
        mode = task.get("mode") or "code"
        console = LanConsole(self, task, self.console)
        read_only = mode in ("ask", "review")
        cfg = self.cfg
        if task.get("max_steps"):
            try:
                cfg = replace(self.cfg, max_steps=int(task["max_steps"]))
            except (TypeError, ValueError):
                cfg = self.cfg
        session = new_session(workspace, mode, title=truncate(task["prompt"], 40))
        try:
            result = run_agent(
                workspace,
                task["prompt"],
                cfg,
                mode=mode,
                console=console,
                history=None,
                max_steps=cfg.max_steps,
                read_only=read_only,
                assume_yes=False,
                session=session,
                allowed_roots=allowed_workspace_roots(),
                ask_handler=self._ask_handler(task),
            )
            task["steps"] = result.steps
            task["summary"] = result.summary
            task["usage"] = result.usage
            task["status"] = "done" if result.ok else "failed"
            task["error"] = result.error or ""
            task["result"] = {
                "ok": bool(result.ok),
                "summary": result.summary,
                "steps": result.steps,
                "usage": result.usage,
                "session_id": result.session_id,
                "files_written": getattr(result, "files_written", 0),
                "error": result.error,
            }
        except Exception as exc:  # 任务失败不能拖垮手机端服务
            task["status"] = "failed"
            task["error"] = "%s: %s" % (type(exc).__name__, exc)
            self.log(task, "error", task["error"])
        finally:
            task["finished"] = now_iso()
            self._broadcast({"type": "task", "task": self._task_public(task)})
            self.log(task, "step", "任务结束：%s" % task["status"], echo=True)

    def ask_handler_for(self, task):
        """给测试用的 _ask_handler 别名（保持语义清晰）。"""
        return self._ask_handler(task)

    # -- 文件（工作区权威源） --------------------------------------------------
    def fs_list(self, rel="", workspace=None):
        root = self._resolve_workspace(workspace)
        target = self._resolve_path(root, rel)
        if not target.exists():
            raise FileNotFoundError("目录不存在：%s" % rel)
        if not target.is_dir():
            raise NotADirectoryError("不是目录：%s" % rel)
        entries = []
        for child in sorted(target.iterdir(), key=lambda p: (p.is_dir(), p.name.lower())):
            try:
                stat = child.stat()
            except OSError:
                continue
            entries.append({
                "name": child.name,
                "path": str(child.relative_to(root)),
                "type": "dir" if child.is_dir() else "file",
                "size": stat.st_size,
                "mtime": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
            })
        return {"root": str(root), "path": str(target.relative_to(root)) if target != root else "", "entries": entries}

    def fs_read(self, rel, workspace=None):
        root = self._resolve_workspace(workspace)
        target = self._resolve_path(root, rel)
        if not target.is_file():
            raise FileNotFoundError("文件不存在：%s" % rel)
        data = target.read_bytes()
        binary = b"\x00" in data[:4096]
        return {
            "path": str(target.relative_to(root)),
            "size": len(data),
            "sha256": sha256_bytes(data),
            "binary": binary,
            "content": None if binary else data.decode("utf-8", errors="replace"),
            "mtime": datetime.fromtimestamp(target.stat().st_mtime).isoformat(timespec="seconds"),
        }

    def fs_write(self, rel, data, workspace=None, base_sha256=None):
        """写入文件；base_sha256 与手机端当前内容不一致时抛 ConflictError（避免双主冲突）。"""
        root = self._resolve_workspace(workspace)
        target = self._resolve_path(root, rel)
        if len(data) > MAX_UPLOAD_BYTES:
            raise ValueError("文件过大（上限 %d 字节）" % MAX_UPLOAD_BYTES)
        current = sha256_bytes(target.read_bytes()) if target.is_file() else ""
        if base_sha256 is not None and base_sha256 != current:
            raise FileConflict(current)
        ensure_dir(target.parent)
        tmp = target.with_name(target.name + ".chxhx-upload")
        tmp.write_bytes(data)
        tmp.replace(target)
        return {
            "path": str(target.relative_to(root)),
            "size": len(data),
            "sha256": sha256_bytes(data),
        }

    def _resolve_workspace(self, workspace):
        root = Path(workspace).expanduser().resolve() if workspace else self.workspace
        if not self._allowed(root):
            raise PermissionError("工作区不在允许范围内：%s" % root)
        return root

    def _resolve_path(self, root, rel):
        rel = str(rel or "").replace("\\", "/").strip()
        candidate = Path(rel)
        target = candidate if candidate.is_absolute() else (root / candidate)
        target = target.resolve()
        if not is_relative_to(target, root):
            raise PermissionError("路径越界：%s" % rel)
        if any(part == ".git" for part in target.relative_to(root).parts):
            raise PermissionError("不允许访问 .git：%s" % rel)
        return target


class FileConflict(Exception):
    """手机端文件已被修改（双主冲突）。"""

    def __init__(self, current_sha):
        super().__init__("文件已在手机端被修改，请先下载最新版本再改。")
        self.current_sha = current_sha


# -- HTTP 层 -----------------------------------------------------------------

class LanHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, lan):
        super().__init__(addr, LanHandler)
        self.lan = lan


class LanHandler(BaseHTTPRequestHandler):
    server_version = "ChxHxLan/" + __version__
    protocol_version = "HTTP/1.1"

    # -- 基础工具 -----------------------------------------------------------
    @property
    def lan(self):
        return self.server.lan

    def log_message(self, fmt, *args):
        return

    def _query(self):
        parsed = urlparse(self.path)
        return parsed.path, parse_qs(parsed.query)

    def _read_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return b""
        if length > MAX_UPLOAD_BYTES:
            raise ValueError("请求体过大（上限 %d 字节）" % MAX_UPLOAD_BYTES)
        return self.rfile.read(length)

    def _json_body(self):
        raw = self._read_body()
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ValueError("请求体不是合法 JSON")
        return data if isinstance(data, dict) else {}

    def _send(self, status, body=b"", content_type="application/json; charset=utf-8", headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass
        self.close_connection = True

    def _error(self, status, message, **extra):
        payload = {"ok": False, "error": message}
        payload.update(extra)
        self._send(status, payload)

    def _token(self, query):
        header = self.headers.get(TOKEN_HEADER) or ""
        if not header:
            auth = self.headers.get("Authorization") or ""
            if auth.lower().startswith("bearer "):
                header = auth[7:]
        if not header and "token" in query:
            header = (query.get("token") or [""])[0]
        return header.strip()

    def _require_auth(self, query):
        if self.lan.check_token(self._token(query)):
            return True
        self._error(401, "未配对或令牌无效：请在浏览器打开 http://<手机IP>:%d/ 并输入手机端显示的配对码。"
                    % self.lan.port)
        return False

    def _send_ui(self, path):
        name, content_type = UI_FILES[path]
        target = UI_DIR / name
        try:
            body = target.read_bytes()
        except OSError:
            self._error(500, "控制台界面文件缺失：%s" % name)
            return
        self._send(200, body, content_type=content_type)

    # -- 路由 ---------------------------------------------------------------
    def do_GET(self):
        path, query = self._query()
        try:
            if path in UI_FILES:
                self._send_ui(path)
                return
            if path == "/api/info":
                self._send(200, {
                    "ok": True,
                    "name": APP_NAME,
                    "version": __version__,
                    "mode": "direct",
                    "need_code": True,
                    "paired": self.lan.check_token(self._token(query)),
                    "workspace": str(self.lan.workspace),
                    "workspaces": [str(self.lan.workspace)],
                    "port": self.lan.port,
                    "server_time": now_iso(),
                })
                return
            if path == "/api/ws":
                if not self._require_auth(query):
                    return
                self._handle_ws()
                return
            if path in ("/api/state", "/api/tasks", "/api/files", "/api/file", "/api/tasks/") or path.startswith("/api/tasks/"):
                if not self._require_auth(query):
                    return
                if path == "/api/state":
                    self._send(200, self.lan.state_snapshot())
                    return
                if path == "/api/tasks":
                    self._send(200, {"ok": True, "tasks": self.lan.list_tasks()})
                    return
                if path.startswith("/api/tasks/"):
                    task_id = path.rsplit("/", 1)[-1]
                    detail = self.lan.task_detail(task_id)
                    if detail is None:
                        self._error(404, "任务不存在：%s" % task_id)
                    else:
                        self._send(200, {"ok": True, "task": detail})
                    return
                if path == "/api/files":
                    rel = (query.get("path") or [""])[0]
                    ws = (query.get("workspace") or [None])[0]
                    self._send(200, dict(self.lan.fs_list(rel, ws), ok=True))
                    return
                if path == "/api/file":
                    rel = (query.get("path") or [""])[0]
                    ws = (query.get("workspace") or [None])[0]
                    try:
                        info = self.lan.fs_read(rel, ws)
                    except PermissionError as exc:
                        self._error(403, str(exc))
                        return
                    except FileNotFoundError as exc:
                        self._error(404, str(exc))
                        return
                    if (query.get("raw") or ["0"])[0] in ("1", "true"):
                        target = Path(self.lan._resolve_workspace(ws)) / info["path"]
                        data = target.read_bytes()
                        self._send(200, data, content_type="application/octet-stream", headers={
                            "X-ChxHx-Sha256": info["sha256"],
                            "Content-Disposition": 'attachment; filename="%s"' % target.name,
                        })
                    else:
                        self._send(200, dict(info, ok=True))
                    return
            self._error(404, "未知接口：%s" % path)
        except PermissionError as exc:
            self._error(403, str(exc))
        except FileNotFoundError as exc:
            self._error(404, str(exc))
        except NotADirectoryError as exc:
            self._error(400, str(exc))
        except ValueError as exc:
            self._error(400, str(exc))
        except Exception as exc:
            self._error(500, "%s: %s" % (type(exc).__name__, exc))

    def do_POST(self):
        path, query = self._query()
        try:
            if path == "/api/pair":
                body = self._json_body()
                if not self.lan.check_code(body.get("code")):
                    self._error(403, "配对码不正确（手机端 chxhx lan 启动时会显示配对码，也可用 chxhx lan --show-code 查看）。")
                    return
                self._send(200, {
                    "ok": True,
                    "token": self.lan.token,
                    "name": APP_NAME,
                    "version": __version__,
                    "workspace": str(self.lan.workspace),
                })
                return
            if not self._require_auth(query):
                return
            if path == "/api/tasks":
                body = self._json_body()
                try:
                    task = self.lan.submit(
                        body.get("prompt"),
                        mode=body.get("mode") or "code",
                        workspace=body.get("workspace"),
                        max_steps=body.get("max_steps"),
                    )
                except ValueError as exc:
                    self._error(400, str(exc))
                    return
                self._send(200, {"ok": True, "task": task})
                return
            if path.startswith("/api/tasks/") and path.endswith("/cancel"):
                task_id = path.split("/")[3]
                ok = self.lan.cancel(task_id)
                self._send(200 if ok else 404, {"ok": ok, "error": "" if ok else "任务不存在或已结束"})
                return
            if path.startswith("/api/questions/"):
                qid = path.rsplit("/", 1)[-1]
                body = self._json_body()
                ok = self.lan.answer_question(qid, body.get("answers"))
                self._send(200 if ok else 404, {"ok": ok, "error": "" if ok else "问题不存在或已回答"})
                return
            if path == "/api/file":
                rel = (query.get("path") or [""])[0]
                ws = (query.get("workspace") or [None])[0]
                base = query.get("base_sha256")
                base_sha = base[0] if base else None
                data = self._read_body()
                try:
                    info = self.lan.fs_write(rel, data, ws, base_sha256=base_sha)
                except FileConflict as exc:
                    self._error(409, str(exc), sha256=exc.current_sha)
                    return
                self.lan._broadcast({"type": "file", "action": "write", "path": info["path"]})
                self._send(200, dict(info, ok=True))
                return
            self._error(404, "未知接口：%s" % path)
        except PermissionError as exc:
            self._error(403, str(exc))
        except ValueError as exc:
            self._error(400, str(exc))
        except Exception as exc:
            self._error(500, "%s: %s" % (type(exc).__name__, exc))

    def _handle_ws(self):
        try:
            ws = wsproto.upgrade(self)
        except wsproto.WebSocketError as exc:
            self._error(400, str(exc))
            return
        self.close_connection = True
        self.lan.subscribe(ws)
        stop = threading.Event()

        def heartbeat():
            # 浏览器页面空闲时也要保活：以前的读超时会直接把远控连接踢断
            while not stop.wait(WS_IDLE_PING):
                ws.ping()

        beater = threading.Thread(target=heartbeat, daemon=True, name="chxhx-lan-ws-ping")
        beater.start()
        try:
            while True:
                message = ws.recv_json()
                if message is None:
                    break
                kind = message.get("type")
                if kind == "ping":
                    ws.send_json({"type": "pong", "ts": now_iso()})
                elif kind == "answer":
                    self.lan.answer_question(message.get("id"), message.get("answers"))
                elif kind == "subscribe":
                    ws.send_json({"type": "state", "state": self.lan.state_snapshot()})
        except (OSError, wsproto.WebSocketError):
            pass
        finally:
            stop.set()
            self.lan.unsubscribe(ws)
            try:
                ws.close()
            except Exception:
                pass


def build_server(lan):
    """按 lan 的 host/port 创建 HTTP 服务器。"""
    return LanHTTPServer((lan.host, lan.port), lan)
