"""联网工具：web_search / web_fetch。

"""

import html as html_module
import ipaddress
import re
import socket
import urllib.error
import urllib.parse
import urllib.request

from . import __version__
from .errors import ToolError
from .utils import truncate

USER_AGENT = "Mozilla/5.0 (Linux; Android 10) ChxHx/%s (+termux)" % __version__
MAX_FETCH_BYTES = 2 * 1024 * 1024
MAX_RESULT_CHARS = 8000
SEARCH_TIMEOUT = 25
FETCH_TIMEOUT = 30

_PRIVATE_HOST_SUFFIXES = (".local", ".localdomain", ".internal", ".home.arpa", ".lan")
_ALLOWED_CONTENT_TYPES = (
    "text/html", "text/plain", "application/json", "application/xml",
    "text/xml", "text/csv", "text/markdown", "application/xhtml",
)


def _is_public_ip(value):
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    return not (
        ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
        or ip.is_multicast or ip.is_unspecified
    )


def check_url(url):
    """校验 URL，返回规范化后的 (url, host)；不安全时抛 ToolError。"""
    text = str(url or "").strip()
    if not text:
        raise ToolError("url 不能为空。")
    if len(text) > 2048:
        raise ToolError("url 太长（超过 2048 字符）。")
    parts = urllib.parse.urlsplit(text)
    if parts.scheme.lower() not in ("http", "https"):
        raise ToolError("只允许 http/https 链接：%s" % truncate(text, 120))
    if not parts.hostname:
        raise ToolError("链接缺少主机名：%s" % truncate(text, 120))
    if parts.username or parts.password:
        raise ToolError("不允许在链接里携带用户名/密码。")
    host = parts.hostname.strip().strip("[]").lower()
    if host in ("localhost", "localhost.localdomain", "ip6-localhost") or host.endswith(".localhost"):
        raise ToolError("不允许访问本机地址：%s" % host)
    if host.endswith(_PRIVATE_HOST_SUFFIXES):
        raise ToolError("不允许访问内网域名：%s" % host)
    try:
        ipaddress.ip_address(host)
        if not _is_public_ip(host):
            raise ToolError("不允许访问内网/保留地址：%s" % host)
    except ValueError:
        pass
    return text, host


def _assert_resolved_public(host, timeout=5):
    """域名解析后再确认一次：全部解析结果都必须是公网地址。"""
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, OSError):
        return  # 解析不了就交给真正的请求去报错
    addresses = {info[4][0] for info in infos if info[4]}
    for address in addresses:
        if not _is_public_ip(address):
            raise ToolError("域名 %s 解析到内网地址 %s，已拒绝。" % (host, address))


def http_get(url, timeout=20, max_bytes=MAX_FETCH_BYTES, accept=None):
    """GET 一个公网 URL，返回 (final_url, content_type, text)。"""
    url, host = check_url(url)
    _assert_resolved_public(host)
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": accept or "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.5",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=max(5, int(timeout))) as response:
            final_url = response.geturl() or url
            check_url(final_url)
            content_type = (response.headers.get("Content-Type") or "").lower()
            raw = response.read(max_bytes + 1)
            if len(raw) > max_bytes:
                raw = raw[:max_bytes]
            charset = response.headers.get_content_charset()
    except urllib.error.HTTPError as exc:
        raise ToolError("抓取失败：HTTP %s（%s）" % (exc.code, truncate(url, 120)))
    except urllib.error.URLError as exc:
        raise ToolError("抓取失败：%s（%s）" % (exc.reason, truncate(url, 120)))
    except (socket.timeout, TimeoutError):
        raise ToolError("抓取超时（%ss）：%s" % (timeout, truncate(url, 120)))
    except OSError as exc:
        raise ToolError("抓取失败：%s（%s）" % (exc, truncate(url, 120)))
    text = raw.decode(charset or "utf-8", errors="replace")
    return final_url, content_type, text


def html_to_text(markup, max_chars=MAX_RESULT_CHARS):
    """把 HTML 压成可读纯文本（去掉脚本、样式、注释和大部分标签）。"""
    text = str(markup or "")
    text = re.sub(r"(?is)<(script|style|noscript|template|svg)[^>]*>.*?</\1>", " ", text)
    text = re.sub(r"(?s)<!--.*?-->", " ", text)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(p|div|section|article|li|tr|h[1-6]|ul|ol|table|blockquote)>", "\n", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = html_module.unescape(text)
    text = text.replace("\u00a0", " ")
    lines = []
    for line in text.splitlines():
        cleaned = re.sub(r"[ \t\u3000]+", " ", line).strip()
        if cleaned:
            lines.append(cleaned)
    joined = "\n".join(lines)
    joined = re.sub(r"\n{3,}", "\n\n", joined)
    return truncate(joined, max_chars)


def _clean_title(value):
    return re.sub(r"\s+", " ", html_module.unescape(re.sub(r"(?s)<[^>]+>", "", value or ""))).strip()


def _decode_ddg_url(href):
    """把 DuckDuckGo 的跳转链接还原成目标 URL。"""
    raw = (href or "").strip()
    if not raw:
        return ""
    if raw.startswith("//"):
        raw = "https:" + raw
    parsed = urllib.parse.urlsplit(raw)
    query = urllib.parse.parse_qs(parsed.query)
    if "uddg" in query and query["uddg"]:
        return urllib.parse.unquote(query["uddg"][0])
    return raw


def parse_search_html(markup, limit=5):
    """从 DuckDuckGo HTML/Lite 结果页里提取 title/url/snippet。"""
    results = []
    pattern = re.compile(
        r"<a[^>]+class=\"[^\"]*(?:result__a|result-link)[^\"]*\"[^>]*href=\"([^\"]+)\"[^>]*>(.*?)</a>",
        re.I | re.S,
    )
    snippet_re = re.compile(
        r"<a[^>]+class=\"[^\"]*result__snippet[^\"]*\"[^>]*>(.*?)</a>"
        r"|<td[^>]+class='result-snippet'[^>]*>(.*?)</td>",
        re.I | re.S,
    )
    snippets = []
    for match in snippet_re.finditer(markup):
        snippets.append(_clean_title(match.group(1) or match.group(2) or ""))
    for index, match in enumerate(pattern.finditer(markup)):
        url = _decode_ddg_url(match.group(1))
        title = _clean_title(match.group(2))
        if not url.startswith("http"):
            continue
        if any(item["url"] == url for item in results):
            continue
        results.append({
            "title": title or url,
            "url": url,
            "snippet": snippets[index] if index < len(snippets) else "",
        })
        if len(results) >= limit:
            break
    return results


def web_search(query, count=5):
    """用 DuckDuckGo 的 HTML 端点搜索，返回 [{title,url,snippet}]。"""
    query = (query or "").strip()
    if not query:
        raise ToolError("query 不能为空。")
    if len(query) > 500:
        raise ToolError("query 太长（超过 500 字符）。")
    count = max(1, min(8, int(count or 5)))
    errors = []
    endpoints = (
        ("https://html.duckduckgo.com/html/?q=" + urllib.parse.quote_plus(query),
         "https://html.duckduckgo.com/html/"),
        ("https://lite.duckduckgo.com/lite/?q=" + urllib.parse.quote_plus(query),
         "https://lite.duckduckgo.com/lite/"),
    )
    for url, _origin in endpoints:
        try:
            _final, _ctype, text = http_get(url, timeout=SEARCH_TIMEOUT)
        except ToolError as exc:
            errors.append(str(exc))
            continue
        results = parse_search_html(text, limit=count)
        if results:
            return results
        errors.append("搜索结果页没有解析出条目（可能是验证码或改版）。")
    raise ToolError("搜索失败：%s" % "；".join(errors[:3]))


def web_fetch(url, max_chars=MAX_RESULT_CHARS):
    """抓取一个公网页面并转成纯文本，返回 (final_url, title, text)。"""
    final_url, content_type, body = http_get(url, timeout=FETCH_TIMEOUT)
    if content_type and not any(item in content_type for item in _ALLOWED_CONTENT_TYPES):
        raise ToolError(
            "不支持的内容类型：%s（只处理 html/text/json/xml/csv）" % content_type[:80]
        )
    title = ""
    match = re.search(r"(?is)<title[^>]*>(.*?)</title>", body)
    if match:
        title = _clean_title(match.group(1))
    if "html" in (content_type or "") or "<html" in body[:2000].lower():
        text = html_to_text(body, max_chars=max_chars)
    else:
        text = truncate(body.strip(), max_chars)
    return final_url, title, text
