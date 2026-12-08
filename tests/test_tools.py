import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from chxhx.config import Config, save_config
from chxhx.storage import config_path, ensure_layout
from chxhx.tools import ToolContext, execute_tool, tool_edit_file, tool_read_file, tool_run_command, tool_write_file
from tests.support import cleanup, make_temp

SECRET = "sk-TESTKEY0123456789abcdef"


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


class SecretLeakTests(unittest.TestCase):
    """只读模式不能用 shell 读到工作区外的 config.json（API Key）。"""

    def setUp(self):
        self.tmp = make_temp("chxhx-secret-")
        self.workspace = self.tmp / "ws"
        self.workspace.mkdir()
        self.env = mock.patch.dict(os.environ, {"CHXHX_HOME": str(self.tmp / "home")}, clear=False)
        self.env.start()
        ensure_layout()
        self.cfg = Config(api_key=SECRET)
        save_config(self.cfg)
        self.config_file = config_path()
        self.ro = ToolContext(workspace=self.workspace, config=self.cfg, read_only=True, assume_yes=True)
        self.rw = ToolContext(workspace=self.workspace, config=self.cfg, assume_yes=True)

    def tearDown(self):
        self.env.stop()
        cleanup(self.tmp)

    def assertBlockedNoSecret(self, command, ctx=None):
        result = execute_tool(ctx or self.ro, "run_command", {"command": command})
        self.assertTrue(result.startswith("错误"), "%s 未被拦截：%s" % (command, result))
        self.assertNotIn(SECRET, result)
        return result

    def test_readonly_cannot_cat_config_absolute(self):
        self.assertTrue(self.config_file.exists())
        self.assertBlockedNoSecret("cat %s" % self.config_file)
        self.assertBlockedNoSecret("head -n 5 %s" % self.config_file)
        self.assertBlockedNoSecret("grep -r api_key %s" % self.config_file.parent)

    def test_readonly_cannot_expand_to_config(self):
        self.assertBlockedNoSecret("cat $HOME/config.json")
        self.assertBlockedNoSecret("cat ${HOME}/config.json")
        self.assertBlockedNoSecret("cat '${HOME}'/config.json")
        self.assertBlockedNoSecret("cat ~/config.json")
        self.assertBlockedNoSecret("cd .. && cat config.json")
        self.assertBlockedNoSecret("cat ../home/config.json")
        self.assertBlockedNoSecret("find .. -name config.json")
        self.assertBlockedNoSecret("find / -name '*.json'")
        self.assertBlockedNoSecret("grep -rn api_key /")

    def test_readonly_blocks_bypass_syntax(self):
        self.assertBlockedNoSecret("cat $(echo %s)" % self.config_file)
        self.assertBlockedNoSecret("cat %s > copy.txt" % self.config_file)
        self.assertBlockedNoSecret("ls . | xargs cat")
        self.assertBlockedNoSecret("find . -exec cat %s ;" % self.config_file)
        self.assertBlockedNoSecret("echo hi | rm -rf .")

    def test_readonly_still_works(self):
        (self.workspace / "a").mkdir()
        (self.workspace / "a" / "b.txt").write_text("hello\n", encoding="utf-8")
        for command in ("ls -la", "cat a/b.txt", "grep -rn hello .", "cat a/b.txt | wc -l", "cd a && cat b.txt"):
            result = execute_tool(self.ro, "run_command", {"command": command})
            self.assertIn("退出码：0", result, "%s 被误拦截：%s" % (command, result))

    def test_sensitive_files_blocked_in_any_mode(self):
        (self.workspace / ".env").write_text("DEEPSEEK_API_KEY=%s\n" % SECRET, encoding="utf-8")
        result = execute_tool(self.rw, "run_command", {"command": "cat .env"})
        self.assertTrue(result.startswith("错误"))
        self.assertNotIn(SECRET, result)
        result = execute_tool(self.rw, "read_file", {"path": ".env"})
        self.assertTrue(result.startswith("错误"))
        self.assertNotIn(SECRET, result)

    def test_output_redacts_api_key(self):
        (self.workspace / "key.txt").write_text("%s\n" % SECRET, encoding="utf-8")
        result = execute_tool(self.rw, "run_command", {"command": "cat key.txt"})
        self.assertNotIn(SECRET, result)
        self.assertIn("…", result)
        result = execute_tool(self.rw, "run_command", {"command": "echo sk-0123456789abcdefgh"})
        self.assertNotIn("sk-0123456789abcdefgh", result)


if __name__ == "__main__":
    unittest.main()
