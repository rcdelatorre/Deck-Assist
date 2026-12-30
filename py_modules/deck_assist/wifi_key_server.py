"""Ephemeral LAN HTTP server for QR-code AI provider API key setup with PIN lockout."""

import asyncio
import hmac
import html
import json
import secrets
import socket
import time
import urllib.parse
from typing import Any, Awaitable, Callable, Dict, Optional, Tuple

from .config_loader import get_provider_spec, normalize_provider_id
from .qr_encoder import encode_qr_rows

MAX_FAILED_PIN_ATTEMPTS = 8
MAX_CONCURRENT_CONNECTIONS = 8

SaveAndVerifyFn = Callable[[str, str], Awaitable[dict]]
GetStatusKeyInfoFn = Callable[[str], Tuple[bool, str]]


def get_lan_ip() -> str:
    for target in (("8.8.8.8", 80), ("192.168.1.1", 80), ("10.0.0.1", 80)):
        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.settimeout(0.4)
            sock.connect(target)
            ip = sock.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
        except OSError:
            pass
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
    return ""


class WifiKeyReceiver:
    """Temporary LAN receiver allowing phone/PC browsers to verify & store an API key."""

    def __init__(
        self,
        save_and_verify_fn: SaveAndVerifyFn,
        get_status_key_info_fn: GetStatusKeyInfoFn,
        logger=None,
    ):
        self._save_and_verify = save_and_verify_fn
        self._get_status_key_info = get_status_key_info_fn
        self._logger = logger
        self._server = None
        self._pin = ""
        self._url = ""
        self._qr_rows: list = []
        self._expires_at = 0.0
        self._last_result = ""
        self._failed_pin_attempts = 0
        self._active_connections = 0
        self._lan_ip = ""
        self._port = 0
        self._stop_task = None
        self._provider = "gemini"

    def _log_debug(self, message: str) -> None:
        if self._logger is not None and hasattr(self._logger, "debug"):
            try:
                self._logger.debug(message)
            except (AttributeError, OSError, TypeError, ValueError):
                pass

    def _schedule_stop(self) -> None:
        if self._stop_task is not None and not self._stop_task.done():
            return
        self._stop_task = asyncio.create_task(self.stop())

    async def stop(self) -> None:
        cur_task = asyncio.current_task()
        if self._stop_task is not None and self._stop_task is not cur_task and not self._stop_task.done():
            self._stop_task.cancel()
            try:
                await self._stop_task
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                self._log_debug(f"Wi-Fi key receiver stop task error: {exc}")
        self._stop_task = None

        srv = self._server
        self._server = None
        self._pin = ""
        self._url = ""
        self._qr_rows = []
        self._expires_at = 0.0
        self._failed_pin_attempts = 0
        self._lan_ip = ""
        self._port = 0
        if srv is not None:
            try:
                srv.close()
                await srv.wait_closed()
            except OSError as exc:
                self._log_debug(f"Wi-Fi key receiver close error: {exc}")

    async def start(self, provider: str = "gemini") -> dict:
        await self.stop()
        self._provider = normalize_provider_id(provider)
        lan_ip = get_lan_ip()
        if not lan_ip:
            return {"ok": False, "error": "Steam Deck Wi-Fi IP not found. Connect to Wi-Fi first."}

        self._last_result = ""
        pin = f"{secrets.randbelow(900000) + 100000}"
        try:
            srv = await asyncio.start_server(self._handle_http, "0.0.0.0", 0, limit=16384)
        except OSError as exc:
            return {"ok": False, "error": f"Unable to open local Wi-Fi port: {exc}"}

        port = srv.sockets[0].getsockname()[1]
        self._server = srv
        self._lan_ip = lan_ip
        self._port = port
        self._pin = pin
        self._expires_at = time.monotonic() + 300.0
        self._url = f"http://{lan_ip}:{port}/#pin={pin}"
        self._qr_rows = encode_qr_rows(self._url)
        return {
            "ok": True,
            "provider": self._provider,
            "url": self._url,
            "pin": pin,
            "qr_rows": self._qr_rows,
            "expires_in_sec": 300,
        }

    async def status(self) -> dict:
        if self._server is not None and time.monotonic() > self._expires_at:
            await self.stop()
            self._last_result = "Wi-Fi key receiver timed out after 5 minutes."
        has_api_key, key_masked = self._get_status_key_info(self._provider)
        return {
            "active": self._server is not None,
            "provider": self._provider,
            "url": self._url,
            "pin": self._pin,
            "qr_rows": self._qr_rows,
            "last_result": self._last_result,
            "has_api_key": bool(has_api_key),
            "key_masked": key_masked,
        }

    @staticmethod
    async def _send_response(
        writer,
        status_code: int,
        reason: str,
        content_type: str,
        body_text: str,
        csp_nonce: str = "",
    ) -> None:
        body_bytes = body_text.encode("utf-8")
        if csp_nonce:
            csp = (
                f"default-src 'none'; "
                f"style-src 'nonce-{csp_nonce}'; "
                f"script-src 'nonce-{csp_nonce}'; "
                f"connect-src 'self'; "
                f"base-uri 'none'; "
                f"form-action 'self'; "
                f"frame-ancestors 'none'"
            )
        else:
            csp = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        headers = (
            f"HTTP/1.1 {status_code} {reason}\r\n"
            f"Content-Type: {content_type}; charset=utf-8\r\n"
            f"Content-Length: {len(body_bytes)}\r\n"
            "Cache-Control: no-store\r\n"
            "X-Content-Type-Options: nosniff\r\n"
            "X-Frame-Options: DENY\r\n"
            "Referrer-Policy: no-referrer\r\n"
            f"Content-Security-Policy: {csp}\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        writer.write(headers + body_bytes)
        await writer.drain()

    @staticmethod
    def _parse_http_head(raw_head: bytes) -> Tuple[str, str, Dict[str, str]]:
        head_text = raw_head.decode("utf-8", errors="ignore")
        lines = head_text.split("\r\n")
        req_line = lines[0].split(" ")
        method = req_line[0].upper() if len(req_line) >= 1 else "GET"
        target = req_line[1] if len(req_line) >= 2 else "/"
        headers: Dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        return (method, target, headers)

    def _is_allowed_host(self, host_header: str) -> bool:
        if not host_header or not self._port:
            return False
        norm = host_header.strip().lower()
        allowed = {
            f"{self._lan_ip}:{self._port}".lower(),
            f"127.0.0.1:{self._port}",
            f"localhost:{self._port}",
        }
        return norm in allowed

    @staticmethod
    def _is_allowed_origin(origin_header: str, host_header: str) -> bool:
        if not origin_header:
            return True
        try:
            parsed = urllib.parse.urlsplit(origin_header.strip())
        except ValueError:
            return False
        if parsed.scheme != "http" or not parsed.netloc:
            return False
        return parsed.netloc.lower() == host_header.strip().lower()

    async def _record_invalid_pin(self) -> bool:
        self._failed_pin_attempts += 1
        if self._failed_pin_attempts >= MAX_FAILED_PIN_ATTEMPTS:
            self._last_result = "Wi-Fi key receiver stopped after too many invalid PIN attempts."
            self._schedule_stop()
            return True
        return False

    _SETUP_CSS = (
        "body{font-family:system-ui,sans-serif;background:#0b0f17;color:#e2e8f0;margin:0;padding:20px}"
        ".card{max-width:460px;margin:20px auto;background:#131924;border:1px solid #334155;border-radius:14px;padding:20px}"
        "h1{font-size:18px;margin:0 0 6px;color:#fff}.meta{font-size:12px;color:#7dd3fc;margin:0 0 12px}"
        "p,li{font-size:13px;color:#94a3b8;line-height:1.5}a{color:#38bdf8}"
        "label{display:block;font-size:12px;color:#94a3b8;margin-top:8px}"
        "input{width:100%;box-sizing:border-box;padding:12px;border-radius:8px;border:1px solid #475569;background:#090d16;color:#fff;font-family:monospace;font-size:14px;margin:6px 0 10px}"
        "button{width:100%;padding:12px;border-radius:8px;border:0;background:#38bdf8;color:#090d16;font-weight:700;font-size:14px;cursor:pointer}"
        ".msg{margin-top:12px;font-size:13px;padding:10px;border-radius:8px;display:none}"
        ".ok{background:#064e3b;color:#6ee7b7}.err{background:#4c0519;color:#fda4af}.hidden{display:none}"
    )

    _SETUP_SCRIPT = (
        "(()=>{const h=new URLSearchParams(window.location.hash.replace(/^#/,''));"
        "const q=new URLSearchParams(window.location.search);"
        "const initPin=(h.get('pin')||q.get('pin')||'').trim();"
        "const pEl=document.getElementById('p'),pRow=document.getElementById('pin-row');"
        "if(initPin){pEl.value=initPin;pRow.classList.add('hidden');"
        "if(window.history&&window.history.replaceState){window.history.replaceState(null,'','/');}}"
        "document.getElementById('f').addEventListener('submit',async(e)=>{"
        "e.preventDefault();const b=document.getElementById('b'),m=document.getElementById('m');"
        "const pin=pEl.value.trim(),k=document.getElementById('k').value.trim();"
        "b.disabled=true;b.textContent='Verifying...';m.style.display='none';m.className='msg';"
        "try{const r=await fetch('/save',{method:'POST',headers:{'Content-Type':'application/json'},"
        "body:JSON.stringify({pin,api_key:k})});const d=await r.json();m.style.display='block';"
        "if(r.ok&&d.ok){m.className='msg ok';m.textContent='Saved and verified on Steam Deck ('+(d.key_masked||'Active')+'). You can close this tab.';}"
        "else{m.className='msg err';m.textContent=d.error||'Verification failed.';}}"
        "catch(err){m.style.display='block';m.className='msg err';m.textContent='Unable to reach Steam Deck over local Wi-Fi.';}"
        "finally{b.disabled=false;b.textContent='Verify & Save to Steam Deck';}});})();"
    )

    def _build_setup_steps(self, spec: Dict[str, Any], short_label: str) -> Tuple[str, str]:
        docs_url = html.escape(str(spec.get("docsUrl") or ""), quote=True)
        docs_label = html.escape(str(spec.get("docsLabel") or docs_url))
        alt_docs_url = html.escape(str(spec.get("altDocsUrl") or ""), quote=True)
        alt_docs_label = html.escape(str(spec.get("altDocsLabel") or ""))
        api_enable_url = html.escape(str(spec.get("apiEnableUrl") or ""), quote=True)
        api_enable_label = html.escape(str(spec.get("apiEnableLabel") or "API"))
        prefix = html.escape(str(spec.get("keyPrefix") or ""))

        if self._provider == "gemini":
            enable_clause = (
                f", and ensure <a href='{api_enable_url}' target='_blank' rel='noopener'>{api_enable_label}</a> is enabled"
                if api_enable_url
                else ""
            )
            step_one = (
                f"Use an existing key from any project via <a href='{alt_docs_url}' target='_blank' rel='noopener'>{alt_docs_label}</a> "
                f"(pick your project &rarr; click <b>Show key</b>{enable_clause}), "
                f"or create a new free key at <a href='{docs_url}' target='_blank' rel='noopener'>{docs_label}</a>."
            )
            return (step_one, f"Copy your <code>{prefix}...</code> Gemini key and paste it below.")

        setup_text = html.escape(str(spec.get("setupInstructions") or ""))
        alt_clause = (
            f" (then <a href='{alt_docs_url}' target='_blank' rel='noopener'>{alt_docs_label or alt_docs_url}</a>)"
            if alt_docs_url
            else ""
        )
        step_one = f"{setup_text} Open <a href='{docs_url}' target='_blank' rel='noopener'>{docs_label}</a>{alt_clause}."
        step_two = (
            f"Copy your <code>{prefix}...</code> {short_label} key and paste it below."
            if prefix
            else f"Copy your {short_label} API key and paste it below."
        )
        return (step_one, step_two)

    def _render_setup_page(self, nonce: str) -> str:
        spec = get_provider_spec(self._provider)
        label = html.escape(str(spec.get("label") or "Google Gemini"))
        short_label = html.escape(str(spec.get("shortLabel") or "Gemini"))
        model_display = html.escape(str(spec.get("modelDisplay") or ""))
        free_note = html.escape(str(spec.get("freeTierNote") or ""))
        placeholder = html.escape(str(spec.get("placeholder") or "Paste API key"), quote=True)
        step_one, step_two = self._build_setup_steps(spec, short_label)
        return (
            f"<!doctype html><html><head><meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>Deck Assist — {label} Key Setup</title>"
            f"<style nonce='{nonce}'>{self._SETUP_CSS}</style></head>"
            f"<body><div class='card'><h1>Send {label} API Key to Steam Deck</h1>"
            f"<div class='meta'>{model_display} &middot; {free_note}</div>"
            f"<p>Create your free key on this device (avoiding Steam Deck Gaming Mode's browser):</p>"
            f"<ol><li>{step_one}</li><li>{step_two}</li></ol>"
            f"<form id='f'>"
            f"<div id='pin-row'><label for='p'>6-digit PIN from Steam Deck</label>"
            f"<input id='p' name='pin' type='text' inputmode='numeric' pattern='[0-9]{{6}}' placeholder='Enter 6-digit PIN' autocomplete='off' required></div>"
            f"<label for='k'>{short_label} API Key</label>"
            f"<input id='k' name='api_key' type='password' placeholder='Paste {placeholder} {short_label} API key' autocomplete='off' required>"
            f"<button id='b' type='submit'>Verify &amp; Save to Steam Deck</button></form>"
            f"<div id='m' class='msg'></div></div>"
            f"<script nonce='{nonce}'>{self._SETUP_SCRIPT}</script></body></html>"
        )

    async def _handle_get_setup(self, writer, q_pin: str) -> None:
        if q_pin and (not self._pin or not hmac.compare_digest(q_pin, self._pin)):
            await self._record_invalid_pin()
            await self._send_response(
                writer,
                403,
                "Forbidden",
                "text/html",
                "<html><body><h2>Invalid PIN</h2><p>Scan the QR code or open the exact URL shown inside Deck Assist on your Steam Deck.</p></body></html>",
            )
            return
        nonce = secrets.token_urlsafe(16)
        await self._send_response(
            writer,
            200,
            "OK",
            "text/html",
            self._render_setup_page(nonce),
            csp_nonce=nonce,
        )

    async def _read_save_payload(
        self,
        reader,
        writer,
        headers: Dict[str, str],
        host_hdr: str,
    ) -> Optional[Dict[str, Any]]:
        if not self._is_allowed_origin(headers.get("origin", ""), host_hdr):
            await self._send_response(writer, 403, "Forbidden", "application/json", json.dumps({"ok": False, "error": "Invalid request origin."}))
            return None
        if "application/json" not in headers.get("content-type", "").lower():
            await self._send_response(writer, 415, "Unsupported Media Type", "application/json", json.dumps({"ok": False, "error": "Expected application/json payload."}))
            return None
        try:
            content_len = int(headers.get("content-length", ""))
        except ValueError:
            await self._send_response(writer, 400, "Bad Request", "application/json", json.dumps({"ok": False, "error": "Invalid Content-Length header."}))
            return None
        if content_len <= 0 or content_len > 2048:
            await self._send_response(writer, 413, "Payload Too Large", "application/json", json.dumps({"ok": False, "error": "Invalid request size."}))
            return None
        body_bytes = await asyncio.wait_for(reader.readexactly(content_len), timeout=5.0)
        try:
            payload = json.loads(body_bytes.decode("utf-8", errors="ignore"))
        except (json.JSONDecodeError, ValueError, TypeError):
            await self._send_response(writer, 400, "Bad Request", "application/json", json.dumps({"ok": False, "error": "Invalid JSON payload."}))
            return None
        return payload if isinstance(payload, dict) else {}

    async def _handle_post_save(
        self,
        reader,
        writer,
        headers: Dict[str, str],
        host_hdr: str,
        q_pin: str,
    ) -> None:
        payload = await self._read_save_payload(reader, writer, headers, host_hdr)
        if payload is None:
            return

        pin_val = str(payload.get("pin") or q_pin).strip()
        key_val = str(payload.get("api_key") or "").strip()
        if not self._pin or not hmac.compare_digest(pin_val, self._pin):
            await self._record_invalid_pin()
            await self._send_response(writer, 403, "Forbidden", "application/json", json.dumps({"ok": False, "error": "Invalid session PIN."}))
            return

        res = await self._save_and_verify(key_val, self._provider)
        if res.get("ok"):
            short_label = str(get_provider_spec(self._provider).get("shortLabel") or self._provider)
            self._last_result = f"{short_label} key saved via Wi-Fi ({res.get('key_masked', 'Active')})."
            await self._send_response(writer, 200, "OK", "application/json", json.dumps(res))
            self._schedule_stop()
        else:
            await self._send_response(writer, 400, "Bad Request", "application/json", json.dumps(res))

    async def _handle_http(self, reader, writer) -> None:
        if self._active_connections >= MAX_CONCURRENT_CONNECTIONS:
            try:
                await self._send_response(
                    writer,
                    503,
                    "Service Unavailable",
                    "application/json",
                    json.dumps({"ok": False, "error": "Too many active connections. Try again."}),
                )
            except OSError as exc:
                self._log_debug(f"Wi-Fi key receiver 503 write failed: {exc}")
            finally:
                try:
                    writer.close()
                except OSError:
                    pass
            return

        self._active_connections += 1
        try:
            try:
                raw_head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=5.0)
            except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, OSError):
                return

            method, target, headers = self._parse_http_head(raw_head)
            if self._server is None or time.monotonic() > self._expires_at:
                await self._send_response(
                    writer,
                    410,
                    "Gone",
                    "text/html",
                    "<html><body><h2>Session Expired</h2><p>Start the Wi-Fi key receiver again in Deck Assist on your Steam Deck.</p></body></html>",
                )
                return

            host_hdr = headers.get("host", "")
            if not self._is_allowed_host(host_hdr):
                await self._send_response(
                    writer,
                    403,
                    "Forbidden",
                    "application/json",
                    json.dumps({"ok": False, "error": "Invalid Host header."}),
                )
                return

            parsed = urllib.parse.urlsplit(target)
            q_pin = (urllib.parse.parse_qs(parsed.query).get("pin") or [""])[0].strip()

            if method == "GET" and parsed.path == "/":
                await self._handle_get_setup(writer, q_pin)
                return

            if method == "POST" and parsed.path == "/save":
                await self._handle_post_save(reader, writer, headers, host_hdr, q_pin)
                return

            await self._send_response(writer, 404, "Not Found", "text/plain", "Not Found")
        except Exception as exc:
            if self._logger is not None:
                self._logger.error(f"Wi-Fi key receiver error: {exc}")
            try:
                await self._send_response(
                    writer,
                    500,
                    "Internal Server Error",
                    "application/json",
                    json.dumps({"ok": False, "error": "Internal error"}),
                )
            except OSError:
                pass
        finally:
            self._active_connections = max(0, self._active_connections - 1)
            try:
                writer.close()
            except OSError:
                pass
