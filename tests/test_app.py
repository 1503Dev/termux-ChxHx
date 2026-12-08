import os
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from chxhx import __version__
from chxhx.agent import run_agent
from chxhx.cli import main
from chxhx.config import Config, load_app_meta
from chxhx.sessions import new_session
from tests.fake_server import FakeDeepSeekServer
from tests.support import cleanup, make_temp


class AppTests(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp("chxhx-app-")
        self.env = mock.patch.dict(os.environ, {
            "CHXHX_HOME": str(self.tmp / "home"),
            "CHXHX_PROJECTS_DIR": str(self.tmp / "apps"),
        }, clear=False)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        cleanup(self.tmp)

    def _demo(self):
        target = self.tmp / "apps" / "demo"
        code = main(["demo", "--dir", str(target)])
        self.assertEqual(code, 0)
        return target

    def test_demo_and_validate(self):
        target = self._demo()
        self.assertTrue((target / "app.json").exists())
        self.assertTrue((target / "index.html").exists())
        self.assertEqual(load_app_meta(target)["generator"], "ChxHx %s" % __version__)
        self.assertEqual(main(["validate", str(target)]), 0)
        self.assertEqual(main(["list"]), 0)

    def test_app_agent_finish_runs_validator(self):
        target = self._demo()
        server = FakeDeepSeekServer([{"tool": {"name": "finish", "args": {"summary": "校验通过"}}}])
        with server:
            cfg = Config(api_key="sk-test", base_url=server.base_url)
            result = run_agent(
                target, "确认应用完成", cfg, mode="app",
                session=new_session(target, "app", "app-test"),
            )
        self.assertTrue(result.ok, result.error)
        self.assertIsNotNone(result.validation)
        self.assertTrue(result.validation.ok)

    def test_new_pipeline_with_fake_api(self):
        target = self.tmp / "apps" / "new-app"
        template = ROOT / "chxhx" / "templates" / "demo"
        actions = []
        for path in sorted(template.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(template).as_posix()
            actions.append({"tool": {"name": "write_file", "args": {
                "path": rel, "content": path.read_text(encoding="utf-8"),
            }}})
        actions.append({"tool": {"name": "finish", "args": {"summary": "新应用完成"}}})
        server = FakeDeepSeekServer(actions)
        with server:
            with mock.patch.dict(os.environ, {
                "DEEPSEEK_API_KEY": "sk-test",
                "DEEPSEEK_BASE_URL": server.base_url,
            }, clear=False):
                code = main([
                    "new", "测试应用", "--dir", str(target),
                    "--no-apk", "--yes",
                ])
        self.assertEqual(code, 0)
        self.assertTrue((target / "app.json").exists())
        self.assertTrue((target / "index.html").exists())


if __name__ == "__main__":
    unittest.main()
