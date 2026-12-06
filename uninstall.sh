#!/usr/bin/env bash
# ChxHx 1.0.1 build2 · 1503Dev 开发组
# 卸载 ChxHx。默认只删程序/启动器，保留配置、工作区、素材、日志、会话。
grep -q $'\r' "$0" 2>/dev/null && sed -i 's/\r$//' "$0" && exec bash "$0" "$@" # crlf-guard
set -euo pipefail

CHXHX_ROOT="${CHXHX_HOME:-/storage/emulated/0/1503Dev/ChxHx}"
PREFIX="${PREFIX:-$HOME/.local}"
BIN_DIR="${CHXHX_BIN_DIR:-$PREFIX/bin}"
if [ -f "$CHXHX_ROOT/.bin-dir" ]; then
  IFS= read -r SAVED_BIN_DIR < "$CHXHX_ROOT/.bin-dir" || true
  BIN_DIR="${CHXHX_BIN_DIR:-$SAVED_BIN_DIR}"
fi
if [ -z "${BIN_DIR:-}" ]; then BIN_DIR="$PREFIX/bin"; fi
case "$BIN_DIR" in ""|"/") echo "拒绝使用不安全启动器目录：$BIN_DIR" >&2; exit 1 ;; esac
PURGE=0
ASSUME_YES=0
while [ $# -gt 0 ]; do
  case "$1" in
    --purge) PURGE=1 ;;
    --yes|-y) ASSUME_YES=1 ;;
    -h|--help)
      echo "用法: bash uninstall.sh [--yes] [--purge]"
      echo "  --purge  删除整个 $CHXHX_ROOT（含配置、工作区、素材、会话、归档）"
      exit 0
      ;;
    *) echo "未知参数：$1" >&2; exit 2 ;;
  esac
  shift
done
case "$CHXHX_ROOT" in ""|"/"|"$HOME") echo "拒绝使用不安全目录：$CHXHX_ROOT" >&2; exit 1 ;; esac

if [ "$ASSUME_YES" -ne 1 ]; then
  printf "卸载 ChxHx 程序和启动器？[y/N] "
  read -r answer || true
  case "${answer:-N}" in y|Y|yes|YES) ;; *) echo "已取消。"; exit 0 ;; esac
fi
rm -f "$BIN_DIR/chxhx"
rm -rf "$CHXHX_ROOT/app"
echo "已删除 ChxHx 程序和启动器；数据仍保留在 $CHXHX_ROOT"

if [ "$PURGE" -eq 1 ]; then
  if [ "$ASSUME_YES" -ne 1 ]; then
    printf "同时删除整个数据目录（不可恢复）？输入 PURGE 确认："
    read -r answer || true
    [ "$answer" = "PURGE" ] || { echo "保留数据。"; exit 0; }
  fi
  rm -rf "$CHXHX_ROOT"
  echo "已删除 $CHXHX_ROOT"
fi
