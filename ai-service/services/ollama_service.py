import asyncio
import json
from typing import Any
import httpx
from core.config import OLLAMA_BASE_URL, OLLAMA_MODEL, OLLAMA_TIMEOUT_SECONDS

_OLLAMA_SEMAPHORE = asyncio.Semaphore(1)


class OllamaUnavailableError(Exception):
    """Raised when Ollama is unreachable, times out, or returns invalid output."""


async def check_ollama_health() -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{OLLAMA_BASE_URL}/api/tags")
            resp.raise_for_status()
            data = resp.json()
            models = [m.get("name", "") for m in data.get("models", [])]
            model_ready = any(
                m == OLLAMA_MODEL or m.startswith(f"{OLLAMA_MODEL}:")
                for m in models
            )
            return {
                "ollama_reachable": True,
                "model": OLLAMA_MODEL,
                "model_ready": model_ready,
                "available_models": models,
            }
    except Exception as exc:
        return {
            "ollama_reachable": False,
            "model": OLLAMA_MODEL,
            "model_ready": False,
            "error": str(exc),
        }


async def generate_json_chat(messages: list[dict[str, str]]) -> dict[str, Any]:
    payload = {
        "model": OLLAMA_MODEL,
        "messages": messages,
        "format": "json",
        "stream": False,
        "think": False,
        "keep_alive": "30m",
        "options": {
            "temperature": 0.2,
            "num_predict": 1400,
            "num_ctx": 3072,
        },
    }

    try:
        async with _OLLAMA_SEMAPHORE:
            async with httpx.AsyncClient(timeout=OLLAMA_TIMEOUT_SECONDS) as client:
                resp = await client.post(f"{OLLAMA_BASE_URL}/api/chat", json=payload)
                resp.raise_for_status()
                body = resp.json()
    except httpx.TimeoutException as exc:
        raise OllamaUnavailableError("Ollama inference timed out") from exc
    except httpx.HTTPError as exc:
        raise OllamaUnavailableError(f"Ollama HTTP error: {exc}") from exc

    raw_content = (body.get("message") or {}).get("content", "").strip()
    if not raw_content:
        raise OllamaUnavailableError("Ollama returned empty content")

    cleaned = raw_content
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()

    for candidate in (raw_content, cleaned):
        try:
            parsed = json.loads(candidate)
            return {"insights": parsed} if isinstance(parsed, list) else parsed
        except json.JSONDecodeError:
            pass

    for open_ch, close_ch in (("{", "}"), ("[", "]")):
        start = cleaned.find(open_ch)
        end = cleaned.rfind(close_ch)
        if start != -1 and end > start:
            try:
                parsed = json.loads(cleaned[start : end + 1])
                return {"insights": parsed} if isinstance(parsed, list) else parsed
            except json.JSONDecodeError:
                pass

    print(f"[Ollama] Non-JSON raw_content (len={len(raw_content)}): {raw_content[:250]!r} ... {raw_content[-200:]!r}")
    raise OllamaUnavailableError("Ollama returned non-JSON content")
