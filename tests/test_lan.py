import contextlib
import io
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

from chxhx import lan, wsproto
from chxhx.cli import main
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


def http(method, url, body=None, token=None, raw=None):
    data = raw if raw is not None else (json.dumps(body).encode("utf-8") if body is not None else None)
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header(lan.TOKEN_HEADER, token)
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


class LanTestBase(unittest.TestCase):
    actions = [{"content": "好", "tool": {"name": "finish", "args": {"summary": "lan 测试完成"}}}]

    def setUp(self):
        self.tmp = make_temp("chxhx-lan-")
        self.env = mock.patch.dict(os.environ, {
            "CHXHX_HOME": str(self.tmp / "home"),
            "CHXHX_MATERIALS": str(self.tmp / "materials"),
            "CHXHX_WORKSPACE": str(self.tmp / "home" / "workspace"),
        }, clear=False)
        self.env.start()
        self.ws = self.tmp / "home" / "workspace" / "proj"
        self.ws.mkdir(parents=True)
        (self.ws / "a.txt").write_text("hello\n", encoding="utf-8")
        self.state_dir = self.tmp / "lan-state"
        self.fake = None
        self.phone = None
        self.httpd = None
        self.thread = None

    def tearDown(self):
        self._stop_phone()
        if self.fake is not None:
            self.fake.httpd.shutdown()
            self.fake.httpd.server_close()
        self.env.stop()
        cleanup(self.tmp)

    def _start_phone(self, actions=None):
        actions = actions or self.actions
        self.fake = FakeDeepSeekServer(actions)
        self.fake.thread.start()
        cfg = Config(
            api_key="sk-test", base_url=self.fake.base_url, max_steps=6,
            auto_snapshot=False, auto_verify=False, auto_apk=False,
        )
        self.port = free_port()
        self.phone = lan.LanServer(
            cfg, self.ws, host="127.0.0.1", port=self.port,
            console=Console(color=False), state_dir=self.state_dir,
        )
        self.phone.question_timeout = 10
        self.httpd = lan.build_server(self.phone)
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        self.thread.start()
        self.base = "http://127.0.0.1:%d" % self.port
        self.phone.start()
        return self.phone

    def _stop_phone(self):
        if self.phone is not None:
            self.phone.stop()
            self.phone = None
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
        self.thread = None

    def wait_status(self, task_id, statuses=("done", "failed"), timeout=15.0):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            _code, data, _headers = http("GET", self.base + "/api/tasks/" + task_id, token=self.phone.token)
            last = data.get("task") if isinstance(data, dict) else None
            if last and last.get("status") in statuses:
                return last
            time.sleep(0.1)
        self.fail("任务没有在 %ss 内进入 %s：%s" % (timeout, statuses, last))


class LanCredentialTests(LanTestBase):
    def test_pair_and_auth(self):
        self._start_phone()
        status, data, _ = http("GET", self.base + "/api/info")
        self.assertEqual(status, 200)
        self.assertTrue(data["need_code"])
        self.assertFalse(data["paired"])

        status, data, _ = http("GET", self.base + "/api/state")
        self.assertEqual(status, 401)
        self.assertIn("未配对", data["error"])

        status, data, _ = http("POST", self.base + "/api/pair", {"code": "ZZZZZZ"})
        self.assertEqual(status, 403)

        status, data, _ = http("POST", self.base + "/api/pair", {"code": self.phone.pair_code.lower()})
        self.assertEqual(status, 200)
        token = data["token"]
        self.assertEqual(token, self.phone.token)

        status, data, _ = http("GET", self.base + "/api/state", token=token)
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["workspace"], str(self.ws))

    def test_rotate_code_invalidates_old_one(self):
        self._start_phone()
        old = self.phone.pair_code
        new = self.phone.rotate_code()
        self.assertNotEqual(old, new)
        self.assertFalse(self.phone.check_code(old))
        status, _data, _ = http("POST", self.base + "/api/pair", {"code": old})
        self.assertEqual(status, 403)
        status, _data, _ = http("POST", self.base + "/api/pair", {"code": new})
        self.assertEqual(status, 200)

    def test_state_file_is_private(self):
        self._start_phone()
        path = self.state_dir / "state.json"
        self.assertTrue(path.exists())
        # 共享存储（FUSE）上 chmod 可能不生效，只断言没有给其他人可读权限
        mode = path.stat().st_mode & 0o777
        self.assertEqual(mode & 0o007, 0)

    def test_index_page(self):
        self._start_phone()
        status, body, headers = http("GET", self.base + "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        self.assertIn("手机端", body.decode("utf-8"))


class LanTaskTests(LanTestBase):
    def test_task_runs_and_logs(self):
        self._start_phone()
        events = []
        ws = wsproto.connect(
            "ws://127.0.0.1:%d/api/ws" % self.port, headers={lan.TOKEN_HEADER: self.phone.token}, timeout=5,
        )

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
        time.sleep(0.3)
        self.assertTrue(any(e.get("type") == "hello" for e in events))

        status, data, _ = http("POST", self.base + "/api/tasks", {"prompt": "做个任务", "mode": "code"},
                               token=self.phone.token)
        self.assertEqual(status, 200)
        task_id = data["task"]["id"]
        detail = self.wait_status(task_id)
        self.assertEqual(detail["status"], "done")
        self.assertEqual(detail["summary"], "lan 测试完成")
        self.assertTrue(any("任务完成" in entry["text"] for entry in detail["logs"]))

        kinds = {event.get("type") for event in events}
        self.assertIn("task", kinds)
        self.assertIn("log", kinds)
        ws.close()

    def test_submit_rejects_empty_prompt(self):
        self._start_phone()
        status, data, _ = http("POST", self.base + "/api/tasks", {"prompt": "   "}, token=self.phone.token)
        self.assertEqual(status, 400)
        self.assertIn("prompt", data["error"])

    def test_cancel_queued_task(self):
        self._start_phone()
        self._stop_worker_only()
        status, data, _ = http("POST", self.base + "/api/tasks", {"prompt": "排队任务"}, token=self.phone.token)
        task_id = data["task"]["id"]
        self.assertEqual(data["task"]["status"], "queued")
        status, data, _ = http("POST", self.base + "/api/tasks/%s/cancel" % task_id, {}, token=self.phone.token)
        self.assertEqual(status, 200)
        _code, detail, _ = http("GET", self.base + "/api/tasks/" + task_id, token=self.phone.token)
        self.assertEqual(detail["task"]["status"], "cancelled")
        # 取消不存在的任务
        status, _data, _ = http("POST", self.base + "/api/tasks/nope/cancel", {}, token=self.phone.token)
        self.assertEqual(status, 404)

    def _stop_worker_only(self):
        """让 worker 不消费队列：直接把队列标志设为停止后的新队列状态。"""
        self.phone._stop.set()
        if self.phone._worker is not None:
            self.phone._worker.join(timeout=2.0)
        self.phone._worker = None
        self.phone._stop.clear()

    def test_reload_marks_interrupted_task_failed(self):
        self._start_phone()
        self._stop_worker_only()
        http("POST", self.base + "/api/tasks", {"prompt": "会被中断"}, token=self.phone.token)
        self._stop_phone()
        reloaded = lan.LanServer(
            Config(api_key="sk-test"), self.ws, host="127.0.0.1", port=free_port(),
            console=Console(color=False), state_dir=self.state_dir,
        )
        tasks = reloaded.list_tasks()
        self.assertEqual(tasks[0]["status"], "failed")
        self.assertIn("中断", tasks[0]["error"])


class LanQuestionTests(LanTestBase):
    actions = [
        {"reasoning": "先问一下。", "tool": {"name": "ask_question", "args": {"questions": [
            {"id": "q1", "question": "用哪个名字？", "options": ["alpha", "beta"], "multi": False}]}}},
        {"content": "按你的选择来。", "tool": {"name": "finish", "args": {"summary": "已按选择完成"}}},
    ]

    def test_question_is_answered_over_http(self):
        self._start_phone()
        _status, data, _ = http("POST", self.base + "/api/tasks", {"prompt": "起个名"}, token=self.phone.token)
        task_id = data["task"]["id"]
        qid = None
        deadline = time.time() + 10
        while time.time() < deadline and qid is None:
            _code, detail, _ = http("GET", self.base + "/api/tasks/" + task_id, token=self.phone.token)
            for item in detail["task"].get("questions") or []:
                if item.get("status") == "pending":
                    qid = item["id"]
            time.sleep(0.1)
        self.assertIsNotNone(qid, "没有收到提问事件")
        status, _data, _ = http(
            "POST", self.base + "/api/questions/" + qid, {"answers": {"q1": ["beta"]}}, token=self.phone.token
        )
        self.assertEqual(status, 200)
        detail = self.wait_status(task_id)
        self.assertEqual(detail["status"], "done")
        self.assertEqual(detail["questions"][0]["status"], "answered")
        self.assertEqual(detail["questions"][0]["answer"], {"q1": ["beta"]})

    def test_answer_unknown_question_404(self):
        self._start_phone()
        status, _data, _ = http("POST", self.base + "/api/questions/nope", {"answers": {}}, token=self.phone.token)
        self.assertEqual(status, 404)

    def test_question_timeout_continues_with_defaults(self):
        self._start_phone()
        self.phone.question_timeout = 0.3
        _status, data, _ = http("POST", self.base + "/api/tasks", {"prompt": "起个名"}, token=self.phone.token)
        task_id = data["task"]["id"]
        detail = self.wait_status(task_id)
        self.assertEqual(detail["status"], "done")
        self.assertTrue(any("按默认继续" in entry["text"] for entry in detail["logs"]))


class LanFileTests(LanTestBase):
    def setUp(self):
        super().setUp()
        self._start_phone()

    def test_list_and_read(self):
        status, data, _ = http("GET", self.base + "/api/files", token=self.phone.token)
        self.assertEqual(status, 200)
        self.assertEqual([entry["name"] for entry in data["entries"]], ["a.txt"])

        status, data, _ = http("GET", self.base + "/api/file?path=a.txt", token=self.phone.token)
        self.assertEqual(status, 200)
        self.assertEqual(data["content"], "hello\n")
        self.assertFalse(data["binary"])

        status, body, headers = http("GET", self.base + "/api/file?path=a.txt&raw=1", token=self.phone.token)
        self.assertEqual(status, 200)
        self.assertEqual(body, b"hello\n")
        self.assertIn("X-ChxHx-Sha256", headers)

    def test_upload_and_conflict(self):
        status, data, _ = http(
            "POST", self.base + "/api/file?path=b.txt", token=self.phone.token, raw=b"new file\n",
        )
        self.assertEqual(status, 200)
        self.assertEqual((self.ws / "b.txt").read_text(encoding="utf-8"), "new file\n")
        sha = data["sha256"]

        # 版本号一致 → 覆盖成功
        status, data, _ = http(
            "POST", self.base + "/api/file?path=b.txt&base_sha256=" + sha,
            token=self.phone.token, raw=b"v2\n",
        )
        self.assertEqual(status, 200)

        # 版本号过期 → 409，且不覆盖手机端内容
        status, data, _ = http(
            "POST", self.base + "/api/file?path=b.txt&base_sha256=" + sha,
            token=self.phone.token, raw=b"stale\n",
        )
        self.assertEqual(status, 409)
        self.assertIn("手机端被修改", data["error"])
        self.assertEqual(data["sha256"], self.phone.fs_read("b.txt")["sha256"])
        self.assertEqual((self.ws / "b.txt").read_text(encoding="utf-8"), "v2\n")

    def test_path_traversal_and_git_blocked(self):
        status, _data, _ = http("GET", self.base + "/api/file?path=../secret.txt", token=self.phone.token)
        self.assertEqual(status, 403)
        status, _data, _ = http("GET", self.base + "/api/file?path=/etc/passwd", token=self.phone.token)
        self.assertEqual(status, 403)
        (self.ws / ".git").mkdir()
        (self.ws / ".git" / "config").write_text("[core]\n", encoding="utf-8")
        status, _data, _ = http("GET", self.base + "/api/file?path=.git/config", token=self.phone.token)
        self.assertEqual(status, 403)

    def test_missing_file_404(self):
        status, data, _ = http("GET", self.base + "/api/file?path=nope.txt", token=self.phone.token)
        self.assertEqual(status, 404)
        self.assertIn("不存在", data["error"])

    def test_upload_requires_token(self):
        status, _data, _ = http("POST", self.base + "/api/file?path=x.txt", raw=b"x")
        self.assertEqual(status, 401)


class _RecorderConsole:
    """记录手机终端输出的假 Console：验证电脑发起的任务会在手机上实时回显。"""

    def __init__(self):
        self.lines = []

    def write(self, text="", end="\n", err=False):
        self.lines.append(str(text))

    def print(self, text="", end="\n"):
        self.lines.append(str(text))

    def info(self, text):
        self.lines.append(str(text))

    def ok(self, text):
        self.lines.append(str(text))

    def warn(self, text):
        self.lines.append(str(text))

    def error(self, text):
        self.lines.append(str(text))

    def step(self, text):
        self.lines.append(str(text))

    def detail(self, text, indent=2):
        self.lines.append(" " * int(indent) + str(text))

    @property
    def text(self):
        return "\n".join(self.lines)


class LanPhoneEchoTests(LanTestBase):
    def test_pc_task_echoes_to_phone_terminal(self):
        phone = self._start_phone()
        recorder = _RecorderConsole()
        phone.console = recorder
        status, data, _ = http("POST", self.base + "/api/tasks", {"prompt": "电脑发起的任务"}, token=phone.token)
        self.assertEqual(status, 200)
        task = self.wait_status(data["task"]["id"])
        self.assertEqual(task["status"], "done")
        text = recorder.text
        self.assertIn("任务已入队", text)
        self.assertIn("开始执行任务", text)
        self.assertIn("任务结束", text)
        self.assertIn("电脑发起的任务", text)

    def test_cancel_echoes_to_phone_terminal(self):
        phone = self._start_phone()
        phone.stop()  # 停掉工作线程，让任务留在队列里，取消路径稳定
        recorder = _RecorderConsole()
        phone.console = recorder
        task = phone.submit("排队中的任务")
        self.assertTrue(phone.cancel(task["id"]))
        self.assertIn("用户取消（排队中）", recorder.text)


class LanCliTests(LanTestBase):
    def test_show_code_and_new_code(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(["lan", "--show-code", "--workspace", str(self.ws)])
        self.assertEqual(code, 0)
        first = out.getvalue().strip()
        self.assertEqual(len(first), 6)

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(["lan", "--new-code", "--workspace", str(self.ws)])
        self.assertEqual(code, 0)
        self.assertIn("新的配对码", out.getvalue())
        self.assertNotIn(first, out.getvalue())


class LanWebConsoleDirectTests(LanTestBase):
    """手机端 chxhx lan 直接托管 Web 控制台：电脑浏览器同源远控，电脑不用装任何东西。"""

    def test_ui_assets_served_by_phone(self):
        self._start_phone()
        status, body, headers = http("GET", self.base + "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        html = body.decode("utf-8")
        self.assertIn("ChxHx 控制台", html)
        self.assertIn("/assets/app.js", html)
        self.assertIn("/assets/styles.css", html)
        self.assertNotIn("chxhx web --phone", html)

        status, body, headers = http("GET", self.base + "/assets/app.js")
        self.assertEqual(status, 200)
        self.assertIn("application/javascript", headers.get("Content-Type", ""))
        self.assertIn("WebSocket", body.decode("utf-8"))

        status, body, headers = http("GET", self.base + "/assets/styles.css")
        self.assertEqual(status, 200)
        self.assertIn("text/css", headers.get("Content-Type", ""))

        status, data, _ = http("GET", self.base + "/assets/nope.js")
        self.assertEqual(status, 404)
        self.assertFalse(data["ok"])

    def test_info_marks_direct_mode_and_pairing(self):
        phone = self._start_phone()
        status, data, _ = http("GET", self.base + "/api/info")
        self.assertEqual(status, 200)
        self.assertEqual(data["mode"], "direct")
        self.assertFalse(data["paired"])

        status, data, _ = http("POST", self.base + "/api/pair", {"code": phone.pair_code})
        self.assertEqual(status, 200)
        token = data["token"]
        # 浏览器把 token 放在查询串/请求头里去确认自己仍然配对
        status, data, _ = http("GET", self.base + "/api/info?token=" + token)
        self.assertTrue(data["paired"])
        status, data, _ = http("GET", self.base + "/api/info", token="bogus")
        self.assertFalse(data["paired"])

    def test_browser_ws_requires_token_and_pushes_events(self):
        phone = self._start_phone()
        with self.assertRaises(wsproto.WebSocketError):
            wsproto.connect("ws://127.0.0.1:%d/api/ws" % self.port, timeout=5)

        ws = wsproto.connect(
            "ws://127.0.0.1:%d/api/ws?token=%s" % (self.port, phone.token), timeout=5,
        )
        hello = ws.recv_json(timeout=5)
        self.assertEqual(hello["type"], "hello")
        self.assertIn("workspace", hello["server"])

        status, data, _ = http("POST", self.base + "/api/tasks", {"prompt": "浏览器发起的任务"}, token=phone.token)
        self.assertEqual(status, 200)
        task_id = data["task"]["id"]

        kinds = set()
        deadline = time.time() + 10
        while time.time() < deadline and "log" not in kinds:
            try:
                message = ws.recv_json(timeout=1)
            except socket.timeout:
                continue
            if message and message.get("type") in ("task", "log"):
                kinds.add(message["type"])
        self.assertIn("log", kinds, "浏览器直连 WebSocket 没收到日志事件")
        self.wait_status(task_id)
        ws.close()

    def test_idle_browser_ws_is_kept_alive(self):
        phone = self._start_phone()
        with mock.patch.object(lan, "WS_IDLE_PING", 0.3):
            ws = wsproto.connect(
                "ws://127.0.0.1:%d/api/ws?token=%s" % (self.port, phone.token), timeout=5,
            )
            self.assertEqual(ws.recv_json(timeout=5)["type"], "hello")
            time.sleep(1.2)  # 空闲超过若干个 ping 间隔，连接不能掉
            ws.send_json({"type": "ping"})
            got = None
            deadline = time.time() + 6
            while time.time() < deadline and got is None:
                try:
                    message = ws.recv_json(timeout=2)
                except socket.timeout:
                    continue
                if message and message.get("type") == "pong":
                    got = message
            self.assertIsNotNone(got, "空闲后 WebSocket 被服务端断开")
            ws.close()

    def test_download_with_query_token(self):
        phone = self._start_phone()
        status, body, headers = http(
            "GET", self.base + "/api/file?path=a.txt&raw=1&token=" + phone.token,
        )
        self.assertEqual(status, 200)
        self.assertEqual(body, b"hello\n")
        self.assertIn("X-ChxHx-Sha256", headers)


if __name__ == "__main__":
    unittest.main()
