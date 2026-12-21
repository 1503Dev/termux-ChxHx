"""chxhx 配置。"""

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path

from . import __version__
from .errors import ConfigError
from .storage import AUTHOR, config_path, default_projects_dir
from .utils import (
    ensure_dir,
    mask_secret,
    now_iso,
    parse_hex_color,
    read_json,
    safe_package_name,
    slugify,
    write_json,
)

DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-flash"
APP_META_FILE = "app.json"

# 思考模式四档：Off / Low / High / Max，默认 High（足够处理大多数任务）
THINKING_LEVELS = ("off", "low", "high", "max")
DEFAULT_THINKING = "high"
THINKING_LABELS = {
    "off": "Off（关闭思考，最快最省）",
    "low": "Low（轻度思考，简单改动）",
    "high": "High（默认，大多数任务够用）",
    "max": "Max（最慢最深，复杂重构/硬 bug）",
}
_THINKING_ALIASES = {
    "off": "off", "none": "off", "no": "off", "false": "off", "0": "off",
    "disable": "off", "disabled": "off", "close": "off", "关闭": "off", "关": "off",
    "low": "low", "light": "low", "min": "low", "minimal": "low", "低": "low", "轻": "low",
    "high": "high", "medium": "high", "mid": "high", "normal": "high", "on": "high",
    "true": "high", "yes": "high", "1": "high", "enable": "high", "enabled": "high",
    "default": "high", "高": "high", "中": "high", "标准": "high",
    "max": "max", "maximum": "max", "highest": "max", "ultra": "max", "极限": "max",
    "最大": "max", "最高": "max",
}


def normalize_thinking(value, default=DEFAULT_THINKING):
    """把布尔/字符串统一成 off|low|high|max；不认识的值回退到 default。

    兼容旧配置：thinking=true → high，thinking=false → off。
    """
    if isinstance(value, bool):
        return "high" if value else "off"
    if value is None:
        return default
    text = str(value).strip().lower()
    return _THINKING_ALIASES.get(text, default)


def thinking_label(level):
    level = normalize_thinking(level)
    return THINKING_LABELS.get(level, level)


def _bool(value, default):
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on", "y", "是"):
        return True
    if text in ("0", "false", "no", "off", "n", "否"):
        return False
    return default


def _int(value, default, low, high):
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return default


@dataclass
class Config:
    api_key: str = ""
    base_url: str = DEFAULT_BASE_URL
    model: str = DEFAULT_MODEL
    # 思考模式档位：off / low / high / max，默认 high
    thinking: str = DEFAULT_THINKING
    max_steps: int = 80
    max_tokens: int = 16384
    timeout: int = 240
    auto_verify: bool = True
    allow_shell: bool = True
    confirmation: bool = True
    max_context_chars: int = 600000
    projects_dir: str = ""
    android_jar: str = ""
    auto_apk: bool = True
    # 工作区快照：每次动手前自动留一份，最多保留最近 3 份，chxhx snapshot 回滚
    auto_snapshot: bool = True
    # 安全模式：第二个 Agent 审查每次工具调用的 reason，会额外消耗额度，默认关闭
    safe_mode: bool = False
    # 联网开关：决定模型能否用 web_search / web_fetch，默认关闭
    web_access: bool = False

    def __post_init__(self):
        self.base_url = normalize_base_url(self.base_url)
        self.api_key = (self.api_key or "").strip()
        self.model = (self.model or DEFAULT_MODEL).strip()
        self.max_steps = _int(self.max_steps, 80, 5, 400)
        self.max_tokens = _int(self.max_tokens, 16384, 512, 131072)
        self.timeout = _int(self.timeout, 240, 20, 1200)
        self.thinking = normalize_thinking(self.thinking)
        self.auto_verify = _bool(self.auto_verify, True)
        self.allow_shell = _bool(self.allow_shell, True)
        self.confirmation = _bool(self.confirmation, True)
        self.max_context_chars = _int(self.max_context_chars, 600000, 100000, 2000000)
        self.projects_dir = str(Path(self.projects_dir).expanduser()) if self.projects_dir else str(default_projects_dir())
        self.android_jar = str(Path(self.android_jar).expanduser()) if self.android_jar else ""
        self.auto_apk = _bool(self.auto_apk, True)
        self.auto_snapshot = _bool(self.auto_snapshot, True)
        self.safe_mode = _bool(self.safe_mode, False)
        self.web_access = _bool(self.web_access, False)

    def projects_path(self):
        return Path(self.projects_dir).expanduser().resolve()

    def masked_key(self):
        return mask_secret(self.api_key)

    def to_dict(self):
        return asdict(self)


def normalize_base_url(value):
    value = (value or DEFAULT_BASE_URL).strip()
    if not value:
        value = DEFAULT_BASE_URL
    if "://" not in value:
        value = "https://" + value
    return value.rstrip("/")


def load_config(path=None):
    path = Path(path) if path else config_path()
    data = {}
    if path.exists():
        try:
            raw = path.read_text(encoding="utf-8-sig")
            data = json.loads(raw) if raw.strip() else {}
        except (OSError, ValueError) as exc:
            raise ConfigError("配置文件损坏：%s（%s）" % (path, exc))
        if not isinstance(data, dict):
            raise ConfigError("配置文件必须是 JSON 对象：%s" % path)
    cfg = Config()
    for key in cfg.to_dict():
        if key in data and data[key] is not None:
            setattr(cfg, key, data[key])
    cfg.__post_init__()
    if os.environ.get("DEEPSEEK_API_KEY"):
        cfg.api_key = os.environ["DEEPSEEK_API_KEY"].strip()
    if os.environ.get("DEEPSEEK_BASE_URL"):
        cfg.base_url = normalize_base_url(os.environ["DEEPSEEK_BASE_URL"])
    if os.environ.get("DEEPSEEK_MODEL"):
        cfg.model = os.environ["DEEPSEEK_MODEL"].strip()
    if os.environ.get("CHXHX_THINKING") is not None:
        cfg.thinking = normalize_thinking(os.environ.get("CHXHX_THINKING"), cfg.thinking)
    if os.environ.get("CHXHX_MAX_STEPS"):
        cfg.max_steps = _int(os.environ.get("CHXHX_MAX_STEPS"), cfg.max_steps, 5, 400)
    if os.environ.get("CHXHX_ALLOW_SHELL") is not None:
        cfg.allow_shell = _bool(os.environ.get("CHXHX_ALLOW_SHELL"), cfg.allow_shell)
    if os.environ.get("CHXHX_AUTO_VERIFY") is not None:
        cfg.auto_verify = _bool(os.environ.get("CHXHX_AUTO_VERIFY"), cfg.auto_verify)
    if os.environ.get("CHXHX_PROJECTS_DIR"):
        cfg.projects_dir = os.environ["CHXHX_PROJECTS_DIR"].strip()
    if os.environ.get("CHXHX_ANDROID_JAR"):
        cfg.android_jar = os.environ["CHXHX_ANDROID_JAR"].strip()
    if os.environ.get("CHXHX_AUTO_APK") is not None:
        cfg.auto_apk = _bool(os.environ.get("CHXHX_AUTO_APK"), cfg.auto_apk)
    if os.environ.get("CHXHX_AUTO_SNAPSHOT") is not None:
        cfg.auto_snapshot = _bool(os.environ.get("CHXHX_AUTO_SNAPSHOT"), cfg.auto_snapshot)
    if os.environ.get("CHXHX_SAFE_MODE") is not None:
        cfg.safe_mode = _bool(os.environ.get("CHXHX_SAFE_MODE"), cfg.safe_mode)
    if os.environ.get("CHXHX_WEB_ACCESS") is not None:
        cfg.web_access = _bool(os.environ.get("CHXHX_WEB_ACCESS"), cfg.web_access)
    cfg.__post_init__()
    return cfg


def save_config(cfg):
    path = config_path()
    ensure_dir(path.parent)
    write_json(path, cfg.to_dict())
    try:
        os.chmod(str(path), 0o600)
    except OSError:
        pass
    return path


def project_meta_defaults(project, title=None, target="web"):
    project = Path(project).resolve()
    slug = slugify(project.name, "app")
    title = title or project.name
    return {
        "title": title,
        "slug": slug,
        "description": "",
        "target": target,
        "package": safe_package_name(slug),
        "version": "1.0.0",
        "theme_color": "#0F766E",
        "background_color": "#F8FAFC",
        "entry": "index.html" if target == "web" else "main.py",
        "icon": "icon.svg" if target == "web" else "",
        "created_at": now_iso(),
        "generator": "ChxHx %s" % __version__,
        "author": AUTHOR,
    }


def load_app_meta(project, create=False):
    project = Path(project).resolve()
    meta_path = project / APP_META_FILE
    data = read_json(meta_path, default=None)
    if not isinstance(data, dict):
        if not create:
            return project_meta_defaults(project)
        data = project_meta_defaults(project)
    merged = project_meta_defaults(project)
    merged.update({key: value for key, value in data.items() if value is not None})
    merged["title"] = str(merged.get("title") or project.name).strip()[:80]
    merged["target"] = "python" if str(merged.get("target", "web")).lower() == "python" else "web"
    merged["slug"] = slugify(str(merged.get("slug") or project.name), "app")
    merged["package"] = str(merged.get("package") or safe_package_name(merged["slug"])).strip()
    merged["theme_color"] = parse_hex_color(merged.get("theme_color"), "#0F766E")
    merged["background_color"] = parse_hex_color(merged.get("background_color"), "#F8FAFC")
    merged["version"] = str(merged.get("version") or "1.0.0")[:24]
    merged["entry"] = str(merged.get("entry") or ("main.py" if merged["target"] == "python" else "index.html"))
    merged["description"] = str(merged.get("description") or "")[:500]
    merged["author"] = str(merged.get("author") or AUTHOR)[:80]
    return merged


def save_app_meta(project, meta):
    return write_json(Path(project).resolve() / APP_META_FILE, meta)


def find_project(value=".", must_exist=True, projects_dir=None):
    path = Path(value).expanduser()
    search_dir = Path(projects_dir).expanduser() if projects_dir else default_projects_dir()
    candidates = []
    if path.is_absolute():
        candidates.append(path)
    else:
        candidates.append(Path.cwd() / path)
        if search_dir.exists():
            candidates.append(search_dir / path)
            for child in search_dir.iterdir():
                if child.is_dir() and child.name == path.name:
                    candidates.append(child)
    for candidate in candidates:
        try:
            candidate = candidate.resolve()
        except OSError:
            continue
        if candidate.is_dir():
            if (candidate / APP_META_FILE).exists() or (candidate / "index.html").exists() or (candidate / "main.py").exists():
                return candidate
        elif candidate.is_file() and candidate.name == APP_META_FILE:
            return candidate.parent
    if must_exist:
        raise ConfigError("找不到项目：%s" % value)
    return (Path.cwd() / path).resolve()
