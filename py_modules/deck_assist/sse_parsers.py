"""Pure SSE and JSON payload parsers for Gemini and OpenAI-compatible responses."""

import json
from typing import Any, Dict, List


def extract_gemini_candidate_text(payload_obj: Dict[str, Any]) -> str:
    """Extract non-thought text chunks from a Gemini candidate payload."""
    candidates = payload_obj.get("candidates") or []
    if not candidates:
        return ""
    resp_parts = candidates[0].get("content", {}).get("parts", [])
    chunks: List[str] = []
    for part in resp_parts:
        if not isinstance(part, dict) or part.get("thought"):
            continue
        txt = part.get("text")
        if txt:
            chunks.append(txt)
    return "".join(chunks)


def flush_gemini_sse_event(
    event_lines: List[str],
    text_parts: List[str],
    state: Dict[str, Any],
) -> None:
    """Consume accumulated Gemini SSE data lines into text_parts and state."""
    if not event_lines:
        return
    data_str = "\n".join(event_lines).strip()
    event_lines.clear()
    if not data_str or data_str == "[DONE]":
        return
    state["saw_event"] = True
    try:
        obj = json.loads(data_str)
    except (json.JSONDecodeError, TypeError, ValueError):
        return
    if not isinstance(obj, dict):
        return
    if "error" in obj and isinstance(obj["error"], dict):
        err_info = obj["error"]
        code = err_info.get("code", 500)
        status = err_info.get("status", "")
        message = err_info.get("message", data_str[:200])
        raise RuntimeError(f"Gemini HTTP {code}: {status} {message}".strip())
    pf = obj.get("promptFeedback")
    if isinstance(pf, dict) and pf.get("blockReason"):
        state["block_reason"] = str(pf.get("blockReason"))
    if obj.get("candidates"):
        state["saw_candidate"] = True
        delta = extract_gemini_candidate_text(obj)
        if delta:
            text_parts.append(delta)


def _extract_content_field(container: Dict[str, Any]) -> str:
    content = container.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            str(part.get("text") or "")
            for part in content
            if isinstance(part, dict)
        )
    return ""


def extract_openai_text(payload_obj: Dict[str, Any]) -> str:
    """Extract text delta or message content from an OpenAI-compatible payload."""
    choices = payload_obj.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        return ""
    choice = choices[0]
    delta = choice.get("delta")
    if isinstance(delta, dict):
        text = _extract_content_field(delta)
        if text:
            return text
    msg = choice.get("message")
    if isinstance(msg, dict):
        text = _extract_content_field(msg)
        if text:
            return text
    legacy_text = choice.get("text")
    return legacy_text if isinstance(legacy_text, str) else ""


def extract_openai_choice_issue(
    payload_obj: Dict[str, Any],
    provider_label: str = "AI provider",
) -> str:
    """Return a concise issue description for inline errors, refusals, or content filters."""
    choices = payload_obj.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        return ""
    choice = choices[0]
    choice_err = choice.get("error")
    if isinstance(choice_err, dict):
        code = choice_err.get("code", 502)
        message = str(choice_err.get("message") or choice_err).strip()[:200]
        return f"{provider_label} HTTP {code}: {message}".strip()
    msg = choice.get("message")
    if isinstance(msg, dict) and isinstance(msg.get("refusal"), str) and msg["refusal"].strip():
        return f"{provider_label} refused response: {msg['refusal'].strip()[:160]}"
    finish = str(choice.get("finish_reason") or "").strip().lower()
    if finish == "content_filter":
        return f"{provider_label} filtered response"
    return ""


def flush_openai_sse_event(
    event_lines: List[str],
    text_parts: List[str],
    state: Dict[str, Any],
    provider_label: str = "AI provider",
) -> None:
    """Consume accumulated OpenAI-compatible SSE data lines into text_parts and state."""
    if not event_lines:
        return
    data_str = "\n".join(event_lines).strip()
    event_lines.clear()
    if not data_str or data_str == "[DONE]":
        return
    state["saw_event"] = True
    try:
        obj = json.loads(data_str)
    except (json.JSONDecodeError, TypeError, ValueError):
        return
    if not isinstance(obj, dict):
        return
    if "error" in obj:
        err_info = obj["error"]
        if isinstance(err_info, dict):
            code = err_info.get("code", 500)
            message = err_info.get("message", data_str[:200])
            raise RuntimeError(f"{provider_label} HTTP {code}: {message}".strip())
        raise RuntimeError(f"{provider_label}: {str(err_info)[:200]}")
    if obj.get("choices"):
        state["saw_candidate"] = True
        choice_issue = extract_openai_choice_issue(obj, provider_label=provider_label)
        if choice_issue:
            if " HTTP " in choice_issue:
                raise RuntimeError(choice_issue)
            state["choice_issue"] = choice_issue
        delta = extract_openai_text(obj)
        if delta:
            text_parts.append(delta)
