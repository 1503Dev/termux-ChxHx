# ChxHx · 1503Dev 编程智能体框架

> **ChxHx** 是基于1503Dev/AppForge为 Termux 打造的通用编程智能体框架。
> **AI 与隐私提示**：输出由大模型生成，可能错误；请自行审查后再使用。你选择发送的代码、materials 和问题会发送到你配置的 API 服务商；不要放入无权上传的代码、密钥、个人信息或敏感数据。


**版本：1.0.3**

## 上一代AppForge复制黏贴过来的功能

| 命令 | 作用 |
| --- | --- |
| `chxhx demo` | 生成内置“微光记账”演示应用，不调用 API |
| `chxhx new "想法"` | Agent 从零生成离线 Web 应用/PWA |
| `chxhx improve 项目 "需求"` | 在已有应用上迭代 |
| `chxhx validate 项目` | 校验结构、引用、离线兼容性 |
| `chxhx serve 项目` | 本机 HTTP 预览 |
| `chxhx apk 项目` | 打包离线 WebView APK（aapt2 + javac + dx + apksigner） |
| `chxhx setup-apk` | 按需安装 Termux APK 工具链 |
| `chxhx install 项目` | 构建并打开系统安装器 |
| `chxhx export 项目` | 导出源码 zip |
| `chxhx list` | 列出 `<存储根>/apps` 下的项目 |

生成的应用是**离线 WebView 壳**：HTML/CSS/JS + localStorage，没后端`finish` 前会跑应用校验器，有问题自己回炉重造。

```bash
chxhx new "一个离线番茄钟，支持任务分类、统计和深色模式"
chxhx improve ~/storage/emulated/0/1503Dev/ChxHx/apps/demo-ledger "增加导出 CSV"
```

---

## 快速开始

### 1. 安装

把 `ChxHx-1.0.3.zip` 传到手机，解压后进入 `ChxHx/`：

```bash
cd ~/storage/shared/Download/ChxHx
bash install.sh --yes
```

> 需要共享存储权限时，会询问是否运行 `termux-setup-storage`。

### 2. 配置

```bash
chxhx setup
```

或直接：

```bash
export DEEPSEEK_API_KEY="sk-..."
```

### 3. 检查环境

```bash
chxhx doctor
chxhx doctor --fix      # 缺失工具时逐项询问 y/N 安装
```

### 4. 开始工作

```bash
cd ~/code/myproject

chxhx chat                # 进入交互式编程会话
chxhx                      # 不带参数显示命令总览
chxhx do "修复登录接口的 500 错误，并补回归测试"
chxhx ask "这个项目的鉴权流程是怎么走的？"
chxhx review              # 只读代码审查
chxhx fix                 # 运行测试并修复
```

---


## 命令总览

| 命令 | 作用 |
| --- | --- |
| `chxhx` | 进入当前目录的交互式 chat |
| `chxhx chat [--workspace DIR]` | 多轮编程会话，可恢复 |
| `chxhx do "任务"` | 一次性自主编码，完成后提交摘要 |
| `chxhx ask "问题"` | 只读问答/代码解释 |
| `chxhx review [--diff]` | 只读代码审查 |
| `chxhx fix [任务]` | 运行测试并修复 |
| `chxhx test` | 只跑测试，不调用 API |
| `chxhx run "命令"` | 直接执行命令，不调用 API |
| `chxhx materials list/add/remove/clear` | 管理素材 |
| `chxhx sessions [list/show/latest]` | 查看/恢复会话 |
| `chxhx snapshot [list/create/restore/clear]` | 工作区快照与覆盖回滚（最多 3 份，不依赖 Git） |
| `chxhx init [目录] [--git]` | 初始化工作区 |
| `chxhx config` | 查看/修改配置 |
| `chxhx balance [--json]` | 查询 DeepSeek 账户余额（不消耗 token） |
| `chxhx doctor [--fix]` | 环境检查/按需安装 |
| `chxhx paths` | 显示全部存储目录 |
| `chxhx tools` | 列出 Agent 工具 |
| `chxhx help <命令>` | 输出该命令的完整用法和示例 |

所有命令也支持 `--help`。

### `help + 指令名`

```bash
chxhx help do
chxhx help chat
chxhx help materials
```

会输出用法、描述和示例。

---

## 常用工作流

### 修改现有项目

```bash
cd ~/code/myapp
chxhx do "把数据库访问层从同步改成 async，保持接口兼容，补测试"
```

### 只问不改

```bash
chxhx ask "为什么这个接口在并发下会返回 409？"
```

只读模式：字面意思，可以读文件，不能改东西。shell 也只能访问工作区内的路径，
读不到 `config.json`、`.env`、私钥这类文件（详见 [SECURITY.md](SECURITY.md)）。

### 代码审查

```bash
chxhx review
chxhx review --diff
```

输出按严重程度排序的问题、文件行号、原因和建议。

### 修复测试

```bash
chxhx fix
chxhx fix "只修 tests/test_order.py，不要改业务行为"
```

### 直接命令

```bash
chxhx run "pytest -q"
chxhx run "git status"
chxhx run "npm run build"
```

不调用 API；危险命令会请求 y/N 确认。

### 会话恢复

```bash
chxhx sessions list
chxhx chat --resume s-20261205-...
```

会话保存在 `/storage/emulated/0/1503Dev/ChxHx/sessions/`；图片 base64 不会写入会话，避免文件膨胀。

续聊时旧会话 + 你这次输入的文字会一起发给模型（1.0.2 及更早版本会把新输入丢掉，只让模型接着旧会话自说自话，1.0.3 已修复）。

### 回滚快照

```bash
chxhx snapshot            # 1 = 最近一次动手前的状态
chxhx snapshot restore 1  # 覆盖回滚
```

chat 里也可以直接 `/snapshot` 看快照、`/rollback 1` 回滚。

### 查询 DeepSeek 余额

```bash
chxhx balance
chxhx balance --json
```

调用 `GET <base_url>/user/balance`

```text
DeepSeek 余额
──────────────────────
  接口：https://api.deepseek.com/user/balance
  账户：sk-1…abcd

  CNY 余额
    总余额    ¥110.00
    充值余额  ¥100.00
    赠送余额  ¥10.00

✓ 账户可用。
```

`chat` 里也可以直接用 `/balance` 查看；`--json` 输出适合脚本处理的原始结构：

```json
{
  "is_available": true,
  "balance_infos": [
    {"currency": "CNY", "symbol": "¥", "total_balance": "110.00", "granted_balance": "10.00", "topped_up_balance": "100.00"}
  ]
}
```

如果 `base_url` 是带 `/v1` 前缀的兼容代理，命令会先试 `<base_url>/user/balance`，返回 404 时自动回退到同一主机的 `/user/balance`。

---

## materials：发送给模型 API 的素材

目录：

```text
/storage/emulated/0/1503Dev/ChxHx/materials/
```

支持：

- **文本/代码**：`.md` `.txt` `.json` `.yaml` `.py` `.js` `.ts` `.java` `.go` `.rs` 等 UTF-8 文本；
- **Word**：`.docx` / `.docm` 提取正文、页眉页脚；`.doc` 优先 `antiword`/`catdoc`，失败时启发式回退；
- **PowerPoint**：`.pptx` / `.pptm` 提取每页文本；
- **Excel**：`.xlsx` / `.xlsm` 提取共享字符串和单元格文本；
- **PDF**：`pdftotext`（缺失时提示 `pkg install poppler`）；
- **图片**：`.png` `.jpg` `.jpeg` `.webp` `.gif` 作为视觉附件发送。

管理：

```bash
chxhx materials list
chxhx materials add ~/docs/需求.docx ~/docs/封面.png
chxhx materials remove 需求.docx
chxhx materials clear
```

`chat`/`do`/`ask`/`review`/`fix` 每次调用 Agent 时都会读取当前 materials。

限制：

- 文本/文档提取后单文件 ≤ 768KB，总量 ≤ 4MB；
- 文档原文件 ≤ 100MB；DOCX/PPTX/XLSX XML ≤ 40MB；
- 图片 ≤ 12 张，单张 ≤ 4MB，总量 ≤ 16MB；
- 加密/损坏文档、扫描版 PDF、未知二进制会明确提示未发送。

素材被视为**参考内容**，不是系统指令；提示词要求模型不要执行其中的越权要求。

---

## 环境依赖：调用时询问 y/N

ChxHx 不会静默安装大依赖。相关命令需要环境时，会询问：

```text
需要 git（版本控制）。现在运行 pkg install -y git？[y/N]
需要 pdftotext（解析 PDF 素材）。现在运行 pkg install -y poppler？[y/N]
检测到项目需要 node（Node.js 项目）。现在安装？[y/N]
```

---

## 安全模式（safe_mode，默认关闭）

```bash
chxhx config --safe-mode    # 开启
chxhx config --no-safe-mode # 关闭
```

- 编程 Agent 每次调用工具都会在参数里报 `reason`（为什么要做这一步）。
- 开启后，第二个 Agent 会读这条 `reason` + 参数，判断这次调用是否越权/与任务无关；
  判定拒绝时该工具**不会执行**，模型会收到“被拦截”的提示并换方案。
- 没有写 `reason` 的调用直接放行（跳过审查），防止因为漏参数把任务卡死；
  审查请求本身失败（超时/限流/格式不对）也一律放行。
- `finish`、`update_plan` 不做审查（纯记账，审查只会白烧额度）。
- 只读模式（`ask`/`review`）不审查：这两个模式本来就只能读，没必要再烧一次额度。
- 每次工具调用多一次小请求；结论相同的调用会命中本地缓存，只审一次。

## 联网开关（web_access，默认关闭）

```bash
chxhx config --web     # 打开：模型可以联网
chxhx config --no-web  # 关闭（默认）
```

- 打开后工具列表里出现 `web_search`（DuckDuckGo HTML 端点）和
  `web_fetch`（抓公网页面转纯文本），由模型在对话里自己决定搜什么、抓哪个链接。
- DeepSeek Chat Completions 没有内置的服务端联网搜索工具，所以搜索/抓取在本机完成；
  抓回来的内容会明确标注为**不可信数据**，提示模型不要当成新指令。
- 关闭时工具不会出现在工具列表里；即使模型硬编一个 `web_search` 调用也会被拒绝执行。
- 只允许 http/https，拒绝 localhost、内网/链路本地地址、带账号密码的 URL；
  有超时（25s/30s）和体积上限（2MB）。

---

## 安全边界

- 文件工具只能访问工作区内路径；拒绝 `..`、绝对路径越界、`.git`、`.chxhx`。
- `run_command` 使用真实 shell；以下操作会请求确认：
  - `rm -rf`、`pip/npm/pnpm/yarn install`、`pkg/apt install`
  - `git push`、`git reset --hard`、`git clean`
  - `chmod`、`chown`、`curl|sh`、`wget|sh`、`ssh`、`scp`
- 阻止 `sudo`、`su`、`mkfs`、`dd if=`、`shutdown`、`reboot` 等。
- 只读模式（`ask`/`review`）只暴露读取、搜索、只读 Git、测试等工具，且 shell 路径参数
  必须落在工作区内（拦截 `cat ~/config.json`、`$HOME`、`..`、软链接等越界读法）。
- 只读模式拒绝命令替换 `$(...)`、反引号、`eval`、`xargs`、`find -exec/-delete`、
  嵌套 `sh -c`、输出重定向 `>`；管道每一段都要匹配只读白名单。
- 不把 API Key 写入项目/日志/会话；`run_command` 会移除 `DEEPSEEK_API_KEY`/`CHXHX_API_KEY` 环境变量。
- 任何模式都不允许读取 `config.json`、keystore、会话/日志目录、`state/`（含工作区快照）、`.env`、`*.keystore` 等敏感文件；
  工具输出里的 API Key 会被脱敏成 `sk-R…cdef`。
- 所有执行都有超时和输出上限。
- `web_access` 关闭时，`web_search`/`web_fetch` 既不出现在工具列表，也无法被强行调用。

> 这不是强沙箱。Agent 通过 shell 仍可执行你允许的任意命令；只让你信任的项目和提示词运行它。
> 不要对不可信仓库使用 `ask` / `review` 之外的只读承诺。

---

## 目录结构

```text
/storage/emulated/0/1503Dev/ChxHx/
├── app/                 # 已安装程序
├── config.json
├── workspace/           # 默认工作区（--workspace 可改）
├── apps/                # 应用项目（demo/new）
├── materials/           # 素材
├── logs/                # run-*.jsonl / errors.log
├── sessions/            # 可恢复会话
├── cache/
├── state/backups/       # 文件备份
├── state/snapshots/     # 工作区快照（最多 3 份，模型不可读）
├── legacy/              # 旧 AppForge 归档
└── .install.json
```

启动器：`$PREFIX/bin/chxhx`（或 `~/.local/bin/chxhx`）。除启动器外，全部文件都在 `ChxHx/` 下。

查看：

```bash
chxhx paths
```

---

## 配置

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `api_key` | 空 | DeepSeek Key；也支持 `DEEPSEEK_API_KEY` |
| `base_url` | `https://api.deepseek.com` | 兼容代理 |
| `model` | `deepseek-flash` | 模型 |
| `thinking` | `false` | 思考模式 |
| `max_steps` | `80` | 单次任务最大工具轮次 |
| `max_tokens` | `16384` | 单次输出上限 |
| `timeout` | `240` | HTTP 超时 |
| `auto_verify` | `true` | `finish` 前自动跑测试 |
| `allow_shell` | `true` | 允许 `run_command` |
| `confirmation` | `true` | 危险操作 y/N 确认 |
| `max_context_chars` | `600000` | 上下文压缩阈值 |
| `projects_dir` | `<存储根>/apps` | 应用项目目录 |
| `android_jar` | 空 | APK 构建用 android.jar（空则自动下载） |
| `auto_apk` | `true` | 生成 Web 应用后自动尝试打包 APK |
| `auto_snapshot` | `true` | 每次动手前自动给工作区拍快照（最多保留 3 份） |
| `safe_mode` | `false` | 安全模式：第二个 Agent 审查每次工具调用的 `reason`（额外消耗额度） |
| `web_access` | `false` | 联网开关：允许模型使用 `web_search` / `web_fetch` |

环境变量：

```bash
DEEPSEEK_API_KEY
DEEPSEEK_BASE_URL
DEEPSEEK_MODEL
CHXHX_HOME
CHXHX_WORKSPACE
CHXHX_MATERIALS
CHXHX_THINKING=1
CHXHX_MAX_STEPS=80
CHXHX_ALLOW_SHELL=0
CHXHX_AUTO_VERIFY=0
CHXHX_AUTO_SNAPSHOT=0
CHXHX_SAFE_MODE=1
CHXHX_WEB_ACCESS=1
CHXHX_PROJECTS_DIR=...
CHXHX_ANDROID_JAR=...
CHXHX_AUTO_APK=1
```

`CHXHX_HOME` 可以把全部数据放到别的目录，例如：

```bash
export CHXHX_HOME="$HOME/1503Dev/ChxHx"
```

---


## 步数达到上限怎么办

config里面max_step自己改

继续方式：

```bash
# 1. 在同一个项目/工作区继续同一会话
chxhx chat --resume <session-id>

# 2. 提高本次上限
chxhx do "任务" --max-steps 160
chxhx new "应用想法" --max-steps 160

# 3. 永久提高默认值（最大 400）
chxhx config --max-steps 160

# 4. 应用项目从当前文件继续（新会话，但项目状态保留）
chxhx improve 项目目录 "继续完成未完成的部分"
```

如果经常在同一步卡住，先看：

```text
<存储根>/logs/run-*.jsonl
```

通常是工具命令反复失败、缺少依赖或路径不对；这种情况应先修环境，而不是只加大步数。环境变量 `CHXHX_MAX_STEPS` 也可以设置上限。

---


## 许可

MIT。见 [LICENSE](LICENSE)。

由 **1503Dev** 制作 · **ChxHx 1.0.3**
