# Changelog

## 1.0.3 2026-12-13

- 修复 chat 续聊把用户输入静默丢弃的严重bug
- 新增工作区快照与覆盖回滚
- 新增安全模式 `safe_mode`（默认关闭）：编程Agent每次调用工具都带 `reason`，
  开启后由第二个 Agent 审查理由与参数是否越权；判定拒绝则不执行该工具并告知模型；
  没写 reason、审查请求失败、`finish`/`update_plan` 跳过审查，防止卡任务
- 新增联网开关 `web_access`（默认关闭）+ 对应工具 `web_search` / `web_fetch`：
  模型在对话里自己决定搜索/抓取；
  只允许 http/https，拒绝内网/保留地址与带凭据 URL，有超时和 2MB 体积上限；
  关闭时工具不出现在工具列表，硬编调用也会被拒。
- 工具 schema 统一补充可选 `reason` 参数；`chxhx config` 新增
  `--safe-mode/--no-safe-mode`、`--web/--no-web`、`--auto-snapshot/--no-auto-snapshot`；
  环境变量新增 `CHXHX_SAFE_MODE`、`CHXHX_WEB_ACCESS`、`CHXHX_AUTO_SNAPSHOT`。

## 1.0.2 2026-12-08

- 新增 `chxhx balance [--json] [--timeout N]`：调用 `GET /user/balance` 查询 DeepSeek 账户余额（总余额 / 充值 / 赠送），不消耗 token；`base_url` 带 `/v1` 前缀时自动回退到主机根路径。
- `chat` 内新增 `/balance` 快捷命令。
- 余额接口的解析逻辑放在 `chxhx/api.py`（`parse_balance`），测试用假服务同步支持 `/user/balance`。
- 安全修复：只读模式（`ask` / `review`）下 `run_command` 可以用 `cat` / `head` / `grep` 等命令
  读取工作区外的文件，例如 `cat /data/data/com.termux/files/home/config.json` 会把 API Key
  原样返回给模型。现在只读命令的每个路径参数都会做一次解析（含 `~`、`$HOME`、`..`、软链接），
  解析结果必须落在工作区 / `apps/` 内，否则拒绝执行。
- 只读模式逐段校验管道：`&&`、`||`、`;`、`|` 的每一段都要匹配只读白名单，
  修掉 `echo hi | rm -rf .` 这类绕过；同时禁止命令替换 `$(...)`、反引号、`eval`、`xargs`、
  `find -exec/-delete/-fprint`、嵌套 `sh -c`、输出重定向 `>`，以及多余的 `cd` 参数。
- 任何模式都不允许 shell 或 `read_file` 读取 ChxHx 的 `config.json`、`debug.keystore`、
  `sessions/`、`logs/`、`state/`、`~/.config`、`~/.ssh`、`.env`、`*.keystore` 等敏感路径；
  `search_text` 会跳过这些文件。
- 兜底脱敏：工具输出里出现的 API Key（配置里的 key 以及 `sk-` 形式的 key）会被替换成
  `sk-R…cdef`，即使命令意外打印也不会发给模型。
- 新增 6 个回归测试（`tests/test_tools.py::SecretLeakTests`）覆盖上述场景。

晚安，麻枝准
o7

## 1.0.1 (build2) — 2026-12-06

- 工作区限制：Agent 文件工具只允许在 `ChxHx/workspace` 和 `ChxHx/apps` 内读写，外部 `--workspace` 会被拒绝。（之前会默认写进termux的data/data，导致非root环境下的文件管理器很难查看）
- 默认工作区改为 `/storage/emulated/0/1503Dev/ChxHx/workspace`，不再默认使用 Termux home。
- `new` / `demo` 的相对 `--dir` 解析到 `workspace/`，避免写到 `~`。
- 增加 `cd` 越界拦截（shell 内切换目录时）。
- 修复“日志有代码、工作区无文件”：只输出文本不调用 `write_file` 会明确失败。
- 版本标记为 `1.0.1 (build2)`。

## 1.0.0 — 2026-12-05

ChxHx 首个版本，基于AppForge