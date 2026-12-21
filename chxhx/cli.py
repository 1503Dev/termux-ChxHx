"""chxhx 命令行入口。"""

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

from . import APP_NAME, AUTHOR, TAGLINE, VERSION_DISPLAY, __version__, appcli
from .agent import run_agent
from .apk import build_apk
from .config import (
    DEFAULT_THINKING,
    THINKING_LABELS,
    THINKING_LEVELS,
    Config,
    find_project,
    load_app_meta,
    load_config,
    normalize_thinking,
    save_config,
    thinking_label,
)
from .errors import AgentError, ApiError, BuildError, ChxhxError, ConfigError, MaterialError, RequirementError
from .material import load_materials
from .project import find_project_root, git_summary, project_context
from .requirements import RequirementManager
from .server import serve
from .sessions import latest_session, list_sessions, load_session, new_session, save_session
from .snapshot import (
    SNAPSHOT_KEEP,
    clear_snapshots,
    create_snapshot,
    list_snapshots,
    resolve_snapshot,
    restore_snapshot,
)
from .storage import (
    allowed_workspace_roots,
    app_dir,
    backups_dir,
    cache_dir,
    clear_backups,
    config_path,
    ensure_allowed_workspace,
    ensure_layout,
    home,
    keystore_path,
    list_backups,
    logs_dir,
    materials_dir,
    projects_dir,
    sessions_dir,
    snapshots_dir,
    workspace_dir,
)
from .tools import TOOL_SCHEMAS, ToolContext, tool_git_diff, tool_run_command, tool_run_tests
from .ui import Console, ensure_utf8_stdio
from .utils import human_bytes, human_duration, slugify, truncate
from .validator import validate_project


HELP = {
    "chat": (
        "chxhx chat [项目] [--workspace DIR] [--resume ID] [--new]",
        "进入交互式编程会话。Agent 可以读写文件、运行命令、测试、Git；适合边聊边改。",
        [
            "chxhx chat",
            "chxhx chat demo-ledger",
            "chxhx chat --workspace ~/code/myapp",
            "chxhx chat --resume s-20261205-...",
        ],
    ),
    "do": (
        "chxhx do \"任务\" [--workspace DIR] [--max-steps N] [--no-verify] [--yes]",
        "一次性自主编码任务：侦察、修改、测试，最后提交摘要。",
        [
            "chxhx do \"修复登录接口的 500 错误，并补一个回归测试\"",
            "chxhx do \"把项目从 requests 迁移到 httpx\" --workspace ~/code/api",
        ],
    ),
    "ask": (
        "chxhx ask \"问题\" [--workspace DIR]",
        "只读问答：解释代码、定位问题、给方案，不修改文件。",
        ["chxhx ask \"这个项目的鉴权流程是怎么走的？\""],
    ),
    "review": (
        "chxhx review [--workspace DIR] [--diff]",
        "只读代码审查，按严重程度输出问题与建议。",
        ["chxhx review", "chxhx review --diff"],
    ),
    "lan": (
        "chxhx lan [--port 8765] [--workspace DIR] [--show-code] [--new-code]",
        "手机端局域网服务（权威源）+ Web 控制台：手机启动后，同一局域网的电脑浏览器\n"
        "直接打开 http://手机IP:8765/ 输入配对码即可远控。",
        ["chxhx lan", "chxhx lan --show-code", "chxhx lan --new-code"],
    ),
    "web": (
        "chxhx web --phone IP:PORT [--code 配对码] [--port 8788] [--no-open]",
        "可选：电脑本机反代控制台（手机端已能直接用浏览器远控，一般不需要这个）。\n"
        "监听 127.0.0.1:<端口>，浏览器打开图形界面，经局域网 API/WebSocket 调用手机端。",
        ["chxhx web --phone 192.168.1.5:8765", "chxhx web --phone 192.168.1.5:8765 --code K7M2QX"],
    ),
    "fix": (
        "chxhx fix [任务] [--workspace DIR]",
        "运行测试并修复失败；不写任务时默认修复当前测试。",
        ["chxhx fix", "chxhx fix \"让 tests/test_api.py 全部通过\""],
    ),
    "test": (
        "chxhx test [--workspace DIR]",
        "自动检测并运行项目测试，不调用 DeepSeek。",
        ["chxhx test"],
    ),
    "run": (
        "chxhx run \"命令\" [--workspace DIR] [--timeout 120]",
        "在工作区直接运行命令，不调用 DeepSeek；危险操作仍会请求确认。",
        ["chxhx run \"pytest -q\"", "chxhx run \"git status\""],
    ),
    "materials": (
        "chxhx materials [list|add|remove|clear] [文件...] [--json]",
        "管理发送给 DeepSeek 的素材：文本、DOC/DOCX、PPTX、XLSX、PDF、图片。",
        [
            "chxhx materials list",
            "chxhx materials add ~/docs/需求.docx ~/docs/logo.png",
            "chxhx materials remove 需求.docx",
        ],
    ),
    "sessions": (
        "chxhx sessions [list|show ID|latest]",
        "查看/恢复历史会话。chat --resume ID 继续。",
        ["chxhx sessions list", "chxhx sessions show s-20261205-..."],
    ),
    "init": (
        "chxhx init [目录] [--git]",
        "创建/打开一个工作区；可选初始化 Git。",
        ["chxhx init ~/code/newproject --git"],
    ),
    "config": (
        "chxhx config [--api-key KEY] [--model M] [--base-url URL] [--safe-mode] [--web] [--show]",
        "查看或修改 chxhx 配置（API Key 会脱敏显示）；safe_mode / web_access 默认关闭。",
        [
            "chxhx config --show",
            "chxhx config --model deepseek-flash",
            "chxhx config --safe-mode      # 安全模式：第二个 Agent 审查工具调用 reason（额外消耗额度）",
            "chxhx config --web            # 联网开关：允许模型 web_search / web_fetch",
        ],
    ),
    "snapshot": (
        "chxhx snapshot [list|create|restore|clear] [序号|ID] [--workspace DIR] [--yes]",
        "工作区快照与覆盖回滚",
        [
            "chxhx snapshot                  # 查看当前工作区的快照",
            "chxhx snapshot create           # 立刻给当前工作区拍一份",
            "chxhx snapshot restore 1        # 回到最近一份",
            "chxhx snapshot restore 2 --yes  # 回到上一份，跳过确认",
        ],
    ),
    "backup": (
        "chxhx backup [list|clear] [--yes]",
        "查看或一键清除 backups 目录里的文件备份（写文件前的自动备份）。",
        [
            "chxhx backup            # 查看备份列表",
            "chxhx backup clear      # 清除全部文件备份（会确认）",
            "chxhx backup clear --yes",
        ],
    ),
    "balance": (
        "chxhx balance [--json] [--timeout 20]",
        "查询 DeepSeek 账户余额（GET /user/balance）",
        ["chxhx balance", "chxhx balance --json"],
    ),
    "doctor": (
        "chxhx doctor [--fix]",
        "检查存储、API、Git、测试工具、PDF/Office 素材工具；--fix 会按需询问安装。",
        ["chxhx doctor", "chxhx doctor --fix"],
    ),
    "paths": ("chxhx paths", "显示 chxhx 的配置、工作区、素材、日志、会话目录。", ["chxhx paths"]),
    "tools": ("chxhx tools", "列出 Agent 可用的全部工具。", ["chxhx tools"]),
    "help": ("chxhx help [命令]", "显示总览或某个命令的详细用法、示例。", ["chxhx help do"]),
    "setup": ("chxhx setup [--api-key KEY] [--no-test]", "配置 DeepSeek API Key、模型和 Base URL。", ["chxhx setup"]),
    "version": ("chxhx version", "显示版本和开发组。", ["chxhx version"]),
}

HELP.update({
    "new": (
        "chxhx new \"应用想法\" [--name 名称] [--target web|python] [--apk] [--open]",
        "用 Agent 从零制作一个应用：生成 HTML/CSS/JS/PWA，校验后可选打包 APK。",
        ["chxhx new \"一个离线记账应用，支持分类和月度统计\"",
         "chxhx new \"番茄钟\" --target web --apk --open"],
    ),
    "improve": (
        "chxhx improve 项目 \"修改需求\" [--apk] [--open]",
        "在已有应用上继续迭代；finish 前会跑应用校验器。",
        ["chxhx improve demo-ledger \"增加深色模式\""],
    ),
    "demo": (
        "chxhx demo [--apk] [--open]",
        "生成内置演示应用，不调用 API；用于 30 秒体验和验证 APK 工具链。",
        ["chxhx demo", "chxhx demo --apk"],
    ),
    "validate": ("chxhx validate [项目]", "校验 Web/Python 应用结构、引用和离线兼容性。", ["chxhx validate"]),
    "serve": ("chxhx serve [项目] [--port 8080] [--host 0.0.0.0]", "启动本地预览服务器。", ["chxhx serve demo-ledger"]),
    "apk": ("chxhx apk [项目]", "把 Web 项目打包成离线 WebView APK。", ["chxhx apk demo-ledger"]),
    "setup-apk": ("chxhx setup-apk [--yes]", "安装 Termux APK 工具链（aapt2/javac/dx/apksigner/android.jar）。", ["chxhx setup-apk"]),
    "install": ("chxhx install [项目]", "构建并打开系统安装器。", ["chxhx install demo-ledger"]),
    "export": ("chxhx export [项目] [--output 文件]", "导出项目源码 zip。", ["chxhx export demo-ledger"]),
    "list": ("chxhx list [--all]", "列出应用项目。", ["chxhx list"]),
    "material": ("chxhx material [--json]", "兼容旧 AppForge 命令，查看 material 资料。", ["chxhx material"]),
})


def build_parser():
    parser = argparse.ArgumentParser(
        prog="chxhx",
        description=TAGLINE + " — 在 Termux 上完成真实编程工作",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="使用 `chxhx help <命令>` 查看详细用法；不带参数运行 `chxhx` 显示命令总览。",
    )
    parser.add_argument("--version", action="version", version="%(prog)s " + VERSION_DISPLAY)
    parser.add_argument("--no-color", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", metavar="命令")

    p = sub.add_parser("setup", help="配置 DeepSeek API")
    p.add_argument("--api-key")
    p.add_argument("--base-url")
    p.add_argument("--model")
    p.add_argument("--thinking", choices=list(THINKING_LEVELS),
                   help="思考档位：off / low / high / max（默认 high）")
    p.add_argument("--no-test", action="store_true")

    p = sub.add_parser("config", help="查看/修改配置")
    p.add_argument("--api-key")
    p.add_argument("--clear-key", action="store_true")
    p.add_argument("--base-url")
    p.add_argument("--model")
    p.add_argument("--max-steps", type=int)
    p.add_argument("--thinking", dest="thinking", choices=list(THINKING_LEVELS), default=None,
                   help="思考档位：off / low / high / max（默认 high）")
    p.add_argument("--no-thinking", dest="thinking", action="store_const", const="off",
                   help="等同 --thinking off")
    p.add_argument("--auto-verify", dest="auto_verify", action="store_true", default=None)
    p.add_argument("--no-auto-verify", dest="auto_verify", action="store_false")
    p.add_argument("--show", action="store_true")
    p.add_argument("--projects-dir")
    p.add_argument("--android-jar")
    p.add_argument("--auto-apk", dest="auto_apk", action="store_true", default=None)
    p.add_argument("--no-auto-apk", dest="auto_apk", action="store_false")
    p.add_argument("--safe-mode", dest="safe_mode", action="store_true", default=None,
                   help="开启安全模式：第二个 Agent 审查工具调用 reason（额外消耗额度）")
    p.add_argument("--no-safe-mode", dest="safe_mode", action="store_false")
    p.add_argument("--web", dest="web_access", action="store_true", default=None,
                   help="允许模型用 web_search / web_fetch 联网")
    p.add_argument("--no-web", dest="web_access", action="store_false")
    p.add_argument("--auto-snapshot", dest="auto_snapshot", action="store_true", default=None)
    p.add_argument("--no-auto-snapshot", dest="auto_snapshot", action="store_false")
    p.add_argument("--json", action="store_true")
    p.add_argument("--path", action="store_true")

    p = sub.add_parser("snapshot", help="工作区快照：查看/创建/回滚")
    p.add_argument("action", nargs="?", default="list",
                   choices=["list", "create", "restore", "rollback", "clear"])
    p.add_argument("target", nargs="?", help="序号（1 = 最新）或快照 ID，默认最新")
    p.add_argument("--workspace", default=".")
    p.add_argument("--yes", action="store_true", help="跳过确认")
    p.add_argument("--keep", nargs="*", default=[], help="回滚时保留的相对路径")

    p = sub.add_parser("backup", help="文件备份：查看/清除")
    p.add_argument("action", nargs="?", default="list", choices=["list", "clear"])
    p.add_argument("--yes", action="store_true", help="跳过确认")

    p = sub.add_parser("balance", help="查询 DeepSeek 账户余额")
    p.add_argument("--json", action="store_true")
    p.add_argument("--timeout", type=int, default=20)

    p = sub.add_parser("chat", help="交互式编程会话")
    p.add_argument("project", nargs="?", default=".", help="项目目录（兼容 AppForge 用法）")
    p.add_argument("--workspace", default=".")
    p.add_argument("--resume", help="恢复会话 ID")
    p.add_argument("--new", action="store_true", help="强制新会话")
    p.add_argument("--max-steps", type=int)
    p.add_argument("--model")
    p.add_argument("--think", nargs="?", const="high", default=None, metavar="LEVEL",
                   choices=list(THINKING_LEVELS),
                   help="思考档位：off / low / high / max（不带值等于 high）")
    p.add_argument("--yes", action="store_true")

    p = sub.add_parser("do", help="一次性自主编码任务")
    p.add_argument("task", nargs="+")
    p.add_argument("--workspace", default=".")
    p.add_argument("--max-steps", type=int)
    p.add_argument("--model")
    p.add_argument("--think", nargs="?", const="high", default=None, metavar="LEVEL",
                   choices=list(THINKING_LEVELS),
                   help="思考档位：off / low / high / max（不带值等于 high）")
    p.add_argument("--no-verify", action="store_true")
    p.add_argument("--yes", action="store_true")

    p = sub.add_parser("ask", help="只读问答")
    p.add_argument("question", nargs="+")
    p.add_argument("--workspace", default=".")
    p.add_argument("--max-steps", type=int)

    p = sub.add_parser("review", help="只读代码审查")
    p.add_argument("--workspace", default=".")
    p.add_argument("--diff", action="store_true", help="重点审查当前 Git diff")

    p = sub.add_parser("fix", help="运行测试并修复")
    p.add_argument("task", nargs="*")
    p.add_argument("--workspace", default=".")
    p.add_argument("--max-steps", type=int)
    p.add_argument("--yes", action="store_true")

    p = sub.add_parser("lan", help="手机端局域网服务 + Web 控制台（电脑浏览器直接打开即可远控）")
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--workspace", default=".")
    p.add_argument("--show-code", action="store_true", help="只显示配对码，不启动服务")
    p.add_argument("--new-code", action="store_true", help="换一个新配对码并显示")

    p = sub.add_parser("web", help="可选：本机反代控制台（手机端已可直接用浏览器远控，一般不需要）")
    p.add_argument("--phone", help="手机端地址，例如 192.168.1.5:8765")
    p.add_argument("--code", help="手机端显示的配对码")
    p.add_argument("--port", type=int, default=8788)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--no-open", action="store_true", help="不自动打开浏览器")

    p = sub.add_parser("test", help="运行项目测试（不调用 API）")
    p.add_argument("--workspace", default=".")
    p.add_argument("--timeout", type=int, default=300)

    p = sub.add_parser("run", help="直接运行命令（不调用 API）")
    p.add_argument("shell_command", nargs="+")
    p.add_argument("--workspace", default=".")
    p.add_argument("--timeout", type=int, default=120)
    p.add_argument("--yes", action="store_true")

    p = sub.add_parser("materials", help="管理素材")
    p.add_argument("action", nargs="?", default="list", choices=["list", "add", "remove", "clear"])
    p.add_argument("files", nargs="*")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("sessions", help="查看/恢复会话")
    p.add_argument("action", nargs="?", default="list", choices=["list", "show", "latest"])
    p.add_argument("session_id", nargs="?")

    p = sub.add_parser("init", help="创建/打开工作区")
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("--git", action="store_true")

    p = sub.add_parser("doctor", help="环境诊断")
    p.add_argument("--fix", action="store_true")

    sub.add_parser("paths", help="显示存储目录")
    sub.add_parser("tools", help="列出 Agent 工具")
    p = sub.add_parser("help", help="显示帮助")
    p.add_argument("name", nargs="?")
    sub.add_parser("version", help="显示版本")
    appcli.register(sub)
    return parser


def print_help(console, name=None):
    if name:
        item = HELP.get(name)
        if not item:
            console.error("未知命令：%s" % name)
            console.detail("可用：%s" % ", ".join(sorted(HELP)))
            return 1
        usage, description, examples = item
        console.section("chxhx help · %s" % name)
        console.detail("用法：%s" % usage, indent=2)
        console.print("")
        console.detail(description, indent=2)
        console.print("")
        console.detail("示例：", indent=2)
        for example in examples:
            console.detail(example, indent=4)
        return 0
    console.banner()
    console.print("")
    console.section("常用工作流")
    for line in (
        "chxhx demo                30 秒体验内置应用（不调 API）",
        "chxhx new \"应用想法\"      从零制作一个离线应用",
        "chxhx serve 项目           本机预览",
        "chxhx apk 项目             打包 Android APK",
        "chxhx chat                 进入交互式编程会话",
        "chxhx do \"任务\"           一次性完成编码任务",
        "chxhx materials list       查看会发给模型的素材",
        "chxhx balance              查询 DeepSeek 账户余额",
        "chxhx doctor --fix         检查并安装缺失环境",
        "chxhx help <命令>          查看详细用法",
    ):
        console.detail(line, indent=2)
    console.section("命令")
    for key in sorted(HELP):
        usage, description, _ = HELP[key]
        console.detail("%-12s %s" % (key, description), indent=2)
    console.print("")
    console.detail("所有命令都支持 --help；help+指令名会输出更完整的使用指南。", indent=2)
    return 0


def _workspace(value):
    if value in (None, "", "."):
        return workspace_dir().resolve()
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = workspace_dir() / path
    return path.resolve()


def _config_for_args(args):
    cfg = load_config()
    if getattr(args, "model", None):
        cfg.model = args.model
    if getattr(args, "max_steps", None):
        cfg.max_steps = max(5, min(400, args.max_steps))
    if getattr(args, "think", None):
        cfg.thinking = normalize_thinking(args.think, cfg.thinking)
    if getattr(args, "no_verify", False):
        cfg.auto_verify = False
    if getattr(args, "no_shell", False):
        cfg.allow_shell = False
    if getattr(args, "android_jar", None):
        cfg.android_jar = str(Path(args.android_jar).expanduser())
    if getattr(args, "projects_dir", None):
        cfg.projects_dir = str(Path(args.projects_dir).expanduser())
    return cfg


def ensure_api_key(cfg, req, console):
    if cfg.api_key:
        return cfg
    console.warn("尚未配置 DeepSeek API Key。")
    if not req.confirm("现在配置 API Key？", default=True):
        raise ConfigError("没有 API Key，无法调用 DeepSeek。运行 `chxhx setup`。")
    key = console.ask_secret("API Key")
    if not key:
        raise ConfigError("API Key 不能为空。")
    cfg.api_key = key
    cfg.base_url = console.ask("Base URL", default=cfg.base_url)
    cfg.model = console.ask("模型", default=cfg.model)
    save_config(cfg)
    console.ok("配置已保存：%s" % config_path())
    return cfg


def _print_agent_result(console, result):
    console.section("结果")
    if result.summary:
        console.detail(result.summary, indent=2)
    console.print("")
    cache_rate = float(getattr(result, "cache_hit_rate", 0.0) or 0.0)
    console.detail("模式：%s · 步数：%d · 耗时：%s · Token：%s · 缓存命中：%s" % (
        result.mode, result.steps, human_duration(result.elapsed), result.usage.get("total_tokens", 0),
        ("%.0f%%" % (cache_rate * 100)) if cache_rate > 0 else "—",
    ), indent=2)
    if result.material_summary:
        console.detail("素材：%s" % result.material_summary, indent=2)
    if result.tests:
        console.detail("测试：%s" % result.tests.get("command", ""), indent=2)
    if getattr(result, "files_written", 0):
        console.detail("写入文件：%d 个" % result.files_written, indent=2)
    if getattr(result, "snapshot_id", ""):
        console.detail("运行前快照：%s（回滚：chxhx snapshot restore 1 --workspace %s）"
                       % (result.snapshot_id, result.workspace), indent=2)
    if getattr(result, "safety_reviews", 0):
        console.detail("安全模式：审查 %d 次，拦截 %d 次（审查 token：%d）" % (
            result.safety_reviews, getattr(result, "safety_blocks", 0),
            int((getattr(result, "safety_usage", {}) or {}).get("total_tokens", 0) or 0),
        ), indent=2)
    if getattr(result, "validation", None) is not None and result.validation is not None:
        console.detail("应用校验：%s（%d 错误 / %d 警告）" % (
            "通过" if result.validation.ok else "未通过",
            len(result.validation.errors), len(result.validation.warnings),
        ), indent=2)
    if result.session_id:
        console.detail("会话：%s" % result.session_id, indent=2)
    if result.log_path:
        console.detail("日志：%s" % result.log_path, indent=2)
    if not result.ok and result.error:
        console.error(result.error)


def ask_thinking_level(console, default):
    """让用户在 Off / Low / High / Max 四档里选一个。"""
    default = normalize_thinking(default)
    console.detail("思考模式档位：", indent=2)
    for level in THINKING_LEVELS:
        mark = "  ← 当前默认" if level == default else ""
        console.detail("%-4s %s%s" % (level, THINKING_LABELS.get(level, level), mark), indent=4)
    while True:
        answer = console.ask("选择思考档位", default=default).strip().lower()
        level = normalize_thinking(answer, "")
        if level:
            return level
        console.warn("无效档位：%s，请输入 off / low / high / max。" % answer)


def cmd_setup(args, cfg, console):
    console.section("配置 DeepSeek")
    console.detail("API Key 只保存在本机 config.json（权限 600）。", indent=2)
    key = args.api_key or cfg.api_key
    if args.api_key is None:
        key = console.ask_secret("API Key", default=cfg.api_key)
    if not key:
        console.error("API Key 不能为空。")
        return 1
    cfg.api_key = key
    cfg.base_url = args.base_url or console.ask("Base URL", default=cfg.base_url)
    cfg.model = args.model or console.ask("模型", default=cfg.model)
    if getattr(args, "thinking", None):
        cfg.thinking = normalize_thinking(args.thinking, cfg.thinking)
    elif sys.stdin.isatty():
        cfg.thinking = ask_thinking_level(console, cfg.thinking or DEFAULT_THINKING)
    else:
        cfg.thinking = normalize_thinking(cfg.thinking)
    console.detail("思考档位：%s" % thinking_label(cfg.thinking), indent=2)
    save_config(cfg)
    console.ok("配置已保存：%s" % config_path())
    if not args.no_test:
        from .api import DeepSeekClient
        ok, message = DeepSeekClient(cfg.api_key, cfg.base_url, cfg.model, timeout=20).check_connection()
        console.ok(message) if ok else console.error(message)
    return 0


def cmd_config(args, cfg, console):
    changed = False
    if args.clear_key:
        cfg.api_key = ""
        changed = True
    if args.api_key is not None:
        cfg.api_key = args.api_key.strip()
        changed = True
    if args.base_url:
        cfg.base_url = args.base_url.strip()
        changed = True
    if args.model:
        cfg.model = args.model.strip()
        changed = True
    if args.max_steps:
        cfg.max_steps = max(5, min(400, args.max_steps))
        changed = True
    if args.thinking is not None:
        cfg.thinking = normalize_thinking(args.thinking, cfg.thinking)
        changed = True
    if args.auto_verify is not None:
        cfg.auto_verify = args.auto_verify
        changed = True
    if args.projects_dir is not None:
        cfg.projects_dir = str(Path(args.projects_dir).expanduser())
        changed = True
    if args.android_jar is not None:
        cfg.android_jar = str(Path(args.android_jar).expanduser())
        changed = True
    if args.auto_apk is not None:
        cfg.auto_apk = args.auto_apk
        changed = True
    if getattr(args, "safe_mode", None) is not None:
        cfg.safe_mode = args.safe_mode
        changed = True
    if getattr(args, "web_access", None) is not None:
        cfg.web_access = args.web_access
        changed = True
    if getattr(args, "auto_snapshot", None) is not None:
        cfg.auto_snapshot = args.auto_snapshot
        changed = True
    if changed:
        save_config(cfg)
        console.ok("配置已更新：%s" % config_path())
        if getattr(args, "safe_mode", None):
            console.warn("安全模式已开启：每次工具调用会多一次审查请求，会额外消耗额度。")
        if getattr(args, "web_access", None):
            console.warn("联网已开启：模型可以调用 web_search / web_fetch 访问公网。")
    data = cfg.to_dict()
    data["api_key"] = cfg.masked_key()
    data["config_path"] = str(config_path())
    if args.path:
        console.print(str(config_path()))
        return 0
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    console.section("chxhx 配置")
    console.detail("思考档位：%s" % thinking_label(cfg.thinking), indent=2)
    console.detail(json.dumps(data, ensure_ascii=False, indent=2), indent=2)
    return 0


def _balance_client(cfg, timeout=20):
    from .api import DeepSeekClient

    return DeepSeekClient(cfg.api_key, cfg.base_url, cfg.model, timeout=max(10, int(timeout or 20)))


def _render_balance(console, cfg, balance):
    """把余额结果打印成人能读的样子（balance 命令和 chat /balance 共用）。"""
    console.section("DeepSeek 余额")
    console.detail("接口：%s/user/balance" % cfg.base_url, indent=2)
    console.detail("账户：%s" % cfg.masked_key(), indent=2)
    if not balance.infos:
        console.warn("接口没有返回余额明细。")
    for info in balance.infos:
        console.print("")
        console.detail("%s 余额" % (info.currency or "未知币种"), indent=2)
        console.detail("总余额    %s" % info.display_total(), indent=4)
        console.detail("充值余额  %s%s" % (info.symbol(), info.topped_up_balance), indent=4)
        console.detail("赠送余额  %s%s" % (info.symbol(), info.granted_balance), indent=4)
    console.print("")
    _render_tariff(console, balance)
    console.print("")
    if balance.is_available:
        console.ok("账户可用。")
    else:
        console.warn("账户当前不可用（余额不足或已停用），调用 API 会返回 402。")


def _render_tariff(console, balance=None):
    """峰谷时段提醒 + 余额不足提醒；文案/时段/阈值都在 chxhx/tariff.py 顶部。"""
    from . import tariff

    report = tariff.build_report(balance)
    lines = report["lines"]
    console.detail(lines[0], indent=2)
    for line in lines[1:]:
        console.detail(line, indent=4)
    for warning in report["warnings"]:
        console.print("")
        console.warn(warning)


def cmd_balance(args, cfg, console):
    if not cfg.api_key:
        console.error("尚未配置 DeepSeek API Key。运行 `chxhx setup` 或设置 DEEPSEEK_API_KEY。")
        return 1
    timeout = getattr(args, "timeout", 20) or 20
    try:
        balance = _balance_client(cfg, timeout).get_balance(timeout=timeout)
    except ApiError as exc:
        console.error(str(exc))
        return 1
    if getattr(args, "json", False):
        print(json.dumps(balance.to_dict(), ensure_ascii=False, indent=2))
        return 0
    _render_balance(console, cfg, balance)
    return 0


def cmd_snapshot(args, cfg, console):
    """工作区快照：list / create / restore / clear。纯本地文件复制，不依赖 Git。"""
    workspace = ensure_allowed_workspace(_workspace(getattr(args, "workspace", ".")))
    action = getattr(args, "action", "list") or "list"
    if action == "create":
        workspace.mkdir(parents=True, exist_ok=True)
        meta = create_snapshot(workspace, label="manual")
        if not meta.get("ok"):
            console.error(meta.get("reason") or "快照失败。")
            return 1
        console.ok("已创建快照：%s（%d 个文件，%s）" % (
            meta["id"], meta["file_count"], human_bytes(meta["total_bytes"])))
        for item in (meta.get("skipped") or [])[:5]:
            console.warn("未纳入快照：%s" % item)
        _print_snapshots(workspace, console)
        return 0
    if action == "clear":
        if not (args.yes or console.confirm("删除 %s 的全部快照？" % workspace, default=False)):
            console.info("已取消。")
            return 0
        count = clear_snapshots(workspace)
        console.ok("已删除 %d 份快照。" % count)
        return 0
    if action in ("restore", "rollback"):
        row = resolve_snapshot(workspace, getattr(args, "target", None))
        if not row:
            console.error("没有找到快照。运行 chxhx snapshot list 查看。")
            return 1
        if not (args.yes or console.confirm(
            "把 %s 覆盖回快照 %s？快照之后新建的文件会被删除。" % (workspace, row["id"]),
            default=False,
        )):
            console.info("已取消。")
            return 0
        result = restore_snapshot(
            workspace, row["id"], keep_extra=getattr(args, "keep", None),
        )
        if not result.get("ok"):
            console.error(result.get("reason") or "回滚失败。")
            return 1
        console.section("回滚 · %s" % result["snapshot"])
        console.detail("工作区：%s" % workspace, indent=2)
        console.detail("快照时间：%s" % result.get("created", ""), indent=2)
        console.detail("覆盖写入：%d 个文件" % result.get("restored", 0), indent=2)
        console.detail("删除新增：%d 个文件" % len(result.get("removed") or []), indent=2)
        for item in (result.get("removed") or [])[:10]:
            console.detail("- %s" % item, indent=4)
        for item in (result.get("failed") or [])[:10]:
            console.warn("回滚失败：%s" % item)
        console.ok("已回到快照状态。")
        return 0
    return _print_snapshots(workspace, console)


def _print_snapshots(workspace, console):
    rows = list_snapshots(workspace)
    if not rows:
        console.info("没有快照。运行 chxhx snapshot create，或用 chxhx do / chxhx chat 自动生成。")
        return 0
    console.section("工作区快照 · %s" % workspace)
    console.detail("最多保留 %d 份，回滚：chxhx snapshot restore 1" % SNAPSHOT_KEEP, indent=2)
    for index, row in enumerate(rows, 1):
        console.detail("%d. %-28s %-14s %s · %d 个文件 · %s" % (
            index, row["id"], row["label"] or "-", row["created"],
            row["file_count"], human_bytes(row["total_bytes"]),
        ), indent=2)
    return 0


def cmd_backup(args, cfg, console):
    """文件备份管理：list / clear。"""
    action = getattr(args, "action", "list") or "list"
    if action == "clear":
        rows = list_backups()
        if not rows:
            console.info("backups 目录已经是空的：%s" % backups_dir())
            return 0
        total = sum(row["size"] for row in rows)
        if not (getattr(args, "yes", False) or console.confirm(
            "清除 %s 里的 %d 个文件备份（%s）？此操作不可恢复。" % (
                backups_dir(), len(rows), human_bytes(total)),
            default=False,
        )):
            console.info("已取消。")
            return 0
        count, freed = clear_backups()
        console.ok("已清除 %d 个文件备份，释放 %s。" % (count, human_bytes(freed)))
        return 0
    rows = list_backups()
    if not rows:
        console.info("没有文件备份。备份目录：%s" % backups_dir())
        return 0
    console.section("文件备份 · %s" % backups_dir())
    for row in rows[:40]:
        console.detail("%-40s %s" % (row["name"], human_bytes(row["size"])), indent=2)
    if len(rows) > 40:
        console.detail("…… 共 %d 个" % len(rows), indent=2)
    console.detail("清除全部：chxhx backup clear", indent=2)
    return 0


def cmd_paths(args, cfg, console):
    console.section("ChxHx 存储目录")
    for label, path in (
        ("根目录", home()), ("程序", app_dir()), ("配置", config_path()),
        ("工作区", workspace_dir()), ("当前目录", Path.cwd()),
        ("应用项目", projects_dir()), ("素材", materials_dir()),
        ("日志", logs_dir()), ("会话", sessions_dir()), ("快照", snapshots_dir()),
        ("缓存", cache_dir()), ("调试签名", keystore_path()),
    ):
        console.detail("%-8s %s" % (label, path), indent=2)
    return 0


def cmd_tools(args, cfg, console):
    console.section("Agent 工具")
    for item in TOOL_SCHEMAS:
        console.detail("%-14s %s" % (item["function"]["name"], item["function"].get("description", "")), indent=2)
    return 0


def cmd_materials(args, cfg, console, req):
    if args.action == "add":
        if not args.files:
            console.error("请提供要添加的文件。")
            return 1
        target_dir = materials_dir()
        target_dir.mkdir(parents=True, exist_ok=True)
        for value in args.files:
            src = Path(value).expanduser().resolve()
            if not src.exists():
                console.error("文件不存在：%s" % value)
                continue
            dest = target_dir / src.name
            if src.is_dir():
                if dest.exists():
                    console.error("目标已存在：%s" % dest)
                    continue
                shutil.copytree(str(src), str(dest))
            else:
                shutil.copy2(str(src), str(dest))
            console.ok("已加入素材：%s" % dest)
        return 0
    if args.action == "remove":
        if not args.files:
            console.error("请提供素材名。")
            return 1
        for name in args.files:
            target = (materials_dir() / name).resolve()
            if not str(target).startswith(str(materials_dir().resolve())):
                console.error("非法路径：%s" % name)
                continue
            if target.is_dir():
                shutil.rmtree(str(target))
            elif target.exists():
                target.unlink()
            else:
                console.error("不存在：%s" % name)
        return 0
    if args.action == "clear":
        if not req.confirm("清空 materials 中所有素材？", default=False):
            return 0
        if materials_dir().exists():
            for child in materials_dir().iterdir():
                if child.is_dir():
                    shutil.rmtree(str(child))
                else:
                    child.unlink()
        console.ok("materials 已清空。")
        return 0
    try:
        bundle = load_materials(ensure_tool=req.ensure_command)
    except MaterialError as exc:
        console.error(str(exc))
        return 1
    if args.json:
        print(json.dumps(bundle.to_dict(), ensure_ascii=False, indent=2))
        return 0
    console.section("materials")
    console.detail("目录：%s" % bundle.directory, indent=2)
    console.detail(bundle.summary(), indent=2)
    for name in bundle.files:
        console.print("  - %s" % name)
    for item in bundle.skipped:
        console.warn(item)
    for item in bundle.warnings:
        console.warn(item)
    return 0


def cmd_sessions(args, cfg, console):
    if args.action == "latest":
        session = latest_session()
        if not session:
            console.info("没有历史会话。")
            return 0
        console.print(json.dumps(session.to_dict(), ensure_ascii=False, indent=2)[:12000])
        return 0
    if args.action == "show" and args.session_id:
        session = load_session(args.session_id)
        if not session:
            console.error("找不到会话：%s" % args.session_id)
            return 1
        console.print(json.dumps(session.to_dict(), ensure_ascii=False, indent=2)[:20000])
        return 0
    rows = list_sessions()
    if not rows:
        console.info("没有会话。运行 chxhx 或 chxhx do 开始。")
        return 0
    console.section("会话")
    for row in rows:
        console.detail("%-28s %-6s %s" % (row["id"], row["mode"], row["title"]), indent=2)
    return 0


def cmd_doctor(args, cfg, console, req):
    ok = True
    console.section("chxhx 环境")
    console.detail("版本：%s · %s" % (__version__, AUTHOR), indent=2)
    console.detail("Python：%s" % sys.version.split()[0], indent=2)
    console.detail("存储根：%s" % home(), indent=2)
    try:
        ensure_layout()
        console.ok("存储目录可写")
    except Exception as exc:
        console.error(str(exc))
        ok = False
    console.detail("配置：%s" % config_path(), indent=2)
    console.detail("API Key：%s" % cfg.masked_key(), indent=2)
    console.detail("安全模式：%s · 联网：%s · 自动快照：%s" % (
        "开启（额外消耗额度）" if cfg.safe_mode else "关闭",
        "开启" if cfg.web_access else "关闭",
        "开启" if cfg.auto_snapshot else "关闭",
    ), indent=2)
    if not cfg.api_key:
        console.warn("未配置 API Key；运行 chxhx setup。")
    for command, package, reason in (
        ("git", "git", "Git 操作"), ("pdftotext", "poppler", "PDF 素材"),
        ("node", "nodejs", "Node.js 项目"), ("pytest", "python-pytest", "pytest"),
    ):
        found = shutil.which(command)
        if found:
            console.detail("✓ %-10s %s" % (command, found), indent=2)
        else:
            console.detail("✗ %-10s 未安装（%s）" % (command, reason), indent=2)
            if args.fix:
                try:
                    req.ensure_command(command, package, reason, prompt=True)
                except RequirementError as exc:
                    console.warn(str(exc))
    apk_missing = [name for name in ("aapt2", "dx", "apksigner") if not shutil.which(name)]
    if apk_missing:
        console.detail("APK 工具链缺少：%s；运行 chxhx setup-apk" % ", ".join(apk_missing), indent=2)
    else:
        console.detail("✓ APK 工具链就绪", indent=2)
    try:
        bundle = load_materials()
        console.detail("素材：%s" % bundle.summary(), indent=2)
    except Exception as exc:
        console.warn("素材检查失败：%s" % exc)
    console.print("")
    if ok:
        console.ok("环境检查完成。")
    else:
        console.error("存在需要处理的问题。")
    return 0 if ok else 1


def cmd_init(args, cfg, console, req):
    path = ensure_allowed_workspace(_workspace(args.path))
    path.mkdir(parents=True, exist_ok=True)
    console.ok("工作区：%s" % path)
    if args.git:
        try:
            req.ensure_git()
        except RequirementError as exc:
            console.warn(str(exc))
            return 1
        code = subprocess_run(["git", "init"], path)
        console.ok("git init 完成") if code == 0 else console.warn("git init 失败")
    return 0


def subprocess_run(args, cwd):
    import subprocess
    try:
        return subprocess.run(args, cwd=str(cwd), timeout=60).returncode
    except (OSError, Exception):
        return 1


def cmd_run(args, cfg, console, req):
    workspace = _workspace(args.workspace)
    ctx = ToolContext(workspace=workspace, config=cfg, console=console,
                      assume_yes=args.yes, confirm=console.confirm)
    result = tool_run_command(ctx, {"command": " ".join(args.shell_command), "timeout": args.timeout})
    console.print(result)
    return 0 if "退出码：0" in result else 1


def cmd_test(args, cfg, console, req):
    workspace = _workspace(args.workspace)
    req.ensure_for_workspace(workspace)
    ctx = ToolContext(workspace=workspace, config=cfg, console=console,
                      assume_yes=True, confirm=console.confirm)
    result = tool_run_tests(ctx, {"timeout": args.timeout})
    console.print(result)
    return 0 if "退出码：0" in result else 1


def _report_saved_session(console, exc):
    """ApiError 中断时，本轮上下文已经落盘；提示用户怎么续上。"""
    session_id = getattr(exc, "session_id", "")
    if session_id:
        console.detail("本轮上下文已保存，继续：chxhx chat --resume %s" % session_id, indent=2)


def _run_task(args, cfg, console, req, mode, task, read_only=False, session=None, max_steps=None):
    workspace = ensure_allowed_workspace(_workspace(args.workspace))
    workspace.mkdir(parents=True, exist_ok=True)
    cfg = _config_for_args(args)
    ensure_api_key(cfg, req, console)
    if session is None:
        session = new_session(workspace, mode, title=task[:60] or "chxhx 会话")
    try:
        result = run_agent(
            workspace, task, cfg, mode=mode, console=console,
            history=session.messages if session.messages else None,
            max_steps=max_steps or cfg.max_steps,
            read_only=read_only, assume_yes=getattr(args, "yes", False),
            requirements=req, session=session,
            allowed_roots=allowed_workspace_roots(),
        )
    except (AgentError, ApiError) as exc:
        console.error(str(exc))
        _report_saved_session(console, exc)
        return 1, None
    _print_agent_result(console, result)
    return (0 if result.ok else 1), result


def cmd_do(args, cfg, console, req):
    task = " ".join(args.task).strip()
    code, _ = _run_task(args, cfg, console, req, "code", task)
    return code


def cmd_ask(args, cfg, console, req):
    task = " ".join(args.question).strip()
    workspace = ensure_allowed_workspace(_workspace(args.workspace))
    cfg = _config_for_args(args)
    ensure_api_key(cfg, req, console)
    session = new_session(workspace, "ask", title=task[:60] or "chxhx 问答")
    try:
        result = run_agent(
            workspace, "请回答：" + task, cfg, mode="ask", console=console,
            history=None, max_steps=cfg.max_steps, read_only=True,
            assume_yes=True, requirements=req, session=session,
            allowed_roots=allowed_workspace_roots(),
        )
    except (AgentError, ApiError) as exc:
        console.error(str(exc))
        _report_saved_session(console, exc)
        return 1
    console.section("回答")
    console.detail(result.summary or "（没有回答）", indent=2)
    return 0 if result.ok else 1


def cmd_review(args, cfg, console, req):
    workspace = ensure_allowed_workspace(_workspace(args.workspace))
    cfg = _config_for_args(args)
    ensure_api_key(cfg, req, console)
    task = "请审查当前工作区的代码"
    if args.diff:
        task += "，重点审查 Git diff"
    task += "。只读，不要修改文件；按严重程度输出问题和建议。"
    session = new_session(workspace, "review", title="代码审查")
    try:
        result = run_agent(
            workspace, task, cfg, mode="review", console=console, history=None,
            max_steps=cfg.max_steps, read_only=True, assume_yes=True,
            requirements=req, session=session,
            allowed_roots=allowed_workspace_roots(),
        )
    except (AgentError, ApiError) as exc:
        console.error(str(exc))
        _report_saved_session(console, exc)
        return 1
    console.section("审查结果")
    console.detail(result.summary or "（无结果）", indent=2)
    return 0 if result.ok else 1


def cmd_fix(args, cfg, console, req):
    task = " ".join(args.task).strip() or "运行项目测试，定位并修复失败；保持现有行为，补必要的回归测试。"
    code, _ = _run_task(args, cfg, console, req, "code", task)
    return code


def cmd_lan(args, cfg, console, req):
    """手机端局域网服务：ChxHx 的权威源（任务队列 / 状态 / 日志 / 文件）。"""
    from . import lan

    workspace = ensure_allowed_workspace(_workspace(args.workspace))
    workspace.mkdir(parents=True, exist_ok=True)
    if not cfg.api_key and not (args.show_code or args.new_code):
        console.warn("尚未配置 DeepSeek API Key：手机端收到任务后会因缺少 Key 失败。先运行 chxhx setup。")
    server = lan.LanServer(cfg, workspace, host=args.host, port=args.port, console=console)
    if args.new_code:
        server.rotate_code()
        console.ok("新的配对码：%s" % server.pair_code)
        return 0
    if args.show_code:
        console.print(server.pair_code)
        return 0
    httpd = lan.build_server(server)
    server.start()
    ip = lan.local_ip()
    console.section("ChxHx 手机端局域网服务")
    console.detail("监听：http://%s:%d（本机 %s:%d）" % (ip, server.port, "127.0.0.1", server.port), indent=2)
    console.detail("配对码：%s（在电脑浏览器里输入）" % server.pair_code, indent=2)
    console.detail("工作区：%s" % workspace, indent=2)
    console.detail("权威源在这里：任务队列、运行状态、日志、文件都由手机端保存。", indent=2)
    console.print("")
    console.ok("电脑浏览器直接打开：http://%s:%d/  输入配对码即可远控（电脑不用装 chxhx/termux）" % (ip, server.port))
    console.info("手机自己也能用浏览器打开 http://127.0.0.1:%d/ 当控制台。按 Ctrl+C 停止服务。" % server.port)
    try:
        httpd.serve_forever(poll_interval=0.3)
    finally:
        server.stop()
        httpd.server_close()
    return 0


def cmd_web(args, cfg, console, req):
    """电脑端 Web 控制台：本机 127.0.0.1 提供界面，桥接到手机端。"""
    from . import console as webconsole

    phone = args.phone
    if not phone:
        phone = console.ask("手机端地址（例如 192.168.1.5:%d）" % 8765, default="")
    if not phone:
        console.error(
            "需要 --phone IP:PORT，例如：chxhx web --phone 192.168.1.5:8765\n"
            "提示：手机端 chxhx lan 已经自带 Web 控制台，电脑浏览器直接打开 http://手机IP:8765/ 即可远控，"
            "不需要在电脑上跑 chxhx web。"
        )
        return 2
    try:
        httpd, bridge = webconsole.build_server(
            phone, port=args.port, host=args.host, code=args.code or "",
        )
    except OSError as exc:
        console.error("无法监听 %s:%s：%s" % (args.host, args.port, exc))
        return 1
    bridge.start()
    url = "http://%s:%d/" % ("127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host, args.port)
    console.section("ChxHx 电脑端 Web 控制台")
    console.detail("界面地址：%s" % url, indent=2)
    console.detail("手机端：%s（%s）" % (bridge.phone, "已配对" if bridge.token else "等待配对"), indent=2)
    if not bridge.token:
        console.info("打开界面后输入手机端 chxhx lan 显示的配对码；也可以下次加 --code 配对码直接连。")
    console.info("按 Ctrl+C 停止控制台。")
    if not args.no_open:
        webconsole.open_browser(url)
    try:
        httpd.serve_forever(poll_interval=0.3)
    finally:
        bridge.stop()
        httpd.server_close()
    return 0


def cmd_chat(args, cfg, console, req):
    if getattr(args, "project", ".") not in (".", ""):
        args.workspace = str(find_project(args.project, projects_dir=cfg.projects_path()))
    workspace = ensure_allowed_workspace(_workspace(args.workspace))
    workspace.mkdir(parents=True, exist_ok=True)
    cfg = _config_for_args(args)
    ensure_api_key(cfg, req, console)
    mode = "app" if (workspace / "app.json").exists() else "code"
    session = None if args.new else (load_session(args.resume) if args.resume else latest_session())
    if session and Path(session.workspace) != workspace:
        session = None
    if not session:
        session = new_session(workspace, mode, title="ChxHx 会话")
    console.section("ChxHx Chat")
    console.detail("工作区：%s" % workspace, indent=2)
    console.detail("模式：%s" % ("应用制作" if mode == "app" else "通用编程"), indent=2)
    console.detail("会话：%s" % session.id, indent=2)
    console.detail("命令：/exit /help /run <cmd> /test /diff /materials /balance /validate /apk /serve /snapshot /rollback /clear", indent=2)
    while True:
        try:
            text = input("\n你> ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print("\n再见。")
            return 0
        if not text:
            continue
        if text in ("/exit", "/quit", "exit", "quit"):
            return 0
        if text == "/help":
            console.detail("直接输入需求让 Agent 修改；/run /test /diff /materials /balance /validate /apk /serve /snapshot /rollback /clear /exit", indent=2)
            continue
        if text == "/clear":
            session = new_session(workspace, mode, title="ChxHx 会话")
            console.ok("已新建会话：%s" % session.id)
            continue
        if text == "/validate":
            report = validate_project(workspace)
            console.print(report.text(include_checks=True))
            continue
        if text == "/apk":
            try:
                result = build_apk(workspace, cfg, console)
                console.ok("APK：%s" % result.path)
            except BuildError as exc:
                console.error(str(exc))
            continue
        if text == "/serve":
            serve(workspace, console=console, open_browser=True)
            continue
        if text.startswith("/run "):
            ctx = ToolContext(workspace=workspace, config=cfg, console=console,
                              assume_yes=True, confirm=console.confirm,
                              allowed_roots=allowed_workspace_roots())
            console.print(tool_run_command(ctx, {"command": text[5:].strip(), "timeout": 300}))
            continue
        if text == "/test":
            ctx = ToolContext(workspace=workspace, config=cfg, console=console,
                              assume_yes=True, confirm=console.confirm,
                              allowed_roots=allowed_workspace_roots())
            console.print(tool_run_tests(ctx, {}))
            continue
        if text == "/diff":
            ctx = ToolContext(workspace=workspace, config=cfg, console=console,
                              assume_yes=True, confirm=console.confirm,
                              allowed_roots=allowed_workspace_roots())
            console.print(tool_git_diff(ctx, {}))
            continue
        if text == "/materials":
            try:
                bundle = load_materials()
                console.detail(bundle.summary(), indent=2)
            except Exception as exc:
                console.error(str(exc))
            continue
        if text == "/snapshot":
            _print_snapshots(workspace, console)
            continue
        if text.startswith("/rollback"):
            parts = text.split()
            target = parts[1] if len(parts) > 1 else None
            row = resolve_snapshot(workspace, target)
            if not row:
                console.error("没有快照可用。")
                continue
            if not console.confirm(
                "把 %s 覆盖回快照 %s？快照之后新建的文件会被删除。" % (workspace, row["id"]),
                default=False,
            ):
                console.info("已取消。")
                continue
            restored = restore_snapshot(workspace, row["id"])
            if not restored.get("ok"):
                console.error(restored.get("reason") or "回滚失败。")
                continue
            console.ok("已回滚到 %s：覆盖 %d 个文件，删除 %d 个新增文件。" % (
                restored["snapshot"], restored.get("restored", 0), len(restored.get("removed") or [])))
            continue
        if text == "/balance":
            try:
                balance = _balance_client(cfg).get_balance(timeout=20)
                _render_balance(console, cfg, balance)
            except ApiError as exc:
                console.error(str(exc))
            continue
        try:
            result = run_agent(
                workspace, text, cfg, mode=mode, console=console,
                history=session.messages if session.messages else None,
                max_steps=cfg.max_steps, assume_yes=args.yes,
                requirements=req, session=session,
                allowed_roots=allowed_workspace_roots(),
            )
        except (AgentError, ApiError) as exc:
            console.error(str(exc))
            _report_saved_session(console, exc)
            # 本轮上下文已落盘：重新载入会话，下一轮继续时不会丢
            session = load_session(getattr(exc, "session_id", "") or session.id) or session
            continue
        session = load_session(result.session_id) or session
        _print_agent_result(console, result)


def main(argv=None):
    ensure_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    console = Console(color=False if args.no_color else None, verbose=args.verbose)
    if not args.command:
        return print_help(console)
    if args.command == "help":
        return print_help(console, getattr(args, "name", None))
    if args.command == "version":
        console.print("%s %s" % (APP_NAME, VERSION_DISPLAY))
        console.print("开发组：%s" % AUTHOR)
        console.print("Python %s · %s" % (sys.version.split()[0], sys.platform))
        return 0
    if args.command == "tools":
        return cmd_tools(args, None, console)
    if args.command == "paths":
        try:
            ensure_layout()
        except ChxhxError as exc:
            console.error(str(exc))
            return 2
        return cmd_paths(args, None, console)

    req = RequirementManager(console, assume_yes=getattr(args, "yes", False))
    try:
        req.ensure_storage()
        cfg = _config_for_args(args)
    except (ChxhxError, ConfigError) as exc:
        console.error(str(exc))
        return 2

    if args.command in appcli.COMMANDS:
        try:
            return appcli.run(args, cfg, console, req)
        except (ChxhxError, AgentError, ApiError, BuildError) as exc:
            console.error(str(exc))
            return 1

    handlers = {
        "setup": cmd_setup,
        "config": cmd_config,
        "balance": cmd_balance,
        "chat": cmd_chat,
        "do": cmd_do,
        "ask": cmd_ask,
        "review": cmd_review,
        "fix": cmd_fix,
        "test": cmd_test,
        "run": cmd_run,
        "lan": cmd_lan,
        "web": cmd_web,
        "materials": cmd_materials,
        "sessions": cmd_sessions,
        "snapshot": cmd_snapshot,
        "backup": cmd_backup,
        "init": cmd_init,
        "doctor": cmd_doctor,
    }
    try:
        if args.command == "doctor":
            return cmd_doctor(args, cfg, console, req)
        if args.command == "materials":
            return cmd_materials(args, cfg, console, req)
        if args.command == "init":
            return cmd_init(args, cfg, console, req)
        if args.command == "run":
            return cmd_run(args, cfg, console, req)
        if args.command == "test":
            return cmd_test(args, cfg, console, req)
        handler = handlers.get(args.command)
        if not handler:
            parser.error("未知命令：%s" % args.command)
        if args.command in ("setup", "config", "sessions", "balance", "snapshot", "backup"):
            return handler(args, cfg, console)
        return handler(args, cfg, console, req)
    except KeyboardInterrupt:
        console.print("\n已中断。")
        return 130
    except ApiError as exc:
        console.error(str(exc))
        return 1
    except AgentError as exc:
        console.error(str(exc))
        return 1
    except ChxhxError as exc:
        console.error(str(exc))
        return 1
    except BrokenPipeError:
        return 0
    except Exception as exc:
        console.error("未预期错误：%s: %s" % (type(exc).__name__, exc))
        if getattr(args, "verbose", False):
            import traceback
            traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
