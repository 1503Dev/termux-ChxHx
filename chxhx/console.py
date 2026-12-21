"""可选的本地桥接控制台：127.0.0.1

手机端 ``chxhx lan`` 已经直接托管 Web 控制台（浏览器打开 http://手机IP:8765/ 即可远控），
这里保留一个可选的本地反代，方便手机端只在内网/需要本机中转时使用：

    电脑浏览器 ──HTTP/WS──▶ chxhx web（本机代理）──▶ 手机 chxhx lan（权威源）

"""

import json
import os
import queue
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from . import APP_NAME, __version__
from . import wsproto
from .lan import TOKEN_HEADER

DEFAULT_WEB_PORT = 8788
PROXY_PATHS = ("/api/state", "/api/tasks", "/api/files", "/api/file", "/api/questions")
LOCAL_PATHS = ("/", "/api/info", "/api/pair", "/api/events", "/api/upload", "/api/download", "/api/health")
UI_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/assets/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/assets/app.js": ("app.js", "application/javascript; charset=utf-8"),
}


class BridgeError(Exception):
    """手机端不可达 / 未配对。"""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def _proxy_allowed(path):
    """path 是否属于允许转发给手机端的接口（精确前缀，避免 /api/tasksfoo 之类被误转发）。"""
    for prefix in PROXY_PATHS:
        if path == prefix or path.startswith(prefix + "/"):
            return True
    return False


def normalize_phone(value):
    """把 '192.168.1.5:8765' / 'http://ip:port/' 统一成 host:port。"""
    text = str(value or "").strip()
    for prefix in ("http://", "https://", "ws://", "wss://"):
        if text.startswith(prefix):
            text = text[len(prefix):]
    text = text.rstrip("/")
    if text.endswith("/api/ws"):
        text = text[: -len("/api/ws")]
    return text


class PhoneBridge:
    """到手机端 chxhx lan 的桥：HTTP 转发 + WebSocket 事件订阅 + 自动重连。"""

    def __init__(self, phone, token="", code=""):
        self.phone = normalize_phone(phone)
        self.base_url = "http://" + self.phone
        self.ws_url = "ws://" + self.phone + "/api/ws"
        self.token = str(token or "")
        self.code = str(code or "")
        self.status = "connecting"   # connecting | online | offline | unpaired
        self.error = ""
        self._subscribers = []
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread = None
        self._ws = None

    # -- 状态 ---------------------------------------------------------------
    def info(self):
        return {
            "phone": self.phone,
            "status": self.status,
            "error": self.error,
            "paired": bool(self.token),
            "mode": "bridge",
            "version": __version__,
        }

    def _set_status(self, status, error=""):
        with self._lock:
            changed = (status != self.status) or (error != self.error)
            self.status = status
            self.error = error
        if changed:
            self._broadcast({"type": "bridge", "status": status, "error": error})

    # -- 订阅 ---------------------------------------------------------------
    def subscribe(self):
        q = queue.Queue(maxsize=500)
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q):
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def _broadcast(self, event):
        with self._lock:
            subs = list(self._subscribers)
        for q in subs:
            try:
                q.put_nowait(event)
            except queue.Full:
                # 浏览器读得慢：丢最旧的一条，别堵住手机端事件流
                try:
                    q.get_nowait()
                    q.put_nowait(event)
                except (queue.Empty, queue.Full):
                    pass

    # -- HTTP ---------------------------------------------------------------
    def request(self, method, path, body=None, headers=None, timeout=25):
        """给手机端发请求，返回 (status, body_bytes, headers)。网络不通抛 BridgeError。"""
        data = body
        extra = dict(headers or {})
        if isinstance(body, (dict, list)):
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            extra.setdefault("Content-Type", "application/json; charset=utf-8")
        req = urllib.request.Request(self.base_url + path, data=data, method=method)
        if self.token:
            req.add_header(TOKEN_HEADER, self.token)
        for name, value in extra.items():
            req.add_header(name, value)
        req.add_header("User-Agent", "ChxHxWeb/%s" % __version__)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.read(), dict(resp.headers)
        except urllib.error.HTTPError as exc:
            try:
                payload = exc.read()
            except OSError:
                payload = b""
            finally:
                try:
                    exc.close()
                except OSError:
                    pass
            return exc.code, payload, dict(exc.headers or {})
        except urllib.error.URLError as exc:
            raise BridgeError("无法连接手机端 %s：%s" % (self.phone, getattr(exc, "reason", exc)))
        except OSError as exc:
            raise BridgeError("无法连接手机端 %s：%s" % (self.phone, exc))

    def json_request(self, method, path, body=None, timeout=25):
        status, raw, _headers = self.request(method, path, body=body, timeout=timeout)
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            data = {"ok": False, "error": "手机端返回了非 JSON 响应（HTTP %d）" % status}
        return status, data

    def pair(self, code):
        """用配对码换取 token（token 只存在电脑内存里，不落盘）。"""
        code = str(code or "").strip()
        if not code:
            raise BridgeError("请填写手机端显示的配对码。")
        status, data = self.json_request("POST", "/api/pair", {"code": code})
        if status != 200 or not data.get("ok"):
            raise BridgeError(data.get("error") or "配对失败（HTTP %d）" % status, status=status)
        self.token = str(data.get("token") or "")
        self.code = code
        if not self.token:
            raise BridgeError("手机端没有返回配对令牌。")
        self._set_status("online", "")
        return True

    # -- WebSocket 事件流 + 重连 ---------------------------------------------
    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return self
        self._stop.clear()
        if self.code and not self.token:
            try:
                self.pair(self.code)
            except BridgeError as exc:
                self._set_status("unpaired", str(exc))
        self._thread = threading.Thread(target=self._loop, name="chxhx-web-bridge", daemon=True)
        self._thread.start()
        return self

    def stop(self):
        self._stop.set()
        ws = self._ws
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def _loop(self):
        delay = 1.0
        while not self._stop.is_set():
            if not self.token:
                if self.code:
                    # 启动时给了配对码但手机端还没起来：隔一会儿再试一次配对
                    try:
                        self.pair(self.code)
                        continue
                    except BridgeError as exc:
                        self._set_status("unpaired", str(exc))
                        self._stop.wait(min(8.0, delay))
                        delay = min(8.0, delay * 2)
                        continue
                self._set_status("unpaired", self.error or "还没有配对：请输入手机端显示的配对码。")
                self._stop.wait(0.5)
                continue
            try:
                ws = wsproto.connect(self.ws_url, headers={TOKEN_HEADER: self.token}, timeout=8)
            except (wsproto.WebSocketError, OSError) as exc:
                message = str(exc)
                if "401" in message or "403" in message:
                    # 手机端换了 token / 配对码：清空 token，等用户在界面重新配对
                    self.token = ""
                    self._set_status("unpaired", "配对已失效，请重新输入手机端显示的配对码。")
                else:
                    self._set_status("offline", "手机端离线，正在重连…（%s）" % message)
                self._stop.wait(delay)
                delay = min(8.0, delay * 2)
                continue
            delay = 1.0
            self._ws = ws
            self._set_status("online", "")
            try:
                while not self._stop.is_set():
                    try:
                        text = ws.recv_text(timeout=25)
                    except (TimeoutError, socket.timeout):
                        # 空闲：发个 ping 保活（3.8 的 socket.timeout 不是 TimeoutError）
                        ws.ping()
                        continue
                    except wsproto.WebSocketError as exc:
                        if "断开" in str(exc):
                            break
                        raise
                    if text is None:
                        break
                    try:
                        event = json.loads(text)
                    except ValueError:
                        continue
                    if isinstance(event, dict):
                        self._broadcast(event)
            except (OSError, TimeoutError, socket.timeout, wsproto.WebSocketError) as exc:
                self._set_status("offline", "与手机端的连接断开，正在重连…（%s）" % exc)
            finally:
                self._ws = None
                try:
                    ws.close()
                except Exception:
                    pass
            if not self._stop.is_set() and self.token:
                self._set_status("offline", "与手机端的连接断开，正在重连…")
                self._stop.wait(delay)


# -- 本机 Web 服务 ------------------------------------------------------------

class ConsoleHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, bridge, ui_dir):
        super().__init__(addr, ConsoleHandler)
        self.bridge = bridge
        self.ui_dir = Path(ui_dir)


class ConsoleHandler(BaseHTTPRequestHandler):
    server_version = "ChxHxWeb/" + __version__
    protocol_version = "HTTP/1.1"

    @property
    def bridge(self):
        return self.server.bridge

    def log_message(self, fmt, *args):
        return

    # -- 基础 ---------------------------------------------------------------
    def _query(self):
        parsed = urlparse(self.path)
        return parsed.path, parse_qs(parsed.query)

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

    def _read_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return b""
        return self.rfile.read(length)

    def _relay(self, status, raw, headers):
        """把手机端的响应原样转发给浏览器。"""
        content_type = headers.get("Content-Type") or "application/json; charset=utf-8"
        extra = {}
        for name in ("X-ChxHx-Sha256", "Content-Disposition"):
            if headers.get(name):
                extra[name] = headers[name]
        self._send(status, raw, content_type=content_type, headers=extra)

    # -- 路由 ---------------------------------------------------------------
    def do_GET(self):
        path, query = self._query()
        try:
            if path in UI_FILES:
                name, content_type = UI_FILES[path]
                target = self.server.ui_dir / name
                if not target.is_file():
                    self._error(500, "控制台界面文件缺失：%s" % name)
                    return
                self._send(200, target.read_bytes(), content_type=content_type)
                return
            if path == "/api/health":
                self._send(200, {"ok": True, "name": APP_NAME, "local": True})
                return
            if path == "/api/info":
                self._send(200, dict(self.bridge.info(), ok=True))
                return
            if path == "/api/events":
                self._handle_ws()
                return
            if path == "/api/download":
                self._download(query)
                return
            if path.startswith("/api/"):
                self._proxy("GET", path, query)
                return
            self._error(404, "未知路径：%s" % path)
        except BridgeError as exc:
            self._error(502, str(exc))
        except Exception as exc:
            self._error(500, "%s: %s" % (type(exc).__name__, exc))

    def do_POST(self):
        path, query = self._query()
        try:
            body = self._read_body()
            if path == "/api/pair":
                try:
                    payload = json.loads(body.decode("utf-8") or "{}")
                except (ValueError, UnicodeDecodeError):
                    self._error(400, "请求体不是合法 JSON")
                    return
                self.bridge.pair(payload.get("code") if isinstance(payload, dict) else "")
                self._send(200, {"ok": True, "info": self.bridge.info()})
                return
            if path == "/api/upload":
                self._upload(query, body)
                return
            if path.startswith("/api/"):
                self._proxy("POST", path, query, body=body)
                return
            self._error(404, "未知路径：%s" % path)
        except BridgeError as exc:
            self._error(502, str(exc))
        except Exception as exc:
            self._error(500, "%s: %s" % (type(exc).__name__, exc))

    # -- 转发 ---------------------------------------------------------------
    def _proxy(self, method, path, query, body=None):
        if not _proxy_allowed(path):
            self._error(404, "未知接口：%s" % path)
            return
        if not self.bridge.token:
            self._error(401, "尚未与手机端配对：请输入手机端显示的配对码。")
            return
        query_string = urlparse(self.path).query
        target = path + (("?" + query_string) if query_string else "")
        headers = {}
        if body is not None and self.headers.get("Content-Type"):
            headers["Content-Type"] = self.headers.get("Content-Type")
        status, raw, resp_headers = self.bridge.request(method, target, body=body or None, headers=headers)
        self._relay(status, raw, resp_headers)

    def _upload(self, query, body):
        if not self.bridge.token:
            self._error(401, "尚未与手机端配对。")
            return
        params = {}
        for key in ("path", "workspace", "base_sha256"):
            if key in query and query[key]:
                params[key] = query[key][0]
        if not params.get("path"):
            self._error(400, "缺少 path 参数。")
            return
        target = "/api/file?" + "&".join(
            "%s=%s" % (key, quote(value, safe="")) for key, value in params.items()
        )
        status, raw, headers = self.bridge.request(
            "POST", target, body=body, headers={"Content-Type": "application/octet-stream"}
        )
        self._relay(status, raw, headers)

    def _download(self, query):
        if not self.bridge.token:
            self._error(401, "尚未与手机端配对。")
            return
        if not (query.get("path") or [""])[0]:
            self._error(400, "缺少 path 参数。")
            return
        params = ["path=%s" % quote(query["path"][0], safe=""), "raw=1"]
        if query.get("workspace"):
            params.append("workspace=%s" % quote(query["workspace"][0], safe=""))
        status, raw, headers = self.bridge.request("GET", "/api/file?" + "&".join(params))
        self._relay(status, raw, headers)

    # -- WebSocket：手机事件 → 浏览器 -----------------------------------------
    def _handle_ws(self):
        try:
            ws = wsproto.upgrade(self)
        except wsproto.WebSocketError as exc:
            self._error(400, str(exc))
            return
        self.close_connection = True
        box = self.bridge.subscribe()
        last_ping = time.time()
        try:
            ws.send_json({"type": "bridge", "status": self.bridge.status, "error": self.bridge.error})
            while True:
                try:
                    event = box.get(timeout=1.0)
                except queue.Empty:
                    # 空闲时探活（20s 一次），浏览器断开后这里会抛错，及时清理
                    if time.time() - last_ping >= 20.0:
                        last_ping = time.time()
                        try:
                            ws.ping()
                        except Exception:
                            break
                    continue
                ws.send_json(event)
        except (OSError, wsproto.WebSocketError):
            pass
        finally:
            self.bridge.unsubscribe(box)
            try:
                ws.close()
            except Exception:
                pass


def ui_dir():
    return Path(__file__).resolve().parent / "templates" / "console"


def build_server(phone, port=DEFAULT_WEB_PORT, host="127.0.0.1", token="", code=""):
    """创建本机控制台服务；返回 (httpd, bridge)。"""
    bridge = PhoneBridge(phone, token=token, code=code)
    httpd = ConsoleHTTPServer((host, int(port)), bridge, ui_dir())
    return httpd, bridge


def open_browser(url):
    """尽量打开默认浏览器（失败不影响服务）。"""
    try:
        webbrowser.open(url)
        return True
    except Exception:
        pass
    if sys.platform.startswith("android") or "com.termux" in os.environ.get("PREFIX", ""):
        try:
            subprocess.Popen(["termux-open-url", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except (OSError, ValueError):
            pass
    return False
