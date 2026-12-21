"""DeepSeek Chat Completions 客户端（仅用 Python 标准库）。

"""

import json
import random
import re
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from . import __version__
from .config import normalize_thinking
from .errors import ApiError
from .tariff import parse_http_date
from .utils import truncate

CURRENCY_SYMBOLS = {"CNY": "¥", "USD": "$", "EUR": "€"}

# 思考档位 → 请求体里的 thinking 字段（off 关闭，其余带 effort 提示）
THINKING_EFFORT = {"low": "low", "high": "high", "max": "max"}


def thinking_payload(level):
    level = normalize_thinking(level, "off")
    if level == "off":
        return {"type": "disabled"}
    return {"type": "enabled", "effort": THINKING_EFFORT.get(level, "high")}


def cache_hit_rate(usage):
    """从 usage 里算 prompt 缓存命中率（0~1）；没有缓存字段时返回 None。"""
    usage = usage or {}
    try:
        hit = int(usage.get("prompt_cache_hit_tokens", 0) or 0)
        miss = int(usage.get("prompt_cache_miss_tokens", 0) or 0)
    except (TypeError, ValueError):
        return None
    total = hit + miss
    if total <= 0:
        return None
    return hit / float(total)


@dataclass
class ChatResult:
    message: dict
    content: str = ""
    tool_calls: list = field(default_factory=list)
    finish_reason: str = ""
    usage: dict = field(default_factory=dict)
    raw: dict = field(default_factory=dict)
    truncated: bool = False
    model: str = ""
    elapsed: float = 0.0
    # 与 API 的 ping 延迟：从发出请求到收到首字节/首个 chunk 的时间
    latency: float = 0.0
    reasoning: str = ""

    @property
    def tokens_per_second(self):
        """输出吞吐（completion_tokens / 延迟）。"""
        completion = int((self.usage or {}).get("completion_tokens", 0) or 0)
        if completion and self.elapsed > 0:
            return completion / self.elapsed
        return 0.0

    @property
    def has_tool_calls(self):
        return bool(self.tool_calls)


@dataclass
class BalanceInfo:
    """单个币种的余额明细（DeepSeek 目前只有 CNY / USD）。"""

    currency: str = ""
    total_balance: str = "0.00"
    granted_balance: str = "0.00"
    topped_up_balance: str = "0.00"

    def symbol(self):
        if not self.currency:
            return ""
        return CURRENCY_SYMBOLS.get(self.currency, self.currency + " ")

    def display_total(self):
        return "%s%s" % (self.symbol(), self.total_balance or "0.00")

    def total_value(self):
        """尽力转成 float，失败返回 None（仅用于判断是否为零）。"""
        try:
            return float(self.total_balance)
        except (TypeError, ValueError):
            return None

    def to_dict(self):
        return {
            "currency": self.currency,
            "symbol": self.symbol().strip(),
            "total_balance": self.total_balance,
            "granted_balance": self.granted_balance,
            "topped_up_balance": self.topped_up_balance,
        }


@dataclass
class Balance:
    """GET /user/balance 的结果：是否可用 + 各币种明细。"""

    is_available: bool = False
    infos: list = field(default_factory=list)
    raw: dict = field(default_factory=dict)
    # 余额接口响应里的 HTTP Date 头（UTC datetime），用于联网校时；取不到时为 None。
    server_time: object = None

    @property
    def currencies(self):
        return [info.currency for info in self.infos if info.currency]

    def summary(self):
        if not self.infos:
            text = "接口未返回余额明细"
        else:
            parts = []
            for info in self.infos:
                item = info.display_total()
                extras = []
                if info.topped_up_balance:
                    extras.append("充值 %s%s" % (info.symbol(), info.topped_up_balance))
                if info.granted_balance:
                    extras.append("赠送 %s%s" % (info.symbol(), info.granted_balance))
                if extras:
                    item += "（%s）" % " / ".join(extras)
                parts.append(item)
            text = "余额：%s" % "；".join(parts)
        if not self.is_available:
            text += " · 账户当前不可用"
        return text

    def to_dict(self):
        return {
            "is_available": self.is_available,
            "balance_infos": [info.to_dict() for info in self.infos],
        }


def _amount_text(value):
    """把接口里的金额（字符串或数字）统一成两位小数字符串。"""
    if value is None:
        return "0.00"
    if isinstance(value, bool):
        return "0.00"
    if isinstance(value, (int, float)):
        try:
            return "%.2f" % float(value)
        except (TypeError, ValueError, OverflowError):
            return "0.00"
    text = str(value).strip()
    if not text:
        return "0.00"
    try:
        return "%.2f" % float(text)
    except ValueError:
        return text[:32]


def _truthy(value):
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in ("1", "true", "yes", "on", "y")


def parse_balance(raw):
    """解析 /user/balance 响应；格式异常时抛 ApiError。"""
    if not isinstance(raw, dict):
        raise ApiError("余额接口返回格式异常。")
    infos = []
    for item in raw.get("balance_infos") or []:
        if not isinstance(item, dict):
            continue
        infos.append(
            BalanceInfo(
                currency=str(item.get("currency") or "").strip().upper(),
                total_balance=_amount_text(item.get("total_balance")),
                granted_balance=_amount_text(item.get("granted_balance")),
                topped_up_balance=_amount_text(item.get("topped_up_balance")),
            )
        )
    return Balance(is_available=_truthy(raw.get("is_available")), infos=infos, raw=raw)


def api_origin(base_url):
    """从 base_url 取 scheme://host[:port]，用于兼容带 /v1 前缀的代理。"""
    try:
        parts = urllib.parse.urlsplit(str(base_url or ""))
    except ValueError:
        return ""
    if not parts.scheme or not parts.netloc:
        return ""
    return "%s://%s" % (parts.scheme, parts.netloc)


class DeepSeekClient:
    def __init__(
        self,
        api_key,
        base_url="https://api.deepseek.com",
        model="deepseek-flash",
        thinking="off",
        max_tokens=16384,
        timeout=180,
        max_retries=3,
        on_event=None,
        on_delta=None,
        stream=True,
    ):
        self.api_key = (api_key or "").strip()
        self.base_url = (base_url or "https://api.deepseek.com").rstrip("/")
        self.model = (model or "deepseek-flash").strip()
        # 思考档位：off / low / high / max（旧布尔值 true→high，false→off）
        self.thinking = normalize_thinking(thinking, "off")
        self.max_tokens = int(max_tokens)
        self.timeout = int(timeout)
        self.max_retries = max(0, int(max_retries))
        self.on_event = on_event or (lambda level, message: None)
        # 流式回调：on_delta(kind, text)，kind 为 "reasoning"（思考过程）或 "content"（正文）
        self.on_delta = on_delta
        self.stream = bool(stream)
        self.last_usage = {}

    # -- 低层请求 -----------------------------------------------------------
    def _headers(self):
        return {
            "Authorization": "Bearer " + self.api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "ChxHx/%s (Termux; Python urllib)" % __version__,
        }

    def _open(self, req, timeout, meta=None):
        """发请求并返回 response；统一把网络异常翻译成 ApiError。"""
        context = ssl.create_default_context()
        started = time.time()
        try:
            resp = urllib.request.urlopen(req, timeout=timeout or self.timeout, context=context)
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", errors="replace")
            except OSError:
                pass
            finally:
                try:
                    exc.close()
                except OSError:
                    pass
            raise self._http_error(exc.code, body)
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, ssl.SSLError):
                message = "TLS/SSL 连接失败：%s。请确认 Termux 已安装 ca-certificates。" % reason
            elif isinstance(reason, socket.timeout):
                message = "连接 DeepSeek 超时（%ss）。" % (timeout or self.timeout)
            else:
                message = "无法连接 DeepSeek：%s。请检查网络、代理或 base_url。" % reason
            raise ApiError(message, retryable=True)
        except socket.timeout:
            raise ApiError("请求 DeepSeek 超时（%ss）。" % (timeout or self.timeout), retryable=True)
        except TimeoutError:
            raise ApiError("请求 DeepSeek 超时（%ss）。" % (timeout or self.timeout), retryable=True)
        except ssl.SSLError as exc:
            raise ApiError("TLS/SSL 连接失败：%s。请确认 Termux 已安装 ca-certificates。" % exc, retryable=True)
        except OSError as exc:
            raise ApiError("网络错误：%s。请检查网络、代理或 base_url。" % exc, retryable=True)
        if meta is not None:
            # 顺手把响应头里的服务器时间和首字节延迟带出去：
            # date 用于峰谷时段校时，ttfb 就是与 API 的 ping 延迟。
            meta["date"] = resp.headers.get("Date") or ""
            meta["ttfb"] = time.time() - started
        return resp

    def _request_json(self, method, url, payload=None, timeout=None, meta=None):
        data = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, method=method)
        for key, value in self._headers().items():
            req.add_header(key, value)
        resp = self._open(req, timeout, meta)
        with resp:
            body = resp.read()
            charset = resp.headers.get_content_charset() or "utf-8"
            text = body.decode(charset, errors="replace")
            if not text.strip():
                raise ApiError("API 返回了空响应（HTTP %s）" % resp.status, status=resp.status)
            try:
                return json.loads(text)
            except ValueError:
                raise ApiError(
                    "API 返回的不是 JSON（HTTP %s）：%s" % (resp.status, truncate(text, 500)),
                    status=resp.status,
                    retryable=resp.status >= 500,
                    body=text,
                )

    def _request_stream(self, url, payload, timeout=None, meta=None):
        """POST 并解析 SSE 流，返回 (chunks, meta)。

        每个 chunk 是解析后的 JSON 对象；[DONE] 结束。
        chunk 里的增量同时通过 self.on_delta 实时回调（思考过程 + 正文）。
        """
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, method="POST")
        for key, value in self._headers().items():
            req.add_header(key, value)
        req.add_header("Accept", "text/event-stream")
        resp = self._open(req, timeout, meta)
        chunks = []
        with resp:
            content_type = (resp.headers.get("Content-Type") or "").lower()
            if "event-stream" not in content_type and "text/plain" not in content_type:
                # 服务端忽略了 stream=true，直接当普通 JSON 处理
                body = resp.read().decode("utf-8", errors="replace")
                if not body.strip():
                    raise ApiError("API 返回了空响应（HTTP %s）" % resp.status, status=resp.status)
                try:
                    raw = json.loads(body)
                except ValueError:
                    raise ApiError(
                        "API 返回的不是 JSON（HTTP %s）：%s" % (resp.status, truncate(body, 500)),
                        status=resp.status,
                        retryable=resp.status >= 500,
                        body=body,
                    )
                chunks.append(raw)
                return chunks, meta
            pending = []
            while True:
                line = resp.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").rstrip("\r\n")
                if text == "":
                    if pending:
                        chunks.append(self._handle_sse_data(pending))
                        pending = []
                    continue
                if text.startswith(":"):
                    continue
                if text.startswith("data:"):
                    pending.append(text[5:].lstrip())
            if pending:
                chunks.append(self._handle_sse_data(pending))
        return chunks, meta

    def _handle_sse_data(self, lines):
        payload = "\n".join(lines).strip()
        if payload in ("", "[DONE]"):
            return None
        try:
            return json.loads(payload)
        except ValueError:
            return None

    def _http_error(self, status, body):
        api_message = ""
        try:
            parsed = json.loads(body) if body else {}
            err = parsed.get("error")
            if isinstance(err, dict):
                api_message = err.get("message") or ""
            elif isinstance(err, str):
                api_message = err
            if not api_message:
                api_message = parsed.get("message") or ""
        except ValueError:
            api_message = ""

        if status == 401:
            message = "API Key 无效或已过期。运行 `chxhx setup` 重新配置。"
        elif status == 402:
            message = "DeepSeek 账户余额不足，请先充值。"
        elif status == 404:
            message = "接口地址不存在（404）。请检查 base_url，默认应为 https://api.deepseek.com。"
        elif status == 429:
            message = "请求过于频繁或达到速率限制（429）。稍后会自动重试。"
        elif status == 400:
            message = "请求被 API 拒绝（400）。"
        elif status >= 500:
            message = "DeepSeek 服务暂时不可用（HTTP %s）。" % status
        else:
            message = "DeepSeek API 返回 HTTP %s。" % status
        if api_message:
            message += " " + truncate(api_message, 600)
        retryable = status in (408, 409, 425, 429) or status >= 500
        return ApiError(message, status=status, retryable=retryable, body=body)

    # -- 公开接口 -----------------------------------------------------------
    def chat(self, messages, tools=None, tool_choice="auto", stream=None):
        """一次模型调用；默认流式（SSE），实时回调思考过程与正文。

        返回的 ChatResult.latency 是请求发出到收到首字节/首个 chunk 的时间，
        也就是与 API 的 ping 延迟；elapsed 才是整轮生成耗时。
        """
        if not self.api_key:
            raise ApiError("尚未配置 DeepSeek API Key。运行 `chxhx setup` 或设置 DEEPSEEK_API_KEY。")

        use_stream = self.stream if stream is None else bool(stream)
        payload = {
            "model": self.model,
            "messages": messages,
            "max_tokens": self.max_tokens,
            "temperature": 0.2,
            "stream": use_stream,
            "thinking": thinking_payload(self.thinking),
        }
        if use_stream:
            payload["stream_options"] = {"include_usage": True}
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice

        url = self.base_url + "/chat/completions"
        thinking_retry_done = False
        attempt = 0
        started = time.time()
        while True:
            meta = {}
            try:
                if use_stream:
                    chunks, meta = self._request_stream(url, payload, meta=meta)
                    result = self._parse_stream(chunks)
                else:
                    raw = self._request_json("POST", url, payload, meta=meta)
                    result = self._parse_response(raw)
                result.elapsed = time.time() - started
                result.latency = float(meta.get("ttfb") or 0.0) or result.elapsed
                return result
            except ApiError as exc:
                # 某些兼容代理不认识 thinking 参数：去掉后重试一次
                if (
                    exc.status == 400
                    and not thinking_retry_done
                    and ("thinking" in (exc.body or "").lower() or "unknown" in str(exc).lower())
                ):
                    thinking_retry_done = True
                    payload.pop("thinking", None)
                    self.on_event("warn", "API 不接受 thinking 参数，已自动切换兼容模式")
                    continue
                if not exc.retryable or attempt >= self.max_retries:
                    raise
                attempt += 1
                delay = min(30.0, (2 ** attempt) + random.uniform(0, 1.2))
                self.on_event("warn", "%s %s 秒后重试（%d/%d）" % (exc, delay, attempt, self.max_retries))
                time.sleep(delay)

    def _emit(self, kind, text):
        callback = self.on_delta
        if not callback or not text:
            return
        try:
            callback(kind, text)
        except Exception:
            pass

    def _parse_stream(self, chunks):
        content_parts = []
        reasoning_parts = []
        tool_calls = {}
        usage = {}
        finish_reason = ""
        model = self.model
        last = {}
        for chunk in chunks or []:
            if not isinstance(chunk, dict):
                continue
            if chunk.get("error"):
                error = chunk["error"]
                if isinstance(error, dict):
                    error = error.get("message") or error
                raise ApiError("DeepSeek 返回错误：%s" % truncate(str(error), 600), retryable=True)
            if chunk.get("usage"):
                usage = chunk["usage"]
            if chunk.get("model"):
                model = chunk["model"]
            last = chunk
            for choice in chunk.get("choices") or []:
                if not isinstance(choice, dict):
                    continue
                if choice.get("finish_reason"):
                    finish_reason = choice["finish_reason"]
                delta = choice.get("delta")
                if not isinstance(delta, dict):
                    delta = choice.get("message") or {}
                if not isinstance(delta, dict):
                    continue
                reasoning = delta.get("reasoning_content") or delta.get("reasoning") or ""
                if reasoning:
                    reasoning_parts.append(reasoning)
                    self._emit("reasoning", reasoning)
                piece = delta.get("content") or ""
                if piece:
                    content_parts.append(piece)
                    self._emit("content", piece)
                for index, call in enumerate(delta.get("tool_calls") or []):
                    if not isinstance(call, dict):
                        continue
                    slot_index = call.get("index", index)
                    try:
                        slot_index = int(slot_index)
                    except (TypeError, ValueError):
                        slot_index = index
                    slot = tool_calls.setdefault(slot_index, {"id": "", "name": "", "arguments": ""})
                    if call.get("id"):
                        slot["id"] = call["id"]
                    function = call.get("function") or {}
                    if function.get("name") and not slot["name"]:
                        slot["name"] = function["name"]
                    if function.get("arguments"):
                        slot["arguments"] += str(function["arguments"])
        if not chunks:
            raise ApiError("DeepSeek 流式响应为空。", retryable=True)
        if not content_parts and not reasoning_parts and not tool_calls and not finish_reason:
            error = last.get("error") if isinstance(last, dict) else None
            if error:
                raise ApiError("DeepSeek 返回错误：%s" % truncate(str(error), 600), retryable=True)
            raise ApiError("DeepSeek 流式响应没有内容。", retryable=True)
        message = {"role": "assistant", "content": "".join(content_parts)}
        reasoning_text = "".join(reasoning_parts)
        if reasoning_text:
            message["reasoning_content"] = reasoning_text
        calls = []
        for index in sorted(tool_calls):
            slot = tool_calls[index]
            if not slot["name"]:
                continue
            calls.append({
                "id": slot["id"] or "call_%d_%d" % (int(time.time()), index),
                "type": "function",
                "function": {"name": slot["name"], "arguments": slot["arguments"] or "{}"},
            })
        if calls:
            message["tool_calls"] = calls
        result = self._result_from_message(message, finish_reason, usage, last, model)
        result.reasoning = reasoning_text
        return result

    def _parse_response(self, raw):
        if not isinstance(raw, dict):
            raise ApiError("API 返回格式异常。", retryable=True)
        choices = raw.get("choices") or []
        if not choices:
            error = raw.get("error")
            if error:
                raise ApiError("DeepSeek 返回错误：%s" % truncate(str(error), 600), retryable=True)
            raise ApiError("DeepSeek 未返回 choices。", retryable=True)
        choice = choices[0] or {}
        message = choice.get("message") or {}
        if not isinstance(message, dict):
            raise ApiError("DeepSeek 返回的 message 格式异常。", retryable=True)
        finish_reason = choice.get("finish_reason") or ""
        return self._result_from_message(
            message, finish_reason, raw.get("usage") or {}, raw, raw.get("model") or self.model
        )

    def _result_from_message(self, message, finish_reason, usage, raw, model):
        content = message.get("content")
        if content is None:
            content = ""
        if not isinstance(content, str):
            content = str(content)

        tool_calls = []
        for index, call in enumerate(message.get("tool_calls") or []):
            if not isinstance(call, dict):
                continue
            function = call.get("function") or {}
            name = function.get("name") or ""
            arguments = function.get("arguments")
            if isinstance(arguments, dict):
                arguments = json.dumps(arguments, ensure_ascii=False)
            if arguments is None:
                arguments = "{}"
            if not isinstance(arguments, str):
                arguments = str(arguments)
            if not arguments.strip():
                arguments = "{}"
            call_id = call.get("id") or "call_%d_%d" % (int(time.time()), index)
            tool_calls.append(
                {
                    "id": call_id,
                    "type": "function",
                    "function": {"name": name, "arguments": arguments},
                }
            )

        if not isinstance(usage, dict):
            usage = {}
        if usage:
            self.last_usage = usage
        truncated = finish_reason == "length"
        if finish_reason == "insufficient_system_resource":
            raise ApiError("DeepSeek 服务资源不足，请稍后重试。", status=503, retryable=True)
        if finish_reason == "content_filter":
            raise ApiError("输出被内容安全策略拦截，请调整应用描述后重试。")

        reasoning = message.get("reasoning_content") or ""
        return ChatResult(
            message=message,
            content=content,
            tool_calls=tool_calls,
            finish_reason=finish_reason,
            usage=usage,
            raw=raw if isinstance(raw, dict) else {},
            truncated=truncated,
            model=model or self.model,
            reasoning=reasoning if isinstance(reasoning, str) else str(reasoning),
        )

    def list_models(self, timeout=20):
        url = self.base_url + "/models"
        raw = self._request_json("GET", url, timeout=timeout)
        models = raw.get("data") if isinstance(raw, dict) else None
        if isinstance(models, list):
            return [m.get("id") for m in models if isinstance(m, dict) and m.get("id")]
        return []

    def check_connection(self, timeout=20):
        """返回 (ok, message)。GET /models 不消耗 token。"""
        if not self.api_key:
            return False, "尚未配置 API Key"
        try:
            models = self.list_models(timeout=timeout)
            if models:
                return True, "连接正常，可用模型：%s" % ", ".join(models[:6])
            return True, "连接正常（/models 未返回模型列表）"
        except ApiError as exc:
            if exc.status == 404:
                return True, "服务可达（该兼容端点没有 /models）"
            return False, str(exc)

    def balance_urls(self):
        """余额接口候选地址：先试 base_url，再回退到同一主机的根路径。"""
        urls = []
        for base in (self.base_url, api_origin(self.base_url)):
            if not base:
                continue
            url = base + "/user/balance"
            if url not in urls:
                urls.append(url)
        return urls

    def get_balance(self, timeout=20):
        """GET /user/balance 查询账户余额，不消耗 token。失败抛 ApiError。"""
        if not self.api_key:
            raise ApiError("尚未配置 DeepSeek API Key。运行 `chxhx setup` 或设置 DEEPSEEK_API_KEY。")
        last_error = None
        for url in self.balance_urls():
            meta = {}
            try:
                raw = self._request_json("GET", url, timeout=timeout, meta=meta)
            except ApiError as exc:
                # 只有 404 才回退到主机根路径；其它错误（401/402/超时）直接抛出。
                if exc.status != 404:
                    raise
                last_error = exc
                continue
            balance = parse_balance(raw)
            if meta.get("date"):
                balance.server_time = parse_http_date(meta.get("date"))
            return balance
        raise last_error or ApiError("查不到 DeepSeek 余额接口。")


def normalize_messages(messages):
    """去掉 API 不接受的内部字段（以 _ 开头）。"""
    cleaned = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        item = {k: v for k, v in message.items() if not str(k).startswith("_")}
        cleaned.append(item)
    return cleaned


def estimate_tokens(text):
    """粗略估算，仅用于 1M 上下文保护。中文约 0.7 token/字，英文约 0.25。"""
    text = str(text or "")
    if not text:
        return 0
    cjk = len(re.findall(r"[\u3400-\u9fff]", text))
    other = max(0, len(text) - cjk)
    return int(cjk * 0.8 + other / 3.6) + 1
