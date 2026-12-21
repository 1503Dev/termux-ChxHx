# Changelog

## 1.0.5 2026-12-20

本月最后一次更新

新功能

- `chxhx balance`（以及 `chat` 里的 `/balance`）新增**梁文峰谷时段提醒**。
- 余额不足5块钱时自动提醒（仅对CNY生效）。
- 新增 `ChxHx/__init__.py`（仅作包标记，不参与打包）：让在上级工作区目录执行
  `python -m unittest discover -v` 时也能递归发现 `ChxHx/tests`。
- 传输思考内容，实时打到终端。`DeepSeekClient(stream=False)` 保留非流式兼容路径。
- 每次工具调用显示缓存命中率，整轮结束的摘要里也加了缓存命中。
- 新增 `ask_question` 需求模糊时由模型主动提多选问题，同时也让用户有点参与感
  `ToolContext.ask_handler` 让它可被局域网/Web 控制台接管
- `review`允许调用run_command

修复

1. `chxhx lan` 手机端：电脑端发来的任务以前要等 agent 输出才在手机终端出现，
   现在「任务已入队 / 开始执行任务 / 等待电脑回答 / 任务结束 / 取消」都会实时回显在手机终端
   （`LanServer.log(..., echo=True)`，去重不重复打印 agent 自己的输出）。
2. 桥接的转发路径改为精确前缀匹配（`_proxy_allowed`），`/api/tasksfoo` 这类路径
   不再被转到手机端，直接返回 404。
3. 控制台前端 `ask_question` 选项框 `name` 的兜底与提交逻辑不一致（问题缺 `id` 时取不到答案），已统一。

## 1.0.4 2026-12-15

新功能

- 模型调用时同步展示**延迟**与 **tok/s**
- 新增 `chxhx backup [list|clear]`：`backup clear` 一键清除 `state/backups/` 里的
  文件备份（会确认，`--yes` 跳过），并显示释放的空间。
- `install.sh` 新增卸载旧chxhx功能，此功能尚不稳定，若在清理termux后无法唤起chxhx，请重新安装一次，在卸载选项中选择`N`。

修复

1. 只读模式（`ask` / `review`）下 `2>file`、`1>file`、`&>file`、`>>`、`>|`、`<>`
   等写重定向不被拦截，可以无确认截断工作区文件。现在统一拦截所有写重定向，
   同时保留 `2>&1` / `>&2` 这类fd复制（不写文件）。
2. `web_fetch` 重定向目标不复核私网，且校验发生在请求已发出之后（盲 SSRF）。
   现在用不自动跟随重定向的 opener，每一跳都重新做 URL + DNS 解析校验，
   内网目标在发请求之前就被拒绝；重定向次数上限5。
3. 快照创建中断会留下没有 `manifest.json` 的孤儿目录且永不清理。现在创建过程
   异常时删除半成品目录，每次创建/裁剪时顺手清理历史孤儿目录。
4. `git_commit` / `finish` 继承完整环境变量，git hook 可拿到 API Key。现在所有
   子进程（shell、git、测试）统一走 `_child_env()`，剥离 `*_API_KEY`、`API_KEY`、
   `CHXHX_CONFIG` 等密钥类变量，并移除值等于当前 API Key 的环境变量。
5. `ApiError` 时整轮会话不落盘，`--resume` 丢失本轮上下文。现在无论成功、失败还是
   中断都会保存会话，`AgentError` 带上 `session_id`，CLI 提示 `chxhx chat --resume <id>`。
6. 续聊分支把 materials 正文注入两遍。现在只注入一次；历史里已含同一份
   素材正文时本轮不再重复发送。
7. 回滚会删掉快照时就在、但没进快照的文件（超过大小/数量上限被 skip 的），
   造成永久数据丢失。现在这些文件会被保留并在结果里列出 `kept`。
8. `_parse_response` 抛出的可重试错误永远不重试。现在解析放进重试循环，
   解析阶段的临时性错误（无 choices、message 格式异常等）会真正重试。
9. 中文（纯非 ASCII）工作区的快照目录键每秒变化，导致回滚失效 + 快照无限堆积。
   `workspace_key()` 不再用会回退成时间戳的 `slugify()`，改为ASCII 名+路径哈希。
10. `chxhx do` 修复过长任务造成的未响应问题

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