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

from chxhx.cli import main
from tests.fake_server import FakeDeepSeekServer
from tests.support import cleanup, make_temp


def agent_actions():
    return [
        {"tool": {"name": "write_file", "args": {"path": "hello.py", "content": "def hi():\n    return 'hi'\n"}}},
        {"tool": {"name": "write_file", "args": {"path": "test_hello.py", "content": "from hello import hi\nimport unittest\nclass T(unittest.TestCase):\n    def test_hi(self): self.assertEqual(hi(),'hi')\n"}}},
        {"tool": {"name": "run_tests", "args": {}}},
        {"tool": {"name": "finish", "args": {"summary": "done"}}},
    ]


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp("chxhx-cli-")
        self.env = mock.patch.dict(os.environ, {
            "CHXHX_HOME": str(self.tmp / "home"),
            "CHXHX_MATERIALS": str(self.tmp / "materials"),
            # 外部 shell 若导出 CHXHX_WORKSPACE，会让 agent 的越界校验指向真实目录，
            # 这里显式隔离，保证测试工作区始终在临时目录内。
            "CHXHX_WORKSPACE": str(self.tmp / "home" / "workspace"),
        }, clear=False)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        cleanup(self.tmp)

    def test_help(self):
        self.assertEqual(main(["help"]), 0)
        self.assertEqual(main(["help", "do"]), 0)
        self.assertEqual(main(["version"]), 0)

    def test_paths(self):
        self.assertEqual(main(["paths"]), 0)

    def test_materials_empty(self):
        self.assertEqual(main(["materials", "list", "--json"]), 0)

    def test_test_command(self):
        ws = self.tmp / "ws"
        (ws / "tests").mkdir(parents=True)
        (ws / "calc.py").write_text("def add(a,b): return a+b\n", encoding="utf-8")
        (ws / "tests" / "test_calc.py").write_text(
            "from calc import add\nimport unittest\nclass T(unittest.TestCase):\n"
            "    def test_add(self): self.assertEqual(add(1,2),3)\n",
            encoding="utf-8",
        )
        self.assertEqual(main(["test", "--workspace", str(ws)]), 0)

    def test_do_with_fake_api(self):
        ws = self.tmp / "home" / "workspace" / "code"
        ws.mkdir(parents=True)
        server = FakeDeepSeekServer(agent_actions())
        with server:
            with mock.patch.dict(os.environ, {
                "DEEPSEEK_API_KEY": "sk-test",
                "DEEPSEEK_BASE_URL": server.base_url,
            }, clear=False):
                code = main(["do", "创建 hello 模块", "--workspace", str(ws), "--yes"])
        self.assertEqual(code, 0)
        self.assertTrue((ws / "hello.py").exists())

    def test_ask_readonly(self):
        ws = self.tmp / "home" / "workspace" / "askcode"
        ws.mkdir(parents=True)
        server = FakeDeepSeekServer([{"content": "只读回答"}])
        with server:
            with mock.patch.dict(os.environ, {
                "DEEPSEEK_API_KEY": "sk-test",
                "DEEPSEEK_BASE_URL": server.base_url,
            }, clear=False):
                code = main(["ask", "解释一下", "--workspace", str(ws)])
        self.assertEqual(code, 0)
        self.assertEqual(list(ws.iterdir()), [])

    def test_balance_json(self):
        server = FakeDeepSeekServer([])
        out = io.StringIO()
        with server:
            with mock.patch.dict(os.environ, {
                "DEEPSEEK_API_KEY": "sk-test",
                "DEEPSEEK_BASE_URL": server.base_url,
            }, clear=False):
                with contextlib.redirect_stdout(out):
                    code = main(["balance", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue())
        self.assertTrue(payload["is_available"])
        self.assertEqual(payload["balance_infos"][0]["currency"], "CNY")
        self.assertEqual(payload["balance_infos"][0]["total_balance"], "110.00")

    def test_balance_human_readable(self):
        server = FakeDeepSeekServer([])
        out = io.StringIO()
        with server:
            with mock.patch.dict(os.environ, {
                "DEEPSEEK_API_KEY": "sk-test",
                "DEEPSEEK_BASE_URL": server.base_url,
            }, clear=False):
                with contextlib.redirect_stdout(out):
                    code = main(["balance"])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("¥110.00", text)
        self.assertIn("账户可用", text)

    def test_balance_without_key(self):
        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": ""}, clear=False):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = main(["balance"])
        self.assertEqual(code, 1)
        self.assertIn("API Key", out.getvalue())

    def test_backup_list_and_clear(self):
        """backup clear 一键清除 backups 里的文件备份。"""
        backups = self.tmp / "home" / "state" / "backups"
        backups.mkdir(parents=True, exist_ok=True)
        (backups / "20260101-000000-a.txt").write_text("x" * 100, encoding="utf-8")
        (backups / "20260101-000001-b.txt").write_text("y" * 50, encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["backup"]), 0)
        self.assertIn("20260101-000000-a.txt", out.getvalue())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["backup", "clear", "--yes"]), 0)
        self.assertIn("已清除 2 个文件备份", out.getvalue())
        self.assertEqual(list(backups.iterdir()), [])

    def test_backup_clear_empty(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["backup", "clear", "--yes"]), 0)
        self.assertIn("已经是空的", out.getvalue())

    def test_version_matches_pyproject(self):
        from chxhx import __version__

        pyproject = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('version = "%s"' % __version__, pyproject)


if __name__ == "__main__":
    unittest.main()
