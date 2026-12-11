import { buildAuthorizedContext, ContextAccessError } from "./ai.context.service.js";
import {
  AIServiceUnavailableError,
  checkAIServiceHealth,
  forwardChatStreamToAIService,
  forwardChatToAIService,
} from "./ai.proxy.service.js";

const VALID_PAGES = new Set([
  "my_dashboard",
  "all_dashboard",
  "ticket_detail",
  "new_ticket",
  "master_data",
  "employees",
  "notifications",
]);

const validateConversationHistory = (rawHistory) => {
  if (rawHistory === undefined || rawHistory === null) return [];
  if (!Array.isArray(rawHistory)) {
    throw new ContextAccessError(400, "conversation_history must be an array.");
  }
  if (rawHistory.length > 8) {
    throw new ContextAccessError(400, "conversation_history cannot exceed 8 messages.");
  }

  return rawHistory.map((item) => {
    if (!item || typeof item !== "object") {
      throw new ContextAccessError(400, "Each conversation_history entry must be an object.");
    }
    if (item.role !== "user" && item.role !== "assistant") {
      throw new ContextAccessError(
        400,
        "conversation_history only permits 'user' and 'assistant' roles.",
      );
    }
    if (typeof item.content !== "string") {
      throw new ContextAccessError(400, "conversation_history content must be a string.");
    }
    const trimmed = item.content.trim();
    if (!trimmed || trimmed.length > 1000) {
      throw new ContextAccessError(
        400,
        "conversation_history content must be between 1 and 1000 characters.",
      );
    }
    return { role: item.role, content: trimmed };
  });
};

const sanitizeInsightContext = (raw) => {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const ticketIds = Array.isArray(raw.ticketIds)
    ? raw.ticketIds
        .filter((id) => typeof id === "string" && /^TKT-\d+$/i.test(id.trim()))
        .map((id) => id.trim().toUpperCase())
        .slice(0, 10)
    : [];
  return {
    type: typeof raw.type === "string" ? raw.type.slice(0, 50) : "trends",
    title: typeof raw.title === "string" ? raw.title.slice(0, 200) : "",
    metric: typeof raw.metric === "string" ? raw.metric.slice(0, 100) : "",
    summary: typeof raw.summary === "string" ? raw.summary.slice(0, 500) : "",
    ticketIds,
  };
};

const validateAndBuildChatPayload = async (req) => {
  const {
    page,
    message,
    conversation_history,
    ticket_id,
    form_state,
    insight_context,
  } = req.body || {};

  if (!VALID_PAGES.has(page)) {
    throw new ContextAccessError(400, "Invalid page context.");
  }

  if (typeof message !== "string" || !message.trim() || message.trim().length > 1000) {
    throw new ContextAccessError(400, "Message must be between 1 and 1000 characters.");
  }

  const validatedHistory = validateConversationHistory(conversation_history);
  const sanitizedInsight = sanitizeInsightContext(insight_context);

  const contextData = await buildAuthorizedContext({
    user: req.user,
    page,
    ticketId: ticket_id || null,
    formState: form_state || null,
    insightContext: sanitizedInsight,
    message: message.trim(),
    conversationHistory: validatedHistory,
  });

  return {
    role: req.user.role,
    page,
    message: message.trim(),
    conversation_history: validatedHistory,
    context_data: contextData,
  };
};

export const postAskAIChat = async (req, res, next) => {
  try {
    const aiPayload = await validateAndBuildChatPayload(req);
    const aiResult = await forwardChatToAIService(aiPayload);

    return res.status(200).json({
      success: true,
      ai_offline: false,
      ...aiResult,
    });
  } catch (err) {
    if (err instanceof ContextAccessError) {
      return res.status(err.status).json({
        success: false,
        message: err.message,
      });
    }
    if (err instanceof AIServiceUnavailableError) {
      return res.status(503).json({
        success: false,
        ai_offline: true,
        error_code: err.errorCode,
        message: err.message,
      });
    }
    return next(err);
  }
};

export const postAskAIChatStream = async (req, res, next) => {
  try {
    const aiPayload = await validateAndBuildChatPayload(req);
    await forwardChatStreamToAIService(aiPayload, res, req);
  } catch (err) {
    if (res.headersSent) {
      if (!res.writableEnded) {
        res.write(
          `data: ${JSON.stringify({
            type: "error",
            ai_offline: err instanceof AIServiceUnavailableError,
            message: err.message || "Streaming error.",
          })}\n\n`,
        );
        res.end();
      }
      return;
    }
    if (err instanceof ContextAccessError) {
      return res.status(err.status).json({
        success: false,
        message: err.message,
      });
    }
    if (err instanceof AIServiceUnavailableError) {
      return res.status(503).json({
        success: false,
        ai_offline: true,
        error_code: err.errorCode,
        message: err.message,
      });
    }
    return next(err);
  }
};

export const getAskAIHealth = async (req, res) => {
  const health = await checkAIServiceHealth();
  if (!health.ok) {
    return res.status(503).json({
      success: false,
      ai_offline: true,
      ...health,
    });
  }
  return res.status(200).json({
    success: true,
    ai_offline: false,
    ...health,
  });
};
