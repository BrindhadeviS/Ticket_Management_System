import { Router } from "express";
import { getAskAIHealth, postAskAIChat, postAskAIChatStream } from "./ai.controller.js";

const router = Router();

router.post("/chat", postAskAIChat);
router.post("/chat/stream", postAskAIChatStream);
router.get("/health", getAskAIHealth);

export default router;
