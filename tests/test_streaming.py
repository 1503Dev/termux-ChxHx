import contextlib
import io
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from chxhx.agent import _format_metrics, run_agent
from chxhx.api import DeepSeekClient, cache_hit_rate
from chxhx.config import Config
from chxhx.ui import Console
from tests.fake_server import FakeDeepSeekServer
from tests.support import cleanup, make_temp


class CacheHitRateTests(unittest.TestCase):
    def test_rate_from_usage(self):
        usage = {"prompt_cache_hit_tokens": 75, "prompt_cache_miss_tokens": 25}
        self.assertAlmostEqual(cache_hit_rate(usage), 0.75)

    def test_no_cache_fields(self):
        self.assertIsNone(cache_hit_rate({"prompt_tokens": 10}))
        self.assertIsNone(cache_hit_rate({}))

    def test_metrics_line_shows_ping_and_cache(self):
        usage = {
            "completion_tokens": 40,
            "prompt_cache_hit_tokens": 60,
            "prompt_cache_miss_tokens": 40,
        }
        text = _format_metrics(2.0, usage, latency=0.25)
        self.assertIn("延迟 0.25s（ping）", text)
        self.assertIn("20.0 tok/s", text)
        self.assertIn("缓存命中 60%", text)

    def test_metrics_line_without_latency_stays_compatible(self):
        text = _format_metrics(1.0, {"completion_tokens": 10})
        self.assertIn("延迟 1.00s", text)
        self.assertNotIn("ping", text)


class StreamingChatTests(unittest.TestCase):
    def test_reasoning_and_content_are_streamed(self):
        server = FakeDeepSeekServer([{"reasoning": "先看目录。", "content": "完成。"}])
        deltas = []
        with server:
            client = DeepSeekClient(
                "sk-test", server.base_url, timeout=10,
                on_delta=lambda kind, text: deltas.append((kind, text)),
            )
            result = client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(result.content, "完成。")
        self.assertEqual(result.reasoning, "先看目录。")
        self.assertIn(("reasoning", "先看目录。"), deltas)
        self.assertIn(("content", "完成。"), deltas)
        self.assertGreater(result.latency, 0.0)
        self.assertGreaterEqual(result.elapsed, result.latency)

    def test_tool_call_arguments_are_reassembled(self):
        server = FakeDeepSeekServer([{"tool": {"name": "read_file", "args": {"path": "a/b/c.txt"}}}])
        with server:
            client = DeepSeekClient("sk-test", server.base_url, timeout=10)
            result = client.chat([{"role": "user", "content": "read"}])
        self.assertEqual(result.tool_calls[0]["function"]["name"], "read_file")
        self.assertIn('"a/b/c.txt"', result.tool_calls[0]["function"]["arguments"])
        self.assertEqual(result.finish_reason, "tool_calls")

    def test_usage_from_stream_final_chunk(self):
        usage = {
            "prompt_tokens": 200, "completion_tokens": 5, "total_tokens": 205,
            "prompt_cache_hit_tokens": 150, "prompt_cache_miss_tokens": 50,
        }
        server = FakeDeepSeekServer([{"content": "ok", "usage": usage}])
        with server:
            client = DeepSeekClient("sk-test", server.base_url, timeout=10)
            result = client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(result.usage["total_tokens"], 205)
        self.assertAlmostEqual(cache_hit_rate(result.usage), 0.75)

    def test_non_stream_mode_still_works(self):
        server = FakeDeepSeekServer([{"reasoning": "想想", "content": "ok"}])
        with server:
            client = DeepSeekClient("sk-test", server.base_url, timeout=10, stream=False, on_delta=None)
            result = client.chat([{"role": "user", "content": "hi"}])
            self.assertFalse(server.requests[0]["stream"])
        self.assertEqual(result.content, "ok")
        self.assertEqual(result.reasoning, "想想")


class AgentStreamingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp("chxhx-stream-")
        self.env = mock.patch.dict(os.environ, {
            "CHXHX_HOME": str(self.tmp / "home"),
            "CHXHX_MATERIALS": str(self.tmp / "materials"),
            "CHXHX_WORKSPACE": str(self.tmp / "home" / "workspace"),
        }, clear=False)
        self.env.start()
        self.ws = self.tmp / "home" / "workspace" / "proj"
        self.ws.mkdir(parents=True)

    def tearDown(self):
        self.env.stop()
        cleanup(self.tmp)

    def _run(self, actions):
        cfg = Config(api_key="sk-test", max_steps=6, auto_snapshot=False, auto_verify=False)
        out = io.StringIO()
        server = FakeDeepSeekServer(actions)
        with server:
            cfg.base_url = server.base_url
            with contextlib.redirect_stdout(out):
                result = run_agent(self.ws, "做一个任务", cfg, console=Console(color=False))
        return result, out.getvalue(), server

    def test_reasoning_streamed_to_console_and_metrics(self):
        actions = [
            {"reasoning": "第一步：先确认工作区。", "content": "看看目录。",
             "tool": {"name": "list_tree", "args": {}}},
            {"reasoning": "可以收尾了。", "tool": {"name": "finish", "args": {"summary": "搞定"}}},
        ]
        result, output, _server = self._run(actions)
        self.assertTrue(result.ok)
        self.assertIn("◇ 思考", output)
        self.assertIn("第一步：先确认工作区。", output)
        self.assertIn("延迟", output)
        self.assertIn("（ping）", output)
        self.assertIn("缓存命中", output)

    def test_result_exposes_cache_hit_rate(self):
        usage = {
            "prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110,
            "prompt_cache_hit_tokens": 80, "prompt_cache_miss_tokens": 20,
        }
        actions = [{"content": "ok", "usage": usage, "tool": {"name": "finish", "args": {"summary": "ok"}}}]
        result, _output, _server = self._run(actions)
        self.assertAlmostEqual(result.cache_hit_rate, 0.8)


if __name__ == "__main__":
    unittest.main()
