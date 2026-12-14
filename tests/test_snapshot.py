"""工作区快照 / 覆盖回滚测试。"""

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from chxhx.config import Config
from chxhx.snapshot import (
    SNAPSHOT_KEEP,
    clear_snapshots,
    create_snapshot,
    list_snapshots,
    restore_snapshot,
    snapshots_dir,
    workspace_snapshots_dir,
)
from chxhx.tools import ToolContext, execute_tool
from tests.support import cleanup, make_temp


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp("chxhx-snap-")
        self.workspace = self.tmp / "ws"
        (self.workspace / "src").mkdir(parents=True)
        (self.workspace / "src" / "app.py").write_text("print('v1')\n", encoding="utf-8")
        (self.workspace / "README.md").write_text("# demo\n", encoding="utf-8")
        self.env = mock.patch.dict(os.environ, {"CHXHX_HOME": str(self.tmp / "home")}, clear=False)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        cleanup(self.tmp)

    def test_create_snapshot_copies_files(self):
        meta = create_snapshot(self.workspace, label="manual")
        self.assertTrue(meta["ok"])
        self.assertEqual(meta["file_count"], 2)
        self.assertTrue((workspace_snapshots_dir(self.workspace) / meta["id"] / "manifest.json").exists())
        rows = list_snapshots(self.workspace)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], meta["id"])

    def test_keeps_only_three_snapshots(self):
        ids = []
        for index in range(5):
            (self.workspace / "counter.txt").write_text("v%d\n" % index, encoding="utf-8")
            ids.append(create_snapshot(self.workspace, label="manual")["id"])
        rows = list_snapshots(self.workspace)
        self.assertEqual(len(rows), SNAPSHOT_KEEP)
        self.assertEqual(rows[0]["id"], ids[-1])
        self.assertEqual({row["id"] for row in rows}, set(ids[-3:]))
        leftovers = [p.name for p in workspace_snapshots_dir(self.workspace).iterdir()]
        self.assertEqual(len(leftovers), SNAPSHOT_KEEP)

    def test_restore_overwrites_and_removes_new_files(self):
        create_snapshot(self.workspace, label="before")
        (self.workspace / "src" / "app.py").write_text("print('v2')\n", encoding="utf-8")
        (self.workspace / "src" / "extra.py").write_text("print('new')\n", encoding="utf-8")
        (self.workspace / "new_dir").mkdir()
        (self.workspace / "new_dir" / "a.txt").write_text("x\n", encoding="utf-8")
        result = restore_snapshot(self.workspace, 1)
        self.assertTrue(result["ok"], result)
        self.assertGreaterEqual(result["restored"], 1)
        self.assertEqual((self.workspace / "src" / "app.py").read_text(encoding="utf-8"), "print('v1')\n")
        self.assertFalse((self.workspace / "src" / "extra.py").exists())
        self.assertFalse((self.workspace / "new_dir").exists())
        self.assertIn("src/extra.py", result["removed"])

    def test_restore_without_snapshot(self):
        result = restore_snapshot(self.workspace, None)
        self.assertFalse(result["ok"])
        self.assertIn("没有可用的快照", result["reason"])

    def test_clear_snapshots(self):
        create_snapshot(self.workspace)
        self.assertEqual(clear_snapshots(self.workspace), 1)
        self.assertEqual(list_snapshots(self.workspace), [])

    def test_snapshot_skips_ignored_dirs(self):
        (self.workspace / ".git").mkdir()
        (self.workspace / ".git" / "config").write_text("x\n", encoding="utf-8")
        (self.workspace / "node_modules").mkdir()
        (self.workspace / "node_modules" / "x.js").write_text("x\n", encoding="utf-8")
        meta = create_snapshot(self.workspace)
        paths = {entry["path"] for entry in meta["files"]}
        self.assertNotIn(".git/config", paths)
        self.assertNotIn("node_modules/x.js", paths)
        self.assertIn("src/app.py", paths)

    def test_snapshots_live_outside_workspace(self):
        create_snapshot(self.workspace)
        self.assertFalse(str(snapshots_dir()).startswith(str(self.workspace)))


class SnapshotUnreadableTests(unittest.TestCase):
    """快照和 config/sessions/logs 一样，模型不能读。"""

    def setUp(self):
        self.tmp = make_temp("chxhx-snap-secret-")
        self.workspace = self.tmp / "ws"
        self.workspace.mkdir()
        (self.workspace / "keep.txt").write_text("hello\n", encoding="utf-8")
        self.env = mock.patch.dict(os.environ, {"CHXHX_HOME": str(self.tmp / "home")}, clear=False)
        self.env.start()
        self.meta = create_snapshot(self.workspace, label="secret")
        self.ctx = ToolContext(workspace=self.workspace, config=Config(), assume_yes=True)
        self.ro = ToolContext(workspace=self.workspace, config=Config(), read_only=True, assume_yes=True)

    def tearDown(self):
        self.env.stop()
        cleanup(self.tmp)

    def _manifest(self):
        return workspace_snapshots_dir(self.workspace) / self.meta["id"] / "manifest.json"

    def test_read_file_blocked(self):
        result = execute_tool(self.ctx, "read_file", {"path": str(self._manifest())})
        self.assertTrue(result.startswith("错误"), result)

    def test_list_tree_blocked(self):
        result = execute_tool(self.ctx, "list_tree", {"path": str(snapshots_dir())})
        self.assertTrue(result.startswith("错误"), result)

    def test_shell_blocked(self):
        for command in (
            "cat %s" % self._manifest(),
            "ls %s" % snapshots_dir(),
            "cat %s" % (self._manifest().parent / "files" / "keep.txt"),
        ):
            result = execute_tool(self.ctx, "run_command", {"command": command})
            self.assertTrue(result.startswith("错误"), "%s 未被拦截：%s" % (command, result))

    def test_readonly_shell_blocked(self):
        result = execute_tool(self.ro, "run_command", {"command": "ls %s" % snapshots_dir()})
        self.assertTrue(result.startswith("错误"), result)


if __name__ == "__main__":
    unittest.main()
