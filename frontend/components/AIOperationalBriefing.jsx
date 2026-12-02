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
  RefreshCw,
  ChevronLeft,
  ChevronRight,
  WifiOff,
  ArrowUpRight,
  Contrast,
} from "lucide-react";

const TYPE_META = {
  trends: { label: "Trends", icon: TrendingUp },
  bottleneck: { label: "Bottleneck", icon: Clock3 },
  urgent: { label: "Urgent", icon: AlertTriangle },
  repeated: { label: "Repeated", icon: Repeat },
  patterns: { label: "Patterns", icon: TrendingUp },
  direct: { label: "Direct", icon: ArrowUpRight },
};

export default function AIOperationalBriefing({ allTickets = [], scope = "default" }) {
  const { me, setSel, aiBriefings, setAiBriefings } = useApp();
  const userId = me?.employee_id || me?.id;
  const cacheKey = userId ? `${userId}:${scope}` : null;
  const briefing = cacheKey ? aiBriefings[cacheKey] || null : null;

  const [loading, setLoading] = useState(!briefing);
  const [refreshing, setRefreshing] = useState(false);
  const [highContrast, setHighContrast] = useState(true);
  const [activeIndex, setActiveIndex] = useState(0);

  const loadBriefing = useCallback(async (isManual = false) => {
    if (!cacheKey) return;
    if (isManual) setRefreshing(true);
    else setLoading(true);

    const data = await fetchAIBriefing(scope);
    if (data && data.success) {
      setAiBriefings((prev) => ({ ...prev, [cacheKey]: data }));
      setActiveIndex(0);

      // Background pre-fetch My Dashboard briefing for non-Employee roles
      if (scope === "default" && me?.role && me.role !== "Employee") {
        const myKey = `${userId}:my`;
        if (!aiBriefings[myKey]) {
          fetchAIBriefing("my").then((myData) => {
            if (myData && myData.success) {
              setAiBriefings((prev) =>
                prev[myKey] ? prev : { ...prev, [myKey]: myData }
              );
            }
          });
        }
      }
    }
    setLoading(false);
    setRefreshing(false);
  }, [cacheKey, scope, userId, me?.role, aiBriefings, setAiBriefings]);

  useEffect(() => {
    if (!cacheKey) return;
    if (briefing) {
      setLoading(false);
      return;
    }
    loadBriefing(false);
  }, [cacheKey, briefing, loadBriefing]);

  const handleOpenTicket = (ticketId) => {
    if (!ticketId) return;
    setSel(String(ticketId));
  };

  const insights = briefing?.insights || [];
  const isOffline = Boolean(briefing?.ai_offline);

  if (loading) {
    return (
      <div
        className="rounded-xl border p-4 sm:p-5 animate-pulse"
        style={{
          backgroundColor: highContrast ? "#2B2447" : "var(--sf)",
          borderColor: highContrast ? "#443a6d" : "var(--ln)",
        }}
      >
        <div className="flex items-center justify-between mb-3">
          <div className="h-4 w-48 rounded bg-white/15" />
          <div className="h-4 w-24 rounded bg-white/15" />
        </div>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          {[0, 1, 2].map((i) => (
            <div key={i} className="h-28 rounded-lg bg-white/10" />
          ))}
        </div>
      </div>
    );
  }

  if (!briefing || insights.length === 0) {
    return null;
  }

  return (
    <section
      aria-label="AI Operational Briefing"
      className="rounded-xl border p-4 sm:p-5 shadow-xs transition-colors duration-200"
      style={{
        backgroundColor: highContrast ? "#2B2447" : "var(--sf)",
        borderColor: highContrast ? "#473c73" : "var(--ln)",
        color: highContrast ? "#f5f3ff" : "var(--tx)",
      }}
    >
      {/* Top Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 pb-3 mb-3 border-b border-white/10">
        <div className="flex items-center gap-2">
          <div
            className="flex h-7 w-7 items-center justify-center rounded-lg"
            style={{
              backgroundColor: highContrast ? "rgba(184, 169, 240, 0.18)" : "var(--pu2)",
              color: highContrast ? "#d4cdf0" : "var(--pu)",
            }}
          >
            <Sparkles size={15} />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h2
                className={`text-sm font-bold tracking-tight ${
                  highContrast ? "text-white" : "text-black dark:text-white"
                }`}
              >
                AI Operational Briefing
              </h2>
              <span
                className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                  isOffline
                    ? "bg-amber-500/20 text-amber-200 border border-amber-400/30"
                    : highContrast
                    ? "bg-[#6D5BB8]/35 text-[#e2dbfa] border border-[#8e7ce0]/40"
                    : "bg-[#eeeafb] text-[#6d5bb8] border border-[#d4cdf0]"
                }`}
              >
                {isOffline ? (
                  <>
                    <WifiOff size={10} />
                    AI reasoning offline - showing live data
                  </>
                ) : (
                  <>Gemma 4 E2B · {scope === "my" ? "My Tickets" : briefing.role}</>
                )}
              </span>
            </div>
          </div>
        </div>

        {/* Controls */}
        <div className="flex items-center gap-1.5">
          {insights.length > 1 && (
            <div className="flex md:hidden items-center gap-1 mr-1">
              <button
                type="button"
                onClick={() =>
                  setActiveIndex((prev) => (prev - 1 + insights.length) % insights.length)
                }
                aria-label="Previous insight"
                className="p-1.5 rounded-lg hover:bg-white/10 transition-colors cursor-pointer"
              >
                <ChevronLeft size={14} />
              </button>
              <span className="text-[11px] font-mono opacity-80">
                {activeIndex + 1}/{insights.length}
              </span>
              <button
                type="button"
                onClick={() => setActiveIndex((prev) => (prev + 1) % insights.length)}
                aria-label="Next insight"
                className="p-1.5 rounded-lg hover:bg-white/10 transition-colors cursor-pointer"
              >
                <ChevronRight size={14} />
              </button>
            </div>
          )}

          <button
            type="button"
            onClick={() => setHighContrast((v) => !v)}
            title={highContrast ? "Switch to Soft Lavender surface" : "Switch to Deep Plum contrast"}
            className={`inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] font-semibold border transition-colors cursor-pointer ${
              highContrast
                ? "border-white/15 bg-white/10 text-white hover:bg-white/15"
                : "border-[var(--ln)] bg-[var(--bg)] text-[var(--tx)] hover:bg-[var(--ac2)]"
            }`}
          >
            <Contrast size={12} />
            <span className="hidden sm:inline">{highContrast ? "Plum" : "Lavender"}</span>
          </button>

          <button
            type="button"
            onClick={() => loadBriefing(true)}
            disabled={refreshing}
            title="Refresh AI insights"
            className={`inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] font-semibold border transition-colors cursor-pointer disabled:opacity-50 ${
              highContrast
                ? "border-white/15 bg-white/10 text-white hover:bg-white/15"
                : "border-[var(--ln)] bg-[var(--bg)] text-[var(--tx)] hover:bg-[var(--ac2)]"
            }`}
          >
            <RefreshCw size={12} className={refreshing ? "animate-spin" : ""} />
            <span className="hidden sm:inline">Refresh</span>
          </button>
        </div>
      </div>

      {/* Insight Cards Grid (all visible on md+, carousel on mobile) */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
        {insights.map((item, idx) => {
          const meta = TYPE_META[item.type] || TYPE_META.trends;
          const IconComponent = meta.icon;
          const isMobileActive = idx === activeIndex;

          return (
            <div
              key={item.insight_id || idx}
              className={`${
                isMobileActive ? "flex" : "hidden md:flex"
              } flex-col justify-between rounded-xl border p-3.5 transition-all duration-150`}
              style={{
                backgroundColor: highContrast ? "rgba(255, 255, 255, 0.06)" : "var(--bg)",
                borderColor: highContrast ? "rgba(212, 205, 240, 0.16)" : "var(--ln)",
              }}
            >
              <div>
                <div className="flex items-center justify-between gap-2 mb-2">
                  <span
                    className={`inline-flex items-center gap-1 text-[10px] font-bold uppercase tracking-wider ${
                      highContrast ? "text-[#c7bce8]" : "text-[var(--pu)]"
                    }`}
                  >
                    <IconComponent size={12} />
                    {meta.label}
                  </span>
                  <span
                    className={`rounded-md px-2 py-0.5 text-[10px] font-bold font-mono ${
                      highContrast
                        ? "bg-[#6D5BB8]/45 text-white border border-[#9d8ee0]/35"
                        : "bg-[var(--pu2)] text-[var(--pu)]"
                    }`}
                  >
                    {item.metric_tag}
                  </span>
                </div>

                <h3
                  className={`text-xs sm:text-sm font-bold leading-snug mb-1.5 ${
                    highContrast ? "text-white" : "text-black dark:text-white"
                  }`}
                >
                  {item.headline}
                </h3>
                <p
                  className={`text-xs leading-relaxed ${
                    highContrast ? "text-[#d8d2ec]" : "text-[var(--mu)]"
                  }`}
                >
                  {item.summary}
                </p>
              </div>

              {item.has_sufficient_data !== false &&
                Array.isArray(item.referenced_ticket_ids) &&
                item.referenced_ticket_ids.length > 0 && (
                  <div className="flex flex-wrap items-center gap-1.5 mt-3 pt-2.5 border-t border-white/10">
                    {item.referenced_ticket_ids.slice(0, 3).map((tid) => (
                      <button
                        key={tid}
                        type="button"
                        onClick={() => handleOpenTicket(tid)}
                        className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[11px] font-mono font-semibold transition-colors cursor-pointer ${
                          highContrast
                            ? "bg-white/10 text-white hover:bg-[#6D5BB8]"
                            : "bg-[var(--sf)] text-[var(--pu)] border border-[var(--ln)] hover:bg-[var(--pu2)]"
                        }`}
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
