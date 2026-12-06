"""本地预览服务器：在手机上用浏览器/Kiwi 打开，也方便同 Wi-Fi 的电脑调试。"""

import http.server
import mimetypes
import os
import socketserver
import threading
import webbrowser
from pathlib import Path
from urllib.parse import unquote, urlparse

from .config import load_app_meta
from .errors import ChxhxError
from .utils import local_ip, which

mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("application/javascript", ".js")


class _Handler(http.server.SimpleHTTPRequestHandler):
    server_version = "ChxHxPreview/1.0"

    def end_headers(self):
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        parts = [part for part in path.split("/") if part]
        if any(part.startswith(".") or part == ".." for part in parts):
            self.send_error(404, "Not found")
            return
        super().do_GET()

    def list_directory(self, path):
        self.send_error(404, "Directory listing disabled")
        return None

    def log_message(self, fmt, *args):
        # 预览时只记录错误，避免手机终端刷屏
        if args and str(args[0]).startswith(("4", "5")):
            http.server.SimpleHTTPRequestHandler.log_message(self, fmt, *args)


class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _try_open(url):
    opener = which("termux-open-url")
    if opener:
        try:
            os.spawnlp(os.P_NOWAIT, opener, opener, url)
            return True
        except OSError:
            pass
    try:
        return bool(webbrowser.open(url))
    except Exception:
        return False


def serve(project, host="127.0.0.1", port=8080, open_browser=True, console=None):
    project = Path(project).resolve()
    if not project.is_dir():
        raise ChxhxError("项目目录不存在：%s" % project)
    if not (project / "index.html").exists():
        raise ChxhxError("项目没有 index.html，无法作为 Web 应用预览。")
    meta = load_app_meta(project, create=False)

    handler = lambda *args, **kwargs: _Handler(*args, directory=str(project), **kwargs)
    httpd = None
    chosen_port = int(port)
    for offset in range(0, 20):
        candidate = int(port) + offset if int(port) != 0 else 0
        try:
            httpd = _Server((host, candidate), handler)
            chosen_port = httpd.server_address[1]
            break
        except OSError:
            if int(port) == 0:
                raise
            continue
    if httpd is None:
        raise ChxhxError("端口 %s-%s 都被占用，无法启动预览。" % (port, int(port) + 19))

    if host in ("0.0.0.0", "::"):
        url = "http://%s:%d/" % (local_ip(), chosen_port)
        local_url = "http://127.0.0.1:%d/" % chosen_port
    else:
        url = "http://%s:%d/" % (host, chosen_port)
        local_url = url

    if console:
        console.ok("预览已启动：%s" % local_url)
        console.detail("项目：%s" % meta.get("title", project.name), indent=2)
        console.detail("目录：%s" % project, indent=2)
        if host in ("0.0.0.0", "::") and url != local_url:
            console.detail("局域网：%s" % url, indent=2)
        console.detail("按 Ctrl+C 停止。", indent=2)
    if open_browser:
        threading.Thread(target=_try_open, args=(local_url,), daemon=True).start()

    try:
        httpd.serve_forever(poll_interval=0.4)
    except KeyboardInterrupt:
        if console:
            console.print("\n预览已停止。")
    finally:
        httpd.server_close()
    return 0
