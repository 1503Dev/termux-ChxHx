# 安全与隐私

## API Key

- 配置保存在 `CHXHX_HOME/config.json`，写入时尝试 `chmod 600`。
- Android 共享存储 `/storage/emulated/0/...` 对其他拥有存储权限的应用可能可读。更安全的做法：

```bash
export CHXHX_HOME="$HOME/.local/share/chxhx"
```

- 不要把 `config.json`、API Key 截图、日志或会话文件发到公开仓库。
- `run_command` 会从子进程环境中移除 `DEEPSEEK_API_KEY` 和 `CHXHX_API_KEY`，但这不能阻止命令读取配置文件本身。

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
