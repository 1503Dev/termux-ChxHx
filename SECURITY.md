# 安全与隐私

## API Key

- 配置保存在 `CHXHX_HOME/config.json`，写入时尝试 `chmod 600`。
- Android 共享存储 `/storage/emulated/0/...` 对其他拥有存储权限的应用可能可读。更安全的做法：

```bash
export CHXHX_HOME="$HOME/.local/share/chxhx"
```

- 不要把 `config.json`、API Key 截图、日志或会话文件发到公开仓库。
- `run_command` 会从子进程环境中移除 `DEEPSEEK_API_KEY` 和 `CHXHX_API_KEY`。
- 直接读取配置文件也会被拦截：只读模式只能访问工作区内的路径，任何模式都不允许
  shell / `read_file` 读取 `config.json`、keystore、会话日志和 `.env` 等密钥文件；
  工具输出里的 Key 会被脱敏（详见下面“只读模式的路径边界”）。

## 数据发送

`chat` / `do` / `ask` / `review` / `fix` 会把以下内容发送到你配置的 API：

- 你的任务/问题；
- 工作区文件树、相关文件内容、Git 状态/diff；
- `materials/` 中的文本、Office/PDF 提取文本、图片；
- 工具执行结果（可能包含代码、路径、命令输出）；
- 开启安全模式（`safe_mode`）时，每次工具调用的 `{工具名, 参数, reason}` 会额外发一次审查请求；
- 开启联网（`web_access`）时，搜索词会发给 DuckDuckGo，抓取的页面内容会进入上下文。

不会自动上传整个工作区；但模型可能通过工具读取它认为相关的文件。**不要在工作区放无权上传的密钥、个人信息或商业秘密。**

## 工作区快照（1.0.4）

- 快照存放在 `<存储根>/state/snapshots/`，和 `config.json`、`sessions/`、`logs/` 一样属于
  **模型不可读**的路径：文件工具只能访问工作区，shell 的路径检查会把整棵 `state/` 判为敏感路径，
  Agent 也没有任何快照相关工具。回滚只能由你在命令行执行 `chxhx snapshot restore`。
- 快照是工作区的历史副本，**会包含你当时工作区里的所有文件**（含 `.env` 之类，如果在工作区里），
  比当前工作区多留存 3 份历史。位于 `/storage/emulated/0` 时其它有存储权限的应用可能可读；
  在意的话请把 `CHXHX_HOME` 放到应用私有目录（见上文），或 `chxhx snapshot clear`。
- 实现是纯本地文件复制（`shutil.copy2` + `os.replace`），不调用 Git，不上传任何数据。
- 1.0.4 修复：创建中断不再留下没有 `manifest.json` 的孤儿目录（异常时删除半成品，
  每次创建/裁剪时顺手清理历史孤儿）；回滚不再删除「快照时就在、但没进快照」的文件；
  纯中文工作区的快照目录键不再每秒变化。

## 联网（1.0.4，默认关闭）

- `web_access=false`（默认）时，`web_search` / `web_fetch` 不出现在工具列表，硬编调用也会被拒绝。
- 打开后：只允许 http/https；拒绝 localhost、内网/保留地址、`*.local`、带账号密码的 URL；
  抓取有超时（25s/30s）与 2MB 上限，正文会被标注为“不可信外部内容”。
- 搜索使用 DuckDuckGo 的公开 HTML 端点，会把查询词发给它；抓取的 URL 会发给目标站点。
- **重定向逐跳校验（1.0.4 修复）**：使用不自动跟随重定向的 opener，每一跳都重新做
  URL 检查 + DNS 解析检查，内网目标在发请求之前就被拒绝（不再有“先请求、后校验”的盲 SSRF）；
  重定向次数上限 5。

## 子进程环境变量（1.0.4）

- `run_command`、`git_commit`、`finish` 等所有子进程统一走 `_child_env()`：
  剥离 `*_API_KEY`、`API_KEY`、`CHXHX_CONFIG` 等密钥类环境变量，并移除值等于当前 API Key 的变量。
  git hook 无法再通过 `env` 拿到 API Key。

## 只读模式重定向（1.0.4）

- 只读模式（`ask` / `review`）拦截所有写重定向：`>`、`>>`、`1>`、`2>`、`&>`、`&>>`、`>|`、`<>`；
  `2>&1` / `>&2` 这类 fd 复制不写文件，仍然允许。

## 安全模式（1.0.3，默认关闭）

- 开启后，每次工具调用会额外发一次小请求，由第二个 Agent 审查 `reason` 与参数是否越权
  ——**会额外消耗额度**，且审查请求里会带上工具参数原文。
- 这是加固层，不是保证：没有 `reason`、审查失败、`finish`/`update_plan` 都会跳过审查。
  高风险场景仍应人工确认。

## 命令执行

- `run_command` 使用真实 shell，不是沙箱。只读模式可用
- `rm -rf`、安装依赖、`git push`、`chmod`、`ssh` 等会请求 y/N。
- `sudo`、`su`、`mkfs`、`dd if=`、`shutdown` 等被阻止。
- 只读模式（`ask`/`review`）限制为读取/搜索/只读 Git/测试，但仍会执行测试命令。
  注意：`pytest` / `python -m unittest` / `npm test` 会**执行仓库里的代码**（`conftest.py`、
  `scripts.test`），因此只读模式不是执行隔离——不要用它去“安全地”跑不可信仓库的测试。

### 只读模式的路径边界

只读模式下的 shell 命令**只能引用工作区（`workspace/`、`apps/`）内的路径**，这是为了
防止模型用 `cat` / `head` / `grep` 读到工作区外的 `config.json` 并泄露 API Key：

- 绝对路径、`~`、`$HOME`/`${HOME}`、`..` 只要解析后落在工作区外就被拒绝；
- 命令替换 `$(...)`、反引号、`eval`、`xargs`、`find -exec`/`-delete`/`-fprint`、
  嵌套 `sh -c`、输出重定向 `>` 在只读模式一律拒绝（它们能绕过路径检查或写文件）；
- 管道/`&&`/`;` 的每一段都会单独检查白名单，`echo hi | rm -rf .` 这类写法会被拒绝；
- `cd` 只允许切到工作区内已存在的目录。

任何模式（含 `do`/`fix`/`chat`）都不允许 shell 或 `read_file` 读取以下内容：

- ChxHx 的 `config.json`、`debug.keystore`、`sessions/`、`logs/`、`state/`（含工作区快照）；
- `~/.config`、`~/.ssh`、`~/.gnupg`、`~/.netrc`、`~/.termux`；
- `.env`、`.netrc`、`id_rsa`、`*.keystore`、`*.jks`、`*.p12`、`*.pfx`、`*.kdbx` 等密钥/凭据文件。

最后还有一层兜底：工具输出里出现的 API Key 会被脱敏（`sk-R…cdef`），即使某个命令
意外打印了密钥，也不会被发送给模型。

只在你信任的仓库、且已备份的情况下运行。

## 生成内容

AI 生成的代码、命令、提交信息可能：

- 有 bug 或安全漏洞；
- 引入不兼容的许可证代码；
- 删除/覆盖文件；
- 包含过时 API。

使用前请审查、测试、备份。`finish` 会跑测试和 `git diff --check`，但这不构成安全审计。

## 报告问题

这是本地工具，没有远程服务端。发现安全问题请在项目仓库开 issue，不要附带真实 API Key、个人数据或未修复漏洞的利用细节。
