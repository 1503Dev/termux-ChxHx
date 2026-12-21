"""纯标准库的最小 WebSocket 实现（RFC 6455）
"""

import base64
import hashlib
import json
import os
import socket
import struct
import threading
from urllib.parse import urlparse

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_PAYLOAD = 8 * 1024 * 1024

OP_CONT = 0x0
OP_TEXT = 0x1
OP_BINARY = 0x2
OP_CLOSE = 0x8
OP_PING = 0x9
OP_PONG = 0xA


class WebSocketError(Exception):
    """WebSocket 握手或帧层面的错误。"""


def accept_key(key):
    """按 RFC 6455 计算 Sec-WebSocket-Accept。"""
    digest = hashlib.sha1((str(key).strip() + GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


class WebSocket:
    """一条已握手的连接。send_* 线程安全；recv_* 应在单线程里调用。"""

    def __init__(self, sock, is_server=False, reader=None, timeout=None):
        self.sock = sock
        self.is_server = bool(is_server)
        self.reader = reader
        self._send_lock = threading.Lock()
        self._buf = b""
        self.closed = False
        if timeout is not None:
            try:
                self.sock.settimeout(timeout)
            except OSError:
                pass

    # -- 发送 ---------------------------------------------------------------
    def _send_frame(self, opcode, payload):
        if self.closed:
            raise WebSocketError("连接已关闭")
        mask = not self.is_server  # 客户端发出的帧必须掩码
        header = bytearray([0x80 | opcode])
        length = len(payload)
        mask_bit = 0x80 if mask else 0
        if length < 126:
            header.append(mask_bit | length)
        elif length < 65536:
            header.append(mask_bit | 126)
            header += struct.pack("!H", length)
        else:
            header.append(mask_bit | 127)
            header += struct.pack("!Q", length)
        if mask:
            key = os.urandom(4)
            header += key
            payload = bytes(byte ^ key[i % 4] for i, byte in enumerate(payload))
        with self._send_lock:
            try:
                self.sock.sendall(bytes(header) + payload)
            except OSError as exc:
                self.closed = True
                raise WebSocketError("发送失败：%s" % exc)

    def send_text(self, text):
        self._send_frame(OP_TEXT, str(text).encode("utf-8"))

    def send_json(self, obj):
        self.send_text(json.dumps(obj, ensure_ascii=False))

    def ping(self, data=b""):
        try:
            self._send_frame(OP_PING, data)
        except (OSError, WebSocketError):
            pass

    def close(self, code=1000, reason=""):
        if self.closed:
            return
        try:
            self._send_frame(OP_CLOSE, struct.pack("!H", code) + str(reason).encode("utf-8"))
        except (OSError, WebSocketError):
            pass
        self.closed = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass

    # -- 接收 ---------------------------------------------------------------
    def _read_exact(self, size):
        while len(self._buf) < size:
            want = max(4096, size - len(self._buf))
            try:
                if self.reader is not None:
                    read = getattr(self.reader, "read1", self.reader.read)
                    chunk = read(want)
                else:
                    chunk = self.sock.recv(want)
            except socket.timeout:
                raise
            except OSError as exc:
                raise WebSocketError("读取失败：%s" % exc)
            if not chunk:
                raise WebSocketError("连接已断开")
            self._buf += chunk
        out, self._buf = self._buf[:size], self._buf[size:]
        return out

    def recv(self, timeout=None):
        """返回 (opcode, payload)；收到 close 返回 None。自动回 pong、拼接分片。"""
        if timeout is not None:
            try:
                self.sock.settimeout(timeout)
            except OSError:
                pass
        fragments = []
        frag_opcode = None
        while True:
            first, second = self._read_exact(2)
            fin = bool(first & 0x80)
            opcode = first & 0x0F
            masked = bool(second & 0x80)
            length = second & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._read_exact(8))[0]
            if length > MAX_PAYLOAD:
                raise WebSocketError("帧过大（%d 字节）" % length)
            key = self._read_exact(4) if masked else b""
            payload = self._read_exact(length) if length else b""
            if masked:
                payload = bytes(byte ^ key[i % 4] for i, byte in enumerate(payload))
            if opcode == OP_CLOSE:
                self.closed = True
                return None
            if opcode == OP_PING:
                try:
                    self._send_frame(OP_PONG, payload)
                except (OSError, WebSocketError):
                    pass
                continue
            if opcode == OP_PONG:
                continue
            if opcode == OP_CONT:
                if frag_opcode is None:
                    continue
                fragments.append(payload)
            else:
                fragments = [payload]
                frag_opcode = opcode
            if fin:
                data = b"".join(fragments)
                op = frag_opcode
                fragments = []
                frag_opcode = None
                return op, data

    def recv_text(self, timeout=None):
        """收到文本帧返回 str，收到 close 返回 None，二进制帧忽略并继续读。"""
        while True:
            item = self.recv(timeout=timeout)
            if item is None:
                return None
            opcode, payload = item
            if opcode == OP_TEXT:
                return payload.decode("utf-8", errors="replace")

    def recv_json(self, timeout=None):
        text = self.recv_text(timeout=timeout)
        if text is None:
            return None
        try:
            data = json.loads(text)
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}


def upgrade(handler):
    """在 BaseHTTPRequestHandler 里完成握手并返回 WebSocket。"""
    key = handler.headers.get("Sec-WebSocket-Key")
    if not key:
        raise WebSocketError("缺少 Sec-WebSocket-Key")
    handler.send_response(101, "Switching Protocols")
    handler.send_header("Upgrade", "websocket")
    handler.send_header("Connection", "Upgrade")
    handler.send_header("Sec-WebSocket-Accept", accept_key(key))
    handler.end_headers()
    try:
        handler.wfile.flush()
    except OSError:
        pass
    handler.close_connection = True
    # 读用 handler.rfile（可能已经预读），写用底层 socket
    return WebSocket(handler.connection, is_server=True, reader=handler.rfile)


def connect(url, headers=None, timeout=10):
    """连接 ws://host:port/path，返回已握手的 WebSocket。"""
    parsed = urlparse(url)
    if parsed.scheme not in ("ws", ""):
        raise WebSocketError("只支持 ws:// 地址，收到：%s" % url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 80
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
    except OSError as exc:
        raise WebSocketError("无法连接 %s:%d：%s" % (host, port, exc))
    try:
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        lines = [
            "GET %s HTTP/1.1" % path,
            "Host: %s:%d" % (host, port),
            "Upgrade: websocket",
            "Connection: Upgrade",
            "Sec-WebSocket-Key: %s" % key,
            "Sec-WebSocket-Version: 13",
        ]
        for name, value in (headers or {}).items():
            lines.append("%s: %s" % (name, value))
        sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("utf-8"))
        raw = b""
        while b"\r\n\r\n" not in raw:
            chunk = sock.recv(4096)
            if not chunk:
                raise WebSocketError("握手时连接被关闭")
            raw += chunk
            if len(raw) > 65536:
                raise WebSocketError("握手响应过大")
        head, rest = raw.split(b"\r\n\r\n", 1)
        head_text = head.decode("iso-8859-1")
        status = head_text.splitlines()[0] if head_text else ""
        if " 101" not in status:
            raise WebSocketError("握手被拒绝：%s" % (status or "无响应"))
        if accept_key(key) not in head_text:
            raise WebSocketError("握手校验失败（Sec-WebSocket-Accept 不匹配）")
    except BaseException:
        try:
            sock.close()
        except OSError:
            pass
        raise
    ws = WebSocket(sock, is_server=False, timeout=timeout)
    ws._buf = rest
    return ws
