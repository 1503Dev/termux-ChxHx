import contextlib
import io
import os
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from chxhx import tariff
from chxhx.api import Balance, BalanceInfo
from chxhx.cli import main
from tests.fake_server import FakeDeepSeekServer
from tests.support import cleanup, make_temp


def day(weekday, hour=0, minute=0):
    """2026-01-05 是周一，按 weekday（0=周一）取一个固定日期。"""
    base = date(2026, 1, 5) + timedelta(days=weekday)
    return datetime(base.year, base.month, base.day, hour, minute)


def balance_of(total="110.00", currency="CNY", available=True):
    return Balance(
        is_available=available,
        infos=[BalanceInfo(currency=currency, total_balance=total)],
    )


class PeakWindowTests(unittest.TestCase):
    def test_working_day_windows(self):
        monday = 0
        cases = [
            ((8, 59), False),
            ((9, 0), True),
            ((11, 59), True),
            ((12, 0), False),
            ((13, 59), False),
            ((14, 0), True),
            ((17, 59), True),
            ((18, 0), False),
            ((23, 30), False),
        ]
        for (hour, minute), expected in cases:
            moment = day(monday, hour, minute)
            self.assertEqual(tariff.is_peak(moment), expected, "工作日 %02d:%02d" % (hour, minute))

    def test_weekend_is_always_valley(self):
        for weekday in (5, 6):
            for hour in (9, 10, 15, 17):
                self.assertFalse(tariff.is_peak(day(weekday, hour, 30)))

    def test_labels(self):
        self.assertEqual(tariff.period_label(day(0, 10, 0)), tariff.PEAK_LABEL)
        self.assertEqual(tariff.period_label(day(0, 12, 30)), tariff.VALLEY_LABEL)
        self.assertEqual(tariff.period_label(day(5, 10, 0)), tariff.VALLEY_LABEL)


class NextSwitchTests(unittest.TestCase):
    def test_before_morning_peak(self):
        moment, label = tariff.next_switch(day(0, 8, 30))
        self.assertEqual(moment, day(0, 9, 0))
        self.assertEqual(label, tariff.PEAK_LABEL)

    def test_inside_morning_peak(self):
        moment, label = tariff.next_switch(day(0, 11, 30))
        self.assertEqual(moment, day(0, 12, 0))
        self.assertEqual(label, tariff.VALLEY_LABEL)

    def test_between_windows(self):
        moment, label = tariff.next_switch(day(0, 12, 30))
        self.assertEqual(moment, day(0, 14, 0))
        self.assertEqual(label, tariff.PEAK_LABEL)

    def test_friday_evening_jumps_to_monday(self):
        moment, label = tariff.next_switch(day(4, 18, 30))
        self.assertEqual(moment, day(7, 9, 0))
        self.assertEqual(label, tariff.PEAK_LABEL)

    def test_weekend_jumps_to_monday(self):
        moment, label = tariff.next_switch(day(5, 10, 0))
        self.assertEqual(moment, day(7, 9, 0))
        self.assertEqual(label, tariff.PEAK_LABEL)


class TimeSourceTests(unittest.TestCase):
    def test_network_time_becomes_beijing_time(self):
        utc = datetime(2026, 1, 5, 2, 0, tzinfo=timezone.utc)
        moment, source = tariff.resolve_now(server_time=utc)
        self.assertEqual(source, tariff.TIME_SOURCE_BEIJING)
        self.assertEqual((moment.hour, moment.minute), (10, 0))
        self.assertEqual(moment.utcoffset(), timedelta(hours=8))

    def test_offline_falls_back_to_local_time(self):
        moment, source = tariff.resolve_now(server_time=None)
        self.assertEqual(source, tariff.TIME_SOURCE_LOCAL)
        self.assertIsNone(moment.tzinfo)

    def test_parse_http_date(self):
        parsed = tariff.parse_http_date("Mon, 05 Jan 2026 02:00:00 GMT")
        self.assertEqual(parsed, datetime(2026, 1, 5, 2, 0, tzinfo=timezone.utc))
        self.assertIsNone(tariff.parse_http_date(""))
        self.assertIsNone(tariff.parse_http_date("not a date"))


class ReportTests(unittest.TestCase):
    def test_peak_report(self):
        report = tariff.build_report(now=day(0, 10, 0))
        self.assertTrue(report["peak"])
        self.assertEqual(report["label"], tariff.PEAK_LABEL)
        text = "\n".join(report["lines"])
        self.assertIn(tariff.PEAK_LABEL, text)
        self.assertIn("双倍价格", text)
        self.assertIn("12:00", text)

    def test_valley_report_on_weekend(self):
        report = tariff.build_report(now=day(6, 15, 0))
        self.assertFalse(report["peak"])
        text = "\n".join(report["lines"])
        self.assertIn(tariff.VALLEY_LABEL, text)
        self.assertIn(tariff.WEEKEND_NOTE, text)

    def test_report_uses_network_time_when_available(self):
        balance = balance_of()
        balance.server_time = datetime(2026, 1, 5, 7, 0, tzinfo=timezone.utc)  # 北京 15:00 周一
        report = tariff.build_report(balance)
        self.assertEqual(report["peak"], True)
        self.assertEqual(report["source"], tariff.TIME_SOURCE_BEIJING)


class LowBalanceTests(unittest.TestCase):
    def test_below_threshold_warns(self):
        warnings = tariff.low_balance_warnings(balance_of("4.99"))
        self.assertEqual(len(warnings), 1)
        self.assertIn("4.99", warnings[0])
        self.assertIn("¥5", warnings[0])

    def test_at_threshold_is_silent(self):
        self.assertEqual(tariff.low_balance_warnings(balance_of("5.00")), [])

    def test_other_currency_is_ignored(self):
        self.assertEqual(tariff.low_balance_warnings(balance_of("1.00", currency="USD")), [])


class BalanceCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp("chxhx-tariff-")
        self.env = mock.patch.dict(os.environ, {
            "CHXHX_HOME": str(self.tmp / "home"),
            "CHXHX_MATERIALS": str(self.tmp / "materials"),
            "CHXHX_WORKSPACE": str(self.tmp / "home" / "workspace"),
        }, clear=False)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        cleanup(self.tmp)

    def _run_balance(self, balance=None, moment=None):
        server = FakeDeepSeekServer([], balance=balance)
        out = io.StringIO()
        patch = mock.patch.object(
            tariff, "resolve_now",
            lambda server_time=None, now=None: (moment, tariff.TIME_SOURCE_BEIJING),
        )
        with server:
            with mock.patch.dict(os.environ, {
                "DEEPSEEK_API_KEY": "sk-test",
                "DEEPSEEK_BASE_URL": server.base_url,
            }, clear=False):
                with patch, contextlib.redirect_stdout(out):
                    code = main(["balance"])
        return code, out.getvalue()

    def test_peak_reminder_printed(self):
        code, text = self._run_balance(moment=day(0, 10, 0))
        self.assertEqual(code, 0)
        self.assertIn(tariff.PEAK_LABEL, text)
        self.assertIn("下一次切换", text)

    def test_valley_reminder_printed(self):
        code, text = self._run_balance(moment=day(0, 20, 0))
        self.assertEqual(code, 0)
        self.assertIn(tariff.VALLEY_LABEL, text)

    def test_low_balance_warning_printed(self):
        balance = {
            "is_available": True,
            "balance_infos": [{
                "currency": "CNY",
                "total_balance": "3.20",
                "granted_balance": "0.00",
                "topped_up_balance": "3.20",
            }],
        }
        code, text = self._run_balance(balance=balance, moment=day(0, 10, 0))
        self.assertEqual(code, 0)
        self.assertIn("余额不足", text)
        self.assertIn("¥3.20", text)


if __name__ == "__main__":
    unittest.main()
