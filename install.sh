#!/usr/bin/env bash
# ChxHx 1.0.4 · 1503Dev 开发组 · Termux 安装脚本
# 用法：bash install.sh [--yes] [--keep-old]
grep -q $'\r' "$0" 2>/dev/null && sed -i 's/\r$//' "$0" && exec bash "$0" "$@" # crlf-guard
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ASSUME_YES=0
KEEP_OLD=0
while [ $# -gt 0 ]; do
  case "$1" in
    --yes|-y) ASSUME_YES=1 ;;
    --keep-old) KEEP_OLD=1 ;;
    -h|--help)
      echo "用法: bash install.sh [--yes] [--keep-old]"
      echo "  --yes       自动确认卸载旧 ChxHx / 旧 AppForge 和安装 Python"
      echo "  --keep-old  保留旧 ChxHx / 旧 AppForge，不卸载（仍会归档但不删除）"
      exit 0
      ;;
    *) echo "未知参数: $1" >&2; exit 2 ;;
  esac
  shift
done

say() { printf '%s\n' "$*"; }
fail() { printf '错误：%s\n' "$*" >&2; exit 1; }
confirm() {
  if [ "$ASSUME_YES" -eq 1 ]; then return 0; fi
  printf "%s [y/N] " "$1"
  read -r answer || true
  case "${answer:-N}" in y|Y|yes|YES) return 0 ;; *) return 1 ;; esac
}

CHXHX_ROOT="${CHXHX_HOME:-/storage/emulated/0/1503Dev/ChxHx}"
PREFIX="${PREFIX:-$HOME/.local}"
BIN_DIR="${CHXHX_BIN_DIR:-$PREFIX/bin}"
case "$CHXHX_ROOT" in ""|"/"|"$HOME") fail "拒绝使用不安全安装目录：$CHXHX_ROOT" ;; esac

if [ ! -d "$ROOT/chxhx" ]; then
  fail "找不到 $ROOT/chxhx，请在 ChxHx 发布包根目录运行本脚本。"
fi

say "ChxHx 1.0.4 · 1503Dev 开发组"
say "  程序/数据目录: $CHXHX_ROOT"
say "  启动器:        $BIN_DIR/chxhx"
say ""

if ! command -v python3 >/dev/null 2>&1; then
  if command -v pkg >/dev/null 2>&1; then
    if confirm "未找到 python3，运行 pkg install -y python ca-certificates？"; then
      pkg install -y python ca-certificates
    else
      fail "需要 Python 3.8+：pkg install -y python ca-certificates"
    fi
  else
    fail "未找到 python3，请先安装 Python 3.8+。"
  fi
fi
python3 - <<'PY' || fail "Python 版本过低，需要 3.8+"
import sys
raise SystemExit(0 if sys.version_info >= (3, 8) else 1)
PY

# 共享存储权限（Termux）
if [ ! -d "$CHXHX_ROOT" ]; then
  mkdir -p "$CHXHX_ROOT" 2>/dev/null || true
fi
if [ ! -w "$CHXHX_ROOT" ]; then
  if command -v termux-setup-storage >/dev/null 2>&1; then
    if confirm "无法写入 $CHXHX_ROOT。运行 termux-setup-storage 授权存储权限？"; then
      termux-setup-storage || true
    fi
  fi
fi
mkdir -p "$CHXHX_ROOT" "$CHXHX_ROOT/app" "$CHXHX_ROOT/workspace" "$CHXHX_ROOT/apps" "$CHXHX_ROOT/materials" "$CHXHX_ROOT/logs" "$CHXHX_ROOT/sessions" "$CHXHX_ROOT/cache" "$CHXHX_ROOT/state" "$CHXHX_ROOT/legacy" 2>/dev/null || fail "无法创建 $CHXHX_ROOT"
rm -rf "$CHXHX_ROOT/app/chxhx"
cp -R "$ROOT/chxhx" "$CHXHX_ROOT/app/chxhx"
for name in README.md LICENSE CHANGELOG.md NOTICE.md COMPLIANCE.md SECURITY.md; do
  [ -f "$ROOT/$name" ] && cp "$ROOT/$name" "$CHXHX_ROOT/$name" 2>/dev/null || true
done
if [ -d "$ROOT/docs" ]; then
  rm -rf "$CHXHX_ROOT/docs"
  cp -R "$ROOT/docs" "$CHXHX_ROOT/docs"
fi
find "$CHXHX_ROOT/app/chxhx" -type d -name "__pycache__" -prune -exec rm -rf {} + 2>/dev/null || true

# 卸载手机里已安装的旧版本 ChxHx（先归档，再删除程序/启动器；数据保留）
OLD_CHXHX_FOUND=0
OLD_CHXHX_VERSION=""
OLD_CHXHX_LAUNCHERS=""
for candidate in "$BIN_DIR/chxhx" "$PREFIX/bin/chxhx" "$HOME/.local/bin/chxhx" "/usr/local/bin/chxhx" "/data/data/com.termux/files/usr/bin/chxhx"; do
  [ -f "$candidate" ] || continue
  case ":$OLD_CHXHX_LAUNCHERS:" in *":$candidate:"*) continue ;; esac
  OLD_CHXHX_LAUNCHERS="$OLD_CHXHX_LAUNCHERS:$candidate"
  OLD_CHXHX_FOUND=1
done
if [ -f "$CHXHX_ROOT/.install.json" ]; then
  OLD_CHXHX_FOUND=1
  OLD_CHXHX_VERSION="$(sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$CHXHX_ROOT/.install.json" 2>/dev/null | head -n 1 || true)"
fi
if [ -d "$CHXHX_ROOT/app/chxhx" ]; then
  OLD_CHXHX_FOUND=1
fi
if [ "$OLD_CHXHX_FOUND" -eq 1 ]; then
  say ""
  if [ -n "$OLD_CHXHX_VERSION" ]; then
    say "检测到已安装的旧版本 ChxHx ${OLD_CHXHX_VERSION}。"
  else
    say "检测到已安装的旧版本 ChxHx。"
  fi
  if [ "$KEEP_OLD" -eq 0 ]; then
    if confirm "卸载旧版本 ChxHx（保留配置/工作区/素材/会话，程序与启动器会被替换）？"; then
      old_archive="$CHXHX_ROOT/legacy/chxhx-old-$(date +%Y%m%d-%H%M%S)"
      mkdir -p "$old_archive" 2>/dev/null || true
      # 归档旧程序与旧启动器，便于回退
      if [ -d "$CHXHX_ROOT/app/chxhx" ]; then
        cp -a "$CHXHX_ROOT/app/chxhx" "$old_archive/chxhx" 2>/dev/null || true
      fi
      if [ -f "$CHXHX_ROOT/.install.json" ]; then
        cp "$CHXHX_ROOT/.install.json" "$old_archive/install.json" 2>/dev/null || true
      fi
      old_ifs="$IFS"
      IFS=':'
      for launcher in $OLD_CHXHX_LAUNCHERS; do
        [ -n "$launcher" ] || continue
        [ -f "$launcher" ] || continue
        cp "$launcher" "$old_archive/$(basename "$(dirname "$launcher")")-chxhx" 2>/dev/null || true
        rm -f "$launcher" 2>/dev/null || true
      done
      IFS="$old_ifs"
      rm -rf "$CHXHX_ROOT/app/chxhx" 2>/dev/null || true
      rm -f "$CHXHX_ROOT/.install.json" 2>/dev/null || true
      say "旧版本 ChxHx 已卸载；归档：$old_archive"
    else
      say "保留旧版本 ChxHx（将直接覆盖安装）。"
    fi
  else
    say "按 --keep-old 保留旧版本 ChxHx（将直接覆盖安装）。"
  fi
fi

# 卸载旧 AppForge（先归档，再删除；保留旧数据到 legacy）
OLD_LAUNCHER="$PREFIX/bin/appforge"
OLD_LAUNCHER_ALT="$HOME/.local/bin/appforge"
OLD_PROGRAM="$HOME/.local/share/appforge"
OLD_CONFIG="$HOME/.config/appforge"
OLD_PROJECTS="$HOME/appforge/apps"
OLD_CACHE="$HOME/.cache/appforge"
OLD_STORAGE="/storage/emulated/0/1503Dev/appforge"
OLD_FOUND=0
for item in "$OLD_LAUNCHER" "$OLD_LAUNCHER_ALT" "$OLD_PROGRAM" "$OLD_CONFIG" "$OLD_PROJECTS" "$OLD_CACHE" "$OLD_STORAGE"; do
  if [ -e "$item" ]; then OLD_FOUND=1; fi
done
if [ "$OLD_FOUND" -eq 1 ]; then
  say ""
  say "检测到旧 AppForge。ChxHx 会先归档，再卸载旧的命令和程序。"
  if [ "$KEEP_OLD" -eq 0 ]; then
    if confirm "归档并卸载旧 AppForge？旧数据不会丢失，会放在 $CHXHX_ROOT/legacy/"; then
      archive="$CHXHX_ROOT/legacy/appforge-$(date +%Y%m%d-%H%M%S)"
      mkdir -p "$archive"
      archive_ok=1
      copy_old() {
        [ -e "$1" ] || return 0
        cp -a "$1" "$archive/$2" 2>/dev/null || archive_ok=0
      }
      copy_old "$OLD_CONFIG" "config"
      copy_old "$OLD_PROJECTS" "projects"
      copy_old "$OLD_CACHE" "cache"
      copy_old "$OLD_STORAGE" "storage"
      if [ "$archive_ok" -ne 1 ]; then
        say "警告：旧数据归档失败，为安全起见没有删除旧 AppForge。"
      else
        # 旧配置导入为 ChxHx 配置（不覆盖已有配置）
        if [ ! -f "$CHXHX_ROOT/config.json" ] && [ -f "$OLD_CONFIG/config.json" ]; then
          cp "$OLD_CONFIG/config.json" "$CHXHX_ROOT/config.json" 2>/dev/null || true
        fi
        if [ ! -f "$CHXHX_ROOT/config.json" ] && [ -f "$OLD_STORAGE/config.json" ]; then
          cp "$OLD_STORAGE/config.json" "$CHXHX_ROOT/config.json" 2>/dev/null || true
        fi
        rm -f "$OLD_LAUNCHER" "$OLD_LAUNCHER_ALT" 2>/dev/null || true
        rm -rf "$OLD_PROGRAM" "$OLD_CONFIG" "$OLD_PROJECTS" "$OLD_CACHE" "$OLD_STORAGE" 2>/dev/null || true
        say "旧 AppForge 已卸载；归档：$archive"
      fi
    else
      say "保留旧 AppForge。"
    fi
  else
    say "按 --keep-old 保留旧 AppForge。"
  fi
fi

if mkdir -p "$BIN_DIR" 2>/dev/null && [ -w "$BIN_DIR" ]; then :; else
  BIN_DIR="$HOME/.local/bin"
  mkdir -p "$BIN_DIR"
  say "提示：$PREFIX/bin 不可写，启动器改放到 $BIN_DIR"
fi
cat > "$BIN_DIR/chxhx" <<EOF
#!/usr/bin/env bash
export CHXHX_HOME="\${CHXHX_HOME:-$CHXHX_ROOT}"
export PYTHONPATH="$CHXHX_ROOT/app\${PYTHONPATH:+:\$PYTHONPATH}"
exec python3 -m chxhx "\$@"
EOF
chmod 755 "$BIN_DIR/chxhx"
printf '%s\n' "$BIN_DIR" > "$CHXHX_ROOT/.bin-dir"
printf '{"version":"1.0.4","installed_at":"%s","root":"%s"}\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$CHXHX_ROOT" > "$CHXHX_ROOT/.install.json"

say ""
say "验证安装..."
CHXHX_HOME="$CHXHX_ROOT" PYTHONPATH="$CHXHX_ROOT/app" python3 -m chxhx version
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) say ""; say "把下面一行加入 ~/.bashrc："; say "  export PATH=\"$BIN_DIR:\$PATH\"" ;;
esac
say ""
say "下一步："
say "  chxhx setup                 # 配置 DeepSeek API Key"
say "  chxhx                      # 进入交互式编程会话"
say "  chxhx help do              # 看详细用法"
say "  chxhx doctor --fix         # 按需安装环境"
