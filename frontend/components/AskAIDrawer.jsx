"use client";

import React, { useState, useEffect, useRef, useCallback, memo } from "react";
import { useApp } from "@/context/AppContext";
import { useHierarchy } from "@/hooks/useHierarchy";
import { sendAskAIChatStream } from "@/lib/api";
import ReactMarkdown from "react-markdown";
import {
  Sparkles,
  X,
  ArrowUp,
  Square,
  Loader2,
  RotateCcw,
  ArrowUpRight,
  WifiOff,
  AlertCircle,
  CheckCircle2,
  Paperclip,
} from "lucide-react";

const STARTER_SUGGESTIONS = [
  "Summarize my ticket activity",
  "Show high-priority tickets",
  "Which tickets need attention?",
];

function decodeHtmlEntities(str) {
  const named = {
    "&amp;": "&",
    "&lt;": "<",
    "&gt;": ">",
    "&quot;": '"',
    "&#39;": "'",
    "&apos;": "'",
    "&nbsp;": " ",
  };
  let out = String(str || "");
  for (let pass = 0; pass < 2; pass += 1) {
    out = out
      .replace(/&#x([0-9a-fA-F]+);/g, (_, hex) => String.fromCodePoint(parseInt(hex, 16)))
      .replace(/&#(\d+);/g, (_, dec) => String.fromCodePoint(parseInt(dec, 10)))
      .replace(/&(amp|lt|gt|quot|apos|nbsp|#39);/g, (m) => named[m] || m);
  }
  return out;
}

function stabilizeStreamingMarkdown(text, isStreaming) {
  if (!text) return "";
  let out = decodeHtmlEntities(String(text))
    .replace(/\r\n/g, "\n")
    .replace(/\\([*_#])/g, "$1")
    .replace(/^\s*#{1,6}\s*$/gm, "")
    .replace(/\s+#+\s*$/gm, "")
    .replace(/`?\bcurrent_7d\b`?/g, "current 7-day period")
    .replace(/`?\bprevious_7d\b`?/g, "previous 7-day period")
    .replace(/`?\bstage_wait_duration\b`?/g, "wait duration")
    .replace(/`?\btotal_age_duration\b`?/g, "total age")
    .replace(/\s*\(?\bcreator_dept\s+is\s+(?:null|None)\)?/gi, "")
    .replace(/(\bTKT-\d+)(?=TKT-\d+\b)/g, "$1, ")
    .replace(/\*\*([A-Za-z][^*\n:]{0,40})\*\*:(?=[A-Za-z0-9])/g, "**$1:** ")
    .replace(/([^\n#])\s*(#{1,4}\s+)/g, "$1\n\n$2")
    .replace(/^[ \t]*\*\s+/gm, "- ")
    .replace(/^(#{1,4}\s+[^\n]+)\n([^\n#\-*\d])/gm, "$1\n\n$2")
    .replace(/([^\n])\n(\*\*[A-Za-z][^*\n]{0,45}:\*\*)/g, "$1\n\n$2")
    .replace(/\n{3,}/g, "\n\n");

  const seenIntros = [];
  out = out
    .split("\n")
    .map((ln) => {
      if (/^[ \t]*-\s+/.test(ln)) {
        const mUnder = ln.match(/\s*\(under\s+([^()\n]+?)\)\s*$/i);
        if (mUnder && seenIntros.some((intro) => intro.includes(mUnder[1].trim().toLowerCase()))) {
          return ln.slice(0, mUnder.index).replace(/\s+$/, "");
        }
      } else if (ln.trim()) {
        seenIntros.push(ln.toLowerCase());
      }
      return ln;
    })
    .join("\n");

  if (!isStreaming) return out;
  const boldMatches = out.match(/\*\*/g);
  if (boldMatches && boldMatches.length % 2 === 1) {
    out = `${out}**`;
  }
  return out;
}

function splitMarkdownSegments(text) {
  const lines = String(text || "").split("\n");
  const segments = [];
  let textBuf = [];
  let tableBuf = [];

  const flushText = () => {
    if (textBuf.length > 0) {
      segments.push({ type: "md", value: textBuf.join("\n") });
      textBuf = [];
    }
  };

  const flushTable = () => {
    if (tableBuf.length > 0) {
      const parsedRows = tableBuf
        .map((row) =>
          row
            .trim()
            .replace(/^\|/, "")
            .replace(/\|$/, "")
            .split("|")
            .map((c) => c.trim())
        )
        .filter((cells) => cells.length >= 2 && !cells.every((c) => /^:?-{2,}:?$/.test(c)));
      if (parsedRows.length >= 2) {
        segments.push({ type: "table", headers: parsedRows[0], rows: parsedRows.slice(1) });
      } else {
        segments.push({ type: "md", value: tableBuf.join("\n") });
      }
      tableBuf = [];
    }
  };

  for (const line of lines) {
    const isTableLine = /^\s*\|.*\|\s*$/.test(line);
    if (isTableLine) {
      flushText();
      tableBuf.push(line);
    } else {
      flushTable();
      textBuf.push(line);
    }
  }
  flushTable();
  flushText();
  return segments;
}

const MD_COMPONENTS = {
  p: ({ children }) => <p className="mb-2 last:mb-0">{children}</p>,
  h1: ({ children }) => (
    <h1 className="text-sm font-bold mb-1.5 mt-2 first:mt-0 text-[#2B2447]">{children}</h1>
  ),
  h2: ({ children }) => (
    <h2 className="text-[13px] font-bold mb-1 mt-2 first:mt-0 text-[#2B2447]">{children}</h2>
  ),
  h3: ({ children }) => (
    <h3 className="text-xs font-bold mb-1 mt-1.5 first:mt-0 text-[#2B2447]">{children}</h3>
  ),
  ul: ({ children }) => <ul className="list-disc pl-4 my-1.5 space-y-1">{children}</ul>,
  ol: ({ children }) => <ol className="list-decimal pl-4 my-1.5 space-y-1">{children}</ol>,
  li: ({ children }) => <li className="my-0">{children}</li>,
  hr: () => <hr className="my-3 border-[#dcd3f5]" />,
  strong: ({ children }) => <strong className="font-semibold text-[#2B2447]">{children}</strong>,
  code: ({ children }) => (
    <code className="rounded bg-white px-1 py-0.5 font-mono text-[11px] text-[#2B2447] border border-[#e6e1f1]">
      {children}
    </code>
  ),
};

const MarkdownContent = memo(function MarkdownContent({ content, isStreaming }) {
  const displayContent = stabilizeStreamingMarkdown(content, isStreaming);
  const segments = splitMarkdownSegments(displayContent);

  return (
    <div className="text-[13px] leading-relaxed text-[#2B2447] space-y-2">
      {segments.map((seg, idx) =>
        seg.type === "table" ? (
          <div
            key={`tbl_${idx}`}
            className="overflow-x-auto rounded-lg border border-[#dcd3f5] bg-white my-1.5"
          >
            <table className="w-full border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-[#e6e1f1] bg-[#f6f4fc]">
                  {seg.headers.map((h, hIdx) => (
                    <th key={hIdx} className="px-2.5 py-1.5 font-semibold text-[#2B2447]">
                      <ReactMarkdown components={{ p: ({ children }) => <>{children}</>, strong: MD_COMPONENTS.strong, code: MD_COMPONENTS.code }}>
                        {h}
                      </ReactMarkdown>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {seg.rows.map((cells, rIdx) => (
                  <tr key={rIdx} className="border-b border-[#f0ecf8] last:border-b-0">
                    {cells.map((cell, cIdx) => (
                      <td
                        key={cIdx}
                        className={`px-2.5 py-1.5 ${
                          cIdx === 0 ? "font-semibold text-[#2B2447] whitespace-nowrap" : "text-[#483f65]"
                        }`}
                      >
                        <ReactMarkdown components={{ p: ({ children }) => <>{children}</>, strong: MD_COMPONENTS.strong, code: MD_COMPONENTS.code }}>
                          {cell}
                        </ReactMarkdown>
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <ReactMarkdown key={`md_${idx}`} components={MD_COMPONENTS}>
            {seg.value}
          </ReactMarkdown>
        )
      )}
    </div>
  );
});

export default function AskAIDrawer() {
  const {
    me,
    draft,
    setDraft,
    view,
    setView,
    showToast,
    submitTicket,
    validateDraftForm,
    newTicketSubmitting,
    newTicketErrors,
    setNewTicketErrors,
    askAiOpen,
    askAiContext,
    setAskAiContext,
    askAiMessages,
    setAskAiMessages,
    askAiPendingPrompt,
    setAskAiPendingPrompt,
    setPendingWorkflowDraft,
    closeAskAi,
    resetAskAiConversation,
  } = useApp();

  const { categories, subCategories, items } = useHierarchy();

  const [input, setInput] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [streaming, setStreaming] = useState(false);
  const [lastFailedPrompt, setLastFailedPrompt] = useState(null);
  const [attachmentEnabled, setAttachmentEnabled] = useState(false);
  const [draftAttachment, setDraftAttachment] = useState(null);
  const [draftAttachmentError, setDraftAttachmentError] = useState(null);

  const scrollContainerRef = useRef(null);
  const isNearBottomRef = useRef(true);
  const inputRef = useRef(null);
  const fileInputRef = useRef(null);
  const abortControllerRef = useRef(null);
  const inFlightRef = useRef(false);
  const typingQueueRef = useRef("");
  const streamTargetIdRef = useRef(null);
  const streamDoneDataRef = useRef(null);
  const rafIdRef = useRef(null);

  const isBusy = submitting || streaming;

  const buildDraftFromPatch = useCallback(
    (patch) => {
      if (!patch) return null;
      const matchedCatObj = categories.find(
        (c) =>
          Number(c.category_id) === Number(patch.category_id) ||
          (patch.category_name &&
            c.name.trim().toLowerCase() === patch.category_name.trim().toLowerCase())
      );
      const selectedCatId = matchedCatObj ? Number(matchedCatObj.category_id) : undefined;
      const draftSubOptions = selectedCatId
        ? subCategories.filter((sc) => Number(sc.category_id) === selectedCatId)
        : [];
      const matchedSubObj = draftSubOptions.find(
        (sc) =>
          Number(sc.sub_category_id) === Number(patch.sub_category_id) ||
          (patch.sub_category_name &&
            sc.name.trim().toLowerCase() === patch.sub_category_name.trim().toLowerCase())
      );
      const selectedSubId = matchedSubObj ? Number(matchedSubObj.sub_category_id) : undefined;
      const draftItemOptions = selectedSubId
        ? items.filter((it) => Number(it.sub_category_id) === selectedSubId)
        : [];
      const matchedItemObj = draftItemOptions.find(
        (it) =>
          Number(it.item_id) === Number(patch.item_id) ||
          (patch.item_name &&
            it.name.trim().toLowerCase() === patch.item_name.trim().toLowerCase())
      );
      const selectedItemId = matchedItemObj ? Number(matchedItemObj.item_id) : undefined;

      return {
        cat: matchedCatObj?.name || patch.category_name || "",
        catId: selectedCatId,
        sub: matchedSubObj?.name || patch.sub_category_name || "",
        subId: selectedSubId,
        item: matchedItemObj?.name || patch.item_name || "",
        itemId: selectedItemId,
        pr: patch.priority || "Medium",
        title: patch.title || "",
        desc: patch.description || "",
      };
    },
    [categories, subCategories, items]
  );

  const handleAttachmentChange = useCallback(
    (e) => {
      const selectedFiles = Array.from(e.target.files || []);
      if (!selectedFiles.length) return;
      const file = selectedFiles[0];
      const allowedTypes = ["image/jpeg", "image/png", "application/pdf"];
      const allowedExtensions = [".jpg", ".jpeg", ".png", ".pdf"];
      const dotIdx = file.name.lastIndexOf(".");
      const ext = dotIdx >= 0 ? file.name.slice(dotIdx).toLowerCase() : "";

      let errText = null;
      if (!allowedTypes.includes(file.type) || !allowedExtensions.includes(ext)) {
        errText = "Only JPG, PNG, or PDF files are allowed (max 5 MB).";
      } else if (file.size > 5 * 1024 * 1024) {
        errText = "File must be 5 MB or smaller.";
      } else if (file.size === 0) {
        errText = "This file is empty (0 KB). Please choose a valid file.";
      }

      if (errText) {
        setDraftAttachmentError(errText);
        setAskAiMessages((prev) => [
          ...prev,
          {
            id: `a_att_err_${Date.now()}`,
            role: "assistant",
            content: `Attachment could not be added: **${errText}**`,
            isStreaming: false,
            follow_up_questions: [],
            scope_choices: [],
          },
        ]);
        e.target.value = "";
        return;
      }
      setDraftAttachmentError(null);
      setDraftAttachment(file);
      e.target.value = "";
    },
    [setAskAiMessages]
  );

  const finalizeStreamedMessage = useCallback(
    (targetId, data) => {
      streamTargetIdRef.current = null;
      streamDoneDataRef.current = null;
      inFlightRef.current = false;
      abortControllerRef.current = null;
      setSubmitting(false);
      setStreaming(false);

      let resolvedDraftPatch = null;
      setAskAiMessages((prev) => {
        const prevDraftMsg = [...prev]
          .reverse()
          .find(
            (item) =>
              item.role === "assistant" &&
              item.draft_patch &&
              !item.draft_patch.__submittedTicketId &&
              !item.draft_patch.__cancelled
          );
        const mergedDraftPatch = data?.draft_patch
          ? {
              ...(prevDraftMsg?.draft_patch || {}),
              ...Object.fromEntries(
                Object.entries(data.draft_patch).filter(([, v]) => v !== null && v !== undefined)
              ),
            }
          : null;
        resolvedDraftPatch = mergedDraftPatch;

        return prev.map((m) => {
          if (m.id !== targetId) return m;
          const finalContent =
            typeof data?.reply === "string" && data.reply.trim()
              ? data.reply
              : m.content || "No response returned.";
          return {
            ...m,
            content: finalContent,
            isStreaming: false,
            needs_more_info: Boolean(data?.needs_more_info),
            scope_choices: Array.isArray(data?.scope_choices) ? data.scope_choices : [],
            follow_up_questions: Array.isArray(data?.follow_up_questions)
              ? data.follow_up_questions
              : [],
            draft_patch: mergedDraftPatch,
            workflow_draft: data?.workflow_draft || null,
          };
        });
      });

      if (resolvedDraftPatch && !resolvedDraftPatch.__submittedTicketId) {
        const synced = buildDraftFromPatch(resolvedDraftPatch);
        if (synced) {
          setDraft((prev) => ({
            ...prev,
            cat: synced.cat || prev.cat,
            catId: synced.catId ?? prev.catId,
            sub: synced.sub || prev.sub,
            subId: synced.subId ?? prev.subId,
            item: synced.item || prev.item,
            itemId: synced.itemId ?? prev.itemId,
            pr: synced.pr || prev.pr || "Medium",
            title: synced.title || prev.title,
            desc: synced.desc || prev.desc,
          }));
          setNewTicketErrors({});
        }
      }
    },
    [setAskAiMessages, buildDraftFromPatch, setDraft, setNewTicketErrors]
  );

  const runTypingFrame = useCallback(() => {
    rafIdRef.current = null;
    const targetId = streamTargetIdRef.current;
    if (!targetId) return;

    const queue = typingQueueRef.current;
    if (queue.length > 0) {
      const stepSize = queue.length > 180 ? 4 : queue.length > 80 ? 2 : 1;
      const nextChars = queue.slice(0, stepSize);
      typingQueueRef.current = queue.slice(stepSize);

      setAskAiMessages((prev) =>
        prev.map((m) =>
          m.id === targetId ? { ...m, content: `${m.content || ""}${nextChars}` } : m
        )
      );

      rafIdRef.current = requestAnimationFrame(runTypingFrame);
      return;
    }

    if (streamDoneDataRef.current !== null) {
      finalizeStreamedMessage(targetId, streamDoneDataRef.current);
    }
  }, [finalizeStreamedMessage, setAskAiMessages]);

  const scheduleTypingLoop = useCallback(() => {
    if (rafIdRef.current === null) {
      rafIdRef.current = requestAnimationFrame(runTypingFrame);
    }
  }, [runTypingFrame]);

  useEffect(() => {
    if (!askAiOpen) return;
    isNearBottomRef.current = true;
    const scrollToLatest = () => {
      const el = scrollContainerRef.current;
      if (el) {
        el.scrollTop = el.scrollHeight;
      }
    };
    const rafId = requestAnimationFrame(scrollToLatest);
    const timerId = setTimeout(() => {
      scrollToLatest();
      inputRef.current?.focus();
    }, 60);
    return () => {
      cancelAnimationFrame(rafId);
      clearTimeout(timerId);
    };
  }, [askAiOpen]);

  const handleScroll = useCallback(() => {
    const el = scrollContainerRef.current;
    if (!el) return;
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    isNearBottomRef.current = distanceFromBottom < 80;
  }, []);

  useEffect(() => {
    const el = scrollContainerRef.current;
    if (!el || !isNearBottomRef.current) return;
    el.scrollTop = el.scrollHeight;
  }, [askAiMessages, submitting, streaming]);

  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 120)}px`;
  }, [input]);

  const stopGeneration = useCallback(() => {
    if (rafIdRef.current !== null) {
      cancelAnimationFrame(rafIdRef.current);
      rafIdRef.current = null;
    }
    typingQueueRef.current = "";
    streamDoneDataRef.current = null;
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }
    streamTargetIdRef.current = null;
    inFlightRef.current = false;
    setSubmitting(false);
    setStreaming(false);
    setAskAiMessages((prev) =>
      prev.map((m) => (m.isStreaming ? { ...m, isStreaming: false, isStopped: true } : m))
    );
  }, [setAskAiMessages]);

  const handleResetChat = useCallback(() => {
    stopGeneration();
    setLastFailedPrompt(null);
    setAttachmentEnabled(false);
    setDraftAttachment(null);
    setDraftAttachmentError(null);
    isNearBottomRef.current = true;
    resetAskAiConversation();
  }, [stopGeneration, resetAskAiConversation]);

  const sendMessage = useCallback(
    async (rawText) => {
      const text = String(rawText || "").trim();
      if (!text || inFlightRef.current || !me) return;

      const latestDraftMsg = [...askAiMessages]
        .reverse()
        .find(
          (m) =>
            m.role === "assistant" &&
            m.draft_patch &&
            !m.draft_patch.__submittedTicketId &&
            !m.draft_patch.__cancelled
        );
      const latestAssistantMsg = [...askAiMessages]
        .reverse()
        .find((m) => m.role === "assistant");
      const isAwaitingCancelConfirm =
        Boolean(latestDraftMsg?.draft_patch) &&
        /\bare\s+you\s+sure\s+you\s+want\s+to\s+delete\s+this\s+ticket\s+draft\b/i.test(
          latestAssistantMsg?.content || ""
        );
      const isAwaitingClarificationOrSwitch =
        isAwaitingCancelConfirm ||
        Boolean(latestAssistantMsg?.needs_more_info) ||
        /\b(?:are\s+you\s+sure\s+you\s+want\s+to\s+switch|proceed\s+with\s+the\s+requested|keep\s+(?:the\s+)?existing|could\s+you\s+share\s+(?:a\s+few\s+)?more\s+details|before\s+updating\s+the\s+description)\b/i.test(
          latestAssistantMsg?.content || ""
        );
      const hasPendingNewTicketDraft =
        Boolean(latestDraftMsg?.draft_patch) &&
        !isAwaitingClarificationOrSwitch;

      // Handle Yes / No reply to "Are you sure you want to delete this ticket draft?"
      if (isAwaitingCancelConfirm) {
        const isConfirmDelete =
          /^(?:yes|yeah|yep|yup|confirm|confirmed|delete(?:\s+it)?|cancel(?:\s+it)?|discard(?:\s+it)?|ok|okay|sure)[.!]*$/i.test(
            text
          );
        const isDeclineDelete =
          /^(?:no|nope|nah|keep(?:\s+it)?|don'?t\s+(?:delete|cancel)|preserve(?:\s+it)?)[.!]*$/i.test(
            text
          );
        if (isConfirmDelete || isDeclineDelete) {
          const userMsgId = `u_${Date.now()}`;
          setInput("");
          if (isConfirmDelete) {
            setDraftAttachment(null);
            setAttachmentEnabled(false);
            setDraftAttachmentError(null);
            if (fileInputRef.current) fileInputRef.current.value = "";
            setDraft((prev) => ({
              ...prev,
              cat: "",
              catId: "",
              sub: "",
              subId: "",
              item: "",
              itemId: "",
              pr: "Medium",
              title: "",
              desc: "",
            }));
            setNewTicketErrors({});
            setAskAiMessages((prev) => [
              ...prev.map((m) =>
                m.draft_patch && !m.draft_patch.__submittedTicketId
                  ? { ...m, draft_patch: { ...m.draft_patch, __cancelled: true } }
                  : m
              ),
              { id: userMsgId, role: "user", content: text },
              {
                id: `a_cancel_${Date.now()}`,
                role: "assistant",
                content: "Ticket draft has been cancelled and discarded.",
                isStreaming: false,
                follow_up_questions: ["Create a ticket for keyboard", "Show all categories"],
                scope_choices: [],
              },
            ]);
          } else {
            const p = latestDraftMsg.draft_patch || {};
            const restoredReply =
              `Kept your existing ticket draft.\n\n**Suggested Ticket Draft**\n\n` +
              `**Title:** ${p.title || draft?.title || ""}\n\n` +
              `**Category:** ${p.category_name || draft?.cat || ""}\n\n` +
              `**Subcategory:** ${p.sub_category_name || draft?.sub || ""}\n\n` +
              `**Item:** ${p.item_name || draft?.item || ""}\n\n` +
              `**Priority:** ${p.priority || draft?.pr || "Medium"}\n\n` +
              `**Description:** ${p.description || draft?.desc || ""}\n\n` +
              `Can I submit this ticket now, or would you like to change any field or add an attachment?`;
            setAskAiMessages((prev) => [
              ...prev,
              { id: userMsgId, role: "user", content: text },
              {
                id: `a_keep_draft_${Date.now()}`,
                role: "assistant",
                content: restoredReply,
                isStreaming: false,
                draft_patch: latestDraftMsg.draft_patch,
                follow_up_questions: ["Change priority to High", "Change priority to Low"],
                scope_choices: [],
              },
            ]);
          }
          return;
        }
      }

      // Intercept cancel / discard / don't want intent while a ticket draft is pending
      const isCancelDraftIntent =
        Boolean(latestDraftMsg?.draft_patch) &&
        !isAwaitingCancelConfirm &&
        (/\b(?:cancel|delete|discard|drop|abort|withdraw|remove)\s+(?:the\s+|this\s+|my\s+)?(?:ticket|draft|form|it)\b/i.test(
          text
        ) ||
          /^(?:cancel|discard|never\s*mind|forget\s+it)[.!]*$/i.test(text) ||
          /\b(?:don'?t|do\s+not|no\s+longer)\s+(?:want|need)\s+(?:this\s+|the\s+|to\s+(?:create|submit)\s+(?:this\s+|the\s+)?)?(?:ticket|draft|it)\b/i.test(
            text
          ));

      if (isCancelDraftIntent) {
        const userMsgId = `u_${Date.now()}`;
        setInput("");
        setAskAiMessages((prev) => [
          ...prev,
          { id: userMsgId, role: "user", content: text },
          {
            id: `a_cancel_confirm_${Date.now()}`,
            role: "assistant",
            content: "Are you sure you want to delete this ticket draft?",
            isStreaming: false,
            needs_more_info: true,
            follow_up_questions: [],
            scope_choices: ["Yes", "No"],
          },
        ]);
        return;
      }
      const isLatestAssistantAwaitingSubmit =
        hasPendingNewTicketDraft &&
        (latestAssistantMsg?.id === latestDraftMsg?.id ||
          /\b(?:can\s+i\s+submit|would\s+you\s+like\s+(?:me\s+)?to\s+submit|ready\s+to\s+submit)\b/i.test(
            latestAssistantMsg?.content || ""
          ));
      const isBareApproval =
        /^(?:yes|yeah|yep|yup|ok|okay|sure|please|go\s+ahead|approve|approved|confirm|confirmed)(?:\s+(?:please|it|now))?[.!]*$/i.test(
          text
        );
      const isExplicitSubmit =
        /^(?:(?:yes|yeah|yep|yup|ok|okay|sure|please|go\s+ahead)\s+)?(?:submit|send)(?:\s+(?:the\s+|this\s+|my\s+)?(?:ticket|draft|form|it))?(?:\s+(?:now|please))?[.!]*$/i.test(
          text
        );
      const isSubmitApproval =
        (isLatestAssistantAwaitingSubmit && (isBareApproval || isExplicitSubmit)) ||
        (hasPendingNewTicketDraft && isExplicitSubmit);

      if (isSubmitApproval) {
        if (newTicketSubmitting) return;
        const userMsgId = `u_${Date.now()}`;
        setAskAiMessages((prev) => [
          ...prev,
          { id: userMsgId, role: "user", content: text },
        ]);
        setInput("");
        const patchDraft = buildDraftFromPatch(latestDraftMsg.draft_patch);
        const draftOverride =
          view === "new" && draft?.cat && draft?.title
            ? {
                ...patchDraft,
                ...draft,
              }
            : patchDraft;
        const ok = await submitTicket(
          draftAttachment,
          new Date().toLocaleDateString("en-CA"),
          { categories, subCategories, items },
          draftOverride
        );
        if (ok) {
          setDraftAttachment(null);
          setAttachmentEnabled(false);
          setDraftAttachmentError(null);
          if (fileInputRef.current) fileInputRef.current.value = "";
        } else {
          const { errors } = validateDraftForm({ categories, subCategories, items }, draftOverride);
          const errMessages = Object.values(errors || {}).filter(Boolean);
          setAskAiMessages((prev) => [
            ...prev,
            {
              id: `a_err_${Date.now()}`,
              role: "assistant",
              content:
                errMessages.length > 0
                  ? `I could not submit the ticket yet because some fields need attention:\n\n${errMessages
                      .map((e) => `- ${e}`)
                      .join("\n")}`
                  : "I could not submit the ticket yet. Please check the required fields and try again.",
              isStreaming: false,
              follow_up_questions: [],
              scope_choices: [],
            },
          ]);
        }
        return;
      }

      inFlightRef.current = true;
      isNearBottomRef.current = true;
      setLastFailedPrompt(null);

      const userMsgId = `u_${Date.now()}`;
      const assistantMsgId = `a_${Date.now() + 1}`;
      typingQueueRef.current = "";
      streamDoneDataRef.current = null;
      streamTargetIdRef.current = assistantMsgId;

      const historyPayload = askAiMessages
        .filter((m) => m.role === "user" || (m.role === "assistant" && !m.isError && m.content))
        .slice(-8)
        .map((m) => ({
          role: m.role,
          content: String(m.content || "").slice(0, 1000),
        }));

      setAskAiMessages((prev) => [
        ...prev,
        { id: userMsgId, role: "user", content: text },
        { id: assistantMsgId, role: "assistant", content: "", isStreaming: true },
      ]);
      setInput("");
      setSubmitting(true);
      setStreaming(false);

      const controller = new AbortController();
      abortControllerRef.current = controller;
      let receivedFirstChunk = false;

      const isExplainPrompt = /^Explain(?:\s+the)?\s+.+\s+insight(?:\s+in\s+detail)?\.?$/i.test(text);
      const isInsightFollowUp =
        Boolean(askAiContext.insightContext) &&
        /^(?:what\s+about|how\s+about|why\s+(?:are|is)|which\s+ones?|tell\s+me\s+more|and\s+(?:for|about)|only\b)/i.test(
          text
        ) &&
        !/\b(?:count|breakdown|by\s+priority|by\s+status|by\s+category|by\s+department)\b/i.test(text);

      const effectiveInsightCtx =
        isExplainPrompt || isInsightFollowUp ? askAiContext.insightContext || null : null;

      const isGeneralFilterOrAggQuery =
        /\b(?:all\s+(?:the\s+|my\s+)?tickets|my\s+tickets|dashboard|overview|statistics|stats|breakdown|by\s+(?:priority|status|category|categories|department|departments|dept|depts)|(?:critical|high|medium|low)[\s-]*priority\b.*\btickets?|(?:show|list|find|get|display|give\s+me)\b.*\btickets?|waiting\s+(?:for\s+)?approval|approval\s+(?:trends?|patterns?)|which\s+employees?\b)/i.test(
          text
        );
      const isTicketRefOrFollowUp =
        /\bTKT-\d+\b/i.test(text) ||
        (!isGeneralFilterOrAggQuery &&
          (/\b(?:it|its|that\s+ticket|this\s+ticket|same\s+ticket|current\s+status|pending\s+action|priority|how\s+long|current\s+stage|stage\s+wait)\b/i.test(
            text
          ) ||
            askAiContext.page === "ticket_detail"));
      const effectiveTicketId = isTicketRefOrFollowUp ? askAiContext.ticketId || null : null;

      if (!effectiveInsightCtx || !effectiveTicketId) {
        setAskAiContext((prev) => ({
          ...prev,
          insightContext: effectiveInsightCtx,
          ticketId: effectiveTicketId,
        }));
      }

      await sendAskAIChatStream({
        page: askAiContext.page || "my_dashboard",
        message: text.slice(0, 1000),
        conversation_history: historyPayload,
        ticket_id: effectiveTicketId,
        form_state:
          !isExplainPrompt && (askAiContext.page === "new_ticket" || latestDraftMsg?.draft_patch)
            ? (() => {
                const activeDraft = latestDraftMsg?.draft_patch
                  ? buildDraftFromPatch(latestDraftMsg.draft_patch)
                  : null;
                return {
                  cat: activeDraft?.cat || draft?.cat || "",
                  sub: activeDraft?.sub || draft?.sub || "",
                  item: activeDraft?.item || draft?.item || "",
                  priority: activeDraft?.pr || draft?.pr || "Medium",
                  title: activeDraft?.title || draft?.title || "",
                  desc: activeDraft?.desc || draft?.desc || "",
                };
              })()
            : null,
        insight_context: effectiveInsightCtx,
        signal: controller.signal,
        onDelta: (chunk) => {
          if (!chunk) return;
          if (!receivedFirstChunk) {
            receivedFirstChunk = true;
            setSubmitting(false);
            setStreaming(true);
            const firstChar = chunk.slice(0, 1);
            const rest = chunk.slice(1);
            if (rest) {
              typingQueueRef.current += rest;
            }
            setAskAiMessages((prev) =>
              prev.map((m) =>
                m.id === assistantMsgId ? { ...m, content: `${m.content || ""}${firstChar}` } : m
              )
            );
            if (typingQueueRef.current.length > 0) {
              scheduleTypingLoop();
            }
            return;
          }
          typingQueueRef.current += chunk;
          scheduleTypingLoop();
        },
        onDone: (data) => {
          if (typingQueueRef.current.length === 0 && rafIdRef.current === null) {
            finalizeStreamedMessage(assistantMsgId, data || {});
          } else {
            streamDoneDataRef.current = data || {};
            scheduleTypingLoop();
          }
        },
        onError: (err) => {
          if (rafIdRef.current !== null) {
            cancelAnimationFrame(rafIdRef.current);
            rafIdRef.current = null;
          }
          typingQueueRef.current = "";
          streamDoneDataRef.current = null;
          streamTargetIdRef.current = null;
          inFlightRef.current = false;
          abortControllerRef.current = null;
          setSubmitting(false);
          setStreaming(false);
          setLastFailedPrompt(text);

          setAskAiMessages((prev) =>
            prev.map((m) => {
              if (m.id !== assistantMsgId) return m;
              const partial = m.content ? `${m.content}\n\n` : "";
              return {
                ...m,
                content: `${partial}${err?.message || "Unable to get a response from Ask AI."}`,
                isStreaming: false,
                isError: !m.content,
                isOffline: Boolean(err?.ai_offline),
              };
            })
          );
        },
      });
    },
    [
      me,
      askAiMessages,
      askAiContext,
      setAskAiMessages,
      scheduleTypingLoop,
      finalizeStreamedMessage,
      buildDraftFromPatch,
      submitTicket,
      validateDraftForm,
      draftAttachment,
      categories,
      subCategories,
      items,
      newTicketSubmitting,
      draft,
      view,
    ]
  );

  useEffect(() => {
    if (askAiOpen && askAiPendingPrompt) {
      if (inFlightRef.current) {
        stopGeneration();
      }
      const promptToRun = askAiPendingPrompt;
      setAskAiPendingPrompt(null);
      sendMessage(promptToRun);
    }
  }, [askAiOpen, askAiPendingPrompt, setAskAiPendingPrompt, sendMessage, stopGeneration]);

  if (!askAiOpen || !me) return null;

  const canSend = Boolean(input.trim()) && !isBusy;

  const isNewTicketPage = askAiContext.page === "new_ticket";

  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      {/* Backdrop */}
      <div
        className={`fixed inset-0 ${
          isNewTicketPage ? "bg-[#2B2447]/20" : "bg-[#2B2447]/30 backdrop-blur-[1px]"
        }`}
        onClick={closeAskAi}
        aria-hidden="true"
      />

      {/* Drawer Panel */}
      <aside
        aria-label="Ask AI"
        className="relative z-10 flex h-full w-full max-w-[460px] flex-col border-l bg-white shadow-2xl"
        style={{
          borderColor: "#e6e1f1",
          color: "#2B2447",
        }}
      >
        {/* Minimal Lavender Header */}
        <header
          className="flex flex-none items-center justify-between border-b px-4 py-3"
          style={{
            backgroundColor: "#f6f4fc",
            borderColor: "#e6e1f1",
          }}
        >
          <div className="flex items-center gap-2.5">
            <div
              className="flex h-8 w-8 items-center justify-center rounded-xl"
              style={{ backgroundColor: "#2B2447", color: "#ffffff" }}
            >
              <Sparkles size={15} />
            </div>
            <h2 className="text-sm font-bold tracking-tight text-[#2B2447]">Ask AI</h2>
          </div>

          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={handleResetChat}
              disabled={askAiMessages.length === 0 && !isBusy}
              title="New Chat"
              aria-label="Start new chat"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg border transition-colors cursor-pointer hover:bg-[#eeeafb] disabled:opacity-40 disabled:cursor-not-allowed"
              style={{
                backgroundColor: "#ffffff",
                borderColor: "#dcd3f5",
                color: "#2B2447",
              }}
            >
              <RotateCcw size={14} />
            </button>

            <button
              type="button"
              onClick={closeAskAi}
              title="Close (Esc)"
              aria-label="Close Ask AI"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg border transition-colors cursor-pointer hover:bg-[#eeeafb]"
              style={{
                backgroundColor: "#ffffff",
                borderColor: "#dcd3f5",
                color: "#2B2447",
              }}
            >
              <X size={15} />
            </button>
          </div>
        </header>

        {/* Scrollable Conversation Area */}
        <div
          ref={scrollContainerRef}
          onScroll={handleScroll}
          className="flex-1 overflow-y-auto px-4 py-4 space-y-4 bg-white"
        >
          {askAiMessages.length === 0 ? (
            <div className="flex flex-col justify-center h-full max-w-sm mx-auto space-y-4 py-6">
              <div
                className="rounded-2xl border p-4 text-center space-y-1.5"
                style={{
                  backgroundColor: "#f6f4fc",
                  borderColor: "#e6e1f1",
                }}
              >
                <div
                  className="mx-auto flex h-10 w-10 items-center justify-center rounded-xl mb-2"
                  style={{ backgroundColor: "#2B2447", color: "#ffffff" }}
                >
                  <Sparkles size={18} />
                </div>
                <p className="text-sm font-bold text-[#2B2447]">How can I help?</p>
                <p className="text-xs leading-relaxed text-[#5c537a]">
                  Ask about your tickets, priorities, notifications, or drafting a new request.
                </p>
              </div>

              <div className="space-y-2">
                {STARTER_SUGGESTIONS.map((q) => (
                  <button
                    key={q}
                    type="button"
                    onClick={() => sendMessage(q)}
                    className="flex w-full items-center justify-between gap-2 rounded-xl border px-3.5 py-2.5 text-left text-xs font-medium transition-colors cursor-pointer hover:bg-[#f6f4fc]"
                    style={{
                      borderColor: "#e6e1f1",
                      color: "#2B2447",
                    }}
                  >
                    <span>{q}</span>
                    <ArrowUpRight size={13} className="flex-none text-[#2B2447]" />
                  </button>
                ))}
              </div>
            </div>
          ) : (
            askAiMessages.map((msg, idx) => {
              const isLatest = idx === askAiMessages.length - 1;

              if (msg.role === "user") {
                return (
                  <div key={msg.id} className="flex justify-end">
                    <div
                      className="max-w-[82%] rounded-2xl rounded-br-md px-4 py-2.5 text-[13px] leading-relaxed text-white shadow-xs whitespace-pre-wrap"
                      style={{ backgroundColor: "#2B2447" }}
                    >
                      {msg.content}
                    </div>
                  </div>
                );
              }

              if (msg.isError) {
                return (
                  <div
                    key={msg.id}
                    className="rounded-2xl border p-3.5 text-xs space-y-2"
                    style={{
                      backgroundColor: msg.isOffline ? "#fff8e6" : "#fff2f0",
                      borderColor: msg.isOffline ? "#f3dca4" : "#f2c8c2",
                      color: msg.isOffline ? "#8a5a08" : "#9e3329",
                    }}
                  >
                    <div className="flex items-start gap-2">
                      {msg.isOffline ? (
                        <WifiOff size={14} className="mt-0.5 flex-none" />
                      ) : (
                        <AlertCircle size={14} className="mt-0.5 flex-none" />
                      )}
                      <span className="leading-relaxed">{msg.content}</span>
                    </div>
                    {lastFailedPrompt && isLatest && (
                      <button
                        type="button"
                        onClick={() => sendMessage(lastFailedPrompt)}
                        className="rounded-lg border border-current/25 bg-white/80 px-2.5 py-1 text-[11px] font-semibold cursor-pointer hover:bg-white"
                      >
                        Retry
                      </button>
                    )}
                  </div>
                );
              }

              return (
                <div key={msg.id} className="flex justify-start">
                  <div
                    className="max-w-[94%] rounded-2xl rounded-bl-md border px-4 py-3 space-y-2.5"
                    style={{
                      backgroundColor: "#f6f4fc",
                      borderColor: "#e6e1f1",
                      color: "#2B2447",
                    }}
                  >
                    {msg.isStreaming && !msg.content ? (
                      <div className="flex items-center gap-2 py-0.5 text-xs text-[#2B2447]">
                        <Loader2 size={14} className="animate-spin" />
                        <span>Thinking...</span>
                      </div>
                    ) : (
                      <>
                        <MarkdownContent content={msg.content} isStreaming={msg.isStreaming} />
                        {msg.isStreaming && (
                          <div className="flex items-center gap-1 pt-0.5" aria-label="Streaming response">
                            <span className="h-1.5 w-1.5 rounded-full bg-[#2B2447]/60 animate-pulse" />
                            <span className="h-1.5 w-1.5 rounded-full bg-[#2B2447]/40 animate-pulse [animation-delay:150ms]" />
                            <span className="h-1.5 w-1.5 rounded-full bg-[#2B2447]/25 animate-pulse [animation-delay:300ms]" />
                          </div>
                        )}
                      </>
                    )}

                    {msg.isStopped && (
                      <p className="text-[11px] italic text-[#5c537a]">Response stopped.</p>
                    )}

                    {msg.draft_patch?.__submittedTicketId && (
                      <div className="pt-1">
                        <span className="inline-flex items-center gap-1 rounded-lg bg-[#e8f6ee] px-3 py-1.5 text-[11px] font-semibold text-[#1e6f43]">
                          <CheckCircle2 size={13} />
                          Submitted ({msg.draft_patch.__submittedTicketId})
                        </span>
                      </div>
                    )}

                    {isLatest &&
                      !isBusy &&
                      msg.draft_patch &&
                      !msg.draft_patch.__submittedTicketId &&
                      !msg.draft_patch.__cancelled &&
                      !attachmentEnabled && (
                        <div className="flex flex-wrap gap-1.5 pt-1.5 border-t border-[#e6e1f1]">
                          <button
                            type="button"
                            onClick={() => {
                              setAttachmentEnabled(true);
                              setTimeout(() => fileInputRef.current?.click(), 50);
                            }}
                            className="inline-flex items-center gap-1.5 rounded-lg border bg-white px-2.5 py-1 text-[11px] font-medium transition-colors cursor-pointer hover:bg-[#eeeafb]"
                            style={{ borderColor: "#dcd3f5", color: "#2B2447" }}
                          >
                            <Paperclip size={12} />
                            Add attachment
                          </button>
                        </div>
                      )}

                    {msg.workflow_draft && (
                      <div
                        className="rounded-xl border p-3 space-y-2 bg-white"
                        style={{ borderColor: "#dcd3f5" }}
                      >
                        <div className="text-xs font-bold text-[#2B2447]">
                          Workflow Draft ({msg.workflow_draft.ticket_id})
                        </div>
                        <textarea
                          rows={3}
                          value={msg.workflow_draft.text || ""}
                          onChange={(e) => {
                            const nextText = e.target.value;
                            setAskAiMessages((prev) =>
                              prev.map((m) =>
                                m.id === msg.id
                                  ? { ...m, workflow_draft: { ...m.workflow_draft, text: nextText } }
                                  : m
                              )
                            );
                          }}
                          className="w-full rounded border border-[#dcd3f5] bg-white px-2 py-1.5 text-[11px] text-[#2B2447] resize-y"
                        />
                        <div className="flex flex-wrap items-center gap-2">
                          <button
                            type="button"
                            onClick={() => {
                              setPendingWorkflowDraft({
                                ticketId: msg.workflow_draft.ticket_id,
                                draftType: msg.workflow_draft.draft_type,
                                text: msg.workflow_draft.text || "",
                                nonce: Date.now(),
                              });
                              showToast("Draft applied to ticket workflow form. Review and submit when ready.");
                              closeAskAi();
                            }}
                            className="inline-flex items-center gap-1 rounded-lg px-3 py-1.5 text-[11px] font-semibold text-white cursor-pointer hover:opacity-95"
                            style={{ backgroundColor: "#2B2447" }}
                          >
                            Apply to Form
                          </button>
                        </div>
                      </div>
                    )}

                    {/* Role-based scope choices */}
                    {isLatest &&
                      !isBusy &&
                      Array.isArray(msg.scope_choices) &&
                      msg.scope_choices.length > 0 && (
                        <div className="flex flex-wrap gap-1.5 pt-1.5 border-t border-[#e6e1f1]">
                          {msg.scope_choices.map((sc) => (
                            <button
                              key={sc}
                              type="button"
                              onClick={() => sendMessage(sc)}
                              className="rounded-lg border border-[#dcd3f5] bg-white px-2.5 py-1 text-[11px] font-semibold text-[#2B2447] transition-colors cursor-pointer hover:bg-[#2B2447] hover:text-white hover:border-[#2B2447] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#2B2447]/40 active:bg-[#2B2447] active:text-white"
                            >
                              {sc}
                            </button>
                          ))}
                        </div>
                      )}

                    {/* Grounded contextual follow-up suggestions */}
                    {isLatest &&
                      !isBusy &&
                      Array.isArray(msg.follow_up_questions) &&
                      msg.follow_up_questions.length > 0 &&
                      (!msg.scope_choices || msg.scope_choices.length === 0) && (
                        <div className="flex flex-wrap gap-1.5 pt-1.5 border-t border-[#e6e1f1]">
                          {msg.follow_up_questions.map((fq, fqIdx) => (
                            <button
                              key={`${fq}-${fqIdx}`}
                              type="button"
                              onClick={() => sendMessage(fq)}
                              className="rounded-lg border bg-white px-2.5 py-1 text-left text-[11px] font-medium transition-colors cursor-pointer hover:bg-[#eeeafb]"
                              style={{
                                borderColor: "#dcd3f5",
                                color: "#2B2447",
                              }}
                            >
                              {fq}
                            </button>
                          ))}
                        </div>
                      )}
                  </div>
                </div>
              );
            })
          )}
        </div>

        {/* Fixed Rounded Composer (no colored footer) */}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (streaming) {
              stopGeneration();
            } else if (canSend) {
              sendMessage(input);
            }
          }}
          className="flex-none bg-white px-4 pb-4 pt-2"
        >
          {(draftAttachment || draftAttachmentError) && (
            <div className="mb-2 flex flex-wrap items-center gap-2">
              {draftAttachment && (
                <span className="inline-flex items-center gap-1.5 rounded-lg border border-[#dcd3f5] bg-[#f7f5fc] px-2.5 py-1 text-[11px] font-medium text-[#2B2447]">
                  <Paperclip size={12} />
                  <span className="max-w-[200px] truncate">{draftAttachment.name}</span>
                  <button
                    type="button"
                    aria-label="Remove attachment"
                    onClick={() => {
                      setDraftAttachment(null);
                      setDraftAttachmentError(null);
                    }}
                    className="ml-0.5 text-[#7a7199] hover:text-[#2B2447] cursor-pointer"
                  >
                    <X size={12} />
                  </button>
                </span>
              )}
              {draftAttachmentError && (
                <span className="text-[11px] text-[#9e3329]">{draftAttachmentError}</span>
              )}
            </div>
          )}
          <div
            className="relative flex items-end rounded-2xl border bg-white pr-2 pl-3 py-2 shadow-xs transition-shadow focus-within:ring-2 focus-within:ring-[#2B2447]/20"
            style={{ borderColor: "#dcd3f5" }}
          >
            <input
              ref={fileInputRef}
              type="file"
              accept=".jpg,.jpeg,.png,.pdf"
              onChange={handleAttachmentChange}
              className="hidden"
            />
            {attachmentEnabled &&
              askAiMessages.some(
                (m) =>
                  m.role === "assistant" &&
                  m.draft_patch &&
                  !m.draft_patch.__submittedTicketId &&
                  !m.draft_patch.__cancelled
              ) && (
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                title="Attach JPG, PNG, or PDF (max 5MB)"
                aria-label="Attach file"
                className="mr-1.5 flex h-8 w-8 flex-none items-center justify-center rounded-xl text-[#5a507d] transition-colors cursor-pointer hover:bg-[#eeeafb] hover:text-[#2B2447]"
              >
                <Paperclip size={15} />
              </button>
            )}
            <textarea
              ref={inputRef}
              rows={1}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  if (canSend) sendMessage(input);
                }
              }}
              maxLength={1000}
              placeholder="Ask anything across TMS..."
              className="w-full resize-none appearance-none !border-0 !outline-none !ring-0 !shadow-none bg-transparent py-1 pr-2 text-[13px] leading-5 text-[#2b2447] placeholder:text-[#8b83a8] focus:!border-0 focus:!outline-none focus:!ring-0 focus-visible:!outline-none focus-visible:!ring-0 max-h-[120px]"
            />

            {streaming ? (
              <button
                type="button"
                onClick={stopGeneration}
                title="Stop generating"
                aria-label="Stop generating"
                className="flex h-8 w-8 flex-none items-center justify-center rounded-xl text-white transition-transform cursor-pointer hover:scale-105"
                style={{ backgroundColor: "#2B2447" }}
              >
                <Square size={12} fill="currentColor" />
              </button>
            ) : submitting ? (
              <button
                type="button"
                disabled
                aria-label="Sending message"
                className="flex h-8 w-8 flex-none items-center justify-center rounded-xl text-white opacity-85"
                style={{ backgroundColor: "#2B2447" }}
              >
                <Loader2 size={15} className="animate-spin" />
              </button>
            ) : (
              <button
                type="submit"
                disabled={!canSend}
                title="Send message"
                aria-label="Send message"
                className="flex h-8 w-8 flex-none items-center justify-center rounded-xl transition-all cursor-pointer disabled:cursor-not-allowed"
                style={{
                  backgroundColor: canSend ? "#2B2447" : "#f6f4fc",
                  color: canSend ? "#ffffff" : "#b3a9d6",
                }}
              >
                <ArrowUp size={16} strokeWidth={2.25} />
              </button>
            )}
          </div>
        </form>
      </aside>
    </div>
  );
}
