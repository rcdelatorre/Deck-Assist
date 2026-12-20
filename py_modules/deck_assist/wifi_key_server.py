"""Ephemeral LAN HTTP server for QR-code AI provider API key setup with PIN lockout."""

import asyncio
import hmac
import html
import inspect
import json
import secrets
import socket
import time
import urllib.parse

from .config_loader import get_provider_spec, normalize_provider_id
from .qr_encoder import encode_qr_rows

MAX_FAILED_PIN_ATTEMPTS = 8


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
        except Exception:
            pass
        finally:
            if sock is not None:
                try:
                    sock.close()
                except Exception:
                    pass
    return ""


class WifiKeyReceiver:
    """Temporary LAN receiver allowing phone/PC browsers to verify & store an API key."""

    def __init__(self, save_and_verify_fn, get_status_key_info_fn, logger=None):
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
        self._stop_task = None
        self._provider = "gemini"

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
            except BaseException:
                pass
        if self._stop_task is cur_task:
            self._stop_task = None
        else:
            self._stop_task = None
        srv = self._server
        self._server = None
        self._pin = ""
        self._url = ""
        self._qr_rows = []
        self._expires_at = 0.0
        self._failed_pin_attempts = 0
        if srv is not None:
            try:
                srv.close()
                await srv.wait_closed()
            except Exception:
                pass

    def _invoke_get_status_key_info(self) -> tuple:
        try:
            sig = inspect.signature(self._get_status_key_info)
            params = [
                p for p in sig.parameters.values()
                if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
            ]
            if len(params) >= 1 or any(
                p.kind == inspect.Parameter.VAR_POSITIONAL for p in sig.parameters.values()
            ):
                return self._get_status_key_info(self._provider)
        except (TypeError, ValueError):
            pass
        return self._get_status_key_info()

    async def _invoke_save_and_verify(self, key_val: str) -> dict:
        try:
            sig = inspect.signature(self._save_and_verify)
            params = [
                p for p in sig.parameters.values()
                if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
            ]
            if len(params) >= 2 or any(
                p.kind == inspect.Parameter.VAR_POSITIONAL for p in sig.parameters.values()
            ):
                return await self._save_and_verify(key_val, self._provider)
        except (TypeError, ValueError):
            pass
        return await self._save_and_verify(key_val)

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
        except Exception as exc:
            return {"ok": False, "error": f"Unable to open local Wi-Fi port: {exc}"}
        port = srv.sockets[0].getsockname()[1]
        self._server = srv
        self._pin = pin
        self._expires_at = time.monotonic() + 300.0
        self._url = f"http://{lan_ip}:{port}/?pin={pin}"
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
        has_api_key, key_masked = self._invoke_get_status_key_info()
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
    async def _send_response(writer, status_code: int, reason: str, content_type: str, body_text: str) -> None:
        body_bytes = body_text.encode("utf-8")
        headers = (
            f"HTTP/1.1 {status_code} {reason}\r\n"
            f"Content-Type: {content_type}; charset=utf-8\r\n"
            f"Content-Length: {len(body_bytes)}\r\n"
            "Cache-Control: no-store\r\n"
            "X-Content-Type-Options: nosniff\r\n"
            "X-Frame-Options: DENY\r\n"
            "Content-Security-Policy: default-src 'self' 'unsafe-inline'\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        writer.write(headers + body_bytes)
        await writer.drain()

    async def _record_invalid_pin(self) -> bool:
        self._failed_pin_attempts += 1
        if self._failed_pin_attempts >= MAX_FAILED_PIN_ATTEMPTS:
            self._last_result = "Wi-Fi key receiver stopped after too many invalid PIN attempts."
            self._schedule_stop()
            return True
        return False

    async def _handle_http(self, reader, writer) -> None:
        try:
            raw_head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=5.0)
        except Exception:
            try:
                writer.close()
            except Exception:
                pass
            return

        try:
            head_text = raw_head.decode("utf-8", errors="ignore")
            lines = head_text.split("\r\n")
            req_line = lines[0].split(" ")
            method = req_line[0].upper() if len(req_line) >= 1 else "GET"
            target = req_line[1] if len(req_line) >= 2 else "/"
            headers = {}
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()

            if self._server is None or time.monotonic() > self._expires_at:
                await self._send_response(
                    writer,
                    410,
                    "Gone",
                    "text/html",
                    "<html><body style='font-family:sans-serif;background:#0b0f17;color:#f1f5f9;padding:24px'><h2>Session Expired</h2><p>Start the Wi-Fi key receiver again in Deck Assist on your Steam Deck.</p></body></html>",
                )
                return

            parsed = urllib.parse.urlsplit(target)
            query = urllib.parse.parse_qs(parsed.query)
            q_pin = (query.get("pin") or [""])[0].strip()

            if method == "GET" and parsed.path == "/":
                if not self._pin or not hmac.compare_digest(q_pin, self._pin):
                    await self._record_invalid_pin()
                    await self._send_response(
                        writer,
                        403,
                        "Forbidden",
                        "text/html",
                        "<html><body style='font-family:sans-serif;background:#0b0f17;color:#f1f5f9;padding:24px'><h2>Invalid PIN</h2><p>Scan the QR code or open the exact URL shown inside Deck Assist on your Steam Deck.</p></body></html>",
                    )
                    return

                safe_pin = html.escape(self._pin, quote=True)
                spec = get_provider_spec(self._provider)
                label = html.escape(str(spec.get("label") or "Google Gemini"))
                short_label = html.escape(str(spec.get("shortLabel") or "Gemini"))
                model_display = html.escape(str(spec.get("modelDisplay") or ""))
                free_note = html.escape(str(spec.get("freeTierNote") or ""))
                placeholder = html.escape(str(spec.get("placeholder") or "Paste API key"), quote=True)
                docs_url = html.escape(str(spec.get("docsUrl") or ""), quote=True)
                docs_label = html.escape(str(spec.get("docsLabel") or docs_url))
                alt_docs_url = html.escape(str(spec.get("altDocsUrl") or ""), quote=True)
                alt_docs_label = html.escape(str(spec.get("altDocsLabel") or ""))
                prefix = html.escape(str(spec.get("keyPrefix") or ""))

                if self._provider == "gemini":
                    step_one = (
                        f"Use an existing key from any project via <a href='{alt_docs_url}' target='_blank' rel='noopener'>{alt_docs_label}</a> "
                        f"(pick your project &rarr; click <b>Show key</b>, and ensure <a href='https://console.cloud.google.com/apis/library/generativelanguage.googleapis.com' target='_blank' rel='noopener'>Generative Language API</a> is enabled), "
                        f"or create a new free key at <a href='{docs_url}' target='_blank' rel='noopener'>{docs_label}</a>."
                    )
                    step_two = f"Copy your <code>{prefix}...</code> Gemini key and paste it below."
                else:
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

                page = f"""<!doctype html><html><head><meta name='viewport' content='width=device-width,initial-scale=1'><title>Deck Assist — {label} Key Setup</title>
<style>body{{font-family:system-ui,sans-serif;background:#0b0f17;color:#e2e8f0;margin:0;padding:20px}}.card{{max-width:460px;margin:20px auto;background:#131924;border:1px solid #334155;border-radius:14px;padding:20px}}h1{{font-size:18px;margin:0 0 6px;color:#fff}}.meta{{font-size:12px;color:#7dd3fc;margin:0 0 12px}}p,li{{font-size:13px;color:#94a3b8;line-height:1.5}}a{{color:#38bdf8}}input{{width:100%;box-sizing:border-box;padding:12px;border-radius:8px;border:1px solid #475569;background:#090d16;color:#fff;font-family:monospace;font-size:14px;margin:10px 0}}button{{width:100%;padding:12px;border-radius:8px;border:0;background:#38bdf8;color:#090d16;font-weight:700;font-size:14px;cursor:pointer}}.msg{{margin-top:12px;font-size:13px;padding:10px;border-radius:8px;display:none}}</style></head>
<body><div class='card'><h1>Send {label} API Key to Steam Deck</h1>
<div class='meta'>{model_display} &middot; {free_note}</div>
<p>Create your free key on this device (avoiding Steam Deck Gaming Mode's browser):</p>
<ol style='padding-left:18px'><li>{step_one}</li><li>{step_two}</li></ol>
<form id='f'><input type='hidden' name='pin' value='{safe_pin}'><input id='k' name='api_key' type='password' placeholder='Paste {placeholder} {short_label} API key' autocomplete='off' required><button id='b' type='submit'>Verify &amp; Save to Steam Deck</button></form>
<div id='m' class='msg'></div></div>
<script>
document.getElementById('f').addEventListener('submit', async (e) => {{
  e.preventDefault();
  const b = document.getElementById('b'), m = document.getElementById('m'), k = document.getElementById('k').value.trim();
  b.disabled = true; b.textContent = 'Verifying...'; m.style.display = 'none';
  try {{
    const r = await fetch('/save', {{ method: 'POST', headers: {{ 'Content-Type': 'application/json' }}, body: JSON.stringify({{ pin: '{safe_pin}', api_key: k }}) }});
    const d = await r.json();
    m.style.display = 'block';
    if (r.ok && d.ok) {{
      m.style.background = '#064e3b'; m.style.color = '#6ee7b7';
      m.textContent = 'Saved and verified on Steam Deck (' + (d.key_masked || 'Active') + '). You can close this tab.';
    }} else {{
      m.style.background = '#4c0519'; m.style.color = '#fda4af';
      m.textContent = d.error || 'Verification failed.';
    }}
  }} catch (err) {{
    m.style.display = 'block'; m.style.background = '#4c0519'; m.style.color = '#fda4af';
    m.textContent = 'Unable to reach Steam Deck over local Wi-Fi.';
  }} finally {{
    b.disabled = false; b.textContent = 'Verify & Save to Steam Deck';
  }}
}});
</script></body></html>"""

                await self._send_response(writer, 200, "OK", "text/html", page)
                return

            if method == "POST" and parsed.path == "/save":
                try:
                    content_len = int(headers.get("content-length", "0"))
                except ValueError:
                    content_len = 0
                if content_len <= 0 or content_len > 2048:
                    await self._send_response(
                        writer, 413, "Payload Too Large", "application/json", json.dumps({"ok": False, "error": "Invalid request size."})
                    )
                    return
                body_bytes = await asyncio.wait_for(reader.readexactly(content_len), timeout=5.0)
                body_str = body_bytes.decode("utf-8", errors="ignore")
                ctype = headers.get("content-type", "")
                pin_val = q_pin
                key_val = ""
                if "application/json" in ctype:
                    try:
                        payload = json.loads(body_str)
                    except (json.JSONDecodeError, ValueError, TypeError):
                        await self._send_response(
                            writer,
                            400,
                            "Bad Request",
                            "application/json",
                            json.dumps({"ok": False, "error": "Invalid JSON payload."}),
                        )
                        return
                    if isinstance(payload, dict):
                        pin_val = str(payload.get("pin") or pin_val).strip()
                        key_val = str(payload.get("api_key") or "").strip()
                else:
                    form = urllib.parse.parse_qs(body_str)
                    pin_val = (form.get("pin") or [pin_val])[0].strip()
                    key_val = (form.get("api_key") or [""])[0].strip()

                if not self._pin or not hmac.compare_digest(pin_val, self._pin):
                    await self._record_invalid_pin()
                    await self._send_response(
                        writer, 403, "Forbidden", "application/json", json.dumps({"ok": False, "error": "Invalid session PIN."})
                    )
                    return

                res = await self._invoke_save_and_verify(key_val)
                if res.get("ok"):
                    short_label = str(get_provider_spec(self._provider).get("shortLabel") or self._provider)
                    self._last_result = f"{short_label} key saved via Wi-Fi ({res.get('key_masked', 'Active')})."
                    await self._send_response(writer, 200, "OK", "application/json", json.dumps(res))
                    self._schedule_stop()
                else:
                    await self._send_response(writer, 400, "Bad Request", "application/json", json.dumps(res))
                return

            await self._send_response(writer, 404, "Not Found", "text/plain", "Not Found")
        except Exception as exc:
            if self._logger is not None:
                self._logger.error(f"Wi-Fi key receiver error: {exc}")
            try:
                await self._send_response(
                    writer, 500, "Internal Server Error", "application/json", json.dumps({"ok": False, "error": "Internal error"})
                )
            except Exception:
                pass
        finally:
            try:
                writer.close()
            except Exception:
                pass
