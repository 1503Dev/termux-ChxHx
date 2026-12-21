# ChxHx · 1503Dev 编程智能体框架

> **ChxHx** 是基于1503Dev/AppForge为 Termux 打造的通用编程智能体框架。
> **AI 与隐私提示**：输出由大模型生成，可能错误；请自行审查后再使用。你选择发送的代码、materials 和问题会发送到你配置的 API 服务商；不要放入无权上传的代码、密钥、个人信息或敏感数据。


**版本：1.0.5**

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

把 `ChxHx-1.0.5.zip` 传到手机，解压后进入 `ChxHx/`：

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
| `chxhx backup [list/clear]` | 查看/一键清除 `state/backups/` 里的文件备份 |
| `chxhx init [目录] [--git]` | 初始化工作区 |
| `chxhx lan [--port 8765]` | 手机端局域网服务（权威源：任务队列/状态/日志/文件）+ 配对码 |
| `chxhx web --phone IP:PORT` | 电脑端 Web 控制台（本机 `127.0.0.1`，桥接手机端） |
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

输出按严重程度排序的问题、文件行号、原因和建议。review 是只读模式，但**有 `run_command`**：
可以跑 `unittest/pytest`、`ruff`、`flake8`、`pylint`、`mypy`、`eslint`、`tsc --noEmit`、
`black --check`、`git diff/log` 等只读命令来验证判断，写文件/改环境的命令依旧被拦截。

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

会话保存在 `/storage/emulated/0/1503Dev/ChxHx/sessions/`；图片 base64 不会写入会话。

续聊时旧会话 + 你这次输入的文字会一起发给模型

### 回滚快照

```bash
chxhx snapshot            # 1 = 最近一次动手前的状态
chxhx snapshot restore 1  # 覆盖回滚
```

chat 里也可以直接 `/snapshot` 看快照、`/rollback 1` 回滚。

### 清除文件备份

```bash
chxhx backup              # 查看 state/backups/ 里的文件备份
chxhx backup clear        # 一键清除全部文件备份（会确认）
chxhx backup clear --yes  # 跳过确认
```

### 模型调用指标

模型用 SSE 流式返回，**思考过程实时打在终端上**（灰字、带 `◇ 思考：` 前缀，超过 6000 字自动截断）：

```text
  ◇ 思考：先看目录结构，再定位 balance 的实现……
  模型响应：延迟 0.05s（ping） · 109.2 tok/s · 输出 20 tok · 缓存命中 62%
```

- `延迟 xx（ping）` = 从发出请求到收到首字节/首个 chunk 的时间，也就是**与 API 的 ping 延迟**
  （不再用整轮生成耗时充当延迟）；
- `缓存命中 xx%` = `prompt_cache_hit_tokens / (hit + miss)`，来自本次调用的 usage；
- 整轮结束后再汇总一次「步数 / 耗时 / Token / 缓存命中」。

### 四个手动挡：Off / Low / High / Max

```bash
chxhx setup                      # 交互式选择四档，默认 High
chxhx config --thinking max      # 改默认档位
chxhx config --no-thinking       # 等同 --thinking off
chxhx do "重构订单模块" --think max
chxhx chat --think off
```

| 档位 | 适用场景 |
| --- | --- |
| `off` | 关闭思考，最快最省 |
| `low` | 轻度思考，简单改动 |
| `high` | 默认，足够处理大多数任务 |
| `max` | 最慢最深，复杂重构/硬bug |

请求体里 `off` 对应 `thinking: {"type": "disabled"}`，其余档位对应
`{"type": "enabled", "effort": "low|high|max"}`。旧配置里的 `thinking: true/false` 仍然兼容
（`true → high`，`false → off`）。

### 需求模糊时先问：`ask_question`

Agent 遇到影响方向/命名/范围的选择时，会用 `ask_question` 主动向你提问（1-4 个问题、每题 2-6 个选项，默认多选），
而不是靠猜：

```text
  需要你确认
    1. 改哪个入口？（可多选）
      1) cli.py
      2) todo.py
    回答方式：输入编号（多个用逗号分隔，如 1,3），回车跳过，或直接写补充说明。
  问题 1 > 1,2
```

非交互环境（`--yes`、管道）无法提问时，工具会明确告诉模型「按最合理的默认继续，并在摘要里说明假设」。
在电脑 Web 控制台里，这类问题会变成可点选的多选卡片，见下一节。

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

  时段提醒：梁文峰时间（双倍价格）
    当前时间：2026-12-18 10:30（北京时间·联网）
    DeepSeek 双倍价格时段，非紧急任务建议等到梁文谷时间再跑。
    下一次切换：梁文谷时间 · 2026-12-18 12:00（1 小时 30 分钟后）

✓ 账户可用。
```

峰谷时段：工作日 **9:00-12:00**、**14:00-18:00** 是 DeepSeek 双倍价格的
**梁文峰时间**；其余时间（含双休日全天）是正常价格的 **梁文谷时间**。
时间优先取余额接口响应里的 HTTP `Date` 头换算成北京时间，取不到（未联网）时回退本机时间。
总余额低于 **5 元** 时会额外打印一条余额不足提醒。
这些文案、时段与阈值都在 [`chxhx/tariff.py`](chxhx/tariff.py) 顶部的常量里，
改完运行 `python -m unittest discover -v` 即可验证。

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

### 浏览器图形化界面：`chxhx lan`

```bash
chxhx lan                      # 默认监听 0.0.0.0:8765，打印局域网地址和配对码
chxhx lan --show-code          # 只打印配对码
chxhx lan --new-code           # 换一个配对码（旧码失效，已配对令牌不受影响）
```

输出示例：

```text
ChxHx 手机端局域网服务
────────────────────────────
  监听：http://192.168.1.5:8765（本机 127.0.0.1:8765）
  配对码：K7M2QX（电脑上运行 chxhx web 时输入）
  工作区：/storage/emulated/0/1503Dev/ChxHx/workspace/ChxHx
  权威源在这里：任务队列、运行状态、日志、文件都由手机端保存。
  电脑端：chxhx web --phone 192.168.1.5:8765
```

手机端提供的接口（除 `/`、`/api/info`、`/api/pair` 外都需要 `X-ChxHx-Token` 令牌）：

| 方法 | 路径 | 作用 |
| --- | --- | --- |
| GET | `/api/info` | 版本、工作区、是否已配对 |
| POST | `/api/pair` | `{"code": "K7M2QX"}` → 换取令牌 |
| GET | `/api/state` | 权威状态：队列、当前任务、任务列表、工作区 |
| POST | `/api/tasks` | `{"prompt", "mode": "code\|ask\|review", "max_steps"}` 入队 |
| GET | `/api/tasks/<id>` | 任务详情 + 日志（含流式思考过程） |
| POST | `/api/tasks/<id>/cancel` | 取消排队/运行中的任务 |
| POST | `/api/questions/<qid>` | 回答 `ask_question` 的问题 |
| GET | `/api/files` / `/api/file` | 列目录 / 读文件（`&raw=1` 直接下载） |
| POST | `/api/file` | 上传/覆盖文件（带 `base_sha256` 冲突检测） |
| GET | `/api/ws` | WebSocket 事件流：`hello` / `task` / `log` / `log_append` / `question` / `file` |

任务队列、日志、文件都存在手机端 `state/lan/`（`queue.json`、`logs/<任务>.jsonl`、`state.json` 权限 600），
手机端重启后任务列表还在；上次没跑完的任务会标成「中断」。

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
- `finish`、`update_plan`、`ask_question` 不做审查（纯记账/澄清，审查只会白烧额度）。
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
├── state/lan/           # 手机端局域网服务：queue.json、logs/、state.json（配对令牌，600）
├── legacy/              # 旧 AppForge 归档
└── .install.json
```

启动器：`$PREFIX/bin/chxhx`（或 `~/.local/bin/chxhx`）。除启动器外，全部文件都在 `ChxHx/` 下。

主要模块（`ChxHx/chxhx/`）：

| 文件 | 作用 |
| --- | --- |
| `cli.py` | 命令行入口与子命令（setup/do/ask/review/lan/web/...） |
| `agent.py` | 自主 Agent 主循环（流式思考、指标、安全审查、快照、会话） |
| `api.py` | DeepSeek 客户端（SSE 流式、ping 延迟、缓存命中率、余额） |
| `tools.py` | 工具实现与 schema（含 `ask_question`） |
| `config.py` | 配置读写（含 Off/Low/High/Max 思考档位） |
| `prompts.py` | 系统提示与各模式提示词 |
| `lan.py` | 手机端局域网服务：配对鉴权、权威任务队列、日志、文件、WebSocket |
| `console.py` | 电脑端 Web 控制台：`127.0.0.1` 服务 + 到手机端的桥接与重连 |
| `wsproto.py` | 纯标准库 WebSocket（握手 + 帧），零第三方依赖 |
| `tariff.py` | 峰谷时段（梁文峰/梁文谷时间）与余额不足提醒文案 |
| `templates/console/` | 电脑端控制台前端（index.html / styles.css / app.js） |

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
| `thinking` | `high` | 思考档位：`off` / `low` / `high` / `max` |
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
CHXHX_THINKING=high   # off / low / high / max（旧的 1/0 仍兼容）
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



如果经常在同一步卡住，先看：

```text
<存储根>/logs/run-*.jsonl
```

通常是工具命令反复失败、缺少依赖或路径不对；这种情况应先修环境，而不是只加大步数。环境变量 `CHXHX_MAX_STEPS` 也可以设置上限。

---


## 许可

MIT。见 [LICENSE](LICENSE)。

由 **1503Dev** 制作 · **ChxHx 1.0.5**

## 作者立场声明

本项目采用 MIT 许可证。但作者个人不希望本项目及其衍生代码被 Anthropic, PBC 及其关联方用于模型训练、评测或相关管线的开发。这仅代表作者的个人立场，不构成对 MIT 许可证条款的修改或额外限制。
