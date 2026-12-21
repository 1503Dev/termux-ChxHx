"""测试用的假 DeepSeek API 服务。"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class _FakeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        return

    def _send_json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?", 1)[0].rstrip("/")
        if path in ("/models", "/v1/models"):
            self._send_json({"object": "list", "data": [{"id": "deepseek-flash", "object": "model"}]})
        elif path == "/user/balance":
            self.server.balance_requests.append(self.headers.get("Authorization", ""))
            self._send_json(self.server.balance)
        else:
            self._send_json({"error": {"message": "not found"}}, status=404)

    def do_POST(self):
        if not self.path.endswith("/chat/completions"):
            self._send_json({"error": {"message": "not found"}}, status=404)
            return
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        self.server.requests.append(payload)
        index = len(self.server.requests) - 1
        actions = self.server.actions
        if index >= len(actions):
            action = {"content": "没有更多动作。", "tool": None}
        else:
            action = actions[index]
        tool = action.get("tool")
        if action.get("status"):
            # 模拟 API 错误响应（例如 500 / 429）
            self._send_json(
                {"error": {"message": action.get("error", "fake error")}},
                status=int(action["status"]),
            )
            return
        message = {"role": "assistant", "content": action.get("content", "")}
        if action.get("reasoning"):
            message["reasoning_content"] = action["reasoning"]
        finish_reason = "stop"
        if tool:
            name = tool["name"]
            arguments = json.dumps(tool.get("args", {}), ensure_ascii=False)
            message["tool_calls"] = [
                {
                    "id": "call_%d" % (index + 1),
                    "type": "function",
                    "function": {"name": name, "arguments": arguments},
                }
            ]
            finish_reason = "tool_calls"
        usage = action.get("usage") or {
            "prompt_tokens": 100 + index,
            "completion_tokens": 20,
            "total_tokens": 120 + index,
            "prompt_cache_hit_tokens": 0,
            "prompt_cache_miss_tokens": 100 + index,
        }
        response = {
            "id": "chatcmpl-fake-%d" % (index + 1),
            "object": "chat.completion",
            "created": 1700000000 + index,
            "model": "deepseek-flash",
            "choices": [
                {
                    "index": 0,
                    "message": message,
                    "finish_reason": finish_reason,
                    "logprobs": None,
                }
            ],
            "usage": usage,
            "system_fingerprint": "fake",
        }
        if payload.get("stream"):
            self._send_sse(self._stream_chunks(index, action, message, finish_reason, usage))
            return
        self._send_json(response)

    def _stream_chunks(self, index, action, message, finish_reason, usage):
        """把一条完整响应拆成 OpenAI 风格的 SSE delta 序列。"""
        base = {
            "id": "chatcmpl-fake-%d" % (index + 1),
            "object": "chat.completion.chunk",
            "created": 1700000000 + index,
            "model": "deepseek-flash",
        }
        chunks = []

        def choice(delta, reason=None):
            item = dict(base)
            item["choices"] = [{"index": 0, "delta": delta, "finish_reason": reason}]
            return item

        if message.get("reasoning_content"):
            chunks.append(choice({"role": "assistant", "reasoning_content": message["reasoning_content"]}))
        if message.get("content"):
            chunks.append(choice({"role": "assistant", "content": message["content"]}))
        for call in message.get("tool_calls") or []:
            function = call["function"]
            chunks.append(choice({"tool_calls": [{
                "index": 0, "id": call["id"], "type": "function",
                "function": {"name": function["name"], "arguments": ""},
            }]}))
            arguments = function["arguments"]
            half = max(1, len(arguments) // 2)
            chunks.append(choice({"tool_calls": [{
                "index": 0, "function": {"arguments": arguments[:half]},
            }]}))
            chunks.append(choice({"tool_calls": [{
                "index": 0, "function": {"arguments": arguments[half:]},
            }]}))
        chunks.append(choice({}, finish_reason))
        tail = dict(base)
        tail["choices"] = []
        tail["usage"] = usage
        chunks.append(tail)
        return chunks

    def _send_sse(self, chunks):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            for chunk in chunks:
                line = "data: %s\n\n" % json.dumps(chunk, ensure_ascii=False)
                self.wfile.write(line.encode("utf-8"))
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except OSError:
            pass
        self.close_connection = True


DEFAULT_BALANCE = {
    "is_available": True,
    "balance_infos": [
        {
            "currency": "CNY",
            "total_balance": "110.00",
            "granted_balance": "10.00",
            "topped_up_balance": "100.00",
        }
    ],
}


class FakeDeepSeekServer:
    def __init__(self, actions, balance=None):
        self.actions = list(actions)
        self.requests = []
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _FakeHandler)
        self.httpd.actions = self.actions
        self.httpd.requests = self.requests
        self.httpd.balance = balance if balance is not None else dict(DEFAULT_BALANCE)
        self.httpd.balance_requests = []
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def balance_requests(self):
        return self.httpd.balance_requests

    @property
    def base_url(self):
        host, port = self.httpd.server_address
        return "http://%s:%d" % (host, port)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)
        return False


def minimal_app_actions():
    """一组能通过内置校验的最小应用工具调用。"""
    html = """<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>测试应用</title>
  <link rel="stylesheet" href="styles.css">
  <link rel="manifest" href="manifest.webmanifest">
</head>
<body>
  <main>
    <h1>测试应用</h1>
    <p id="hint">还没有记录。</p>
    <button id="go" type="button">添加一条</button>
  </main>
  <script src="app.js" defer></script>
</body>
</html>
"""
    css = """body{margin:0;padding:24px;font-family:sans-serif;background:#f8fafc;color:#0f172a}
main{max-width:420px;margin:auto}h1{font-size:24px}button{min-height:44px;padding:0 18px}
"""
    js = """(function(){
  "use strict";
  var count = parseInt(localStorage.getItem("demo.count") || "0", 10);
  function render(){ document.getElementById("hint").textContent = count ? "共有 " + count + " 条记录。" : "还没有记录。"; }
  document.getElementById("go").addEventListener("click", function(){
    count += 1;
    localStorage.setItem("demo.count", String(count));
    render();
  });
  render();
})();
"""
    readme = "# 测试应用\n\n一个用于 AppForge 集成测试的最小离线应用。点击按钮会累加计数，数据保存在 localStorage。\n"
    manifest = """{
  "name": "测试应用",
  "short_name": "测试",
  "start_url": "./",
  "display": "standalone",
  "background_color": "#F8FAFC",
  "theme_color": "#0F766E",
  "icons": [{"src": "icon.svg", "sizes": "any", "type": "image/svg+xml"}]
}
"""
    sw = """self.addEventListener("install", function(){ self.skipWaiting(); });
self.addEventListener("fetch", function(event){ event.respondWith(fetch(event.request).catch(function(){ return caches.match(event.request); })); });
"""
    icon = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="#0F766E"/><path d="M35 10 18 36h12l-2 18 17-26H33l2-18Z" fill="#fff"/></svg>\n"""
    meta = {
        "title": "测试应用",
        "slug": "test-app",
        "description": "AppForge 集成测试应用",
        "target": "web",
        "package": "com.appforge.testapp",
        "version": "1.0.0",
        "theme_color": "#0F766E",
        "background_color": "#F8FAFC",
        "entry": "index.html",
        "icon": "icon.svg",
    }
    return [
        {"tool": {"name": "write_file", "args": {"path": "app.json", "content": json.dumps(meta, ensure_ascii=False, indent=2)}}},
        {"tool": {"name": "write_file", "args": {"path": "index.html", "content": html}}},
        {"tool": {"name": "write_file", "args": {"path": "styles.css", "content": css}}},
        {"tool": {"name": "write_file", "args": {"path": "app.js", "content": js}}},
        {"tool": {"name": "write_file", "args": {"path": "manifest.webmanifest", "content": manifest}}},
        {"tool": {"name": "write_file", "args": {"path": "sw.js", "content": sw}}},
        {"tool": {"name": "write_file", "args": {"path": "icon.svg", "content": icon}}},
        {"tool": {"name": "write_file", "args": {"path": "README.md", "content": readme}}},
        {"tool": {"name": "validate_project", "args": {}}},
        {"tool": {"name": "finish", "args": {"summary": "测试应用已完成：可以点击按钮累加计数，数据保存在 localStorage。"}}},
    ]
