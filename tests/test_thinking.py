import contextlib
import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from chxhx.api import DeepSeekClient, thinking_payload
from chxhx.cli import main
from chxhx.config import Config, THINKING_LEVELS, normalize_thinking, thinking_label
from tests.fake_server import FakeDeepSeekServer
from tests.support import cleanup, make_temp


class ThinkingConfigTests(unittest.TestCase):
    def test_default_is_high(self):
        cfg = Config()
        self.assertEqual(cfg.thinking, "high")
        self.assertEqual(THINKING_LEVELS, ("off", "low", "high", "max"))

    def test_normalize_aliases(self):
        self.assertEqual(normalize_thinking(True), "high")
        self.assertEqual(normalize_thinking(False), "off")
        self.assertEqual(normalize_thinking("off"), "off")
        self.assertEqual(normalize_thinking("LOW"), "low")
        self.assertEqual(normalize_thinking("medium"), "high")
        self.assertEqual(normalize_thinking("max"), "max")
        self.assertEqual(normalize_thinking("最高"), "max")
        self.assertEqual(normalize_thinking("关闭"), "off")
        # 不认识的值回退默认
        self.assertEqual(normalize_thinking("nonsense"), "high")
        self.assertEqual(normalize_thinking("nonsense", "low"), "low")

    def test_config_accepts_legacy_bool(self):
        self.assertEqual(Config(thinking=True).thinking, "high")
        self.assertEqual(Config(thinking=False).thinking, "off")
        self.assertEqual(Config(thinking="max").thinking, "max")

    def test_labels(self):
        for level in THINKING_LEVELS:
            self.assertIn(level.capitalize(), thinking_label(level))


class ThinkingPayloadTests(unittest.TestCase):
    def test_off_disables_thinking(self):
        self.assertEqual(thinking_payload("off"), {"type": "disabled"})

    def test_levels_send_effort(self):
        for level in ("low", "high", "max"):
            payload = thinking_payload(level)
            self.assertEqual(payload["type"], "enabled")
            self.assertEqual(payload["effort"], level)

    def test_request_payload_matches_config(self):
        server = FakeDeepSeekServer([{"content": "ok"}])
        with server:
            for level in ("off", "low", "high", "max"):
                client = DeepSeekClient("sk-test", server.base_url, thinking=level, timeout=10)
                client.chat([{"role": "user", "content": "hi"}], stream=False)
                sent = server.requests[-1]["thinking"]
                self.assertEqual(sent, thinking_payload(level), level)


class ThinkingCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp("chxhx-think-")
        self.env = mock.patch.dict(os.environ, {
            "CHXHX_HOME": str(self.tmp / "home"),
            "CHXHX_MATERIALS": str(self.tmp / "materials"),
            "CHXHX_WORKSPACE": str(self.tmp / "home" / "workspace"),
        }, clear=False)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        cleanup(self.tmp)

    def _config(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(["config", *args])
        self.assertEqual(code, 0, out.getvalue())
        from chxhx.config import load_config

        return load_config().to_dict()

    def test_config_sets_level(self):
        data = self._config("--thinking", "max")
        self.assertEqual(data["thinking"], "max")
        self.assertEqual(self._config("--no-thinking")["thinking"], "off")
        self.assertEqual(self._config("--thinking", "low")["thinking"], "low")

    def test_config_rejects_unknown_level(self):
        with self.assertRaises(SystemExit):
            with contextlib.redirect_stderr(io.StringIO()):
                main(["config", "--thinking", "turbo"])

    def test_setup_accepts_level(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main([
                "setup", "--api-key", "sk-test", "--base-url", "http://127.0.0.1:9",
                "--model", "deepseek-flash", "--thinking", "low", "--no-test",
            ])
        self.assertEqual(code, 0, out.getvalue())
        self.assertEqual(self._config()["thinking"], "low")

    def test_think_flag_on_do_overrides(self):
        ws = self.tmp / "home" / "workspace" / "t"
        ws.mkdir(parents=True)
        server = FakeDeepSeekServer([{"tool": {"name": "finish", "args": {"summary": "ok"}}}])
        with server:
            with mock.patch.dict(os.environ, {
                "DEEPSEEK_API_KEY": "sk-test",
                "DEEPSEEK_BASE_URL": server.base_url,
            }, clear=False):
                with contextlib.redirect_stdout(io.StringIO()):
                    code = main(["do", "随便做点什么", "--workspace", str(ws), "--think", "max", "--yes"])
        self.assertEqual(code, 0)
        self.assertEqual(server.requests[0]["thinking"], {"type": "enabled", "effort": "max"})
        # 只影响本次运行，不改磁盘配置
        self.assertEqual(self._config()["thinking"], "high")


if __name__ == "__main__":
    unittest.main()
