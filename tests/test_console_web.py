import json
import os
import socket
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from chxhx import console as webconsole
from chxhx import lan, wsproto
from chxhx.config import Config
from chxhx.ui import Console
from tests.fake_server import FakeDeepSeekServer
from tests.support import cleanup, make_temp


def free_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def request(method, url, body=None, raw=None):
    if raw is not None:
        data = raw
    elif body is not None:
        data = json.dumps(body).encode("utf-8")
    else:
        data = None
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            payload = resp.read()
            status = resp.status
            headers = dict(resp.headers)
    except urllib.error.HTTPError as exc:
        payload = exc.read()
        status = exc.code
        headers = dict(exc.headers or {})
        exc.close()
    try:
        parsed = json.loads(payload.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        parsed = payload
    return status, parsed, headers


class PhoneHarness:
    """在测试里起一个手机端 LanServer（权威源）。"""

    def __init__(self, workspace, state_dir, actions, port=None):
        self.actions = actions
        self.workspace = workspace
        self.state_dir = state_dir
        self.port = port or free_port()
        self.fake = None
        self.server = None
        self.httpd = None
        self.thread = None

    def start(self):
        self.fake = FakeDeepSeekServer(self.actions)
        self.fake.thread.start()
        cfg = Config(
            api_key="sk-test", base_url=self.fake.base_url, max_steps=6,
            auto_snapshot=False, auto_verify=False, auto_apk=False,
        )
        self.server = lan.LanServer(
            cfg, self.workspace, host="127.0.0.1", port=self.port,
            console=Console(color=False), state_dir=self.state_dir,
        )
        self.httpd = lan.build_server(self.server)
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True,
        )
        self.thread.start()
        self.server.start()
        return self

    def stop(self):
        if self.server is not None:
            self.server.stop()
            self.server = None
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
        if self.fake is not None:
            self.fake.httpd.shutdown()
            self.fake.httpd.server_close()
            self.fake = None


class WebConsoleTestBase(unittest.TestCase):
    actions = [{"content": "好的", "tool": {"name": "finish", "args": {"summary": "web 测试完成"}}}]

    def setUp(self):
        self.tmp = make_temp("chxhx-web-")
        self.env = mock.patch.dict(os.environ, {
            "CHXHX_HOME": str(self.tmp / "home"),
            "CHXHX_MATERIALS": str(self.tmp / "materials"),
            "CHXHX_WORKSPACE": str(self.tmp / "home" / "workspace"),
        }, clear=False)
        self.env.start()
        self.ws = self.tmp / "home" / "workspace" / "proj"
        self.ws.mkdir(parents=True)
        (self.ws / "a.txt").write_text("hello\n", encoding="utf-8")
        self.phone = PhoneHarness(self.ws, self.tmp / "lan", self.actions)
        self.phone_port = None
        self.httpd = None
        self.bridge = None
        self.web_port = free_port()
        self.web_base = None

    def tearDown(self):
        self._stop_web()
        if self.phone_port is not None:
            self.phone.stop()
        self.env.stop()
        cleanup(self.tmp)

    def _start_phone(self):
        self.phone.port = free_port()
        self.phone_port = self.phone.port
        self.phone.start()
        return self.phone

    def _start_web(self, code=None):
        self.httpd, self.bridge = webconsole.build_server(
            "127.0.0.1:%d" % self.phone_port, port=self.web_port, host="127.0.0.1", code=code or "",
        )
        self.bridge.start()
        self.web_base = "http://127.0.0.1:%d" % self.web_port
        threading.Thread(
            target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True,
        ).start()
        return self.bridge

    def _stop_web(self):
        if self.bridge is not None:
            self.bridge.stop()
            self.bridge = None
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None

    def _pair(self):
        status, data, _ = request("POST", self.web_base + "/api/pair", {"code": self.phone.server.pair_code})
        self.assertEqual(status, 200, data)
        return data

    def wait_for(self, predicate, timeout=10.0, message="条件未满足"):
        deadline = time.time() + timeout
        while time.time() < deadline:
            value = predicate()
            if value:
                return value
            time.sleep(0.1)
        self.fail(message)


class WebUiTests(WebConsoleTestBase):
    def test_ui_assets_served(self):
        self._start_phone()
        self._start_web()
        status, body, headers = request("GET", self.web_base + "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        self.assertIn("ChxHx 控制台", body.decode("utf-8"))
        status, body, headers = request("GET", self.web_base + "/assets/app.js")
        self.assertEqual(status, 200)
        self.assertIn("application/javascript", headers.get("Content-Type", ""))
        self.assertIn("WebSocket", body.decode("utf-8"))
        status, _body, headers = request("GET", self.web_base + "/assets/styles.css")
        self.assertEqual(status, 200)
        self.assertIn("text/css", headers.get("Content-Type", ""))

    def test_unknown_path_404(self):
        self._start_phone()
        self._start_web()
        status, data, _ = request("GET", self.web_base + "/api/bogus")
        self.assertEqual(status, 404)
        self.assertFalse(data["ok"])

    def test_proxy_paths_are_matched_strictly(self):
        self.assertTrue(webconsole._proxy_allowed("/api/state"))
        self.assertTrue(webconsole._proxy_allowed("/api/tasks"))
        self.assertTrue(webconsole._proxy_allowed("/api/tasks/t-1"))
        self.assertTrue(webconsole._proxy_allowed("/api/files"))
        self.assertFalse(webconsole._proxy_allowed("/api/tasksfoo"))
        self.assertFalse(webconsole._proxy_allowed("/api/state2"))
        self.assertFalse(webconsole._proxy_allowed("/api/bogus"))


class WebPairingTests(WebConsoleTestBase):
    def test_unpaired_state_is_401(self):
        self._start_phone()
        self._start_web()
        status, data, _ = request("GET", self.web_base + "/api/info")
        self.assertEqual(status, 200)
        self.assertFalse(data["paired"])
        status, data, _ = request("GET", self.web_base + "/api/state")
        self.assertEqual(status, 401)
        self.assertIn("配对", data["error"])

    def test_wrong_code_reports_error(self):
        self._start_phone()
        self._start_web()
        status, data, _ = request("POST", self.web_base + "/api/pair", {"code": "WRONG1"})
        self.assertEqual(status, 502)
        self.assertIn("配对码", data["error"])
        self.assertFalse(self.bridge.token)

    def test_pair_then_proxy(self):
        self._start_phone()
        self._start_web()
        self._pair()
        status, data, _ = request("GET", self.web_base + "/api/info")
        self.assertTrue(data["paired"])
        status, data, _ = request("GET", self.web_base + "/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(data["workspace"], str(self.ws))
        self.assertEqual(data["tasks"], [])

    def test_pair_with_code_flag_connects_automatically(self):
        self._start_phone()
        self._start_web(code=self.phone.server.pair_code)
        self.wait_for(lambda: self.bridge.status == "online", message="自动配对后没有连上手机端")
        self.assertTrue(self.bridge.token)


class WebBridgeTests(WebConsoleTestBase):
    def test_ws_forwards_phone_events(self):
        self._start_phone()
        self._start_web()
        self._pair()
        self.wait_for(lambda: self.bridge.status == "online")
        events = []
        ws = wsproto.connect("ws://127.0.0.1:%d/api/events" % self.web_port, timeout=5)

        def reader():
            while True:
                try:
                    text = ws.recv_text(timeout=0.5)
                except socket.timeout:
                    continue
                except Exception:
                    break
                if text is None:
                    break
                events.append(json.loads(text))

        threading.Thread(target=reader, daemon=True).start()
        self.wait_for(lambda: any(e.get("type") == "bridge" for e in events), message="没收到桥接状态")

        status, data, _ = request("POST", self.web_base + "/api/tasks", {"prompt": "web 发起的任务"})
        self.assertEqual(status, 200)
        task_id = data["task"]["id"]
        self.wait_for(
            lambda: any(e.get("type") == "log" for e in events) and any(
                e.get("type") == "task" and e.get("task", {}).get("id") == task_id for e in events
            ),
            message="手机端的任务/日志事件没有回显到 Web 端",
        )
        ws.close()

    def test_task_lifecycle_through_web(self):
        self._start_phone()
        self._start_web()
        self._pair()
        status, data, _ = request("POST", self.web_base + "/api/tasks", {"prompt": "任务", "mode": "code"})
        self.assertEqual(status, 200)
        task_id = data["task"]["id"]

        def detail():
            _code, payload, _ = request("GET", self.web_base + "/api/tasks/" + task_id)
            task = payload.get("task") or {}
            return task if task.get("status") == "done" else None

        task = self.wait_for(detail, message="任务没有完成")
        self.assertEqual(task["summary"], "web 测试完成")
        self.assertTrue(any("任务完成" in entry["text"] for entry in task["logs"]))

    def test_files_upload_download_and_conflict(self):
        self._start_phone()
        self._start_web()
        self._pair()
        status, data, _ = request("GET", self.web_base + "/api/files")
        self.assertEqual(status, 200)
        self.assertEqual([e["name"] for e in data["entries"]], ["a.txt"])

        status, data, _ = request("GET", self.web_base + "/api/file?path=a.txt")
        self.assertEqual(data["content"], "hello\n")
        sha = data["sha256"]

        status, body, headers = request("GET", self.web_base + "/api/download?path=a.txt")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"hello\n")

        status, data, _ = request(
            "POST", self.web_base + "/api/upload?path=b.txt", raw=b"uploaded\n",
        )
        self.assertEqual(status, 200)
        self.assertEqual((self.ws / "b.txt").read_text(encoding="utf-8"), "uploaded\n")

        status, data, _ = request(
            "POST", self.web_base + "/api/upload?path=a.txt&base_sha256=" + sha, raw=b"v2\n",
        )
        self.assertEqual(status, 200)

        status, data, _ = request(
            "POST", self.web_base + "/api/upload?path=a.txt&base_sha256=" + sha, raw=b"stale\n",
        )
        self.assertEqual(status, 409)
        self.assertIn("手机端被修改", data["error"])
        self.assertEqual((self.ws / "a.txt").read_text(encoding="utf-8"), "v2\n")

    def test_phone_offline_returns_502_then_reconnects(self):
        self._start_phone()
        self._start_web()
        self._pair()
        self.wait_for(lambda: self.bridge.status == "online")
        token = self.bridge.token

        # 手机端掉线：请求转发要给出明确错误，桥接状态变成 offline
        self.phone.stop()
        self.phone_port = self.phone.port  # 保持在同一个端口重启
        self.wait_for(lambda: self.bridge.status == "offline", message="手机端掉线后状态没有变成 offline")
        self.assertIn("离线", self.bridge.error)
        status, data, _ = request("GET", self.web_base + "/api/state")
        self.assertEqual(status, 502)
        self.assertIn("手机端", data["error"])

        # 手机端恢复（同端口同 state_dir，token 不变）→ 自动重连
        self.phone = PhoneHarness(self.ws, self.tmp / "lan", self.actions, port=self.phone_port)
        self.phone.start()
        self.wait_for(lambda: self.bridge.status == "online", timeout=15, message="手机端恢复后没有自动重连")
        self.assertEqual(self.bridge.token, token)
        status, data, _ = request("GET", self.web_base + "/api/state")
        self.assertEqual(status, 200)


class WebCliTests(WebConsoleTestBase):
    def test_web_requires_phone(self):
        from chxhx.cli import main

        import io as _io

        out = _io.StringIO()
        with mock.patch("builtins.input", side_effect=EOFError), mock.patch("sys.stdout", out):
            code = main(["web", "--no-open"])
        self.assertEqual(code, 2)
        self.assertIn("--phone", out.getvalue())


if __name__ == "__main__":
    unittest.main()
