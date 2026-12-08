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
- 工具执行结果（可能包含代码、路径、命令输出）。

不会自动上传整个工作区；但模型可能通过工具读取它认为相关的文件。**不要在工作区放无权上传的密钥、个人信息或商业秘密。**

## 命令执行

- `run_command` 使用真实 shell，不是沙箱。
- `rm -rf`、安装依赖、`git push`、`chmod`、`ssh` 等会请求 y/N。
- `sudo`、`su`、`mkfs`、`dd if=`、`shutdown` 等被阻止。
- 只读模式（`ask`/`review`）限制为读取/搜索/只读 Git/测试，但仍会执行测试命令。

### 只读模式的路径边界

只读模式下的 shell 命令**只能引用工作区（`workspace/`、`apps/`）内的路径**，这是为了
防止模型用 `cat` / `head` / `grep` 读到工作区外的 `config.json` 并泄露 API Key：

- 绝对路径、`~`、`$HOME`/`${HOME}`、`..` 只要解析后落在工作区外就被拒绝；
- 命令替换 `$(...)`、反引号、`eval`、`xargs`、`find -exec`/`-delete`/`-fprint`、
  嵌套 `sh -c`、输出重定向 `>` 在只读模式一律拒绝（它们能绕过路径检查或写文件）；
- 管道/`&&`/`;` 的每一段都会单独检查白名单，`echo hi | rm -rf .` 这类写法会被拒绝；
- `cd` 只允许切到工作区内已存在的目录。

任何模式（含 `do`/`fix`/`chat`）都不允许 shell 或 `read_file` 读取以下内容：

- ChxHx 的 `config.json`、`debug.keystore`、`sessions/`、`logs/`、`state/`；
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
