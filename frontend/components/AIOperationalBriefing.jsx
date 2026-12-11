"use client";

import React, { useEffect, useState, useCallback } from "react";
import { fetchAIBriefing } from "@/lib/api";
import { useApp } from "@/context/AppContext";
import {
  Sparkles,
  TrendingUp,
  Clock3,
  AlertTriangle,
  Repeat,
  ChevronLeft,
  ChevronRight,
  WifiOff,
  ArrowUpRight,
} from "lucide-react";

const TYPE_META = {
  trends: { label: "Trends", icon: TrendingUp },
  bottleneck: { label: "Bottleneck", icon: Clock3 },
  urgent: { label: "Urgent", icon: AlertTriangle },
  repeated: { label: "Repeated", icon: Repeat },
  patterns: { label: "Patterns", icon: TrendingUp },
  direct: { label: "Direct", icon: ArrowUpRight },
};

const ZERO_REPEATED_METRIC_RE = /^\s*0(?:\s|$|[a-z])/i;
const NO_REPEATED_SUMMARY_RE =
  /\bno\s+(?:recurring|repeated)\s+(?:issues?|patterns?|tickets?|requests?)\b/i;
const INSUFFICIENT_INSIGHT_TEXT_RE =
  /\b(?:insufficient|not\s+enough(?:\s+(?:ticket|dated|data))?|low\s+sample|no\s+(?:recurring|repeated)\s+(?:issues?|patterns?|tickets?|requests?)|no\s+data\s+available)\b/i;

export function isInsightInsufficient(item) {
  if (!item) return true;
  if (item.has_sufficient_data === false) return true;
  const tag = String(item.metric_tag || "").trim();
  const headline = String(item.headline || "").trim();
  const summary = String(item.summary || "").trim();
  if (item.type === "repeated" && (ZERO_REPEATED_METRIC_RE.test(tag) || tag.toLowerCase() === "none")) {
    return true;
  }
  if (
    INSUFFICIENT_INSIGHT_TEXT_RE.test(tag) ||
    INSUFFICIENT_INSIGHT_TEXT_RE.test(headline) ||
    INSUFFICIENT_INSIGHT_TEXT_RE.test(summary)
  ) {
    return true;
  }
  return false;
}

export function getInsightTicketIds(item) {
  if (isInsightInsufficient(item)) return [];
  return Array.isArray(item.referenced_ticket_ids)
    ? item.referenced_ticket_ids
    : [];
}

export default function AIOperationalBriefing({ scope = "default" }) {
  const { me, aiBriefings, setAiBriefings, openAskAi } = useApp();
  const userId = me?.employee_id || me?.id;
  const cacheKey = userId ? `${userId}:${scope}` : null;
  const briefing = cacheKey ? aiBriefings[cacheKey] || null : null;

  const [loading, setLoading] = useState(!briefing);
  const [activeIndex, setActiveIndex] = useState(0);

  const loadBriefing = useCallback(async () => {
    if (!cacheKey) return;
    setLoading(true);

    const data = await fetchAIBriefing(scope);
    if (data && data.success) {
      setAiBriefings((prev) => ({ ...prev, [cacheKey]: data }));
      setActiveIndex(0);
    }
    setLoading(false);
  }, [cacheKey, scope, setAiBriefings]);

  useEffect(() => {
    if (!cacheKey) return;
    if (briefing) {
      setLoading(false);
      return;
    }
    loadBriefing();
  }, [cacheKey, briefing, loadBriefing]);

  const getPageKey = () =>
    scope === "my" || me?.role === "Employee" ? "my_dashboard" : "all_dashboard";

  const handleTicketPillClick = (e, ticketId) => {
    e.stopPropagation();
    if (!ticketId) return;
    const tid = String(ticketId).trim();
    const promptText = `Summarize ticket ${tid}, including its issue, current status, priority, department, progress, and how long it has been waiting.`;
    openAskAi({ page: getPageKey(), ticketId: tid, insightContext: null }, promptText);
  };

  const handleInsightClick = (item) => {
    if (isInsightInsufficient(item)) return;
    const typeLabel = TYPE_META[item.type]?.label || "Operational";
    const title = String(item.headline || typeLabel).trim();
    const promptText = `Explain ${typeLabel} insight.`;
    const insightContext = {
      type: item.type || "trends",
      title,
      metric: item.metric_tag || "",
      summary: item.summary || "",
      ticketIds: getInsightTicketIds(item).slice(0, 10),
    };
    openAskAi({ page: getPageKey(), ticketId: null, insightContext }, promptText);
  };

  const insights = briefing?.insights || [];
  const isOffline = Boolean(briefing?.ai_offline);

  if (loading) {
    return (
      <div
        className="rounded-xl border p-4 sm:p-5 animate-pulse"
        style={{
          backgroundColor: "#2B2447",
          borderColor: "#473c73",
        }}
      >
        <div className="flex items-center justify-between mb-3">
          <div className="h-4 w-40 rounded bg-white/15" />
        </div>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          {[0, 1, 2].map((i) => (
            <div key={i} className="h-32 rounded-xl bg-white/10" />
          ))}
        </div>
      </div>
    );
  }

  if (!briefing || insights.length === 0) {
    return (
      <section
        aria-label="AI Insights"
        className="rounded-xl border p-4 sm:p-5 shadow-xs flex flex-wrap items-center justify-between gap-3"
        style={{
          backgroundColor: "#2B2447",
          borderColor: "#473c73",
          color: "#f5f3ff",
        }}
      >
        <div className="flex items-center gap-2">
          <Sparkles size={14} className="text-[#d4cdf0]" />
          <span className="text-xs font-medium text-[#d8d2ec]">
            AI Insights could not be loaded right now.
          </span>
        </div>
        <button
          type="button"
          onClick={loadBriefing}
          className="rounded-lg border border-white/20 bg-white/10 px-3 py-1 text-xs font-semibold text-white hover:bg-white/20 transition-colors cursor-pointer"
        >
          Retry
        </button>
      </section>
    );
  }

  return (
    <section
      aria-label="AI Insights"
      className="rounded-xl border p-4 sm:p-5 shadow-xs"
      style={{
        backgroundColor: "#2B2447",
        borderColor: "#473c73",
        color: "#f5f3ff",
      }}
    >
      {/* Top Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 pb-3 mb-3 border-b border-white/10">
        <div className="flex items-center gap-2">
          <div
            className="flex h-7 w-7 items-center justify-center rounded-lg"
            style={{
              backgroundColor: "rgba(184, 169, 240, 0.18)",
              color: "#d4cdf0",
            }}
          >
            <Sparkles size={14} />
          </div>
          <div className="flex items-center gap-2">
            <h2 className="text-sm font-bold tracking-tight text-white">
              AI Insights
            </h2>
            {isOffline && (
              <span className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold bg-amber-500/20 text-amber-200 border border-amber-400/30">
                <WifiOff size={10} />
                Live data
              </span>
            )}
          </div>
        </div>

        {/* Mobile Carousel Controls */}
        {insights.length > 1 && (
          <div className="flex md:hidden items-center gap-1">
            <button
              type="button"
              onClick={() =>
                setActiveIndex((prev) => (prev - 1 + insights.length) % insights.length)
              }
              aria-label="Previous insight"
              className="p-1.5 rounded-lg text-white hover:bg-white/10 transition-colors cursor-pointer"
            >
              <ChevronLeft size={14} />
            </button>
            <span className="text-[11px] font-mono text-white/80">
              {activeIndex + 1}/{insights.length}
            </span>
            <button
              type="button"
              onClick={() => setActiveIndex((prev) => (prev + 1) % insights.length)}
              aria-label="Next insight"
              className="p-1.5 rounded-lg text-white hover:bg-white/10 transition-colors cursor-pointer"
            >
              <ChevronRight size={14} />
            </button>
          </div>
        )}
      </div>

      {/* Compact Insight Cards Grid */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-3 items-stretch">
        {insights.map((item, idx) => {
          const meta = TYPE_META[item.type] || TYPE_META.trends;
          const IconComponent = meta.icon;
          const isMobileActive = idx === activeIndex;
          const isDisabled = isInsightInsufficient(item);
          const pillIds = getInsightTicketIds(item).slice(0, 3);

          return (
            <div
              key={item.insight_id || idx}
              role={isDisabled ? undefined : "button"}
              tabIndex={isDisabled ? undefined : 0}
              aria-disabled={isDisabled ? "true" : undefined}
              onClick={() => !isDisabled && handleInsightClick(item)}
              onKeyDown={(e) => {
                if (!isDisabled && (e.key === "Enter" || e.key === " ")) {
                  e.preventDefault();
                  handleInsightClick(item);
                }
              }}
              className={`${
                isMobileActive ? "flex" : "hidden md:flex"
              } h-full flex-col justify-between rounded-xl border p-3.5 text-left transition-all duration-200 ease-out ${
                isDisabled
                  ? "cursor-default opacity-65"
                  : "cursor-pointer hover:-translate-y-0.5 hover:translate-x-0.5 hover:border-[#8e7ce0]/60 hover:shadow-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#d4cdf0]/40"
              }`}
              style={{
                backgroundColor: "rgba(255, 255, 255, 0.06)",
                borderColor: "rgba(212, 205, 240, 0.16)",
              }}
            >
              <div className="space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="inline-flex items-center gap-1 text-[10px] font-bold uppercase tracking-wider text-[#c7bce8]">
                    <IconComponent size={12} />
                    {meta.label}
                  </span>
                  <span className="rounded-md px-2 py-0.5 text-[10px] font-bold font-mono bg-[#6D5BB8]/45 text-white border border-[#9d8ee0]/35">
                    {item.metric_tag}
                  </span>
                </div>

                <h3 className="text-xs sm:text-[13px] font-bold leading-snug text-white">
                  {item.headline}
                </h3>
                <p className="text-xs leading-relaxed text-[#d8d2ec]">
                  {isDisabled
                    ? "Not enough ticket data to generate this insight."
                    : item.summary}
                </p>
              </div>

              {/* Supporting Ticket Pills */}
              {!isDisabled && pillIds.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5 mt-2.5 pt-2 border-t border-white/10">
                  {pillIds.map((tid) => (
                    <button
                      key={tid}
                      type="button"
                      onClick={(e) => handleTicketPillClick(e, tid)}
                      className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[11px] font-mono font-semibold transition-colors cursor-pointer bg-white/10 text-white hover:bg-[#6D5BB8]"
                    >
                      {tid}
                      <ArrowUpRight size={10} />
                    </button>
                  ))}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}
