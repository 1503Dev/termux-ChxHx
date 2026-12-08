"""通用工具：路径、文本、颜色、进程与环境检查。"""

import datetime
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path


# ---------------------------------------------------------------------------
# 路径
# ---------------------------------------------------------------------------

def is_relative_to(path, parent):
    """Python 3.8 兼容的 Path.is_relative_to。"""
    try:
        path = Path(path).resolve()
        parent = Path(parent).resolve()
    except OSError:
        return False
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def ensure_dir(path):
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


def resolve_path(path, base=None):
    path = Path(path).expanduser()
    if not path.is_absolute() and base is not None:
        path = Path(base) / path
    return path.resolve()


def atomic_write_text(path, text, mode=0o644):
    """原子写入 UTF-8 文本，避免写一半留下坏文件。"""
    path = Path(path)
    ensure_dir(path.parent)
    fd, tmp_name = tempfile.mkstemp(prefix=".chxhx-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        try:
            os.chmod(tmp_name, mode)
        except OSError:
            pass
        os.replace(tmp_name, str(path))
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
    return path


def read_text(path, max_bytes=None):
    path = Path(path)
    data = path.read_bytes()
    if max_bytes is not None and len(data) > max_bytes:
        data = data[:max_bytes]
    return data.decode("utf-8", errors="replace")


def write_json(path, data, indent=2):
    return atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=indent) + "\n")


def read_json(path, default=None):
    path = Path(path)
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (ValueError, OSError):
        return default


# ---------------------------------------------------------------------------
# 文本
# ---------------------------------------------------------------------------

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def strip_ansi(text):
    return _ANSI_RE.sub("", text)


def truncate(text, limit=4000, suffix="\n…（内容已截断）"):
    text = str(text)
    if len(text) <= limit:
        return text
    return text[:limit] + suffix


def slugify(value, fallback_prefix="app"):
    """生成适合目录名/包名的 ASCII slug。

    中文不会强行音译（那样不可靠），而是回退到 app-时间戳。
    """
    value = unicodedata.normalize("NFKD", value or "")
    value = value.encode("ascii", "ignore").decode("ascii")
    value = value.lower()
    value = re.sub(r"[^a-z0-9]+", "-", value).strip("-")
    value = re.sub(r"-{2,}", "-", value)
    if value and not value[0].isalpha():
        value = fallback_prefix + "-" + value
    if not value:
        stamp = datetime.datetime.now().strftime("%y%m%d-%H%M%S")
        value = "%s-%s" % (fallback_prefix, stamp)
    return value[:48].strip("-")


def safe_package_name(slug, prefix="com.chxhx"):
    parts = [p for p in re.split(r"[^a-zA-Z0-9_]+", slug or "") if p]
    parts = [p for p in parts if p]
    if not parts:
        parts = ["app"]
    # Android 包名每段不能以数字开头
    parts = ["a" + p if p[0].isdigit() else p for p in parts]
    package = prefix + "." + ".".join(parts)
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9_]*(\.[a-zA-Z][a-zA-Z0-9_]*)+$", package):
        package = prefix + ".app"
    return package[:150]


def human_bytes(num):
    try:
        num = float(num)
    except (TypeError, ValueError):
        return "?"
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024 or unit == "GB":
            if unit == "B":
                return "%d B" % int(num)
            return "%.1f %s" % (num, unit)
        num /= 1024.0
    return "%.1f GB" % num


def human_duration(seconds):
    seconds = int(max(0, seconds))
    if seconds < 60:
        return "%ds" % seconds
    minutes, sec = divmod(seconds, 60)
    if minutes < 60:
        return "%dm%02ds" % (minutes, sec)
    hours, minutes = divmod(minutes, 60)
    return "%dh%02dm" % (hours, minutes)


def mask_secret(secret, keep=4):
    if not secret:
        return "(未设置)"
    secret = str(secret)
    if len(secret) <= keep * 2:
        return "*" * len(secret)
    return secret[:keep] + "…" + secret[-keep:]


# 与 validator 保持一致：DeepSeek 风格的真实 key
_SECRET_KEY_RE = re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b")


def redact_secrets(text, secrets=()):
    """把文本里出现的 API Key 替换成掩码，避免随工具输出发给模型。"""
    text = str(text)
    for secret in secrets:
        secret = (secret or "").strip()
        if len(secret) >= 8 and secret in text:
            text = text.replace(secret, mask_secret(secret))
    return _SECRET_KEY_RE.sub(lambda m: m.group(0)[:3] + "***已隐藏***", text)


def now_iso():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 256), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# 颜色 / 图标
# ---------------------------------------------------------------------------

def parse_hex_color(value, default="#0F766E"):
    if not isinstance(value, str):
        return default
    value = value.strip()
    if re.match(r"^#[0-9a-fA-F]{6}$", value):
        return value.upper()
    if re.match(r"^#[0-9a-fA-F]{3}$", value):
        return "#" + "".join(ch * 2 for ch in value[1:]).upper()
    return default


def hex_to_rgb(value):
    value = parse_hex_color(value).lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def relative_luminance(value):
    """WCAG 相对亮度，用于决定状态栏图标颜色。"""
    def channel(c):
        c = c / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = hex_to_rgb(value)
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def is_light_color(value):
    return relative_luminance(value) > 0.55


# ---------------------------------------------------------------------------
# 进程 / 环境
# ---------------------------------------------------------------------------

def which(name):
    return shutil.which(name)


def run_command(args, cwd=None, timeout=60, env=None):
    """运行命令并返回 (returncode, stdout, stderr)。不经过 shell。"""
    full_env = os.environ.copy()
    full_env.setdefault("PYTHONIOENCODING", "utf-8")
    full_env.setdefault("NO_COLOR", "1")
    if env:
        full_env.update(env)
    try:
        proc = subprocess.run(
            args,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=full_env,
            shell=False,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except FileNotFoundError:
        return 127, "", "找不到命令：%s" % args[0]
    except subprocess.TimeoutExpired:
        return 124, "", "命令超时（%ss）：%s" % (timeout, " ".join(args[:4]))
    except OSError as exc:
        return 126, "", "无法执行命令：%s" % exc


def get_android_info():
    """返回 dict：is_termux / android_release / sdk / model。"""
    info = {
        "is_termux": "com.termux" in os.environ.get("PREFIX", ""),
        "android_release": "",
        "sdk": "",
        "model": "",
    }
    if not info["is_termux"]:
        return info
    for prop, key in (
        ("ro.build.version.release", "android_release"),
        ("ro.build.version.sdk", "sdk"),
        ("ro.product.model", "model"),
    ):
        code, out, _ = run_command(["getprop", prop], timeout=5)
        if code == 0:
            info[key] = out.strip()
    return info


def local_ip():
    """尽力获取局域网 IP；失败返回 127.0.0.1。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def is_windows():
    return os.name == "nt"


def python_executable():
    return sys.executable or "python3"
