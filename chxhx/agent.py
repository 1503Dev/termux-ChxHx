"""chxhx 的通用编程 Agent 循环。"""

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__
from .api import DeepSeekClient, cache_hit_rate
from .errors import AgentError, ApiError
from .material import build_user_content, load_materials, strip_images_from_content
from .project import project_context
from .prompts import (
    continuation_message,
    initial_message,
    repair_message,
    system_prompt,
    truncation_message,
)
from .safety import SafetyReviewer
from .sessions import sanitize_messages, save_session
from .snapshot import create_snapshot
from .storage import ensure_layout, logs_dir
from .tools import READONLY_TOOLS, TOOL_SCHEMAS, WEB_TOOLS, ToolContext, execute_tool
from .ui import Console, Progress, Spinner, StreamPrinter
from .utils import ensure_dir, human_duration, is_relative_to, now_iso, truncate
from .validator import validate_project

# 安全模式不审查这些纯记账/收尾/澄清工具：审查它们只会白烧额度，还可能挡住收尾
SAFE_MODE_SKIP = {"finish", "update_plan", "ask_question"}


@dataclass
class AgentResult:
    ok: bool
    workspace: Path
    summary: str = ""
    mode: str = "code"
    steps: int = 0
    usage: dict = field(default_factory=dict)
    error: str = ""
    messages: list = field(default_factory=list)
    session_id: str = ""
    session_path: Path = None
    log_path: Path = None
    material_summary: str = ""
    tests: dict = field(default_factory=dict)
    validation: object = None
    elapsed: float = 0.0
    model: str = ""
    limit_reached: bool = False
    no_tool_failure: bool = False
    files_written: int = 0
    snapshot_id: str = ""
    safety_reviews: int = 0
    safety_blocks: int = 0
    safety_usage: dict = field(default_factory=dict)

    @property
    def total_tokens(self):
        return int(self.usage.get("total_tokens", 0) or 0)

    @property
    def cache_hit_rate(self):
        """整轮 prompt 缓存命中率（0~1）；没有缓存统计时返回 0.0。"""
        return cache_hit_rate(self.usage) or 0.0


class RunLogger:
    def __init__(self, mode):
        ensure_layout()
        stamp = time.strftime("%Y%m%d-%H%M%S")
        self.path = logs_dir() / ("run-%s-%s.jsonl" % (stamp, mode))
        ensure_dir(self.path.parent)
        try:
            self.path.touch(exist_ok=True)
            self.path.chmod(0o600)
        except OSError:
            pass

    def event(self, kind, data=None):
        try:
            with self.path.open("a", encoding="utf-8", newline="\n") as fh:
                fh.write(json.dumps(
                    {"ts": now_iso(), "type": kind, "data": _clean(data)},
                    ensure_ascii=False,
                ) + "\n")
        except OSError:
            pass


def _clean(value, depth=0):
    if depth > 4:
        return "…"
    if isinstance(value, str):
        return value if len(value) <= 4000 else value[:4000] + "…"
    if isinstance(value, dict):
        return {key: ("<%d chars>" % len(item) if key in ("content", "arguments") and isinstance(item, str) and len(item) > 1500 else _clean(item, depth + 1)) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(item, depth + 1) for item in value[:60]]
    return value


def _add_usage(total, usage):
    for key in ("prompt_tokens", "completion_tokens", "total_tokens", "prompt_cache_hit_tokens", "prompt_cache_miss_tokens"):
        try:
            total[key] = int(total.get(key, 0)) + int((usage or {}).get(key, 0) or 0)
        except (TypeError, ValueError):
            pass
    if not total.get("total_tokens"):
        total["total_tokens"] = int(total.get("prompt_tokens", 0)) + int(total.get("completion_tokens", 0))
    return total


def _assistant_message(result):
    message = {"role": "assistant", "content": result.content or ""}
    if result.tool_calls:
        message["tool_calls"] = result.tool_calls
    reasoning = result.message.get("reasoning_content")
    if reasoning:
        message["reasoning_content"] = reasoning
    return message


def _tool_label(name, args):
    if not isinstance(args, dict):
        return name
    if name in ("read_file", "write_file", "append_file", "edit_file", "delete_path", "make_dir", "move_path", "copy_path"):
        return "%s · %s" % (name, args.get("path") or args.get("source") or "")
    if name == "run_command":
        return "run_command · " + truncate(str(args.get("command", "")), 90, "…")
    if name in ("search_text", "find_files"):
        return "%s · %s" % (name, args.get("query") or args.get("pattern") or "")
    if name == "update_plan":
        return "update_plan · 更新计划"
    if name == "finish":
        return "finish · 提交"
    if name == "ask_question":
        questions = args.get("questions") or []
        return "ask_question · 向用户确认 %d 个问题" % (len(questions) if isinstance(questions, list) else 0)
    return name


def _format_metrics(elapsed, usage, latency=None, cache_rate=None):
    """把一次模型调用的 ping 延迟、吞吐和缓存命中率格式化成一行。

    latency 是与 API 的 ping 延迟（首字节/首个 chunk 到达时间）；
    不传时退回 elapsed（兼容旧调用）。
    elapsed 只用于算吞吐。
    """
    usage = usage or {}
    completion = int(usage.get("completion_tokens", 0) or 0)
    total = int(usage.get("total_tokens", 0) or 0)
    ping = float(latency if latency is not None else elapsed or 0.0)
    parts = ["延迟 %.2fs（ping）" % ping if latency is not None else "延迟 %.2fs" % ping]
    if completion and elapsed > 0:
        parts.append("%.1f tok/s" % (completion / elapsed))
        parts.append("输出 %d tok" % completion)
    elif total and elapsed > 0:
        parts.append("%.1f tok/s" % (total / elapsed))
        parts.append("共 %d tok" % total)
    if cache_rate is None:
        cache_rate = cache_hit_rate(usage)
    if cache_rate is not None:
        parts.append("缓存命中 %.0f%%" % (round(cache_rate * 100)))
    return " · ".join(parts)


def _report_step_metrics(console, result, step, limit):
    """模型调用返回后，展示 ping 延迟、tok/s 与缓存命中率。"""
    elapsed = float(getattr(result, "elapsed", 0.0) or 0.0)
    latency = float(getattr(result, "latency", 0.0) or 0.0)
    if elapsed <= 0 and latency <= 0:
        return
    text = _format_metrics(
        elapsed,
        getattr(result, "usage", {}) or {},
        latency=latency or None,
    )
    console.detail("模型响应：%s" % text, indent=2)


def _print_result(console, name, output):
    text = str(output or "")
    if text.startswith("错误"):
        console.error(truncate(text.splitlines()[0], 260, "…"))
        return
    if name == "run_command" or name == "run_tests":
        console.detail(truncate(text.splitlines()[0], 180, "…"), indent=4)
        return
    if name == "read_file":
        console.detail("已读取（内容发送给模型）", indent=4)
        return
    if name == "list_tree":
        console.detail("已查看目录", indent=4)
        return
    if name in ("search_text", "find_files"):
        console.detail(truncate(text.splitlines()[0], 180, "…"), indent=4)
        return
    if name == "update_plan":
        console.detail("计划已更新", indent=4)
        return
    if name == "ask_question":
        first = text.splitlines()[0] if text.splitlines() else ""
        console.detail(truncate(first, 180, "…"), indent=4)
        return
    if name == "finish" and text.startswith("已完成"):
        console.ok("任务完成")
        return
    console.detail(truncate(text, 220, "…"), indent=4)


def _compact(messages, logger, console):
    try:
        size = sum(len(json.dumps(m, ensure_ascii=False)) for m in messages)
    except (TypeError, ValueError):
        size = 0
    if size < 500000 or len(messages) < 24:
        return messages
    keep = 24
    head = messages[:2]
    middle = messages[2:-keep]
    tail = messages[-keep:]
    compacted = []
    for message in middle:
        role = message.get("role")
        if role == "tool":
            compacted.append({"role": "tool", "tool_call_id": message.get("tool_call_id", ""), "content": "[较早工具输出已压缩]"})
        elif role == "assistant":
            item = {"role": "assistant", "content": "" if message.get("tool_calls") else "[较早说明已省略]"}
            if message.get("tool_calls"):
                item["tool_calls"] = message["tool_calls"]
            compacted.append(item)
        else:
            item = dict(message)
            content = item.get("content", "")
            if isinstance(content, list):
                content = strip_images_from_content(content)
            item["content"] = truncate(str(content), 1500, "…")
            compacted.append(item)
    note = {"role": "user", "content": "【上下文压缩】较早工具输出已省略。以当前文件为事实来源，需要时重新读取。"}
    logger.event("compaction", {"before_chars": size, "messages": len(messages)})
    if console:
        console.detail("上下文较大，已压缩较早输出", indent=2)
    return head + [note] + compacted + tail


def _history_has_materials(history, bundle):
    """历史消息里是否已经带着同一份 materials 正文。"""
    if not bundle or not bundle.text:
        return False
    marker = bundle.text.strip()
    if not marker:
        return False
    # 用正文开头一段做指纹，避免整段比较
    fingerprint = marker[:400]
    for message in history or []:
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if isinstance(content, list):
            content = "".join(
                part.get("text", "") for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            )
        if isinstance(content, str) and fingerprint and fingerprint in content:
            return True
    return False


def _prepare_history(history, mode, workspace):
    """把旧会话整理成可继续的消息列表。

    - 去掉旧的 system 消息，换成当前模式的 system 提示词（模式可能在续聊时变化）；
    - 丢掉结尾没有回复的 tool_calls，避免 API 因 tool 消息缺失报 400。
    """
    messages = [dict(message) for message in (history or []) if isinstance(message, dict)]
    messages = [message for message in messages if message.get("role") != "system"]
    pending = None
    for index, message in enumerate(messages):
        if message.get("role") == "assistant" and message.get("tool_calls"):
            answered = set()
            for follow in messages[index + 1:]:
                if follow.get("role") != "tool":
                    break
                answered.add(follow.get("tool_call_id") or "")
            missing = [
                call.get("id") for call in message["tool_calls"]
                if (call.get("id") or "") not in answered
            ]
            if missing:
                pending = index
                break
    if pending is not None:
        messages = messages[:pending]
    return [{"role": "system", "content": system_prompt(mode=mode, workspace=str(workspace))}] + messages


def run_agent(
    workspace,
    task,
    cfg,
    mode="code",
    console=None,
    history=None,
    max_steps=None,
    read_only=False,
    assume_yes=False,
    requirements=None,
    session=None,
    title=None,
    validator=None,
    allowed_roots=None,
    ask_handler=None,
):
    workspace = Path(workspace).resolve()
    ensure_layout()
    if not workspace.exists():
        workspace.mkdir(parents=True, exist_ok=True)
    if allowed_roots:
        roots = [Path(root).expanduser().resolve() for root in allowed_roots]
        if not any(workspace == root or is_relative_to(workspace, root) for root in roots):
            raise AgentError(
                "工作区被限制在 1503Dev 目录内：%s\n可用目录：%s"
                % (workspace, "、".join(str(root) for root in roots))
            )
    console = console or Console()
    read_only = read_only or mode in ("ask", "review")
    if mode == "app" and validator is None:
        validator = validate_project
    logger = RunLogger(mode)
    ensure_tool = requirements.ensure_command if requirements else None
    if requirements:
        try:
            requirements.ensure_for_workspace(workspace)
        except Exception as exc:
            console.warn(str(exc))
    try:
        bundle = load_materials(ensure_tool=ensure_tool)
    except Exception as exc:
        raise AgentError(str(exc))
    if bundle.count or console.verbose:
        console.detail(bundle.summary(), indent=2)
        for warning in bundle.warnings:
            console.warn(warning)

    context = project_context(workspace)
    if history:
        # 续聊：materials 正文只注入一次。
        # 以前这里既把 bundle.text 拼进 user_text，又交给 build_user_content 再拼一次，
        # 同一份素材正文被发了两遍，白白多烧 token。
        # 另外，历史里已经带着上一轮的 materials 正文时，本轮不再重复注入，
        # 只给一句“素材未变”的提示（素材变了才重新注入）。
        user_text = "用户新消息：\n" + (task or "").strip()
        if bundle.text and _history_has_materials(history, bundle):
            user_text += "\n\n（materials 与上一轮相同，正文已在上下文中，不再重复发送。）"
            user_content = user_text
        else:
            user_content = build_user_content(user_text, bundle)
        messages = _prepare_history(history, mode, workspace)
        messages.append({"role": "user", "content": user_content})
    else:
        user_content = build_user_content(
            initial_message(task, context, mode=mode, material_summary=bundle.summary()),
            bundle,
        )
        messages = [
            {"role": "system", "content": system_prompt(mode=mode, workspace=str(workspace))},
            {"role": "user", "content": user_content},
        ]
    logger.event("start", {
        "task": task, "workspace": str(workspace), "mode": mode,
        "model": cfg.model, "max_steps": max_steps or cfg.max_steps,
        "material": bundle.to_dict(),
    })
    logger.event("message", {"role": "user", "content": strip_images_from_content(user_content), "material": bundle.summary()})

    ctx = ToolContext(
        workspace=workspace,
        config=cfg,
        console=console,
        read_only=read_only,
        assume_yes=assume_yes,
        ensure_tool=ensure_tool,
        confirm=console.confirm,
        validator=validator,
        allowed_roots=allowed_roots,
        log_event=logger.event,
        ask_handler=ask_handler,
    )
    tools = [tool for tool in TOOL_SCHEMAS if tool["function"]["name"] not in ({"finish"} if read_only else set())]
    if read_only:
        tools = [tool for tool in tools if tool["function"]["name"] in READONLY_TOOLS]
    web_ok = bool(getattr(cfg, "web_access", False))
    if not web_ok:
        tools = [tool for tool in tools if tool["function"]["name"] not in WEB_TOOLS]

    snapshot_info = {}
    if not read_only and bool(getattr(cfg, "auto_snapshot", True)):
        try:
            snapshot = create_snapshot(workspace, label="%s-auto" % mode)
        except (OSError, ValueError) as exc:
            snapshot = {"ok": False, "reason": "%s: %s" % (type(exc).__name__, exc)}
        if snapshot.get("ok"):
            snapshot_info = {
                "id": snapshot.get("id"),
                "files": snapshot.get("file_count", 0),
                "bytes": snapshot.get("total_bytes", 0),
            }
            console.detail(
                "已保存工作区快照 %s（%d 个文件）；需要回滚：chxhx snapshot restore"
                % (snapshot_info["id"], snapshot_info["files"]),
                indent=2,
            )
        else:
            console.warn("工作区快照未创建：%s" % (snapshot.get("reason") or "未知原因"))
        logger.event("snapshot", snapshot_info or {"ok": False})

    guard = None
    if bool(getattr(cfg, "safe_mode", False)) and not read_only:
        if not getattr(cfg, "api_key", ""):
            console.warn("安全模式需要 API Key，本次跳过 reason 审查。")
        else:
            guard = SafetyReviewer(cfg, console=console, log_event=logger.event)
            console.detail("安全模式：每次工具调用由第二个 Agent 审查 reason（会额外消耗额度）。", indent=2)

    def on_event(level, message):
        if level == "warn":
            console.warn(message)
        elif level == "error":
            console.error(message)
        elif console.verbose:
            console.detail(message, indent=2)

    client = DeepSeekClient(
        api_key=cfg.api_key, base_url=cfg.base_url, model=cfg.model,
        thinking=cfg.thinking, max_tokens=cfg.max_tokens, timeout=cfg.timeout,
        on_event=on_event,
    )
    used = {}
    last_content = ""
    model_name = cfg.model
    steps = 0
    nudges = 0
    limit = max_steps or cfg.max_steps
    started = time.time()
    images_enabled = bool(bundle.images)
    api_error = None
    try:
        for step in range(1, limit + 1):
            steps = step
            messages = _compact(messages, logger, console)
            # 思考过程流式输出：首个 delta 到达时停掉 spinner，边生成边写终端
            stream = StreamPrinter(console)
            spinner_box = {"spinner": None}

            def on_delta(kind, text, _stream=stream, _box=spinner_box):
                if kind != "reasoning":
                    return
                spinner = _box.get("spinner")
                if spinner is not None:
                    spinner.stop()
                _stream.feed(text)

            client.on_delta = on_delta
            with Spinner(console, "DeepSeek 思考中（第 %d/%d 步）" % (step, limit)) as spinner:
                spinner_box["spinner"] = spinner
                try:
                    try:
                        result = client.chat(messages, tools=tools, tool_choice="auto")
                    except ApiError as exc:
                        if images_enabled and exc.status == 400:
                            images_enabled = False
                            console.warn("模型不接受图片素材，已改为只发送文本。")
                            messages[-1]["content"] = strip_images_from_content(messages[-1].get("content", ""))
                            result = client.chat(messages, tools=tools, tool_choice="auto")
                        else:
                            raise
                finally:
                    spinner_box["spinner"] = None
            stream.finish()
            _report_step_metrics(console, result, step, limit)
            model_name = result.model or model_name
            _add_usage(used, result.usage)
            logger.event("api", {"step": step, "usage": result.usage, "finish_reason": result.finish_reason,
                                 "tools": [c.get("function", {}).get("name") for c in result.tool_calls],
                                 "content": result.content})
            if result.truncated:
                if result.content:
                    messages.append({"role": "assistant", "content": result.content})
                messages.append({"role": "user", "content": truncation_message()})
                continue
            if not result.tool_calls:
                last_content = result.content or ""
                if mode in ("ask", "review"):
                    ctx.finished = True
                    ctx.summary = last_content
                    break
                messages.append({"role": "assistant", "content": last_content})
                nudges += 1
                if nudges >= 2:
                    ctx.finished = False
                    ctx.no_tool_failure = True
                    ctx.summary = last_content
                    logger.event("no_tool_failure", {"content": last_content})
                    break
                messages.append({"role": "user", "content": continuation_message()})
                continue
            nudges = 0
            if result.content.strip():
                console.detail("模型：" + truncate(result.content.strip().replace("\n", " "), 180, "…"), indent=2)
            messages.append(_assistant_message(result))
            for call in result.tool_calls:
                name = call.get("function", {}).get("name", "")
                raw = call.get("function", {}).get("arguments", "{}")
                try:
                    args = json.loads(raw) if isinstance(raw, str) else raw
                except ValueError:
                    args = raw
                reason = ""
                if isinstance(args, dict):
                    reason = str(args.get("reason") or "").strip()
                    if reason:
                        args = {key: value for key, value in args.items() if key != "reason"}
                console.print("\n%s %s %s" % (
                    console.magenta("▸"), console.bold("[%d/%d]" % (step, limit)),
                    _tool_label(name, args if isinstance(args, dict) else {}),
                ))
                if reason and console.verbose:
                    console.detail("理由：" + truncate(reason, 200, "…"), indent=4)
                if guard is not None and name not in SAFE_MODE_SKIP:
                    verdict = guard.review(name, args, reason, task=task, workspace=str(workspace))
                    if not verdict.allowed:
                        ctx.stats["safety_blocks"] = ctx.stats.get("safety_blocks", 0) + 1
                        console.warn("安全模式拦截 %s：%s" % (name, verdict.reason))
                        messages.append({
                            "role": "tool",
                            "tool_call_id": call.get("id", ""),
                            "content": (
                                "安全模式拦截：%s\n这次调用没有执行。\n"
                                "请换一个更安全、或与用户任务更贴合的调用方式；"
                                "如果确实必须这样做，先向用户说明原因。"
                            ) % (verdict.reason or "审查不通过"),
                        })
                        logger.event("safe_block", {"tool": name, "reason": reason, "verdict": verdict.reason})
                        continue
                tool_started = time.time()
                output = execute_tool(ctx, name, args)
                tool_elapsed = time.time() - tool_started
                _print_result(console, name, output)
                if tool_elapsed >= 0.05:
                    console.detail("工具耗时 %.2fs" % tool_elapsed, indent=4)
                logger.event("tool", {"name": name, "arguments": args, "reason": reason,
                                      "result": output, "elapsed": round(tool_elapsed, 3)})
                messages.append({"role": "tool", "tool_call_id": call.get("id", ""), "content": truncate(output, 50000)})
                if ctx.finished:
                    break
            if ctx.finished:
                break
    except ApiError as exc:
        api_error = exc
        logger.event("api_error", {"error": str(exc)})
    except KeyboardInterrupt:
        logger.event("interrupted", {})
        raise
    finally:
        elapsed = time.time() - started

    # 无论成功、ApiError 还是中断，都把本轮上下文落盘：
    # 否则 --resume 会丢掉这一轮已经发生的对话和工具调用。
    if session is not None:
        session.messages = sanitize_messages(messages)
        session.usage = used
        session.summary = ctx.summary or last_content
        session.mode = mode
        session_path = save_session(session)
        session_id = session.id
    else:
        session_path = None
        session_id = ""

    if api_error is not None:
        error = AgentError(str(api_error))
        error.session_id = session_id
        error.session_path = session_path
        error.messages = messages
        error.usage = used
        raise error

    result = AgentResult(
        ok=bool(ctx.finished),
        workspace=workspace,
        summary=ctx.summary or last_content,
        mode=mode,
        steps=steps,
        usage=used,
        messages=messages,
        session_id=session_id,
        session_path=session_path,
        log_path=logger.path,
        material_summary=bundle.summary(),
        tests=ctx.last_tests,
        validation=ctx.last_validation,
        elapsed=elapsed,
        model=model_name,
        limit_reached=bool(steps >= limit and not ctx.finished),
        no_tool_failure=bool(ctx.no_tool_failure),
        files_written=int(ctx.stats.get("files_written", 0) or 0),
        snapshot_id=str(snapshot_info.get("id") or ""),
        safety_reviews=int(getattr(guard, "reviews", 0) or 0),
        safety_blocks=int(ctx.stats.get("safety_blocks", 0) or 0),
        safety_usage=dict(getattr(guard, "usage", {}) or {}),
    )
    if not result.ok:
        if result.limit_reached:
            result.error = (
                "已达到最大步数 %d，Agent 未完成。项目文件、会话和日志都已保留。\n"
                "继续方式：\n"
                "  1) chxhx chat --resume %s   （在 %s 里继续同一会话）\n"
                "  2) chxhx config --max-steps %d 后重试\n"
                "  3) app 项目用 chxhx improve %s \"继续完成未完成的部分\"\n"
                "如果是工具反复失败导致卡住，先看日志再加大步数。"
            ) % (limit, session_id or "<session-id>", workspace, min(400, limit * 2), workspace)
        elif result.no_tool_failure:
            if result.files_written:
                result.error = (
                    "模型停止调用工具，任务没有 finish；但已写入 %d 个文件，交付物路径：%s\n"
                    "代码可能仍不完整，不要直接当作已完成。\n"
                    "继续：chxhx chat --resume %s 后要求“检查并完成剩余部分”，或 chxhx improve %s \"继续完成\"。"
                ) % (result.files_written, workspace, session_id or "<session-id>", workspace)
            else:
                result.error = (
                    "模型连续两次只输出文本，没有调用 write_file / finish，所以交付物没有写入工作区。\n"
                    "日志里的 HTML/代码只是模型回复，不是文件。\n"
                    "处理：\n"
                    "  1) 重新运行并明确要求“用 write_file 写入文件”；\n"
                    "  2) 用 chxhx chat 在项目里继续，让它用工具落地；\n"
                    "  3) 如果只是问代码，改用 chxhx ask；\n"
                    "  4) 检查日志中是否有 write_file 错误（路径越界/权限/内容过大）。\n"
                    "项目：%s\n会话：%s"
                ) % (workspace, session_id or "<session-id>")
        else:
            result.error = "Agent 未完成（未调用 finish）"
        if result.snapshot_id:
            result.error += (
                "\n如需回到本次运行前的状态：chxhx snapshot restore 1 --workspace %s" % workspace
            )
    logger.event("end", {"ok": result.ok, "steps": result.steps, "usage": used, "summary": result.summary})
    return result
