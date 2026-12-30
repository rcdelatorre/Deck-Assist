"""Zero-dependency RFC 6455 WebSocket codec and prewarmed Gemini Live session pool."""

import asyncio
import base64
import json
import secrets
import socket
import ssl
import struct
import time
import urllib.parse
from typing import Any, Callable, Dict, Optional, Tuple

from .config_loader import GEMINI_CONFIG


def ws_pack_frame(opcode: int, payload: bytes) -> bytes:
    mask_key = secrets.token_bytes(4)
    length = len(payload)
    header = bytearray([0x80 | (opcode & 0x0F)])
    if length < 126:
        header.append(0x80 | length)
    elif length < 65536:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", length))
    header.extend(mask_key)
    if length == 0:
        return bytes(header)
    full_mask = (mask_key * ((length + 3) // 4))[:length]
    masked_int = int.from_bytes(payload, "big") ^ int.from_bytes(full_mask, "big")
    return bytes(header) + masked_int.to_bytes(length, "big")


async def ws_read_message(reader: asyncio.StreamReader, on_ping: Optional[Callable[[bytes], Any]] = None) -> Tuple[int, bytes]:
    buf = bytearray()
    msg_opcode: Optional[int] = None
    while True:
        hdr = await reader.readexactly(2)
        b1, b2 = hdr[0], hdr[1]
        fin = bool(b1 & 0x80)
        opcode = b1 & 0x0F
        masked = bool(b2 & 0x80)
        length = b2 & 0x7F
        if length == 126:
            length = struct.unpack("!H", await reader.readexactly(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", await reader.readexactly(8))[0]
        mask_key = await reader.readexactly(4) if masked else b""
        payload = await reader.readexactly(length) if length > 0 else b""
        if masked:
            payload = bytes(payload[i] ^ mask_key[i & 3] for i in range(length))
        if opcode == 0x8:
            return (0x8, payload)
        if opcode in (0x9, 0xA):
            if msg_opcode is None:
                return (opcode, payload)
            if opcode == 0x9 and on_ping is not None:
                await on_ping(payload)
            continue
        if msg_opcode is None:
            msg_opcode = opcode
        buf.extend(payload)
        if fin:
            return (msg_opcode, bytes(buf))


def join_transcript_piece(base: str, piece: str) -> str:
    if not piece:
        return base
    if not base:
        return piece
    if base.endswith((" ", "\n")) or piece.startswith((" ", ".", ",", "!", "?", ";", ":", "'", '"', ")", "]", "}")):
        return base + piece
    return base + " " + piece


class LiveWsPool:
    """Manages standby Gemini Live WebSocket sessions for zero-delay voice capture startup."""

    LIVE_MODEL = str(GEMINI_CONFIG["models"]["liveWs"])
    PREWARM_TTL_SEC = 22.0
    PREWARM_REUSE_CHECK_SEC = 18.0

    def __init__(
        self,
        get_api_key_fn: Callable[[], str],
        ssl_context: ssl.SSLContext,
        host: str = "generativelanguage.googleapis.com",
        port: int = 443,
        logger: Any = None,
    ):
        self._get_api_key = get_api_key_fn
        self._ssl_context = ssl_context
        self.host = host
        self.port = int(port)
        self._logger = logger
        self._lock = asyncio.Lock()
        self._held: Optional[Tuple[asyncio.StreamReader, asyncio.StreamWriter, float]] = None
        self._prewarm_task: Optional[asyncio.Task] = None

    @staticmethod
    def _close_writer_quiet(writer: Optional[asyncio.StreamWriter]) -> None:
        if writer is not None:
            try:
                writer.close()
            except (OSError, RuntimeError):
                pass

    async def _open_ipv4_first_tls(
        self,
        timeout_sec: float,
    ) -> Tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        loop = asyncio.get_running_loop()
        infos = await asyncio.wait_for(
            loop.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM),
            timeout=timeout_sec,
        )
        ordered = sorted(infos, key=lambda item: 0 if item[0] == socket.AF_INET else 1)
        last_exc: Optional[BaseException] = None
        for idx, (af, socktype, proto, _, sa) in enumerate(ordered[:4]):
            raw_sock: Optional[socket.socket] = None
            try:
                raw_sock = socket.socket(af, socktype, proto)
                raw_sock.setblocking(False)
                per_addr_timeout = timeout_sec if idx == 0 else min(timeout_sec, 2.0)
                await asyncio.wait_for(loop.sock_connect(raw_sock, sa), timeout=per_addr_timeout)
                try:
                    raw_sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    raw_sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                except OSError:
                    pass
                return await asyncio.wait_for(
                    asyncio.open_connection(
                        sock=raw_sock,
                        ssl=self._ssl_context,
                        server_hostname=self.host,
                    ),
                    timeout=per_addr_timeout,
                )
            except Exception as exc:
                last_exc = exc
                if raw_sock is not None:
                    try:
                        raw_sock.close()
                    except OSError:
                        pass
        if last_exc is not None:
            raise last_exc
        raise OSError(f"Unable to resolve {self.host}:{self.port}")

    async def open_connection(self, timeout_sec: float = 3.5) -> Optional[Tuple[asyncio.StreamReader, asyncio.StreamWriter]]:
        api_key = self._get_api_key()
        if not api_key:
            return None
        ws_path = f"/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent?key={urllib.parse.quote(api_key)}"
        writer: Optional[asyncio.StreamWriter] = None
        try:
            reader, writer = await self._open_ipv4_first_tls(timeout_sec)
            sock = writer.get_extra_info("socket")
            if sock is not None:
                try:
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                except OSError:
                    pass
            ws_key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
            handshake = (
                f"GET {ws_path} HTTP/1.1\r\n"
                f"Host: {self.host}\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {ws_key}\r\n"
                "Sec-WebSocket-Version: 13\r\n\r\n"
            ).encode("ascii")
            writer.write(handshake)
            await writer.drain()
            resp_head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=timeout_sec)
            status_line = resp_head.split(b"\r\n", 1)[0].decode("ascii", errors="ignore")
            if " 101 " not in status_line:
                if self._logger is not None:
                    self._logger.warning(f"Live WS upgrade rejected ({status_line})")
                self._close_writer_quiet(writer)
                return None

            setup_msg = json.dumps({
                "setup": {
                    "model": self.LIVE_MODEL,
                    "generationConfig": {"responseModalities": ["TEXT"]},
                    "inputAudioTranscription": {"languageCodes": []},
                }
            }).encode("utf-8")
            writer.write(ws_pack_frame(0x1, setup_msg))
            await writer.drain()

            setup_ok = False
            while not setup_ok:
                op, data = await asyncio.wait_for(ws_read_message(reader), timeout=timeout_sec)
                if op == 0x8:
                    code = struct.unpack("!H", data[:2])[0] if len(data) >= 2 else 0
                    reason = data[2:].decode("utf-8", errors="ignore") if len(data) > 2 else ""
                    if self._logger is not None:
                        self._logger.warning(f"Live WS closed during setup ({code} {reason})")
                    self._close_writer_quiet(writer)
                    return None
                if op == 0x9:
                    writer.write(ws_pack_frame(0xA, data))
                    await writer.drain()
                    continue
                if op in (0x1, 0x2):
                    parsed = json.loads(data.decode("utf-8", errors="ignore"))
                    if "error" in parsed:
                        if self._logger is not None:
                            self._logger.warning(f"Live WS setup error ({parsed.get('error')})")
                        self._close_writer_quiet(writer)
                        return None
                    if "setupComplete" in parsed:
                        setup_ok = True
            return (reader, writer)
        except Exception as exc:
            if self._logger is not None:
                self._logger.warning(f"Live WS connect failed: {exc}")
            self._close_writer_quiet(writer)
            return None

    async def close(self) -> None:
        if self._prewarm_task is not None and not self._prewarm_task.done():
            self._prewarm_task.cancel()
            try:
                await self._prewarm_task
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                if self._logger is not None:
                    self._logger.debug(f"Live WS prewarm task stop error: {exc}")
        self._prewarm_task = None
        async with self._lock:
            held = self._held
            self._held = None
        if held is not None:
            self._close_writer_quiet(held[1])

    async def claim(self) -> Optional[Tuple[asyncio.StreamReader, asyncio.StreamWriter]]:
        async with self._lock:
            held = self._held
            self._held = None
        if held is None:
            return None
        reader, writer, created_at = held
        if (time.monotonic() - created_at) > self.PREWARM_TTL_SEC or reader.at_eof() or writer.is_closing():
            self._close_writer_quiet(writer)
            return None
        return (reader, writer)

    async def prewarm(
        self,
        is_busy_fn: Callable[[], bool],
        warm_https_fn: Optional[Callable[[], Any]] = None,
    ) -> Dict[str, Any]:
        if not self._get_api_key():
            return {"ok": False}
        if is_busy_fn():
            return {"ok": False, "busy": True}
        async with self._lock:
            held = self._held
            if held is not None:
                reader, writer, created_at = held
                if (time.monotonic() - created_at) <= self.PREWARM_REUSE_CHECK_SEC and not reader.at_eof() and not writer.is_closing():
                    return {"ok": True, "warm": True}
                self._held = None
                self._close_writer_quiet(writer)
        if self._prewarm_task is not None and not self._prewarm_task.done():
            return {"ok": True, "warming": True}

        async def _warm() -> None:
            pair = await self.open_connection(timeout_sec=3.5)
            if pair is None:
                return
            reader, writer = pair
            if is_busy_fn():
                self._close_writer_quiet(writer)
                return
            async with self._lock:
                old = self._held
                self._held = (reader, writer, time.monotonic())
            if old is not None:
                self._close_writer_quiet(old[1])
            if warm_https_fn is not None:
                try:
                    await asyncio.to_thread(warm_https_fn)
                except Exception as exc:
                    if self._logger is not None:
                        self._logger.debug(f"HTTPS connection prewarm failed: {exc}")

        self._prewarm_task = asyncio.create_task(_warm())
        return {"ok": True}
