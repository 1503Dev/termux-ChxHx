"""按需检查/安装 chxhx 的环境依赖。

原则：不静默安装。缺失时向用户提出 y/N，用户同意后才执行。
"""

import os
import shutil
import subprocess
from pathlib import Path

from .errors import RequirementError
from .storage import ensure_layout, is_termux
from .ui import Console


class RequirementManager:
    def __init__(self, console=None, assume_yes=False):
        self.console = console or Console()
        self.assume_yes = bool(assume_yes)

    def confirm(self, message, default=False):
        if self.assume_yes:
            return True
        return self.console.confirm(message, default=default)

    def ensure_storage(self):
        try:
            ensure_layout()
            return True
        except Exception as exc:
            if not is_termux():
                raise RequirementError(str(exc))
            self.console.warn(str(exc))
            if not self.confirm("运行 termux-setup-storage 并授权存储权限？", default=True):
                raise RequirementError("没有存储权限，chxhx 无法保存配置/会话/素材。")
            code = subprocess.run(["termux-setup-storage"]).returncode
            if code != 0:
                raise RequirementError("termux-setup-storage 失败（退出码 %s）。" % code)
            ensure_layout()
            return True

    def ensure_command(self, command, package=None, reason="", prompt=True):
        if shutil.which(command):
            return True
        if not is_termux():
            raise RequirementError(
                "缺少 %s（%s）。请先在系统中安装。" % (command, reason or command)
            )
        package = package or command
        if prompt and not self.confirm(
            "需要 %s（%s）。现在运行 pkg install -y %s？" % (command, reason or command, package),
            default=False,
        ):
            raise RequirementError("用户选择不安装 %s。" % package)
        pkg = shutil.which("pkg")
        if not pkg:
            raise RequirementError("找不到 pkg，无法安装 %s。" % package)
        self.console.info("安装 %s…" % package)
        proc = subprocess.run(
            [pkg, "install", "-y", package],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=1200,
        )
        if proc.returncode != 0:
            raise RequirementError(
                "pkg install %s 失败：\n%s" % (package, (proc.stderr or proc.stdout)[-2000:])
            )
        if not shutil.which(command):
            raise RequirementError("安装完成但仍找不到 %s，请检查 PATH。" % command)
        return True

    def ensure_git(self, prompt=True):
        return self.ensure_command("git", "git", "版本控制", prompt=prompt)

    def ensure_pdf(self, prompt=True):
        return self.ensure_command("pdftotext", "poppler", "解析 PDF 素材", prompt=prompt)

    def ensure_for_workspace(self, workspace):
        """工作区已有明确技术栈时，按需提示安装基础工具。"""
        workspace = Path(workspace)
        checks = []
        if (workspace / ".git").exists():
            checks.append(("git", "git", "读取/提交 Git 仓库"))
        if (workspace / "package.json").exists():
            checks.append(("node", "nodejs", "运行 Node.js 项目"))
        if (workspace / "Cargo.toml").exists():
            checks.append(("cargo", "rust", "运行 Rust 项目"))
        if (workspace / "go.mod").exists():
            checks.append(("go", "golang", "运行 Go 项目"))
        if (workspace / "pom.xml").exists() or (workspace / "build.gradle").exists() or (workspace / "build.gradle.kts").exists():
            checks.append(("java", "openjdk-17", "运行 Java 项目"))
        for command, package, reason in checks:
            if shutil.which(command):
                continue
            if not self.confirm("检测到项目需要 %s（%s）。现在安装？" % (command, reason), default=False):
                self.console.warn("跳过 %s；相关命令可能失败。" % command)
                continue
            try:
                self.ensure_command(command, package, reason, prompt=False)
            except RequirementError as exc:
                self.console.warn(str(exc))

    def ensure_pdf_if_needed(self, materials):
        if "pdftotext" in materials.lower() or "pdf" in materials.lower():
            try:
                self.ensure_pdf(prompt=True)
            except RequirementError as exc:
                self.console.warn(str(exc))
