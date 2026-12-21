"""终端输出：颜色、横幅、交互与轻量 spinner。"""

import getpass
import os
import shutil
import sys
import threading
import time
import unicodedata

from . import APP_NAME, APP_NAME_CN, AUTHOR, VERSION_DISPLAY, __version__
from .utils import strip_ansi


def _display_width(text):
    width = 0
    for char in strip_ansi(str(text)):
        if unicodedata.east_asian_width(char) in ("W", "F"):
            width += 2
        else:
            width += 1
    return width


def ensure_utf8_stdio():
    for stream in (sys.stdout, sys.stderr):
        try:
            encoding = (getattr(stream, "encoding", "") or "").lower()
            if hasattr(stream, "reconfigure") and encoding not in ("utf-8", "utf8"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass


class Console:
    def __init__(self, color=None, verbose=False):
        ensure_utf8_stdio()
        if color is None:
            color = (
                sys.stdout.isatty()
                and not os.environ.get("NO_COLOR")
                and os.environ.get("TERM") != "dumb"
            )
        self.color = bool(color)
        self.verbose = bool(verbose)
        self._lock = threading.Lock()

    # -- 基础 ---------------------------------------------------------------
    def _style(self, code, text):
        if not self.color:
            return str(text)
        return "\033[%sm%s\033[0m" % (code, text)

    def bold(self, text):
        return self._style("1", text)

    def dim(self, text):
        return self._style("2", text)

    def cyan(self, text):
        return self._style("36", text)

    def green(self, text):
        return self._style("32", text)

    def yellow(self, text):
        return self._style("33", text)

    def red(self, text):
        return self._style("31", text)

    def magenta(self, text):
        return self._style("35", text)

    def write(self, text="", end="\n", err=False):
        stream = sys.stderr if err else sys.stdout
        with self._lock:
            stream.write(str(text) + end)
            stream.flush()

    def print(self, text="", end="\n"):
        self.write(text, end=end)

    def info(self, text):
        self.print("%s %s" % (self.cyan("•"), text))

    def ok(self, text):
        self.print("%s %s" % (self.green("✓"), text))

    def warn(self, text):
        self.print("%s %s" % (self.yellow("!"), text), end="\n")

    def error(self, text):
        self.print("%s %s" % (self.red("✗"), text), end="\n")

    def step(self, text):
        self.print("\n%s %s" % (self.magenta("▸"), self.bold(text)))

    def detail(self, text, indent=2):
        prefix = " " * indent
        for line in str(text).splitlines() or [""]:
            self.print(prefix + line)

    # -- 横幅 ---------------------------------------------------------------
    def banner(self, subtitle=None):
        title = "%s · %s" % (APP_NAME, APP_NAME_CN)
        subtitle = subtitle or ""
        width = max(36, min(64, _display_width(title) + 8, terminal_width() - 2))
        if subtitle:
            width = max(width, min(64, _display_width(subtitle) + 4))
        top = "╭" + "─" * width + "╮"
        bottom = "╰" + "─" * width + "╯"

        self.print(self.cyan(top))
        self.print(self.cyan("│") + "  " + self.bold(title) + " " * max(0, width - 2 - _display_width(title)) + self.cyan("│"))
        if subtitle:
            self.print(self.cyan("│") + "  " + subtitle + " " * max(0, width - 2 - _display_width(subtitle)) + self.cyan("│"))
        self.print(self.cyan(bottom))
        self.print(self.dim("  v%s  ·  %s  ·  Termux / Android 8.1+  ·  Chat Completions API" % (VERSION_DISPLAY, AUTHOR)))

    def section(self, title):
        self.print("\n" + self.bold(title))
        self.print(self.dim("─" * min(60, max(20, len(title) * 2))))

    # -- 交互 ---------------------------------------------------------------
    def ask(self, prompt, default=None):
        suffix = " [%s]" % default if default not in (None, "") else ""
        try:
            value = input("%s%s: " % (prompt, suffix))
        except EOFError:
            value = ""
        value = value.strip()
        if not value and default is not None:
            return default
        return value

    def ask_secret(self, prompt, default=None):
        if default:
            prompt = "%s（直接回车保留原值）" % prompt
        try:
            value = getpass.getpass("%s: " % prompt)
        except (EOFError, KeyboardInterrupt):
            value = ""
        if not value and default is not None:
            return default
        return value.strip()

    def confirm(self, prompt, default=False):
        mark = "Y/n" if default else "y/N"
        try:
            value = input("%s [%s]: " % (prompt, mark)).strip().lower()
        except EOFError:
            return default
        if not value:
            return default
        return value in ("y", "yes", "是", "好", "1", "true")


class Spinner:
    """在等待 API 时显示耗时；非 TTY 环境只打印开始/结束。

    注意：非 TTY 环境（管道、重定向、CI）下以前只打印一行“思考中…”，
    用户看不到任何进展，看起来就像 `chxhx do` 卡死没响应。
    现在非 TTY 也会在结束时打印耗时，并且 __exit__ 保证一定收尾。
    """

    FRAMES = ["-", "\\", "|", "/"]

    def __init__(self, console, message="思考中"):
        self.console = console
        self.message = message
        self._stop = threading.Event()
        self._thread = None
        self._start = 0.0
        self._stopped = False
        self._tty = sys.stderr.isatty()

    def __enter__(self):
        self._start = time.time()
        if self._tty:
            self._thread = threading.Thread(target=self._spin, daemon=True)
            self._thread.start()
        else:
            self.console.write("  %s…" % self.message, err=True)
        return self

    def _spin(self):
        i = 0
        while not self._stop.is_set():
            elapsed = time.time() - self._start
            frame = self.FRAMES[i % len(self.FRAMES)]
            text = "\r\033[K  %s %s  %s" % (
                self.console.cyan(frame),
                self.message,
                self.console.dim("%.1fs" % elapsed),
            )
            try:
                sys.stderr.write(text)
                sys.stderr.flush()
            except (OSError, ValueError):
                return
            i += 1
            self._stop.wait(0.12)

    def update(self, message):
        self.message = message

    def stop(self):
        """提前停止 spinner（开始流式输出时调用）；可重复调用。"""
        if getattr(self, "_stopped", False):
            return
        self._stopped = True
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=0.4)
            try:
                sys.stderr.write("\r\033[K")
                sys.stderr.flush()
            except (OSError, ValueError):
                pass

    def __exit__(self, exc_type, exc, tb):
        self.stop()
        elapsed = time.time() - self._start
        if not self._tty:
            self.console.write(" 完成 (%.1fs)" % elapsed, err=True)
        return False


class StreamPrinter:
    """把模型流式输出（思考过程）一点一点写出来。

    思考过程是灰字、带前缀；换行后自动缩进，避免和正文糊在一起。
    输出超过 max_chars 后不再刷屏，只继续计数。
    """

    def __init__(self, console, prefix="  ◇ 思考：", indent="    ", max_chars=6000):
        self.console = console
        self.prefix = prefix
        self.indent = indent
        self.max_chars = max_chars
        self.started = False
        self.chars = 0
        self._truncated = False

    def feed(self, text):
        if not text:
            return
        text = str(text)
        if not self.started:
            self.started = True
            self.console.write(self.console.dim(self.prefix), end="")
        room = self.max_chars - self.chars
        if room <= 0:
            if not self._truncated:
                self._truncated = True
                self.console.write(self.console.dim("…"), end="")
            return
        piece = text[:room]
        self.chars += len(piece)
        if self.chars > self.max_chars:
            piece = piece[:room]
        self.console.write(self.console.dim(piece.replace("\n", "\n" + self.indent)), end="")

    def finish(self):
        if not self.started:
            return
        self.started = False
        self.console.write("")



class Progress:
    """长任务进度提示：非 TTY 下也定期打印一行，避免看起来“没响应”。

    用法：
        with Progress(console, "等待模型响应") as progress:
            progress.tick("第 2 步")
    """

    def __init__(self, console, message="处理中", interval=15.0):
        self.console = console
        self.message = message
        self.interval = max(1.0, float(interval))
        self._stop = threading.Event()
        self._thread = None
        self._start = 0.0
        self._tty = sys.stderr.isatty()

    def __enter__(self):
        self._start = time.time()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def _run(self):
        while not self._stop.wait(self.interval):
            elapsed = time.time() - self._start
            try:
                if self._tty:
                    sys.stderr.write("\r\033[K  %s %s\n" % (self.message, self.console.dim("%.0fs" % elapsed)))
                else:
                    sys.stderr.write("  %s（已等待 %.0fs）\n" % (self.message, elapsed))
                sys.stderr.flush()
            except (OSError, ValueError):
                return

    def tick(self, message=None):
        if message:
            self.message = message

    def __exit__(self, exc_type, exc, tb):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=0.5)
        return False


def terminal_width(default=80):
    try:
        return max(40, shutil.get_terminal_size((default, 24)).columns)
    except OSError:
        return default
