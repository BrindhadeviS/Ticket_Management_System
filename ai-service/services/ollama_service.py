import asyncio
import json
from typing import Any, AsyncGenerator
import httpx
from core.config import OLLAMA_BASE_URL, OLLAMA_MODEL, OLLAMA_TIMEOUT_SECONDS

_OLLAMA_SEMAPHORE = asyncio.Semaphore(2)
DEFAULT_NUM_CTX = 8192


class OllamaUnavailableError(Exception):
    """Raised when Ollama is unreachable, times out, or returns invalid output."""


async def warm_up_ollama() -> None:
    """Pre-load the Ollama model in memory on startup so the first user prompt is fast."""
    try:
        payload = {
            "model": OLLAMA_MODEL,
            "messages": [{"role": "user", "content": "ok"}],
            "stream": False,
            "think": False,
            "keep_alive": "30m",
            "options": {"num_predict": 1, "num_ctx": DEFAULT_NUM_CTX},
        }
        async with httpx.AsyncClient(timeout=15.0) as client:
            await client.post(f"{OLLAMA_BASE_URL}/api/chat", json=payload)
    except Exception:
        pass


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


async def ensure_ollama_available() -> None:
    health = await check_ollama_health()
    if not health.get("ollama_reachable"):
        err = health.get("error") or "All connection attempts failed"
        raise OllamaUnavailableError(f"Ollama connection error: {err}")
    if not health.get("model_ready"):
        raise OllamaUnavailableError(
            f"Ollama model '{health.get('model')}' is not available."
        )


async def _post_ollama_chat(payload: dict[str, Any]) -> dict[str, Any]:
    async with _OLLAMA_SEMAPHORE:
        async with httpx.AsyncClient(timeout=OLLAMA_TIMEOUT_SECONDS) as client:
            resp = await client.post(f"{OLLAMA_BASE_URL}/api/chat", json=payload)
            resp.raise_for_status()
            return resp.json()


async def generate_json_chat(
    messages: list[dict[str, str]],
    num_predict: int = 800,
    num_ctx: int = DEFAULT_NUM_CTX,
) -> dict[str, Any]:
    payload = {
        "model": OLLAMA_MODEL,
        "messages": messages,
        "format": "json",
        "stream": False,
        "think": False,
        "keep_alive": "30m",
        "options": {
            "temperature": 0.3,
            "repeat_penalty": 1.15,
            "repeat_last_n": 64,
            "num_predict": num_predict,
            "num_ctx": num_ctx,
        },
    }

    try:
        body = await _post_ollama_chat(payload)
    except httpx.TimeoutException as exc:
        raise OllamaUnavailableError("Ollama inference timed out") from exc
    except httpx.HTTPStatusError as exc:
        err_body = exc.response.text[:500] if exc.response is not None else ""
        status_code = exc.response.status_code if exc.response is not None else "?"
        if status_code == 500 and "repeat limit" in err_body.lower():
            retry_payload = {
                **payload,
                "options": {
                    **payload["options"],
                    "temperature": 0.45,
                    "repeat_penalty": 1.25,
                },
            }
            try:
                body = await _post_ollama_chat(retry_payload)
            except (httpx.TimeoutException, httpx.HTTPError) as retry_exc:
                print(f"[Ollama] HTTP {status_code} retry failed: {err_body}")
                raise OllamaUnavailableError(f"Ollama HTTP {status_code} error: {err_body or retry_exc}") from retry_exc
        else:
            print(f"[Ollama] HTTP {status_code} error body: {err_body}")
            raise OllamaUnavailableError(f"Ollama HTTP {status_code} error: {err_body or exc}") from exc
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


async def stream_text_chat(
    messages: list[dict[str, str]],
    num_predict: int = 700,
    num_ctx: int = DEFAULT_NUM_CTX,
) -> AsyncGenerator[str, None]:
    payload = {
        "model": OLLAMA_MODEL,
        "messages": messages,
        "stream": True,
        "think": False,
        "keep_alive": "30m",
        "options": {
            "temperature": 0.3,
            "repeat_penalty": 1.15,
            "repeat_last_n": 64,
            "num_predict": num_predict,
            "num_ctx": num_ctx,
        },
    }

    async with _OLLAMA_SEMAPHORE:
        try:
            async with httpx.AsyncClient(timeout=OLLAMA_TIMEOUT_SECONDS) as client:
                async with client.stream("POST", f"{OLLAMA_BASE_URL}/api/chat", json=payload) as resp:
                    if resp.status_code == 503:
                        raise OllamaUnavailableError("Ollama is currently unavailable")
                    if resp.status_code >= 400:
                        raw_err = await resp.aread()
                        err_text = raw_err.decode("utf-8", errors="replace")[:500]
                        print(f"[Ollama] Stream HTTP {resp.status_code} error: {err_text}")
                        raise OllamaUnavailableError(
                            f"Ollama HTTP {resp.status_code} error: {err_text}"
                        )
                    resp.raise_for_status()
                    async for line in resp.aiter_lines():
                        if not line:
                            continue
                        try:
                            chunk = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        token = (chunk.get("message") or {}).get("content", "")
                        if token:
                            yield token
                        if chunk.get("done"):
                            break
        except httpx.TimeoutException as exc:
            raise OllamaUnavailableError("Ollama inference timed out") from exc
        except httpx.HTTPStatusError as exc:
            status_code = exc.response.status_code if exc.response is not None else "?"
            raise OllamaUnavailableError(f"Ollama HTTP {status_code} error") from exc
        except httpx.HTTPError as exc:
            raise OllamaUnavailableError(f"Ollama HTTP error: {exc}") from exc
