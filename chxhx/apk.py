"""把 Web 项目打包成可在 Android 安装的 WebView APK。
"""

import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__
from .assets import write_android_icons
from .config import load_app_meta
from .errors import BuildError
from .storage import AUTHOR, cache_dir, keystore_path, log_dir
from .utils import (
    ensure_dir,
    human_bytes,
    is_light_color,
    is_relative_to,
    parse_hex_color,
    run_command,
    sha256_file,
    which,
)

ANDROID_JAR_URLS = [
    ("https://dl.google.com/android/repository/platform-33_r02.zip", "android-13/android.jar"),
    ("https://dl.google.com/android/repository/platform-33_r01.zip", "android-13/android.jar"),
]
REQUIRED_TOOLS = ("aapt2", "javac", "dx", "apksigner", "keytool")
OPTIONAL_TOOLS = ("zipalign",)
EXCLUDE_DIRS = {".chxhx", ".git", ".hg", ".svn", "build", "dist", "node_modules", "__pycache__", ".venv", "venv"}
EXCLUDE_FILES = {"README.md", "BUILD_REPORT.md", "app.json", ".DS_Store"}
MAX_ASSET_BYTES = 40 * 1024 * 1024


@dataclass
class ApkResult:
    path: Path
    package: str
    version: str
    size: int = 0
    sha256: str = ""
    build_dir: Path = None
    log: str = ""
    log_path: Path = None
    signed: bool = True


@dataclass
class ToolchainStatus:
    available: dict = field(default_factory=dict)
    missing: list = field(default_factory=list)
    optional_missing: list = field(default_factory=list)
    android_jar: str = ""
    keystore: str = ""

    @property
    def ready(self):
        return not self.missing and bool(self.android_jar)


def android_jar_path(cfg=None):
    if cfg is not None and getattr(cfg, "android_jar", ""):
        return Path(cfg.android_jar).expanduser().resolve()
    env = os.environ.get("CHXHX_ANDROID_JAR")
    if env:
        return Path(env).expanduser().resolve()
    return cache_dir() / "android" / "android.jar"


def _valid_android_jar(path):
    path = Path(path)
    if not path.exists() or path.stat().st_size < 10 * 1024 * 1024:
        return False
    try:
        with zipfile.ZipFile(str(path)) as zf:
            names = set(zf.namelist())
            return "android/app/Activity.class" in names
    except (OSError, zipfile.BadZipFile):
        return False


def toolchain_status(cfg=None):
    status = ToolchainStatus()
    for name in REQUIRED_TOOLS:
        path = which(name)
        status.available[name] = path or ""
        if not path:
            status.missing.append(name)
    for name in OPTIONAL_TOOLS:
        path = which(name)
        status.available[name] = path or ""
        if not path:
            status.optional_missing.append(name)
    jar = android_jar_path(cfg)
    status.android_jar = str(jar) if _valid_android_jar(jar) else ""
    ks = keystore_path()
    status.keystore = str(ks) if ks.exists() else ""
    return status


def _download_with_progress(url, destination, console=None):
    destination = Path(destination)
    ensure_dir(destination.parent)
    tmp = destination.with_suffix(destination.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "ChxHx/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=120) as response:
            total = int(response.headers.get("Content-Length") or 0)
            done = 0
            last_report = -1
            with open(tmp, "wb") as fh:
                while True:
                    chunk = response.read(1024 * 256)
                    if not chunk:
                        break
                    fh.write(chunk)
                    done += len(chunk)
                    if total:
                        percent = int(done * 100 / total)
                        if percent >= last_report + 5 and console:
                            console.write("  下载 android.jar %d%% (%s/%s)" % (percent, human_bytes(done), human_bytes(total)), err=True)
                            last_report = percent
                    elif console and done % (5 * 1024 * 1024) < 256 * 1024:
                        console.write("  下载 android.jar %s" % human_bytes(done), err=True)
        os.replace(str(tmp), str(destination))
    except urllib.error.HTTPError as exc:
        raise BuildError("下载 android.jar 失败：HTTP %s %s" % (exc.code, url))
    except urllib.error.URLError as exc:
        raise BuildError("下载 android.jar 失败：%s\n可手动下载 %s 并解压 android-13/android.jar 到 %s" % (exc.reason, url, destination))
    except OSError as exc:
        raise BuildError("下载 android.jar 失败：%s" % exc)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def ensure_android_jar(cfg=None, console=None, force=False):
    """下载并缓存 Android SDK platform android.jar（约 60MB，只需一次）。"""
    target = android_jar_path(cfg)
    if not force and _valid_android_jar(target):
        return target
    if cfg is not None and getattr(cfg, "android_jar", ""):
        raise BuildError(
            "配置的 android.jar 不存在或无效：%s\n请检查 chxhx config 的 android_jar，或清除它让 ChxHx 自动下载。" % target
        )
    ensure_dir(target.parent)
    errors = []
    for url, member in ANDROID_JAR_URLS:
        if console:
            console.info("下载 Android platform（约 60MB，只需一次）…")
        zip_path = target.parent / "platform.zip"
        try:
            _download_with_progress(url, zip_path, console)
            with zipfile.ZipFile(str(zip_path)) as zf:
                if member not in zf.namelist():
                    raise BuildError("下载包中找不到 %s" % member)
                with zf.open(member) as src, open(str(target) + ".tmp", "wb") as dst:
                    shutil.copyfileobj(src, dst)
            os.replace(str(target) + ".tmp", str(target))
            try:
                zip_path.unlink()
            except OSError:
                pass
            if _valid_android_jar(target):
                if console:
                    console.ok("android.jar 已就绪：%s" % target)
                return target
            raise BuildError("下载的 android.jar 校验失败")
        except BuildError as exc:
            errors.append(str(exc))
            for leftover in (zip_path, Path(str(target) + ".tmp")):
                try:
                    if leftover.exists():
                        leftover.unlink()
                except OSError:
                    pass
            continue
    raise BuildError(
        "无法自动获取 android.jar。\n"
        + "\n".join("- " + e for e in errors)
        + "\n\n手动方案：下载 https://dl.google.com/android/repository/platform-33_r02.zip，"
        + "解压其中的 android-13/android.jar 到 %s" % target
    )


def ensure_keystore():
    ks = keystore_path()
    if ks.exists():
        return ks
    keytool = which("keytool")
    if not keytool:
        raise BuildError("缺少 keytool（openjdk）。请运行 `chxhx setup-apk`。")
    ensure_dir(ks.parent)
    args = [
        keytool, "-genkeypair",
        "-keystore", str(ks),
        "-storetype", "PKCS12",
        "-alias", "chxhx",
        "-keyalg", "RSA", "-keysize", "2048",
        "-validity", "10000",
        "-storepass", "android",
        "-keypass", "android",
        "-dname", "CN=ChxHx Debug, OU=ChxHx, O=ChxHx, C=CN",
    ]
    code, out, err = run_command(args, timeout=120)
    if code != 0 or not ks.exists():
        raise BuildError("生成调试签名失败：%s" % (err or out))
    try:
        os.chmod(str(ks), 0o600)
    except OSError:
        pass
    return ks


def _xml_escape(value):
    value = str(value)
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def _java_escape(value):
    return str(value).replace("\\", "\\\\").replace('"', '\\"')


def _copy_web_assets(project, assets_www):
    project = Path(project).resolve()
    ensure_dir(assets_www)
    total = 0
    for path in sorted(project.rglob("*")):
        if path.is_dir():
            continue
        rel = path.relative_to(project)
        if any(part in EXCLUDE_DIRS for part in rel.parts):
            continue
        if path.name in EXCLUDE_FILES or path.name.startswith(".chxhx-"):
            continue
        try:
            resolved = path.resolve()
            if not is_relative_to(resolved, project):
                continue
        except OSError:
            continue
        if path.is_symlink():
            continue
        size = path.stat().st_size
        total += size
        if total > MAX_ASSET_BYTES:
            raise BuildError("Web 资源超过 %s，APK 会过大；请压缩图片/数据。" % human_bytes(MAX_ASSET_BYTES))
        dest = assets_www / rel
        ensure_dir(dest.parent)
        shutil.copy2(str(path), str(dest))
    if not (assets_www / "index.html").exists():
        raise BuildError("assets/www 中没有 index.html，无法作为 Android 应用入口。")
    return total


def _write_wrapper(build_dir, meta):
    build_dir = Path(build_dir)
    package = str(meta.get("package") or "com.chxhx.app")
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9_]*(\.[a-zA-Z][a-zA-Z0-9_]*)+$", package):
        raise BuildError("app.json 的 package 不是合法 Android 包名：%s" % package)
    theme = parse_hex_color(meta.get("theme_color"), "#0F766E")
    background = parse_hex_color(meta.get("background_color"), "#F8FAFC")
    title = str(meta.get("title") or "ChxHx App")[:60]
    version = re.sub(r"[^0-9A-Za-z._-]", "", str(meta.get("version") or "1.0.0")) or "1.0.0"
    entry = str(meta.get("entry") or "index.html")
    if ".." in entry or entry.startswith("/") or not re.match(r"^[A-Za-z0-9_./-]+$", entry):
        entry = "index.html"
    light_status = "true" if is_light_color(theme) else "false"

    res = build_dir / "res"
    values = res / "values"
    layout = res / "layout"
    src_dir = build_dir / "src" / Path(package.replace(".", "/"))
    for directory in (values, layout, src_dir):
        ensure_dir(directory)

    (values / "strings.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n<resources>\n    <string name="app_name">%s</string>\n</resources>\n'
        % _xml_escape(title),
        encoding="utf-8",
    )
    (values / "colors.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n<resources>\n'
        '    <color name="theme">%s</color>\n'
        '    <color name="window_bg">%s</color>\n'
        "</resources>\n" % (theme, background),
        encoding="utf-8",
    )
    (values / "styles.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n<resources>\n'
        '    <style name="AppTheme" parent="@android:style/Theme.Material.Light.NoActionBar">\n'
        '        <item name="android:statusBarColor">@color/theme</item>\n'
        '        <item name="android:navigationBarColor">@color/theme</item>\n'
        '        <item name="android:windowLightStatusBar">%s</item>\n'
        '        <item name="android:windowBackground">@color/window_bg</item>\n'
        '        <item name="android:colorAccent">@color/theme</item>\n'
        "    </style>\n</resources>\n" % light_status,
        encoding="utf-8",
    )
    (layout / "activity_main.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<FrameLayout xmlns:android="http://schemas.android.com/apk/res/android"\n'
        '    android:layout_width="match_parent"\n'
        '    android:layout_height="match_parent"\n'
        '    android:background="@color/window_bg">\n'
        '    <WebView\n'
        '        android:id="@+id/webview"\n'
        '        android:layout_width="match_parent"\n'
        '        android:layout_height="match_parent"\n'
        '        android:background="@color/window_bg" />\n'
        '    <ProgressBar\n'
        '        android:id="@+id/progress"\n'
        '        style="?android:attr/progressBarStyleHorizontal"\n'
        '        android:layout_width="match_parent"\n'
        '        android:layout_height="3dp"\n'
        '        android:layout_gravity="top"\n'
        '        android:indeterminate="true"\n'
        '        android:progressTint="@color/theme" />\n'
        "</FrameLayout>\n",
        encoding="utf-8",
    )

    manifest = """<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    package="%s"
    android:versionCode="1"
    android:versionName="%s">

    <uses-sdk android:minSdkVersion="26" android:targetSdkVersion="33" />
    <uses-permission android:name="android.permission.INTERNET" />

    <application
        android:allowBackup="true"
        android:hardwareAccelerated="true"
        android:icon="@mipmap/ic_launcher"
        android:roundIcon="@mipmap/ic_launcher_round"
        android:label="@string/app_name"
        android:supportsRtl="true"
        android:theme="@style/AppTheme"
        android:usesCleartextTraffic="false">
        <activity
            android:name=".MainActivity"
            android:exported="true"
            android:configChanges="orientation|screenSize|keyboardHidden|screenLayout|smallestScreenSize"
            android:launchMode="singleTask"
            android:screenOrientation="unspecified">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
    </application>
</manifest>
""" % (package, _xml_escape(version))
    (build_dir / "AndroidManifest.xml").write_text(manifest, encoding="utf-8")

    java = """package %s;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.view.View;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebChromeClient.FileChooserParams;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.ProgressBar;

public class MainActivity extends Activity {
    private static final int FILE_CHOOSER_REQUEST = 1001;
    private WebView webView;
    private ProgressBar progress;
    private ValueCallback<Uri[]> filePathCallback;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_main);
        webView = (WebView) findViewById(R.id.webview);
        progress = (ProgressBar) findViewById(R.id.progress);

        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        settings.setAllowFileAccess(true);
        settings.setAllowContentAccess(true);
        settings.setAllowFileAccessFromFileURLs(true);
        settings.setAllowUniversalAccessFromFileURLs(true);
        settings.setMediaPlaybackRequiresUserGesture(false);
        settings.setSupportZoom(false);
        settings.setBuiltInZoomControls(false);
        settings.setDisplayZoomControls(false);
        settings.setLoadWithOverviewMode(true);
        settings.setUseWideViewPort(true);

        webView.setWebViewClient(new WebViewClient() {
            private boolean handleUrl(WebView view, String url) {
                if (url.startsWith("file://") || url.startsWith("about:")) {
                    return false;
                }
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
                } catch (ActivityNotFoundException ignored) {
                    // Keep the current page when no app can handle the link.
                }
                return true;
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, String url) {
                return handleUrl(view, url);
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return handleUrl(view, request.getUrl().toString());
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                if (progress != null) {
                    progress.setVisibility(View.GONE);
                }
            }
        });

        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback,
                                             FileChooserParams params) {
                if (filePathCallback != null) {
                    filePathCallback.onReceiveValue(null);
                }
                filePathCallback = callback;
                try {
                    startActivityForResult(params.createIntent(), FILE_CHOOSER_REQUEST);
                    return true;
                } catch (ActivityNotFoundException e) {
                    filePathCallback = null;
                    return false;
                }
            }
        });

        webView.loadUrl("file:///android_asset/www/%s");
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode != FILE_CHOOSER_REQUEST) {
            super.onActivityResult(requestCode, resultCode, data);
            return;
        }
        if (filePathCallback == null) {
            return;
        }
        Uri[] results = null;
        if (resultCode == RESULT_OK && data != null) {
            ClipData clipData = data.getClipData();
            if (clipData != null) {
                results = new Uri[clipData.getItemCount()];
                for (int i = 0; i < clipData.getItemCount(); i++) {
                    results[i] = clipData.getItemAt(i).getUri();
                }
            } else if (data.getData() != null) {
                results = new Uri[]{data.getData()};
            }
        }
        filePathCallback.onReceiveValue(results);
        filePathCallback = null;
    }

    @Override
    public void onBackPressed() {
        if (webView != null && webView.canGoBack()) {
            webView.goBack();
        } else {
            super.onBackPressed();
        }
    }

    @Override
    protected void onPause() {
        super.onPause();
        if (webView != null) {
            webView.onPause();
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (webView != null) {
            webView.onResume();
        }
    }

    @Override
    protected void onDestroy() {
        if (webView != null) {
            webView.loadUrl("about:blank");
            webView.destroy();
            webView = null;
        }
        super.onDestroy();
    }
}
""" % (package, _java_escape(entry))
    (src_dir / "MainActivity.java").write_text(java, encoding="utf-8")

    write_android_icons(res, theme)
    return package, version


def _run_build_step(args, cwd, label, log, timeout=300):
    code, out, err = run_command(args, cwd=cwd, timeout=timeout)
    log.append("$ " + " ".join(str(a) for a in args))
    if out:
        log.append(out.strip())
    if err:
        log.append(err.strip())
    if code != 0:
        tail = "\n".join(log[-8:])
        raise BuildError("%s 失败（退出码 %s）：\n%s" % (label, code, tail[-3500:]))
    return out, err


def build_apk(project, cfg=None, console=None, output_name=None):
    project = Path(project).resolve()
    meta = load_app_meta(project, create=False)
    if meta.get("target") == "python":
        raise BuildError("Python 目标不能打成 APK；请把 target 改为 web，或直接用 `python3 main.py`。")
    if not (project / "index.html").exists():
        raise BuildError("项目中没有 index.html，无法打包 APK。")

    status = toolchain_status(cfg)
    if status.missing:
        raise BuildError(
            "缺少 APK 构建工具：%s\n"
            "在 Termux 运行：pkg install -y openjdk-17 aapt2 apksigner dx zipalign\n"
            "或运行：chxhx setup-apk" % ", ".join(status.missing)
        )
    jar = ensure_android_jar(cfg, console=console)
    keystore = ensure_keystore()

    build_root = project / ".chxhx" / "build"
    if build_root.exists():
        shutil.rmtree(str(build_root), ignore_errors=True)
    apk_dir = build_root / "apk"
    gen = build_root / "gen"
    classes = build_root / "classes"
    assets = build_root / "assets"
    for directory in (apk_dir, gen, classes, assets / "www"):
        ensure_dir(directory)

    if console:
        console.info("准备 WebView 壳与资源…")
    asset_bytes = _copy_web_assets(project, assets / "www")
    package, version = _write_wrapper(build_root, meta)

    log = []
    compiled = build_root / "compiled.zip"
    unsigned = apk_dir / "app-unsigned.apk"
    unaligned = apk_dir / "app-unaligned.apk"
    aligned = apk_dir / "app-aligned.apk"
    signed = apk_dir / "app-signed.apk"

    if console:
        console.info("编译 Android 资源…")
    _run_build_step(
        [which("aapt2"), "compile", "--dir", str(build_root / "res"), "-o", str(compiled)],
        build_root, "aapt2 compile", log,
    )
    _run_build_step(
        [
            which("aapt2"), "link",
            "-I", str(jar),
            "--manifest", str(build_root / "AndroidManifest.xml"),
            "-A", str(assets),
            "--java", str(gen),
            "--min-sdk-version", "26",
            "--target-sdk-version", "33",
            "--auto-add-overlay",
            "-o", str(unsigned),
            str(compiled),
        ],
        build_root, "aapt2 link", log,
    )
    r_java = list(gen.rglob("R.java"))
    if not r_java:
        raise BuildError("aapt2 link 没有生成 R.java，构建失败。")
    java_sources = [str(r_java[0]), str(next((build_root / "src").rglob("MainActivity.java")))]
    if console:
        console.info("编译 Java 并转换为 DEX…")
    _run_build_step(
        [
            which("javac"), "-encoding", "UTF-8",
            "-source", "1.8", "-target", "1.8",
            "-classpath", str(jar),
            "-d", str(classes),
        ] + java_sources,
        build_root, "javac", log,
    )
    dex = build_root / "classes.dex"
    _run_build_step(
        [which("dx"), "--dex", "--output=" + str(dex), str(classes)],
        build_root, "dx", log,
    )
    if not dex.exists():
        raise BuildError("dx 没有生成 classes.dex。")

    if console:
        console.info("打包并签名 APK…")
    shutil.copy2(str(unsigned), str(unaligned))
    with zipfile.ZipFile(str(unaligned), "a", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(str(dex), "classes.dex")

    if which("zipalign"):
        _run_build_step(
            [which("zipalign"), "-f", "-p", "4", str(unaligned), str(aligned)],
            build_root, "zipalign", log,
        )
    else:
        shutil.copy2(str(unaligned), str(aligned))
        if console:
            console.warn("未安装 zipalign，跳过对齐（仍可安装，但建议 pkg install zipalign）。")

    _run_build_step(
        [
            which("apksigner"), "sign",
            "--ks", str(keystore),
            "--ks-key-alias", "chxhx",
            "--ks-pass", "pass:android",
            "--key-pass", "pass:android",
            "--min-sdk-version", "26",
            "--out", str(signed),
            str(aligned),
        ],
        build_root, "apksigner sign", log,
    )
    _run_build_step(
        [which("apksigner"), "verify", "--verbose", str(signed)],
        build_root, "apksigner verify", log,
    )

    safe_version = re.sub(r"[^0-9A-Za-z._-]", "-", version) or "1.0.0"
    if output_name:
        name = Path(output_name).name
    else:
        name = "%s-%s-debug.apk" % (meta.get("slug") or "app", safe_version)
    if not name.lower().endswith(".apk"):
        name += ".apk"
    dist = project / "dist"
    ensure_dir(dist)
    out_path = dist / name
    shutil.copy2(str(signed), str(out_path))
    size = out_path.stat().st_size
    digest = sha256_file(out_path)
    info = {
        "path": str(out_path),
        "package": package,
        "version": version,
        "version_code": 1,
        "min_sdk": 26,
        "target_sdk": 33,
        "size": size,
        "sha256": digest,
        "signed": True,
        "signature": "debug (self-signed)",
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "asset_bytes": asset_bytes,
        "entry": meta.get("entry", "index.html"),
        "generator": "ChxHx %s" % __version__,
        "author": AUTHOR,
    }
    (dist / "build-info.json").write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (build_root / "build.log").write_text("\n".join(log), encoding="utf-8")
    try:
        ensure_dir(log_dir())
        build_log = log_dir() / ("build-%s-%s.log" % (
            meta.get("slug") or "app", time.strftime("%Y%m%d-%H%M%S")
        ))
        build_log.write_text("\n".join(log), encoding="utf-8")
    except OSError:
        build_log = None

    if console:
        console.ok("APK 已生成：%s（%s）" % (out_path, human_bytes(size)))
    return ApkResult(
        path=out_path,
        package=package,
        version=version,
        size=size,
        sha256=digest,
        build_dir=build_root,
        log="\n".join(log),
        log_path=build_log,
        signed=True,
    )


def _run_pkg_install(console):
    pkg = which("pkg")
    if not pkg:
        raise BuildError("找不到 pkg；setup-apk 只能在 Termux 中运行。")
    args = [pkg, "install", "-y", "openjdk-17", "aapt2", "apksigner", "dx"]
    if console:
        console.info("执行：%s" % " ".join(args))
        console.warn("这会下载数百 MB 的软件包，请保持网络与存储空间充足。")
    process = subprocess.Popen(args, cwd=str(Path.home()), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    assert process.stdout is not None
    for line in process.stdout:
        if console:
            console.write("  " + line.rstrip())
    process.stdout.close()
    code = process.wait()
    if code != 0:
        raise BuildError("pkg install 失败（退出码 %s）。请手动运行：pkg install -y openjdk-17 aapt2 apksigner dx" % code)
    # zipalign 是可选包；某些源/架构可能没有，不影响签名安装
    if not which("zipalign"):
        zip_args = [pkg, "install", "-y", "zipalign"]
        if console:
            console.info("尝试安装可选的对齐工具 zipalign…")
        try:
            zip_proc = subprocess.Popen(zip_args, cwd=str(Path.home()), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
            if zip_proc.stdout:
                for line in zip_proc.stdout:
                    if console:
                        console.write("  " + line.rstrip())
                zip_proc.stdout.close()
            zip_proc.wait(timeout=300)
        except (OSError, subprocess.TimeoutExpired):
            pass
        if console and not which("zipalign"):
            console.warn("zipalign 不可用，将跳过 APK 对齐（仍可安装）。")


def setup_apk(cfg=None, console=None, assume_yes=False):
    if not os.environ.get("PREFIX", "").startswith("/data/data/com.termux"):
        raise BuildError("setup-apk 只能在 Termux 中运行。电脑上请安装 Android SDK build-tools，或直接在手机上构建。")
    if not assume_yes and console:
        if not console.confirm("将安装 openjdk-17/aapt2/apksigner/dx/zipalign 并下载 android.jar（约 200-400MB），继续？", default=False):
            raise BuildError("已取消。")
    _run_pkg_install(console)
    jar = ensure_android_jar(cfg, console=console)
    ks = ensure_keystore()
    if console:
        console.ok("APK 工具链就绪")
        console.detail("android.jar: %s" % jar, indent=2)
        console.detail("debug keystore: %s" % ks, indent=2)
    return jar, ks
