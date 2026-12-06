"""项目静态校验。

"""

import json
import re
import sys
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

from .config import load_app_meta
from .utils import human_bytes, is_relative_to, read_text

SKIP_DIRS = {".chxhx", ".git", "build", "dist", "node_modules", "__pycache__", ".idea", ".venv"}

RESOURCE_TAGS = {
    "script": ("src",),
    "link": ("href",),
    "img": ("src", "srcset"),
    "source": ("src", "srcset"),
    "video": ("src", "poster"),
    "audio": ("src",),
    "track": ("src",),
    "iframe": ("src",),
    "embed": ("src",),
    "object": ("data",),
    "input": ("src",),
}

EXTERNAL_OK_PREFIXES = (
    "#", "data:", "blob:", "mailto:", "tel:", "javascript:", "about:", "intent:",
)

PLACEHOLDER_PATTERNS = [
    ("TODO", "包含 TODO"),
    ("FIXME", "包含 FIXME"),
    ("Lorem ipsum", "包含 Lorem ipsum 占位文本"),
    ("占位文本", "包含“占位文本”"),
    ("敬请期待", "包含“敬请期待”"),
    ("Coming soon", "包含 Coming soon"),
]


@dataclass
class ValidationReport:
    project: str
    target: str
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    checks: list = field(default_factory=list)
    stats: dict = field(default_factory=dict)

    @property
    def ok(self):
        return not self.errors

    def to_dict(self):
        return {
            "ok": self.ok,
            "project": self.project,
            "target": self.target,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "checks": list(self.checks),
            "stats": dict(self.stats),
        }

    def add_error(self, message):
        if message not in self.errors:
            self.errors.append(message)

    def add_warning(self, message):
        if message not in self.warnings:
            self.warnings.append(message)

    def add_check(self, message):
        self.checks.append(message)

    def text(self, include_checks=False):
        lines = []
        if self.ok:
            lines.append("校验通过：%d 个文件，%s" % (self.stats.get("files", 0), human_bytes(self.stats.get("bytes", 0))))
        else:
            lines.append("校验失败：%d 个错误，%d 个警告" % (len(self.errors), len(self.warnings)))
        for item in self.errors:
            lines.append("  [错误] " + item)
        for item in self.warnings:
            lines.append("  [警告] " + item)
        if include_checks:
            for item in self.checks:
                lines.append("  [通过] " + item)
        return "\n".join(lines)


class _HTMLCollector(HTMLParser):
    def __init__(self):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.ids = set()
        self.refs = []          # (tag, attr, value)
        self.title_parts = []
        self.lang = ""
        self.viewport = ""
        self.metas = []
        self.inline_scripts = []  # dict: {"type": ..., "code": ...}
        self.inline_styles = []
        self.images = []        # (src, alt)
        self.inputs = 0
        self.inputs_labeled = 0
        self.buttons = 0
        self.inline_handlers = 0
        self._in_title = False
        self._in_script = False
        self._in_style = False
        self._script_type = ""
        self._script_buf = []
        self._style_buf = []

    @staticmethod
    def _attrs(attrs):
        result = {}
        for key, value in attrs:
            result[key.lower()] = value if value is not None else ""
        return result

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        data = self._attrs(attrs)
        if data.get("id"):
            self.ids.add(data["id"])
        if tag == "html" and data.get("lang"):
            self.lang = data["lang"]
        if tag == "meta":
            self.metas.append(data)
            if data.get("name", "").lower() == "viewport":
                self.viewport = data.get("content", "")
        if tag == "title":
            self._in_title = True
        if tag == "script":
            self._in_script = True
            self._script_type = (data.get("type") or "").lower()
            self._script_buf = []
        if tag == "style":
            self._in_style = True
            self._style_buf = []
        for attr, value in data.items():
            if attr.startswith("on") and value:
                self.inline_handlers += 1
        for attr in ("src", "href", "poster", "data", "action"):
            if data.get(attr):
                self.refs.append((tag, attr, data[attr]))
        if data.get("srcset"):
            self.refs.append((tag, "srcset", data["srcset"]))
        if tag == "img":
            self.images.append((data.get("src", ""), data.get("alt", "")))
        if tag == "input":
            self.inputs += 1
            if data.get("aria-label") or data.get("aria-labelledby") or data.get("id") or data.get("title") or data.get("placeholder"):
                self.inputs_labeled += 1
        if tag == "button":
            self.buttons += 1

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag.lower() in ("script", "style", "title"):
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "title":
            self._in_title = False
        if tag == "script":
            if self._in_script:
                self.inline_scripts.append(
                    {"type": self._script_type, "code": "".join(self._script_buf)}
                )
            self._in_script = False
            self._script_type = ""
            self._script_buf = []
        if tag == "style":
            if self._in_style:
                self.inline_styles.append("".join(self._style_buf))
            self._in_style = False
            self._style_buf = []

    def handle_data(self, data):
        if self._in_title:
            self.title_parts.append(data)
        if self._in_script:
            self._script_buf.append(data)
        if self._in_style:
            self._style_buf.append(data)


def _iter_files(project):
    project = Path(project)
    for path in sorted(project.rglob("*")):
        if path.is_dir():
            continue
        rel = path.relative_to(project)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if path.name.startswith(".chxhx-"):
            continue
        yield path, rel


def _external(value):
    value = (value or "").strip()
    return bool(re.match(r"^(https?:)?//", value, re.I))


def _is_ignored_ref(value):
    value = (value or "").strip()
    if not value:
        return True
    lowered = value.lower()
    return any(lowered.startswith(prefix) for prefix in EXTERNAL_OK_PREFIXES)


def _clean_ref(value):
    value = (value or "").strip()
    value = value.split("#", 1)[0].split("?", 1)[0]
    return unquote(value)


def _check_local_ref(project, value):
    """返回 None 表示存在，否则返回错误原因。"""
    cleaned = _clean_ref(value)
    if not cleaned:
        return None
    if cleaned == "/":
        return "使用了根路径 /（应改为相对路径）"
    if cleaned.startswith("/"):
        # 绝对路径在 file:// 和 Android assets 下都不可靠
        return "使用了根路径 %s（应改为相对路径）" % value
    target = (Path(project) / cleaned).resolve()
    if not is_relative_to(target, Path(project).resolve()):
        return "路径逃逸出项目目录：%s" % value
    if not target.exists():
        return "引用的文件不存在：%s" % value
    return None


def _scan_js(report, code, label):
    if not code.strip():
        return
    if re.search(r"^\s*(?:import|export)\s", code, re.M):
        report.add_error("%s 使用了 ES module 的 import/export；Android WebView 从 file:// 加载时会失败，请用普通脚本。" % label)
    if re.search(r"(?<=[A-Za-z0-9_\)\]\}])\?\.", code):
        report.add_warning("%s 使用了可选链 ?.；Android 8.1 的旧 WebView 可能不支持。" % label)
    if "??" in code and not re.search(r"['\"`][^'\"`]*\?\?[^'\"`]*['\"`]", code):
        report.add_warning("%s 使用了空值合并 ??；Android 8.1 的旧 WebView 可能不支持。" % label)
    for pattern, why in (
        (r"\bstructuredClone\s*\(", "structuredClone"),
        (r"\.replaceAll\s*\(", "String.replaceAll"),
        (r"\.matchAll\s*\(", "String.matchAll"),
        (r"\bObject\.hasOwn\s*\(", "Object.hasOwn"),
        (r"\bPromise\.any\s*\(", "Promise.any"),
        (r"\bglobalThis\b", "globalThis"),
    ):
        if re.search(pattern, code):
            report.add_warning("%s 使用了 %s；Android 8.1 的旧 WebView 可能不支持。" % (label, why))
    if re.search(r"\beval\s*\(", code):
        report.add_warning("%s 使用了 eval()，有安全风险。" % label)
    if "document.write" in code:
        report.add_warning("%s 使用了 document.write()，可能破坏页面。" % label)
    if re.search(r"fetch\s*\(\s*['\"]https?://", code) or re.search(
        r"XMLHttpRequest[\s\S]{0,80}?\.open\s*\(\s*['\"](?:GET|POST)['\"]\s*,\s*['\"]https?://", code, re.I
    ):
        report.add_error("%s 直接请求外部网络；应用应离线自包含。" % label)
    if re.search(r"\bsk-[A-Za-z0-9_-]{16,}\b", code):
        report.add_error("%s 中疑似包含 API Key，请立即移除。" % label)
    if "innerHTML" in code:
        report.add_warning("%s 使用 innerHTML；插入用户输入前务必转义。" % label)


def _scan_css(report, code, label):
    if not code.strip():
        return
    if re.search(r"@import\s+(?:url\()?['\"]?https?://", code, re.I):
        report.add_error("%s 通过 @import 加载外部样式，离线应用不允许。" % label)
    if re.search(r"url\(\s*['\"]?https?://", code, re.I):
        report.add_error("%s 引用了外部资源，离线应用不允许。" % label)
    if "@import" in code:
        report.add_warning("%s 使用了 @import；建议合并到单个 CSS 文件。" % label)


def _validate_manifest(project, report):
    manifest_path = Path(project) / "manifest.webmanifest"
    if not manifest_path.exists():
        report.add_warning("缺少 manifest.webmanifest，无法作为 PWA 安装。")
        return
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        report.add_error("manifest.webmanifest 不是有效 JSON：%s" % exc)
        return
    if not isinstance(data, dict):
        report.add_error("manifest.webmanifest 顶层必须是对象。")
        return
    if not data.get("name"):
        report.add_warning("manifest.webmanifest 缺少 name。")
    if not data.get("short_name"):
        report.add_warning("manifest.webmanifest 缺少 short_name（桌面图标名称）。")
    display = str(data.get("display") or "")
    if display not in ("standalone", "fullscreen", "minimal-ui"):
        report.add_warning("manifest.webmanifest 的 display 建议为 standalone。")
    start_url = str(data.get("start_url") or "")
    if start_url and _external(start_url):
        report.add_error("manifest.webmanifest 的 start_url 不能是外部地址。")
    elif start_url:
        problem = _check_local_ref(project, start_url)
        if problem:
            report.add_error("manifest.webmanifest 的 start_url：" + problem)
    scope = str(data.get("scope") or "")
    if scope and _external(scope):
        report.add_error("manifest.webmanifest 的 scope 不能是外部地址。")
    icons = data.get("icons")
    if not isinstance(icons, list) or not icons:
        report.add_warning("manifest.webmanifest 没有 icons，PWA 安装可能失败。")
    else:
        for icon in icons:
            if not isinstance(icon, dict):
                continue
            src = str(icon.get("src") or "")
            if not src:
                continue
            if _external(src):
                report.add_error("manifest 图标不能使用外部地址：%s" % src)
                continue
            problem = _check_local_ref(project, src)
            if problem:
                report.add_error("manifest 图标：" + problem)
        sizes = [str(i.get("sizes", "")) for i in icons if isinstance(i, dict)]
        if not any("192" in s for s in sizes):
            report.add_warning("manifest 图标建议包含 192x192。")
        if not any("512" in s for s in sizes):
            report.add_warning("manifest 图标建议包含 512x512。")


def _validate_sw(project, report):
    sw_path = Path(project) / "sw.js"
    if not sw_path.exists():
        report.add_warning("缺少 sw.js，离线缓存不可用。")
        return
    code = read_text(sw_path, max_bytes=200000)
    if "addEventListener" not in code or "fetch" not in code:
        report.add_warning("sw.js 似乎没有监听 fetch 事件。")
    if "caches" not in code:
        report.add_warning("sw.js 没有使用 Cache API。")
    if re.search(r"https?://", code):
        report.add_warning("sw.js 中包含绝对 URL，离线缓存可能失效。")


def validate_web(project):
    project = Path(project).resolve()
    report = ValidationReport(str(project), "web")
    meta = load_app_meta(project, create=False)
    index = project / "index.html"
    app_js = project / "app.js"
    styles = project / "styles.css"

    files = list(_iter_files(project))
    total_bytes = sum(p.stat().st_size for p, _ in files)
    report.stats = {
        "files": len(files),
        "bytes": total_bytes,
        "js_bytes": app_js.stat().st_size if app_js.exists() else 0,
        "css_bytes": styles.stat().st_size if styles.exists() else 0,
        "html_bytes": index.stat().st_size if index.exists() else 0,
    }

    if not index.exists():
        report.add_error("缺少 index.html（应用入口）。")
        return report
    if index.stat().st_size < 300:
        report.add_error("index.html 太小（%d 字节），不像完整页面。" % index.stat().st_size)
    if not app_js.exists():
        report.add_error("缺少 app.js（应用逻辑）。")
    elif app_js.stat().st_size < 200:
        report.add_warning("app.js 很小（%d 字节），功能可能不完整。" % app_js.stat().st_size)
    if not styles.exists():
        report.add_warning("缺少 styles.css；如果样式内联在 HTML 中可忽略。")
    if not (project / "README.md").exists():
        report.add_warning("缺少 README.md，用户不知道如何运行和安装。")

    try:
        html = index.read_text(encoding="utf-8-sig")
    except OSError as exc:
        report.add_error("无法读取 index.html：%s" % exc)
        return report
    if len(html) > 800000:
        report.add_warning("index.html 超过 800KB，建议拆分资源。")

    parser = _HTMLCollector()
    try:
        parser.feed(html)
    except Exception as exc:  # HTMLParser 对坏 HTML 很宽容，这里只防御性兜底
        report.add_warning("HTML 解析出现异常：%s" % exc)

    title = " ".join(part.strip() for part in parser.title_parts).strip()
    if not title:
        report.add_error("index.html 缺少非空的 <title>。")
    elif len(title) > 80:
        report.add_warning("<title> 较长（%d 字符），桌面图标名称可能被截断。" % len(title))
    if not parser.lang:
        report.add_warning("index.html 的 <html> 缺少 lang 属性。")
    if "width=device-width" not in parser.viewport.replace(" ", "").lower():
        report.add_error("缺少移动端 viewport：<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">")
    if not parser.viewport:
        report.add_error("index.html 没有 viewport meta。")

    if app_js.exists() and "<script" not in html:
        report.add_warning("index.html 没有引用任何脚本，app.js 可能不会执行。")
    if styles.exists() and "stylesheet" not in html.lower():
        report.add_warning("styles.css 存在，但 index.html 没有引用样式表。")

    seen_refs = set()
    for tag, attr, value in parser.refs:
        key = (tag, attr, value)
        if key in seen_refs:
            continue
        seen_refs.add(key)
        if attr == "srcset":
            for part in value.split(","):
                candidate = part.strip().split(" ")[0]
                if candidate:
                    _check_ref(report, project, tag, attr, candidate, parser)
            continue
        _check_ref(report, project, tag, attr, value, parser)

    for script in parser.inline_scripts:
        if script["type"] in ("module",):
            report.add_error("index.html 使用了 <script type=\"module\">；file:// 下会被 CORS 拦截。")
        if script["type"] not in ("", "text/javascript", "application/javascript"):
            continue
        _scan_js(report, script["code"], "index.html 的内联脚本")
    for style in parser.inline_styles:
        _scan_css(report, style, "index.html 的内联样式")

    if app_js.exists():
        js = read_text(app_js, max_bytes=600000)
        _scan_js(report, js, "app.js")
        if len(js) > 400000:
            report.add_error("app.js 超过 400KB，Termux/WebView 加载和编辑都会很慢，请拆分。")
        for match in re.finditer(r"document\.getElementById\s*\(\s*['\"]([^'\"]+)['\"]\s*\)", js):
            element_id = match.group(1)
            if element_id and element_id not in parser.ids:
                # 动态创建的元素很常见，只提示
                report.add_warning("app.js 引用了 #%s，但 index.html 中没有这个 id（如果是动态创建的请忽略）。" % element_id)
                break
        if "localStorage" not in js and "sessionStorage" not in js:
            report.add_warning("app.js 未使用 localStorage；如果应用需要保存数据，刷新后会丢失。")

    # 其他被拆分的脚本也要扫描，避免把外链/ES module 藏进 data.js
    for js_path in sorted(project.rglob("*.js")):
        try:
            rel = js_path.relative_to(project)
        except ValueError:
            continue
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if js_path == app_js or js_path.name == "sw.js":
            continue
        if js_path.stat().st_size > 600 * 1024:
            report.add_warning("%s 超过 600KB，建议拆分。" % rel)
            continue
        _scan_js(report, read_text(js_path, max_bytes=600000), str(rel))

    if styles.exists():
        css = read_text(styles, max_bytes=400000)
        _scan_css(report, css, "styles.css")
        if len(css) > 300000:
            report.add_error("styles.css 超过 300KB，请精简或拆分。")

    if parser.images:
        missing_alt = sum(1 for _, alt in parser.images if not alt.strip())
        if missing_alt:
            report.add_warning("%d 个 <img> 缺少 alt 文本。" % missing_alt)
    if parser.inputs and parser.inputs_labeled < parser.inputs:
        report.add_warning("%d 个输入框可能缺少 label/aria-label。" % (parser.inputs - parser.inputs_labeled))
    if parser.inline_handlers:
        report.add_warning("HTML 中有 %d 个内联事件处理器（onclick 等），建议在 app.js 中绑定。" % parser.inline_handlers)
    if re.search(r"target\s*=\s*['\"]_blank['\"]", html, re.I) and "noopener" not in html:
        report.add_warning("target=\"_blank\" 链接建议加上 rel=\"noopener noreferrer\"。")

    for marker, why in PLACEHOLDER_PATTERNS:
        if marker.lower() in html.lower() or (app_js.exists() and marker.lower() in read_text(app_js, 300000).lower()):
            report.add_warning("页面%s，可能尚未完成。" % why)

    # app.json
    app_json = project / "app.json"
    if not app_json.exists():
        report.add_error("缺少 app.json（标题、包名、主题色等元数据）。")
    else:
        try:
            data = json.loads(app_json.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict):
                report.add_error("app.json 顶层必须是对象。")
            else:
                if not str(data.get("title") or "").strip():
                    report.add_error("app.json 缺少 title。")
                if not str(data.get("package") or "").strip():
                    report.add_error("app.json 缺少 package（Android 包名）。")
                elif not re.match(r"^[a-zA-Z][a-zA-Z0-9_]*(\.[a-zA-Z][a-zA-Z0-9_]*)+$", str(data.get("package"))):
                    report.add_error("app.json 的 package 不是合法 Android 包名。")
                target = str(data.get("target") or "web")
                if target != "web":
                    report.add_warning("app.json 的 target 不是 web，但正在按 web 项目校验。")
                if not str(data.get("author") or "").strip():
                    report.add_warning("app.json 缺少 author；建议保留“1503Dev 开发组”署名。")
        except (OSError, ValueError) as exc:
            report.add_error("app.json 不是有效 JSON：%s" % exc)

    _validate_manifest(project, report)
    _validate_sw(project, report)
    if not (project / "icon.svg").exists():
        report.add_warning("缺少 icon.svg；APK 会使用自动生成的图标。")

    if total_bytes > 20 * 1024 * 1024:
        report.add_error("项目超过 20MB，APK 会很大；请压缩图片/数据。")
    elif total_bytes > 8 * 1024 * 1024:
        report.add_warning("项目超过 8MB，手机上构建和安装会比较慢。")

    if meta.get("title") and title and meta["title"] not in title and title not in meta["title"]:
        report.add_warning("app.json 的 title 与 HTML <title> 不一致。")

    report.add_check("index.html / app.js / app.json 存在")
    report.add_check("HTML 本地资源引用检查完成")
    report.add_check("离线外链检查完成")
    return report


def _check_ref(report, project, tag, attr, value, parser):
    if _is_ignored_ref(value):
        return
    if _external(value):
        if tag == "a" and attr == "href":
            report.add_warning("页面包含外部链接：%s（点击会在浏览器打开）。" % value)
        else:
            report.add_error("离线应用不能引用外部资源：<%s %s=\"%s\">" % (tag, attr, value))
        return
    problem = _check_local_ref(project, value)
    if problem:
        if tag == "a" and attr == "href":
            report.add_warning("超链接目标：" + problem)
        else:
            report.add_error("%s 的 <%s %s>：%s" % ("index.html", tag, attr, problem))


def _stdlib_modules():
    names = getattr(sys, "stdlib_module_names", None)
    if names:
        return set(names)
    return {
        "abc", "argparse", "array", "asyncio", "base64", "bisect", "calendar", "cmath", "collections",
        "concurrent", "configparser", "contextlib", "copy", "csv", "datetime", "decimal", "difflib",
        "email", "enum", "errno", "faulthandler", "filecmp", "fnmatch", "fractions", "ftplib",
        "functools", "gc", "getpass", "gettext", "glob", "gzip", "hashlib", "heapq", "hmac", "html",
        "http", "imaplib", "importlib", "inspect", "io", "ipaddress", "itertools", "json", "logging",
        "lzma", "mailbox", "math", "mimetypes", "multiprocessing", "operator", "os", "pathlib",
        "pickle", "pkgutil", "platform", "plistlib", "poplib", "pprint", "profile", "pty", "queue",
        "random", "re", "readline", "secrets", "select", "shelve", "shlex", "shutil", "signal",
        "smtplib", "socket", "socketserver", "sqlite3", "ssl", "stat", "statistics", "string",
        "struct", "subprocess", "sys", "tarfile", "tempfile", "textwrap", "threading", "time",
        "timeit", "tkinter", "token", "tokenize", "traceback", "types", "typing", "unicodedata",
        "unittest", "urllib", "uuid", "venv", "warnings", "wave", "weakref", "webbrowser", "xml",
        "zipfile", "zlib",
    }


def validate_python(project):
    project = Path(project).resolve()
    report = ValidationReport(str(project), "python")
    main = project / "main.py"
    if not main.exists():
        report.add_error("缺少 main.py（Termux 应用入口）。")
        return report
    files = list(_iter_files(project))
    report.stats = {
        "files": len(files),
        "bytes": sum(p.stat().st_size for p, _ in files),
        "py_files": 0,
    }
    stdlib = _stdlib_modules()
    for path, rel in files:
        if path.suffix != ".py":
            continue
        report.stats["py_files"] += 1
        try:
            source = path.read_text(encoding="utf-8-sig")
            compile(source, str(rel), "exec")
        except SyntaxError as exc:
            report.add_error("%s 语法错误：第 %s 行：%s" % (rel, exc.lineno, exc.msg))
            continue
        except OSError as exc:
            report.add_error("无法读取 %s：%s" % (rel, exc))
            continue
        for match in re.finditer(r"^\s*(?:import|from)\s+([a-zA-Z_][a-zA-Z0-9_]*)", source, re.M):
            module = match.group(1)
            if module not in stdlib and module not in ("__future__",):
                report.add_warning("%s 依赖非标准库模块 %s；Termux 上需要先安装。" % (rel, module))
    if not (project / "README.md").exists():
        report.add_warning("缺少 README.md。")
    if (project / "requirements.txt").exists():
        report.add_warning("存在 requirements.txt；手机端安装第三方依赖可能失败，建议只用标准库。")
    if not (project / "app.json").exists():
        report.add_warning("缺少 app.json；部分命令会使用默认元数据。")
    report.add_check("Python 语法检查完成")
    return report


def validate_project(project):
    project = Path(project).resolve()
    meta = load_app_meta(project, create=False)
    if meta.get("target") == "python":
        return validate_python(project)
    return validate_web(project)


def format_for_tool(report):
    return json.dumps(report.to_dict(), ensure_ascii=False, indent=2)
