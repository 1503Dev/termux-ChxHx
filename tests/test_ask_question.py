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

from chxhx.agent import run_agent
from chxhx.config import Config
from chxhx.errors import ToolError
from chxhx.tools import (
    READONLY_TOOLS,
    TOOL_SCHEMAS,
    ToolContext,
    console_ask_handler,
    execute_tool,
    normalize_questions,
    tool_ask_question,
)
from chxhx.ui import Console
from tests.fake_server import FakeDeepSeekServer
from tests.support import cleanup, make_temp


QUESTIONS = [
    {
        "id": "q1",
        "question": "改哪个入口？",
        "options": ["cli.py", "todo.py", "都不改"],
        "multi": True,
    }
]


class AskQuestionSchemaTests(unittest.TestCase):
    def test_schema_registered_and_readonly(self):
        names = [item["function"]["name"] for item in TOOL_SCHEMAS]
        self.assertIn("ask_question", names)
        self.assertIn("ask_question", READONLY_TOOLS)

    def test_normalize_rejects_bad_input(self):
        with self.assertRaises(ToolError):
            normalize_questions([])
        with self.assertRaises(ToolError):
            normalize_questions([{"question": "", "options": ["a", "b"]}])
        with self.assertRaises(ToolError):
            normalize_questions([{"question": "q", "options": ["只有一项"]}])
        too_many = [{"question": "q%d" % i, "options": ["a", "b"]} for i in range(5)]
        with self.assertRaises(ToolError):
            normalize_questions(too_many)

    def test_normalize_defaults(self):
        questions = normalize_questions([{"question": " 选哪个 ", "options": ["a", "b", "a", " "] }])
        self.assertEqual(questions[0]["id"], "q1")
        self.assertEqual(questions[0]["question"], "选哪个")
        self.assertEqual(questions[0]["options"], ["a", "b"])
        self.assertTrue(questions[0]["multi"])


class AskQuestionToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp("chxhx-ask-")
        self.ws = self.tmp / "ws"
        self.ws.mkdir()
        self.ctx = ToolContext(
            workspace=self.ws, config=Config(), console=Console(color=False),
            assume_yes=False,
        )

    def tearDown(self):
        cleanup(self.tmp)

    def test_answers_are_returned_to_model(self):
        self.ctx.ask_handler = lambda questions: {"q1": ["cli.py"]}
        output = execute_tool(self.ctx, "ask_question", {"questions": QUESTIONS})
        self.assertIn("用户已回答", output)
        self.assertIn("改哪个入口？", output)
        self.assertIn("cli.py", output)

    def test_skipped_answer_mentions_default(self):
        self.ctx.ask_handler = lambda questions: {}
        output = tool_ask_question(self.ctx, {"questions": QUESTIONS})
        self.assertIn("无法提问", output)

    def test_no_handler_and_assume_yes_returns_guidance(self):
        self.ctx.assume_yes = True
        output = tool_ask_question(self.ctx, {"questions": QUESTIONS})
        self.assertIn("无法提问", output)
        self.assertIn("最合理的默认", output)

    def test_handler_exception_does_not_crash(self):
        def boom(_questions):
            raise RuntimeError("断线了")

        self.ctx.ask_handler = boom
        output = tool_ask_question(self.ctx, {"questions": QUESTIONS})
        self.assertIn("提问失败", output)
        self.assertIn("断线了", output)

    def test_bad_questions_raise_tool_error(self):
        output = execute_tool(self.ctx, "ask_question", {"questions": []})
        self.assertTrue(output.startswith("错误"), output)

    def test_console_handler_parses_numbers(self):
        handler = console_ask_handler(Console(color=False))
        out = io.StringIO()
        with mock.patch("builtins.input", side_effect=["1,2", ""]):
            with contextlib.redirect_stdout(out):
                answers = handler(normalize_questions(QUESTIONS))
        self.assertEqual(answers["q1"], ["cli.py", "todo.py"])

    def test_console_handler_free_text(self):
        handler = console_ask_handler(Console(color=False))
        with mock.patch("builtins.input", side_effect=["都别改，先加测试"]):
            with contextlib.redirect_stdout(io.StringIO()):
                answers = handler(normalize_questions(QUESTIONS))
        self.assertEqual(answers["q1"], "都别改，先加测试")

    def test_single_choice_keeps_one_option(self):
        handler = console_ask_handler(Console(color=False))
        questions = normalize_questions([{"id": "q1", "question": "选一个", "options": ["a", "b", "c"], "multi": False}])
        with mock.patch("builtins.input", side_effect=["1,2"]):
            with contextlib.redirect_stdout(io.StringIO()):
                answers = handler(questions)
        self.assertEqual(answers["q1"], ["a"])


class AskQuestionAgentFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = make_temp("chxhx-askflow-")
        self.env = mock.patch.dict(os.environ, {
            "CHXHX_HOME": str(self.tmp / "home"),
            "CHXHX_MATERIALS": str(self.tmp / "materials"),
            "CHXHX_WORKSPACE": str(self.tmp / "home" / "workspace"),
        }, clear=False)
        self.env.start()
        self.ws = self.tmp / "home" / "workspace" / "proj"
        self.ws.mkdir(parents=True)

    def tearDown(self):
        self.env.stop()
        cleanup(self.tmp)

    def test_agent_asks_then_uses_answer(self):
        actions = [
            {"content": "先确认一下。", "tool": {"name": "ask_question", "args": {"questions": QUESTIONS}}},
            {"tool": {"name": "finish", "args": {"summary": "按 cli.py 完成"}}},
        ]
        asked = []

        def handler(questions):
            asked.append(questions)
            return {"q1": ["cli.py"]}

        cfg = Config(api_key="sk-test", max_steps=6, auto_snapshot=False, auto_verify=False)
        server = FakeDeepSeekServer(actions)
        with server:
            cfg.base_url = server.base_url
            with contextlib.redirect_stdout(io.StringIO()):
                result = run_agent(
                    self.ws, "改一下入口", cfg, console=Console(color=False), ask_handler=handler,
                )
        self.assertTrue(result.ok)
        self.assertEqual(len(asked), 1)
        # 第二次请求里必须把用户的答案喂回模型
        tool_messages = [m for m in server.requests[1]["messages"] if m.get("role") == "tool"]
        self.assertTrue(any("用户已回答" in str(m.get("content")) for m in tool_messages))
        self.assertTrue(any("cli.py" in str(m.get("content")) for m in tool_messages))


if __name__ == "__main__":
    unittest.main()
