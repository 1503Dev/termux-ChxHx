"""DeepSeek Chat Completions 客户端（仅用 Python 标准库）。

DeepSeek 的 Chat Completions 与 OpenAI 兼容，也支持 function/tool calling。
这里不依赖 openai SDK，方便在 Termux 上零依赖安装。
"""

import json
import random
import re
import socket
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from . import __version__
from .errors import ApiError
from .utils import truncate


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

    @property
    def has_tool_calls(self):
        return bool(self.tool_calls)


class DeepSeekClient:
    def __init__(
        self,
        api_key,
        base_url="https://api.deepseek.com",
        model="deepseek-flash",
        thinking=False,
        max_tokens=16384,
        timeout=180,
        max_retries=3,
        on_event=None,
    ):
        self.api_key = (api_key or "").strip()
        self.base_url = (base_url or "https://api.deepseek.com").rstrip("/")
        self.model = (model or "deepseek-flash").strip()
        self.thinking = bool(thinking)
        self.max_tokens = int(max_tokens)
        self.timeout = int(timeout)
        self.max_retries = max(0, int(max_retries))
        self.on_event = on_event or (lambda level, message: None)
        self.last_usage = {}

    # -- 低层请求 -----------------------------------------------------------
    def _headers(self):
        return {
            "Authorization": "Bearer " + self.api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "ChxHx/%s (Termux; Python urllib)" % __version__,
        }

    def _request_json(self, method, url, payload=None, timeout=None):
        data = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, method=method)
        for key, value in self._headers().items():
            req.add_header(key, value)
        context = ssl.create_default_context()
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout, context=context) as resp:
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
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", errors="replace")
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
    def chat(self, messages, tools=None, tool_choice="auto"):
        if not self.api_key:
            raise ApiError("尚未配置 DeepSeek API Key。运行 `chxhx setup` 或设置 DEEPSEEK_API_KEY。")

        payload = {
            "model": self.model,
            "messages": messages,
            "max_tokens": self.max_tokens,
            "temperature": 0.2,
            "stream": False,
            "thinking": {"type": "enabled" if self.thinking else "disabled"},
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice

        url = self.base_url + "/chat/completions"
        thinking_retry_done = False
        attempt = 0
        while True:
            try:
                raw = self._request_json("POST", url, payload)
                break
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

        return self._parse_response(raw)

    def _parse_response(self, raw):
        if not isinstance(raw, dict):
            raise ApiError("API 返回格式异常。")
        choices = raw.get("choices") or []
        if not choices:
            error = raw.get("error")
            if error:
                raise ApiError("DeepSeek 返回错误：%s" % truncate(str(error), 600))
            raise ApiError("DeepSeek 未返回 choices。")
        choice = choices[0] or {}
        message = choice.get("message") or {}
        if not isinstance(message, dict):
            raise ApiError("DeepSeek 返回的 message 格式异常。")
        finish_reason = choice.get("finish_reason") or ""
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

        usage = raw.get("usage") or {}
        if isinstance(usage, dict):
            self.last_usage = usage
        truncated = finish_reason == "length"
        if finish_reason == "insufficient_system_resource":
            raise ApiError("DeepSeek 服务资源不足，请稍后重试。", status=503, retryable=True)
        if finish_reason == "content_filter":
            raise ApiError("输出被内容安全策略拦截，请调整应用描述后重试。")

        return ChatResult(
            message=message,
            content=content,
            tool_calls=tool_calls,
            finish_reason=finish_reason,
            usage=usage if isinstance(usage, dict) else {},
            raw=raw,
            truncated=truncated,
            model=raw.get("model") or self.model,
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
