"""工作区识别：文件树、语言、测试命令、Git 摘要。"""

import fnmatch
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

IGNORE_DIRS = {
    ".git", ".hg", ".svn", ".chxhx", "node_modules", ".venv", "venv",
    "__pycache__", ".pytest_cache", ".mypy_cache", "target", "dist", "build",
    ".next", ".turbo", "coverage", ".idea", ".vscode",
}
IGNORE_FILES = {".DS_Store"}


def is_ignored(path, root):
    rel = Path(path).relative_to(root)
    if any(part in IGNORE_DIRS for part in rel.parts):
        return True
    return path.name in IGNORE_FILES


def iter_files(workspace, max_files=500):
    root = Path(workspace).resolve()
    count = 0
    for path in sorted(root.rglob("*")):
        try:
            if path.is_dir() or is_ignored(path, root):
                continue
        except OSError:
            continue
        yield path, path.relative_to(root)
        count += 1
        if count >= max_files:
            break


def repo_map(workspace, max_files=160):
    root = Path(workspace).resolve()
    if not root.exists():
        return "(workspace does not exist)"
    lines = []
    count = 0
    for path, rel in iter_files(root, max_files=max_files * 3):
        if count >= max_files:
            lines.append("… (truncated)")
            break
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        lines.append("%s (%s)" % (str(rel).replace("\\", "/"), _size(size)))
        count += 1
    return "\n".join(lines) or "(empty workspace)"


def _size(num):
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024 or unit == "GB":
            return ("%d %s" % (num, unit)) if unit == "B" else ("%.1f %s" % (num, unit))
        num /= 1024.0
    return "?"


def detect_languages(workspace):
    root = Path(workspace)
    found = []
    checks = [
        ("Python", ["pyproject.toml", "requirements.txt", "setup.py", "Pipfile"]),
        ("Node.js", ["package.json"]),
        ("Rust", ["Cargo.toml"]),
        ("Go", ["go.mod"]),
        ("Java", ["pom.xml", "build.gradle", "build.gradle.kts"]),
        ("C/C++", ["CMakeLists.txt", "Makefile"]),
    ]
    for name, markers in checks:
        if any((root / marker).exists() for marker in markers):
            found.append(name)
    return found


def test_command(workspace):
    """返回 (command, reason) 或 (None, None)。"""
    root = Path(workspace)
    py_markers = any((root / m).exists() for m in ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "Pipfile"))
    py_tests = bool(list(root.glob("test_*.py"))) or bool(list(root.glob("**/test_*.py")))
    if py_markers or py_tests:
        if py_tests:
            if shutil.which("pytest") and (
                (root / "tests").exists() or "pytest" in _read(root / "pyproject.toml")
            ):
                return ("python -m pytest -q", "pytest")
            if (root / "tests").exists():
                return ("python -m unittest discover -s tests -v", "unittest")
            return ("python -m unittest discover -v", "unittest")
        if "pytest" in _read(root / "pyproject.toml"):
            return ("python -m pytest -q", "pytest")
        return (None, None)
    if (root / "package.json").exists():
        data = _json(root / "package.json")
        scripts = data.get("scripts") if isinstance(data, dict) else {}
        if isinstance(scripts, dict) and scripts.get("test"):
            return ("npm test", "npm")
    if (root / "Cargo.toml").exists():
        return ("cargo test", "cargo")
    if (root / "go.mod").exists():
        return ("go test ./...", "go")
    if (root / "pom.xml").exists():
        return ("mvn test", "maven")
    if (root / "gradlew").exists():
        return ("./gradlew test", "gradle")
    if (root / "build.gradle").exists() or (root / "build.gradle.kts").exists():
        return ("gradle test", "gradle")
    if (root / "Makefile").exists():
        text = _read(root / "Makefile")
        if re.search(r"^test\s*:", text, re.M):
            return ("make test", "make")
    return (None, None)


def _read(path, limit=200000):
    try:
        return path.read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""


def _json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def git_available(workspace):
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            cwd=str(workspace), capture_output=True, text=True, timeout=10,
        )
        return proc.returncode == 0 and proc.stdout.strip() == "true"
    except (OSError, subprocess.TimeoutExpired):
        return False


def git_summary(workspace):
    if not git_available(workspace):
        return "not a git repository"
    lines = []
    for args in (["status", "--short"], ["branch", "--show-current"], ["log", "-3", "--oneline"]):
        try:
            proc = subprocess.run(
                ["git"] + args, cwd=str(workspace), capture_output=True,
                text=True, encoding="utf-8", errors="replace", timeout=15,
            )
            text = (proc.stdout or "").strip()
            if text:
                lines.append("$ git " + " ".join(args) + "\n" + text)
        except (OSError, subprocess.TimeoutExpired):
            continue
    return "\n".join(lines) or "(clean)"


def project_context(workspace):
    root = Path(workspace).resolve()
    langs = detect_languages(root)
    cmd, reason = test_command(root)
    return {
        "workspace": str(root),
        "languages": langs,
        "test_command": cmd,
        "test_reason": reason,
        "git": git_summary(root),
        "tree": repo_map(root),
    }


def find_project_root(start="."):
    path = Path(start).expanduser().resolve()
    if path.is_file():
        path = path.parent
    for candidate in [path] + list(path.parents):
        if any((candidate / marker).exists() for marker in (
            ".git", "pyproject.toml", "package.json", "Cargo.toml", "go.mod",
            "pom.xml", "build.gradle", "Makefile",
        )):
            return candidate
    return path


def safe_rel(workspace, path):
    try:
        return str(Path(path).resolve().relative_to(Path(workspace).resolve())).replace("\\", "/")
    except ValueError:
        return str(path)


def glob_files(workspace, pattern):
    root = Path(workspace).resolve()
    results = []
    for path, rel in iter_files(root, max_files=5000):
        if fnmatch.fnmatch(str(rel).replace("\\", "/"), pattern) or fnmatch.fnmatch(path.name, pattern):
            results.append(str(rel).replace("\\", "/"))
            if len(results) >= 200:
                break
    return results


def is_binary(path):
    try:
        with open(path, "rb") as fh:
            chunk = fh.read(1024)
        return b"\x00" in chunk
    except OSError:
        return True
