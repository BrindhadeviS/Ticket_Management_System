const AI_SERVICE_URL = (process.env.AI_SERVICE_URL || "http://127.0.0.1:8001").replace(/\/+$/, "");
const INTERNAL_SERVICE_KEY = process.env.INTERNAL_SERVICE_KEY || "tms-internal-ai-dev-key-change-me";
const AI_PROXY_TIMEOUT_MS = Number(process.env.AI_PROXY_TIMEOUT_MS || 130000);

export class AIServiceUnavailableError extends Error {
  constructor(errorCode, message) {
    super(message);
    this.status = 503;
    this.errorCode = errorCode;
  }
}

export const forwardChatToAIService = async (payload) => {
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), AI_PROXY_TIMEOUT_MS);

  try {
    const res = await fetch(`${AI_SERVICE_URL}/v1/chat`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Internal-Service-Key": INTERNAL_SERVICE_KEY,
      },
      body: JSON.stringify(payload),
      signal: controller.signal,
    });

    if (res.status === 503) {
      const errBody = await res.json().catch(() => ({}));
      throw new AIServiceUnavailableError(
        "OLLAMA_OFFLINE",
        errBody.detail || "AI reasoning (Ollama) is currently offline.",
      );
    }

    if (!res.ok) {
      const errBody = await res.json().catch(() => ({}));
      throw new AIServiceUnavailableError(
        "AI_SERVICE_UNAVAILABLE",
        errBody.detail || `AI service returned status ${res.status}.`,
      );
    }

    return await res.json();
  } catch (err) {
    if (err instanceof AIServiceUnavailableError) {
      throw err;
    }
    if (err?.name === "AbortError") {
      throw new AIServiceUnavailableError(
        "OLLAMA_OFFLINE",
        "AI request timed out while waiting for Ollama.",
      );
    }
    throw new AIServiceUnavailableError(
      "AI_SERVICE_UNAVAILABLE",
      "Python AI service is currently unavailable.",
    );
  } finally {
    clearTimeout(timeoutId);
  }
};

export const forwardChatStreamToAIService = async (payload, clientRes, clientReq) => {
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), AI_PROXY_TIMEOUT_MS);

  const onClientClose = () => {
    controller.abort();
  };
  clientReq.on("close", onClientClose);

  try {
    const upstreamRes = await fetch(`${AI_SERVICE_URL}/v1/chat/stream`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Internal-Service-Key": INTERNAL_SERVICE_KEY,
      },
      body: JSON.stringify(payload),
      signal: controller.signal,
    });

    if (upstreamRes.status === 503) {
      const errBody = await upstreamRes.json().catch(() => ({}));
      throw new AIServiceUnavailableError(
        "OLLAMA_OFFLINE",
        errBody.detail || "AI reasoning (Ollama) is currently offline.",
      );
    }

    if (!upstreamRes.ok || !upstreamRes.body) {
      const errBody = await upstreamRes.json().catch(() => ({}));
      throw new AIServiceUnavailableError(
        "AI_SERVICE_UNAVAILABLE",
        errBody.detail || `AI service returned status ${upstreamRes.status}.`,
      );
    }

    clientRes.status(200);
    clientRes.setHeader("Content-Type", "text/event-stream; charset=utf-8");
    clientRes.setHeader("Cache-Control", "no-cache, no-transform");
    clientRes.setHeader("Connection", "keep-alive");
    clientRes.setHeader("X-Accel-Buffering", "no");
    if (typeof clientRes.flushHeaders === "function") {
      clientRes.flushHeaders();
    }

    const reader = upstreamRes.body.getReader();
    const decoder = new TextDecoder("utf-8");

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      if (value && !clientRes.writableEnded) {
        clientRes.write(decoder.decode(value, { stream: true }));
      }
    }
    if (!clientRes.writableEnded) {
      clientRes.end();
    }
  } catch (err) {
    if (clientReq.aborted || err?.name === "AbortError") {
      if (!clientRes.headersSent) {
        return;
      }
      if (!clientRes.writableEnded) {
        clientRes.end();
      }
      return;
    }
    if (err instanceof AIServiceUnavailableError) {
      throw err;
    }
    throw new AIServiceUnavailableError(
      "AI_SERVICE_UNAVAILABLE",
      "Python AI service is currently unavailable.",
    );
  } finally {
    clearTimeout(timeoutId);
    clientReq.off("close", onClientClose);
  }
};

export const checkAIServiceHealth = async () => {
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), 5000);

  try {
    const res = await fetch(`${AI_SERVICE_URL}/health`, {
      method: "GET",
      signal: controller.signal,
    });
    if (!res.ok) {
      return { ok: false, status: "degraded" };
    }
    const data = await res.json();
    return { ok: true, ...data };
  } catch (_) {
    return { ok: false, status: "unavailable", ollama_reachable: false };
  } finally {
    clearTimeout(timeoutId);
  }
};
