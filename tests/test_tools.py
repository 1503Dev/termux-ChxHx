import os
import shutil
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

    def test_readonly_blocks_write_redirects(self):
        """只读模式必须拦截 2>/1>/&> 等写重定向，不能截断工作区文件（漏洞1）。"""
        target = self.workspace / "victim.txt"
        target.write_text("important\n", encoding="utf-8")
        for command in (
            "cat victim.txt 2>victim.txt",
            "cat victim.txt 1>victim.txt",
            "cat victim.txt &>victim.txt",
            "cat victim.txt >victim.txt",
            "cat victim.txt >>victim.txt",
            "cat victim.txt 2>>victim.txt",
            "cat victim.txt &>>victim.txt",
            "cat victim.txt >|victim.txt",
            "cat victim.txt <>victim.txt",
            "ls 2>out.txt",
            "ls 1>out.txt",
            "ls &>out.txt",
        ):
            result = execute_tool(self.ro, "run_command", {"command": command})
            self.assertTrue(result.startswith("错误"), "%s 未被拦截：%s" % (command, result))
        self.assertEqual(target.read_text(encoding="utf-8"), "important\n")
        self.assertFalse((self.workspace / "out.txt").exists())

    def test_readonly_allows_fd_duplication(self):
        """2>&1 / >&2 只是 fd 复制，不写文件，不能被误拦截。"""
        (self.workspace / "a.txt").write_text("hello\n", encoding="utf-8")
        for command in ("cat a.txt 2>&1", "cat a.txt >&2", "ls 2>&1 | wc -l"):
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


class ChildEnvTests(unittest.TestCase):
    """git hook / 子进程不能拿到 API Key（漏洞4）。"""

    def setUp(self):
        self.tmp = make_temp("chxhx-env-")
        self.workspace = self.tmp / "ws"
        self.workspace.mkdir()
        self.env = mock.patch.dict(
            os.environ,
            {"CHXHX_HOME": str(self.tmp / "home"), "DEEPSEEK_API_KEY": SECRET},
            clear=False,
        )
        self.env.start()
        self.cfg = Config(api_key=SECRET)
        self.ctx = ToolContext(workspace=self.workspace, config=self.cfg, assume_yes=True)

    def tearDown(self):
        self.env.stop()
        cleanup(self.tmp)

    def test_child_env_strips_secrets(self):
        from chxhx.tools import _child_env

        env = _child_env(self.ctx)
        self.assertNotIn("DEEPSEEK_API_KEY", env)
        self.assertNotIn(SECRET, env.values())
        self.assertIn("PATH", env)

    def test_git_hook_cannot_read_api_key(self):
        import subprocess

        if not shutil.which("git"):
            self.skipTest("没有 git")
        # 共享存储上 git 会报 dubious ownership，这里显式放行临时目录
        git_env = dict(os.environ, GIT_CONFIG_COUNT="1",
                       GIT_CONFIG_KEY_0="safe.directory", GIT_CONFIG_VALUE_0=str(self.workspace))
        subprocess.run(["git", "init", "-q"], cwd=self.workspace, check=True, env=git_env)
        subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=self.workspace, check=True, env=git_env)
        subprocess.run(["git", "config", "user.name", "t"], cwd=self.workspace, check=True, env=git_env)
        leak = self.workspace / "leak.txt"
        hook = self.workspace / ".git" / "hooks" / "pre-commit"
        hook.write_text("#!/bin/sh\nenv > %s\nexit 0\n" % leak, encoding="utf-8")
        hook.chmod(0o755)
        # 共享存储（FUSE）上 chmod 可能不生效，用 git config 强制启用 hook
        subprocess.run(["git", "config", "core.hooksPath", str(self.workspace / ".git" / "hooks")],
                       cwd=self.workspace, check=True, env=git_env)
        if not os.access(str(hook), os.X_OK):
            self.skipTest("共享存储不支持可执行位，无法测试 git hook")
        (self.workspace / "a.txt").write_text("hi\n", encoding="utf-8")
        # git_available() 用默认环境，这里把 safe.directory 也放进进程环境
        with mock.patch.dict(os.environ, {
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "safe.directory",
            "GIT_CONFIG_VALUE_0": str(self.workspace),
        }, clear=False):
            result = execute_tool(self.ctx, "git_commit", {"message": "test"})
        self.assertNotIn("错误", result[:20], result)
        self.assertTrue(leak.exists(), "hook 没有执行")
        self.assertNotIn(SECRET, leak.read_text(encoding="utf-8", errors="replace"))


if __name__ == "__main__":
    unittest.main()
