"""工作区快照 / 覆盖回滚测试。"""

import os
import sys
import time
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

    def test_orphan_snapshot_dirs_are_cleaned(self):
        """创建中断留下的无 manifest 目录会被清理（漏洞3）。"""
        base = workspace_snapshots_dir(self.workspace)
        base.mkdir(parents=True, exist_ok=True)
        orphan = base / "20260101-000000-interrupted"
        (orphan / "files").mkdir(parents=True)
        (orphan / "files" / "half.txt").write_text("partial\n", encoding="utf-8")
        self.assertTrue(orphan.exists())
        meta = create_snapshot(self.workspace, label="manual")
        self.assertTrue(meta["ok"])
        self.assertFalse(orphan.exists(), "孤儿快照目录没有被清理")
        self.assertEqual(len(list_snapshots(self.workspace)), 1)

    def test_interrupted_create_leaves_no_orphan(self):
        """create_snapshot 中途异常时不留半成品目录（漏洞3）。"""
        base = workspace_snapshots_dir(self.workspace)
        before = set(p.name for p in base.iterdir()) if base.exists() else set()
        with mock.patch("chxhx.snapshot.write_json", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                create_snapshot(self.workspace, label="boom")
        after = set(p.name for p in base.iterdir()) if base.exists() else set()
        self.assertEqual(before, after, "中断后留下了孤儿目录：%s" % (after - before))

    def test_restore_keeps_files_skipped_from_snapshot(self):
        """快照时就在、但没进快照的文件，回滚不能删（漏洞7）。"""
        big = self.workspace / "big.bin"
        big.write_text("x" * 100, encoding="utf-8")
        with mock.patch("chxhx.snapshot.MAX_FILE_BYTES", 10):
            meta = create_snapshot(self.workspace, label="small-limit")
        self.assertTrue(meta["ok"])
        self.assertTrue(any("big.bin" in item for item in meta["skipped"]), meta["skipped"])
        # 回滚：big.bin 没进快照，但它是快照时就存在的文件，必须保留
        result = restore_snapshot(self.workspace, 1)
        self.assertTrue(result["ok"], result)
        self.assertTrue(big.exists(), "回滚删掉了快照时存在的文件")
        self.assertIn("big.bin", result.get("kept") or [])

    def test_workspace_key_is_stable_for_non_ascii(self):
        """纯中文工作区的快照目录键必须稳定（漏洞9）。"""
        from chxhx.snapshot import workspace_key

        chinese = self.tmp / "中文工作区"
        chinese.mkdir()
        first = workspace_key(chinese)
        time.sleep(1.1)
        second = workspace_key(chinese)
        self.assertEqual(first, second)
        # 键里不能带时间戳（slugify 的回退值）
        self.assertRegex(first, r"^[a-z0-9-]+-[0-9a-f]{8}$")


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
