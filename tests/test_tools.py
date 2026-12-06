import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from chxhx.config import Config
from chxhx.tools import ToolContext, execute_tool, tool_edit_file, tool_read_file, tool_run_command, tool_write_file
from tests.support import cleanup, make_temp


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp("chxhx-tools-")
        self.workspace = self.tmp / "ws"
        self.workspace.mkdir()
        self.env = mock.patch.dict(os.environ, {"CHXHX_HOME": str(self.tmp / "home")}, clear=False)
        self.env.start()
        self.ctx = ToolContext(workspace=self.workspace, config=Config(), assume_yes=True)

    def tearDown(self):
        self.env.stop()
        cleanup(self.tmp)

    def test_file_tools(self):
        tool_write_file(self.ctx, {"path": "a/b.txt", "content": "hello\nworld\n"})
        self.assertIn("hello", tool_read_file(self.ctx, {"path": "a/b.txt"}))
        tool_edit_file(self.ctx, {"path": "a/b.txt", "old_text": "world", "new_text": "chxhx"})
        self.assertIn("chxhx", (self.workspace / "a/b.txt").read_text(encoding="utf-8"))

    def test_traversal(self):
        result = execute_tool(self.ctx, "read_file", {"path": "../outside"})
        self.assertTrue(result.startswith("错误"))

    def test_readonly_blocks_write(self):
        ctx = ToolContext(workspace=self.workspace, config=Config(), read_only=True, assume_yes=True)
        result = execute_tool(ctx, "write_file", {"path": "x.txt", "content": "x"})
        self.assertTrue(result.startswith("错误"))
        self.assertFalse((self.workspace / "x.txt").exists())

    def test_run_command(self):
        result = tool_run_command(self.ctx, {"command": "echo chxhx-test"})
        self.assertIn("chxhx-test", result)
        self.assertIn("退出码：0", result)

    def test_blocked_command(self):
        result = execute_tool(self.ctx, "run_command", {"command": "sudo rm -rf /"})
        self.assertTrue(result.startswith("错误"))


if __name__ == "__main__":
    unittest.main()
