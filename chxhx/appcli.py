"""ChxHx 的应用制作 / 预览 / APK 命令。

来自AppForge；
通用编程命令仍在 cli.py。
"""

import json
import shutil
import subprocess
import zipfile
from pathlib import Path

from . import __version__
from .agent import run_agent
from .apk import build_apk, ensure_android_jar, setup_apk, toolchain_status
from .assets import ensure_pwa_icons
from .config import (
    find_project,
    load_app_meta,
    project_meta_defaults,
    save_app_meta,
)
from .errors import BuildError, ChxhxError, ConfigError, MaterialError
from .material import load_materials
from .server import serve
from .sessions import new_session
from .storage import allowed_workspace_roots, ensure_allowed_workspace, keystore_path, workspace_dir
from .ui import Console
from .utils import ensure_dir, human_bytes, human_duration, slugify, truncate, which
from .validator import format_for_tool, validate_project


COMMANDS = (
    "new", "make", "improve", "validate", "serve", "apk", "setup-apk",
    "install", "export", "demo", "list", "material",
)


def register(sub):
    p = sub.add_parser("new", aliases=["make"], help="用 Agent 从零制作一个应用")
    p.add_argument("idea", nargs="*", help="应用想法")
    p.add_argument("--name", help="应用名称")
    p.add_argument("--dir", help="项目目录")
    p.add_argument("--target", choices=["web", "python"], default="web")
    p.add_argument("--model")
    p.add_argument("--max-steps", type=int)
    p.add_argument("--think", nargs="?", const="high", default=None, metavar="LEVEL",
                   choices=["off", "low", "high", "max"],
                   help="思考档位：off / low / high / max（不带值等于 high）")
    p.add_argument("--no-shell", action="store_true")
    p.add_argument("--apk", dest="apk", action="store_true", default=None)
    p.add_argument("--no-apk", dest="apk", action="store_false")
    p.add_argument("--open", action="store_true")
    p.add_argument("--force", action="store_true")
    p.add_argument("--yes", action="store_true")

    p = sub.add_parser("improve", help="让 Agent 修改已有应用")
    p.add_argument("project", help="项目目录或目录名")
    p.add_argument("request", nargs="+", help="修改需求")
    p.add_argument("--max-steps", type=int)
    p.add_argument("--think", nargs="?", const="high", default=None, metavar="LEVEL",
                   choices=["off", "low", "high", "max"],
                   help="思考档位：off / low / high / max（不带值等于 high）")
    p.add_argument("--no-shell", action="store_true")
    p.add_argument("--apk", dest="apk", action="store_true", default=None)
    p.add_argument("--no-apk", dest="apk", action="store_false")
    p.add_argument("--open", action="store_true")
    p.add_argument("--yes", action="store_true")

    p = sub.add_parser("validate", help="校验应用项目")
    p.add_argument("project", nargs="?", default=".")
    p.add_argument("--json", action="store_true")
    p.add_argument("--checks", action="store_true")

    p = sub.add_parser("serve", help="启动本地预览服务器")
    p.add_argument("project", nargs="?", default=".")
    p.add_argument("--port", type=int, default=8080)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--no-open", action="store_true")

    p = sub.add_parser("apk", help="把 Web 项目打包成 Android APK")
    p.add_argument("project", nargs="?", default=".")
    p.add_argument("--output")
    p.add_argument("--android-jar")

    p = sub.add_parser("setup-apk", help="安装 Termux APK 构建工具链")
    p.add_argument("--yes", action="store_true")
    p.add_argument("--download-only", action="store_true")

    p = sub.add_parser("install", help="构建并打开 APK 安装器")
    p.add_argument("project", nargs="?", default=".")
    p.add_argument("--no-build", action="store_true")
    p.add_argument("--android-jar")

    p = sub.add_parser("export", help="导出项目源码 zip")
    p.add_argument("project", nargs="?", default=".")
    p.add_argument("--output")

    p = sub.add_parser("demo", help="生成内置演示应用（不调用 API）")
    p.add_argument("--dir")
    p.add_argument("--apk", action="store_true")
    p.add_argument("--open", action="store_true")
    p.add_argument("--force", action="store_true")

    p = sub.add_parser("list", help="列出应用项目")
    p.add_argument("--all", action="store_true")

    p = sub.add_parser("material", help="查看 material 资料（兼容旧命令）")
    p.add_argument("--json", action="store_true")


def _require_api(cfg, console):
    if cfg.api_key:
        return True
    console.error("尚未配置 API Key。")
    console.detail("运行：chxhx setup", indent=2)
    return False


def _get_idea(args, console):
    idea = " ".join(getattr(args, "idea", []) or []).strip()
    if idea:
        return idea
    console.print("")
    console.print("用一两句话描述你想做的应用。例如：")
    console.detail("一个离线记账应用，支持分类、月度统计和数据导出。")
    try:
        idea = input("\n应用想法> ").strip()
    except EOFError:
        idea = ""
    if not idea:
        raise ChxhxError("没有输入应用想法。")
    return idea


def _project_from_args(args, cfg):
    if getattr(args, "dir", None):
        project = Path(args.dir).expanduser()
        if not project.is_absolute():
            project = workspace_dir() / project
        return project.resolve()
    title = getattr(args, "name", None) or " ".join(getattr(args, "idea", []) or []) or "app"
    return (cfg.projects_path() / slugify(title, "app")).resolve()


def _prepare_project(project, title, target, force, console):
    project = Path(project).resolve()
    project = ensure_allowed_workspace(project)
    if project.exists() and any(project.iterdir()) and not force:
        raise ChxhxError("目录已存在且非空：%s\n修改现有项目请用 chxhx improve。" % project)
    ensure_dir(project)
    meta = project_meta_defaults(project, title=title, target=target)
    if (project / "app.json").exists() and not force:
        meta = load_app_meta(project, create=False)
    save_app_meta(project, meta)
    return meta


def _finalize_web(project, meta, console):
    if meta.get("target") != "web":
        return
    try:
        made = ensure_pwa_icons(project, meta)
        if made:
            console.detail("已补齐 PWA 图标：%s" % ", ".join(made), indent=2)
    except OSError as exc:
        console.warn("生成 PWA 图标失败：%s" % exc)


def _maybe_apk(project, cfg, console, explicit=None):
    meta = load_app_meta(project, create=False)
    if meta.get("target") == "python":
        if explicit:
            console.warn("Python 目标不能打包 APK；直接运行 python3 main.py。")
        return None
    if explicit is False:
        return None
    should = cfg.auto_apk if explicit is None else bool(explicit)
    if not should:
        return None
    status = toolchain_status(cfg)
    if status.missing:
        message = "APK 工具链未就绪：%s" % ", ".join(status.missing)
        if explicit:
            console.error(message)
            console.detail("运行：chxhx setup-apk", indent=2)
        else:
            console.warn(message + "，已跳过自动打包。")
        return None
    try:
        return build_apk(project, cfg, console)
    except BuildError as exc:
        if explicit:
            raise
        console.warn("自动打包 APK 失败：%s" % truncate(str(exc), 500, "…"))
        return None


def _run_agent(project, task, cfg, console, req, target="web", args=None):
    mode = "app" if target == "web" else "code"
    session = new_session(project, mode, title=task[:60] or "ChxHx 应用")
    result = run_agent(
        project, task, cfg, mode=mode, console=console,
        session=session, requirements=req,
        assume_yes=bool(getattr(args, "yes", False)),
        allowed_roots=allowed_workspace_roots(),
    )
    if target == "web" and result.ok:
        meta = load_app_meta(project, create=False)
        _finalize_web(project, meta, console)
        report = validate_project(project)
        result.validation = report
        result.ok = bool(report.ok)
        if not result.ok:
            result.error = "应用校验未通过：%s" % "; ".join(report.errors[:5])
    return result


def _print_result(result, console, cfg, apk_result=None):
    console.section("完成")
    if result.summary:
        console.detail(result.summary, indent=2)
    if result.material_summary and "为空" not in result.material_summary:
        console.detail("资料：%s" % result.material_summary, indent=2)
    console.print("")
    console.detail("项目：%s" % result.workspace, indent=2)
    if result.validation is not None:
        console.detail("校验：%s（%d 错误 / %d 警告）" % (
            "通过" if result.validation.ok else "未通过",
            len(result.validation.errors), len(result.validation.warnings),
        ), indent=2)
    console.detail("步数：%d · 耗时：%s · Token：%s" % (
        result.steps, human_duration(result.elapsed), result.usage.get("total_tokens", 0)
    ), indent=2)
    if getattr(result, "files_written", 0):
        console.detail("写入文件：%d 个" % result.files_written, indent=2)
    if result.session_path:
        console.detail("日志：%s" % result.session_path, indent=2)
    if apk_result:
        console.ok("APK：%s（%s）" % (apk_result.path, human_bytes(apk_result.size)))
        console.detail("安装：chxhx install %s" % result.workspace, indent=2)
    console.print("")
    console.detail("继续修改：chxhx improve %s \"要改什么\"" % result.workspace, indent=2)
    console.detail("本机预览：chxhx serve %s" % result.workspace, indent=2)
    if result.validation is not None and result.validation.errors:
        console.section("未通过项")
        for item in result.validation.errors[:10]:
            console.error(item)
    if not result.ok and result.error:
        console.error(result.error)


def cmd_new(args, cfg, console, req):
    if not _require_api(cfg, console):
        return 1
    idea = _get_idea(args, console)
    title = args.name or idea.splitlines()[0][:30] or "未命名应用"
    project = _project_from_args(args, cfg)
    _prepare_project(project, title, args.target, args.force, console)
    console.section("开始制作")
    console.detail("名称：%s" % title, indent=2)
    console.detail("目录：%s" % project, indent=2)
    result = _run_agent(project, idea, cfg, console, req, target=args.target, args=args)
    apk_result = _maybe_apk(project, cfg, console, explicit=args.apk)
    _print_result(result, console, cfg, apk_result)
    if args.open and result.ok:
        serve(project, console=console, open_browser=True)
    return 0 if result.ok else 1


def cmd_improve(args, cfg, console, req):
    if not _require_api(cfg, console):
        return 1
    project = find_project(args.project, projects_dir=cfg.projects_path())
    project = ensure_allowed_workspace(project)
    request = " ".join(args.request).strip()
    if not request:
        raise ChxhxError("请提供修改需求。")
    meta = load_app_meta(project, create=False)
    console.section("改进项目")
    console.detail("项目：%s" % project, indent=2)
    result = _run_agent(
        project, request, cfg, console, req,
        target=meta.get("target", "web"), args=args,
    )
    apk_result = _maybe_apk(project, cfg, console, explicit=args.apk)
    _print_result(result, console, cfg, apk_result)
    if args.open and result.ok:
        serve(project, console=console, open_browser=True)
    return 0 if result.ok else 1


def cmd_validate(args, cfg, console, req):
    project = find_project(args.project, projects_dir=cfg.projects_path())
    project = ensure_allowed_workspace(project)
    report = validate_project(project)
    if args.json:
        print(format_for_tool(report))
        return 0 if report.ok else 1
    console.section("校验 · %s" % load_app_meta(project, create=False).get("title", project.name))
    for line in report.text(include_checks=args.checks).splitlines():
        text = line.strip()
        if text.startswith("[错误]"):
            console.error(text[4:].strip())
        elif text.startswith("[警告]"):
            console.warn(text[4:].strip())
        elif text.startswith("[通过]"):
            console.detail("✓ " + text[4:].strip(), indent=2)
        else:
            console.detail(line, indent=0)
    return 0 if report.ok else 1


def cmd_serve(args, cfg, console, req):
    project = find_project(args.project, projects_dir=cfg.projects_path())
    project = ensure_allowed_workspace(project)
    return serve(
        project, host=args.host, port=args.port,
        open_browser=not args.no_open, console=console,
    )


def cmd_apk(args, cfg, console, req):
    project = find_project(args.project, projects_dir=cfg.projects_path())
    project = ensure_allowed_workspace(project)
    if args.android_jar:
        cfg.android_jar = str(Path(args.android_jar).expanduser())
    console.section("打包 Android APK")
    console.detail("项目：%s" % project, indent=2)
    try:
        result = build_apk(project, cfg, console, output_name=args.output)
    except BuildError as exc:
        console.error(str(exc))
        console.detail("首次使用先运行：chxhx setup-apk", indent=2)
        return 1
    console.section("APK 就绪")
    console.detail("文件：%s" % result.path, indent=2)
    console.detail("大小：%s" % human_bytes(result.size), indent=2)
    console.detail("包名：%s · 版本：%s" % (result.package, result.version), indent=2)
    console.detail("SHA256：%s" % result.sha256, indent=2)
    if result.log_path:
        console.detail("构建日志：%s" % result.log_path, indent=2)
    console.detail("安装：chxhx install %s" % project, indent=2)
    return 0


def cmd_setup_apk(args, cfg, console, req):
    console.section("安装 APK 构建工具链")
    if args.download_only:
        jar = ensure_android_jar(cfg, console=console)
        console.ok("android.jar：%s" % jar)
        return 0
    try:
        setup_apk(cfg, console=console, assume_yes=args.yes)
    except BuildError as exc:
        console.error(str(exc))
        return 1
    return 0


def cmd_install(args, cfg, console, req):
    project = find_project(args.project, projects_dir=cfg.projects_path())
    project = ensure_allowed_workspace(project)
    if args.android_jar:
        cfg.android_jar = str(Path(args.android_jar).expanduser())
    apk = None
    if not args.no_build:
        try:
            apk = build_apk(project, cfg, console).path
        except BuildError as exc:
            console.error(str(exc))
            return 1
    else:
        dist = project / "dist"
        candidates = sorted(dist.glob("*.apk"), key=lambda p: p.stat().st_mtime, reverse=True) if dist.exists() else []
        if not candidates:
            console.error("dist 中没有 APK；先运行 chxhx apk %s" % project)
            return 1
        apk = candidates[0]
    opener = which("termux-open")
    if not opener:
        console.info("当前环境没有 termux-open。APK：%s" % apk)
        if which("adb"):
            console.detail("可运行：adb install -r %s" % apk, indent=2)
        return 0
    open_path = apk
    shared = Path.home() / "storage" / "shared"
    if shared.exists():
        try:
            dest = shared / "Download" / apk.name
            ensure_dir(dest.parent)
            shutil.copy2(str(apk), str(dest))
            open_path = dest
        except OSError:
            pass
    try:
        code = subprocess.run(
            [opener, "--content-type", "application/vnd.android.package-archive", str(open_path)],
            capture_output=True, text=True, timeout=60,
        ).returncode
    except (OSError, subprocess.TimeoutExpired) as exc:
        console.warn("调用 termux-open 失败：%s" % exc)
        code = 1
    if code == 0:
        console.ok("已打开系统安装器：%s" % open_path)
        console.detail("如被拦截，请允许 Termux 安装未知应用。", indent=2)
    else:
        console.warn("termux-open 返回 %s，请手动安装：%s" % (code, open_path))
    return 0


def cmd_export(args, cfg, console, req):
    project = find_project(args.project, projects_dir=cfg.projects_path())
    project = ensure_allowed_workspace(project)
    meta = load_app_meta(project, create=False)
    slug = meta.get("slug") or slugify(project.name)
    out = Path(args.output).expanduser() if args.output else project / "dist" / ("%s-source.zip" % slug)
    if not out.is_absolute():
        out = Path.cwd() / out
    ensure_dir(out.parent)
    skip = {".chxhx", ".git", "build", "dist", "node_modules", "__pycache__", ".venv"}
    count = 0
    with zipfile.ZipFile(str(out), "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(project.rglob("*")):
            if path.is_dir():
                continue
            rel = path.relative_to(project)
            if any(part in skip for part in rel.parts):
                continue
            zf.write(str(path), str(Path(slug) / rel))
            count += 1
    console.ok("已导出 %d 个文件：%s（%s）" % (count, out, human_bytes(out.stat().st_size)))
    return 0


def cmd_demo(args, cfg, console, req):
    target = Path(args.dir).expanduser() if args.dir else cfg.projects_path() / "demo-ledger"
    if not target.is_absolute():
        target = workspace_dir() / target
    target = target.resolve()
    target = ensure_allowed_workspace(target)
    template = Path(__file__).resolve().parent / "templates" / "demo"
    if not template.exists():
        console.error("找不到内置演示模板：%s" % template)
        return 1
    if target.exists() and any(target.iterdir()) and not args.force:
        console.error("目标目录已存在且非空：%s（使用 --force 覆盖演示文件）" % target)
        return 1
    ensure_dir(target)
    shutil.copytree(str(template), str(target), dirs_exist_ok=True)
    meta = load_app_meta(target, create=False)
    generator = "ChxHx %s" % __version__
    if meta.get("generator") != generator:
        meta["generator"] = generator
        save_app_meta(target, meta)
    _finalize_web(target, meta, console)
    report = validate_project(target)
    console.section("演示应用已生成")
    console.detail("项目：%s" % target, indent=2)
    console.detail("校验：%s" % report.text(), indent=2)
    if not report.ok:
        return 1
    if args.apk:
        try:
            result = build_apk(target, cfg, console)
            console.ok("APK：%s（%s）" % (result.path, human_bytes(result.size)))
        except BuildError as exc:
            console.error(str(exc))
            return 1
    if args.open:
        serve(target, console=console, open_browser=True)
    else:
        console.detail("预览：chxhx serve %s" % target, indent=2)
        console.detail("打包：chxhx apk %s" % target, indent=2)
    return 0


def cmd_list(args, cfg, console, req):
    roots = [cfg.projects_path()]
    if args.all:
        roots.append(Path.cwd())
    projects = {}
    for root in roots:
        if not root.exists():
            continue
        try:
            for meta_path in root.glob("*/app.json"):
                project = meta_path.parent
                if project not in projects:
                    projects[project] = load_app_meta(project, create=False)
        except OSError:
            continue
    if not projects:
        console.info("还没有应用项目。运行 chxhx demo 或 chxhx new \"你的想法\"。")
        return 0
    console.section("应用项目")
    rows = []
    for project, meta in projects.items():
        try:
            mtime = max((p.stat().st_mtime for p in project.rglob("*") if p.is_file()), default=0)
        except OSError:
            mtime = 0
        rows.append((mtime, meta.get("title") or project.name, meta.get("target", "web"), project))
    for _, title, target, project in sorted(rows, reverse=True):
        console.print("  %-18s %-6s %s" % (truncate(title, 18, "…"), target, project))
    return 0


def cmd_material(args, cfg, console, req):
    try:
        bundle = load_materials(ensure_tool=req.ensure_command)
    except MaterialError as exc:
        console.error(str(exc))
        return 1
    if args.json:
        print(json.dumps(bundle.to_dict(), ensure_ascii=False, indent=2))
        return 0
    console.section("material 资料")
    console.detail("目录：%s" % bundle.directory, indent=2)
    console.detail(bundle.summary(), indent=2)
    for name in bundle.files:
        console.print("  - %s" % name)
    for item in bundle.skipped:
        console.warn(item)
    for item in bundle.warnings:
        console.warn(item)
    return 0


HANDLERS = {
    "new": cmd_new,
    "make": cmd_new,
    "improve": cmd_improve,
    "validate": cmd_validate,
    "serve": cmd_serve,
    "apk": cmd_apk,
    "setup-apk": cmd_setup_apk,
    "install": cmd_install,
    "export": cmd_export,
    "demo": cmd_demo,
    "list": cmd_list,
    "material": cmd_material,
}


def run(args, cfg, console, req):
    handler = HANDLERS.get(args.command)
    if not handler:
        return 1
    return handler(args, cfg, console, req)
