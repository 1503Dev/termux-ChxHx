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

from chxhx.cli import main
from chxhx.config import Config
from chxhx.tools import (
    READONLY_TOOLS,
    TOOL_SCHEMAS,
    ToolContext,
    execute_tool,
    readonly_allowed,
)
from chxhx.ui import Console
from tests.fake_server import FakeDeepSeekServer
from tests.support import cleanup, make_temp


class ReviewCommandPolicyTests(unittest.TestCase):
    def test_review_tools_include_run_command(self):
        self.assertIn("run_command", READONLY_TOOLS)
        readonly_schemas = [
            item["function"]["name"] for item in TOOL_SCHEMAS
            if item["function"]["name"] in READONLY_TOOLS
        ]
        self.assertIn("run_command", readonly_schemas)
        self.assertIn("run_tests", readonly_schemas)
        self.assertIn("ask_question", readonly_schemas)

    def test_review_commands_allowed(self):
        allowed = [
            "python -m unittest discover -v",
            "python3 -m pytest -q",
            "python -m compileall .",
            "ruff check .",
            "flake8 src",
            "mypy chxhx",
            "pylint chxhx",
            "bandit -r chxhx",
            "eslint src",
            "tsc --noEmit",
            "black --check .",
            "shellcheck install.sh",
            "git diff HEAD~1",
            "git status --short",
            "node --check app.js",
            "npm test",
            "go vet ./...",
            "cargo clippy",
        ]
        for command in allowed:
            self.assertTrue(readonly_allowed(command), command)

    def test_write_and_dangerous_commands_blocked(self):
        blocked = [
            "python -c 'open(\"x\",\"w\")'",
            "rm -rf build",
            "git diff --output=/tmp/x.patch",
            "git commit -m x",
            "echo hi > out.txt",
            "npm install left-pad",
            "pip install requests",
        ]
        for command in blocked:
            self.assertFalse(readonly_allowed(command), command)


class ReviewRunCommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp("chxhx-review-")
        self.env = mock.patch.dict(os.environ, {
            "CHXHX_HOME": str(self.tmp / "home"),
            "CHXHX_MATERIALS": str(self.tmp / "materials"),
            "CHXHX_WORKSPACE": str(self.tmp / "home" / "workspace"),
        }, clear=False)
        self.env.start()
        self.ws = self.tmp / "home" / "workspace" / "proj"
        self.ws.mkdir(parents=True)
        (self.ws / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        (self.ws / "test_calc.py").write_text(
            "import unittest\nfrom calc import add\n\n"
            "class T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(1, 2), 3)\n",
            encoding="utf-8",
        )

    def tearDown(self):
        self.env.stop()
        cleanup(self.tmp)

    def test_readonly_context_can_run_tests(self):
        ctx = ToolContext(workspace=self.ws, config=Config(), read_only=True, assume_yes=True)
        output = execute_tool(ctx, "run_command", {"command": "python -m unittest discover -v"})
        self.assertIn("退出码：0", output)
        self.assertIn("OK", output)

    def test_readonly_context_blocks_writes(self):
        ctx = ToolContext(workspace=self.ws, config=Config(), read_only=True, assume_yes=True)
        output = execute_tool(ctx, "run_command", {"command": "rm -rf calc.py"})
        self.assertTrue(output.startswith("错误"), output)
        self.assertTrue((self.ws / "calc.py").exists())

    def test_review_cli_runs_command(self):
        actions = [
            {"content": "跑一下测试看看。",
             "tool": {"name": "run_command", "args": {"command": "python -m unittest discover -v"}}},
            {"tool": {"name": "finish", "args": {"summary": "review 通过：测试全绿"}}},
        ]
        server = FakeDeepSeekServer(actions)
        out = io.StringIO()
        with server:
            with mock.patch.dict(os.environ, {
                "DEEPSEEK_API_KEY": "sk-test",
                "DEEPSEEK_BASE_URL": server.base_url,
            }, clear=False):
                with contextlib.redirect_stdout(out):
                    code = main(["review", "--workspace", str(self.ws)])
        self.assertEqual(code, 0)
        tool_messages = [
            m for m in server.requests[1]["messages"] if m.get("role") == "tool"
        ]
        self.assertTrue(any("退出码：0" in str(m.get("content")) for m in tool_messages))
        # review 不允许改文件（跑测试产生的 __pycache__ 不算）
        self.assertEqual(
            sorted(p.name for p in self.ws.iterdir() if p.name != "__pycache__"),
            ["calc.py", "test_calc.py"],
        )


if __name__ == "__main__":
    unittest.main()
