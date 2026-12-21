import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from chxhx.api import DeepSeekClient, api_origin, parse_balance
from chxhx.errors import ApiError
from tests.fake_server import DEFAULT_BALANCE, FakeDeepSeekServer


class ParseBalanceTests(unittest.TestCase):
    def test_parse_balance(self):
        balance = parse_balance(DEFAULT_BALANCE)
        self.assertTrue(balance.is_available)
        self.assertEqual(balance.currencies, ["CNY"])
        info = balance.infos[0]
        self.assertEqual(info.total_balance, "110.00")
        self.assertEqual(info.granted_balance, "10.00")
        self.assertEqual(info.topped_up_balance, "100.00")
        self.assertEqual(info.display_total(), "¥110.00")
        self.assertAlmostEqual(info.total_value(), 110.0)
        self.assertIn("¥110.00", balance.summary())

    def test_parse_balance_normalizes_numbers(self):
        balance = parse_balance({
            "is_available": "true",
            "balance_infos": [{"currency": "usd", "total_balance": 3, "topped_up_balance": None}],
        })
        self.assertTrue(balance.is_available)
        info = balance.infos[0]
        self.assertEqual(info.currency, "USD")
        self.assertEqual(info.total_balance, "3.00")
        self.assertEqual(info.topped_up_balance, "0.00")
        self.assertEqual(info.display_total(), "$3.00")
        self.assertEqual(info.to_dict()["currency"], "USD")

    def test_parse_balance_unavailable(self):
        balance = parse_balance({"is_available": False, "balance_infos": []})
        self.assertFalse(balance.is_available)
        self.assertEqual(balance.infos, [])
        self.assertIn("不可用", balance.summary())

    def test_parse_balance_invalid(self):
        with self.assertRaises(ApiError):
            parse_balance(["not", "a", "dict"])

    def test_api_origin(self):
        self.assertEqual(api_origin("https://api.deepseek.com/v1"), "https://api.deepseek.com")
        self.assertEqual(api_origin("https://api.deepseek.com/"), "https://api.deepseek.com")
        self.assertEqual(api_origin("not a url"), "")


class BalanceClientTests(unittest.TestCase):
    def test_get_balance(self):
        server = FakeDeepSeekServer([])
        with server:
            client = DeepSeekClient("sk-test", server.base_url, timeout=10)
            balance = client.get_balance()
        self.assertTrue(balance.is_available)
        self.assertEqual(balance.infos[0].total_balance, "110.00")
        self.assertEqual(server.balance_requests, ["Bearer sk-test"])

    def test_get_balance_falls_back_to_origin(self):
        server = FakeDeepSeekServer([])
        with server:
            client = DeepSeekClient("sk-test", server.base_url + "/v1", timeout=10)
            balance = client.get_balance()
        self.assertTrue(balance.is_available)
        # /v1/user/balance 返回 404 后回退到根路径
        self.assertEqual(len(server.balance_requests), 1)

    def test_get_balance_without_key(self):
        client = DeepSeekClient("", "http://127.0.0.1:1", timeout=5)
        with self.assertRaises(ApiError):
            client.get_balance()

    def test_get_balance_bad_response(self):
        server = FakeDeepSeekServer([], balance={"unexpected": True})
        with server:
            client = DeepSeekClient("sk-test", server.base_url, timeout=10)
            balance = client.get_balance()
        self.assertFalse(balance.is_available)
        self.assertEqual(balance.infos, [])


class ParseRetryTests(unittest.TestCase):
    """_parse_response 抛出的可重试错误必须真的重试（漏洞8）。"""

    def test_parse_error_is_retried(self):
        from unittest import mock

        client = DeepSeekClient("sk-test", "http://127.0.0.1:1", timeout=5, max_retries=2, stream=False)
        calls = {"n": 0}

        def fake_request(method, url, payload, meta=None):
            calls["n"] += 1
            if calls["n"] == 1:
                # 第一次返回没有 choices 的响应 → _parse_response 抛可重试 ApiError
                return {"error": {"message": "insufficient_system_resource"}}
            return {
                "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                "model": "deepseek-flash",
            }

        with mock.patch.object(client, "_request_json", side_effect=fake_request), \
             mock.patch("chxhx.api.time.sleep", return_value=None):
            result = client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(calls["n"], 2, "解析错误没有触发重试")
        self.assertEqual(result.content, "ok")

    def test_parse_error_gives_up_after_max_retries(self):
        from unittest import mock

        client = DeepSeekClient("sk-test", "http://127.0.0.1:1", timeout=5, max_retries=1, stream=False)
        calls = {"n": 0}

        def fake_request(method, url, payload, meta=None):
            calls["n"] += 1
            return {"error": {"message": "insufficient_system_resource"}}

        with mock.patch.object(client, "_request_json", side_effect=fake_request), \
             mock.patch("chxhx.api.time.sleep", return_value=None):
            with self.assertRaises(ApiError):
                client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(calls["n"], 2, "重试次数不对（1 次初始 + 1 次重试）")


if __name__ == "__main__":
    unittest.main()
