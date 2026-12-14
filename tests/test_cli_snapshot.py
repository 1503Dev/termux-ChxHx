"""CLI：snapshot 命令与 config 开关测试。"""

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
from chxhx.config import load_config
from tests.support import cleanup, make_temp


class SnapshotCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp("chxhx-cli-snap-")
        self.env = mock.patch.dict(os.environ, {
            "CHXHX_HOME": str(self.tmp / "home"),
            "CHXHX_WORKSPACE": str(self.tmp / "home" / "workspace"),
            "CHXHX_MATERIALS": str(self.tmp / "materials"),
        }, clear=False)
        self.env.start()
        self.workspace = self.tmp / "home" / "workspace" / "proj"
        self.workspace.mkdir(parents=True)
        (self.workspace / "main.py").write_text("print(1)\n", encoding="utf-8")
        self.out = io.StringIO()
        self._stdout = contextlib.redirect_stdout(self.out)
        self._stdout.__enter__()

    def tearDown(self):
        self._stdout.__exit__(None, None, None)
        self.env.stop()
        cleanup(self.tmp)

    def _run(self, argv):
        return main(argv)

    def test_help(self):
        self.assertEqual(self._run(["help", "snapshot"]), 0)

    def test_list_empty(self):
        self.assertEqual(self._run(["snapshot", "--workspace", str(self.workspace)]), 0)
        self.assertIn("没有快照", self.out.getvalue())

    def test_create_and_restore(self):
        self.assertEqual(self._run(["snapshot", "create", "--workspace", str(self.workspace)]), 0)
        self.assertIn("已创建快照", self.out.getvalue())
        (self.workspace / "main.py").write_text("print(2)\n", encoding="utf-8")
        (self.workspace / "added.py").write_text("print(3)\n", encoding="utf-8")
        self.assertEqual(self._run([
            "snapshot", "restore", "1", "--workspace", str(self.workspace), "--yes",
        ]), 0)
        self.assertEqual((self.workspace / "main.py").read_text(encoding="utf-8"), "print(1)\n")
        self.assertFalse((self.workspace / "added.py").exists())

    def test_restore_without_snapshot_fails(self):
        self.assertEqual(self._run(["snapshot", "restore", "1", "--workspace", str(self.workspace)]), 1)

    def test_clear(self):
        self._run(["snapshot", "create", "--workspace", str(self.workspace)])
        self.assertEqual(self._run(["snapshot", "clear", "--workspace", str(self.workspace), "--yes"]), 0)
        self.assertIn("已删除", self.out.getvalue())

    def test_paths_lists_snapshots(self):
        self.assertEqual(self._run(["paths"]), 0)
        self.assertIn("快照", self.out.getvalue())


class ConfigSwitchCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp("chxhx-cli-cfg-")
        self.env = mock.patch.dict(os.environ, {
            "CHXHX_HOME": str(self.tmp / "home"),
            "CHXHX_WORKSPACE": str(self.tmp / "home" / "workspace"),
            "CHXHX_MATERIALS": str(self.tmp / "materials"),
        }, clear=False)
        self.env.start()
        self.out = io.StringIO()
        self._stdout = contextlib.redirect_stdout(self.out)
        self._stdout.__enter__()

    def tearDown(self):
        self._stdout.__exit__(None, None, None)
        self.env.stop()
        cleanup(self.tmp)

    def test_defaults_are_off(self):
        cfg = load_config()
        self.assertFalse(cfg.safe_mode)
        self.assertFalse(cfg.web_access)
        self.assertTrue(cfg.auto_snapshot)

    def test_toggle_safe_mode(self):
        self.assertEqual(main(["config", "--safe-mode", "--json"]), 0)
        self.assertTrue(load_config().safe_mode)
        self.assertIn("额外消耗额度", self.out.getvalue())
        self.assertEqual(main(["config", "--no-safe-mode", "--json"]), 0)
        self.assertFalse(load_config().safe_mode)

    def test_toggle_web(self):
        self.assertEqual(main(["config", "--web", "--json"]), 0)
        self.assertTrue(load_config().web_access)
        self.assertEqual(main(["config", "--no-web", "--json"]), 0)
        self.assertFalse(load_config().web_access)

    def test_toggle_auto_snapshot(self):
        self.assertEqual(main(["config", "--no-auto-snapshot", "--json"]), 0)
        self.assertFalse(load_config().auto_snapshot)
        self.assertEqual(main(["config", "--auto-snapshot", "--json"]), 0)
        self.assertTrue(load_config().auto_snapshot)

    def test_env_overrides(self):
        with mock.patch.dict(os.environ, {"CHXHX_SAFE_MODE": "1", "CHXHX_WEB_ACCESS": "1"}, clear=False):
            cfg = load_config()
        self.assertTrue(cfg.safe_mode)
        self.assertTrue(cfg.web_access)


if __name__ == "__main__":
    unittest.main()
