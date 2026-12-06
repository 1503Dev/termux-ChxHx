# Changelog

## 1.0.1 (build2) — 2026-12-06

- 工作区限制：Agent 文件工具只允许在 `ChxHx/workspace` 和 `ChxHx/apps` 内读写，外部 `--workspace` 会被拒绝。（之前会默认写进termux的data/data，导致非root环境下的文件管理器很难查看）
- 默认工作区改为 `/storage/emulated/0/1503Dev/ChxHx/workspace`，不再默认使用 Termux home。
- `new` / `demo` 的相对 `--dir` 解析到 `workspace/`，避免写到 `~`。
- 增加 `cd` 越界拦截（shell 内切换目录时）。
- 修复“日志有代码、工作区无文件”：只输出文本不调用 `write_file` 会明确失败。
- 版本标记为 `1.0.1 (build2)`。

## 1.0.0 — 2026-12-05

ChxHx 首个版本，基于AppForge