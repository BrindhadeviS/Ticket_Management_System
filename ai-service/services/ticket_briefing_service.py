import asyncio
import re
import time
from typing import Any
from core.db import get_db_connection
from prompts.templates import ROLE_INSIGHT_SLOTS, build_briefing_messages
from schemas.briefing import (
    ApprovalCategoryMetric,
    ApprovalPatternsSummary,
    BriefingGenerateRequest,
    BriefingInsight,
    CategoryTrendMetric,
    MetricsSummaryPayload,
    RejectionReasonMetric,
    SuggestedQuestion,
    TicketSummaryRecord,
)
from services.ollama_service import OllamaUnavailableError, generate_json_chat

TKT_PATTERN = re.compile(r"\bTKT-\d+\b")
_USER_LOCKS: dict[int, asyncio.Lock] = {}
_BRIEFING_CACHE: dict[tuple[int, str], tuple[float, dict[str, Any]]] = {}
_CACHE_TTL_SECONDS = 30.0


def _format_wait_duration(hours: float) -> str:
    h = max(0.0, float(hours or 0.0))
    if h < 1:
        return f"{round(h * 60)}m waiting"
    if h < 24:
        return f"{round(h)}h waiting"
    days = int(h // 24)
    rem_hours = round(h % 24)
    return f"{days}d {rem_hours}h waiting" if rem_hours > 0 else f"{days}d waiting"


def _compute_category_trend(category: str, current_7d: int, previous_7d: int) -> CategoryTrendMetric:
    c = int(current_7d or 0)
    p = int(previous_7d or 0)
    diff = c - p

    if p == 0 and c == 0:
        return CategoryTrendMetric(
            category=category,
            current_7d=c,
            previous_7d=p,
            change_pct=0.0,
            change_display="0 tickets (no activity)",
        )
    if p == 0 and c > 0:
        return CategoryTrendMetric(
            category=category,
            current_7d=c,
            previous_7d=p,
            change_pct=None,
            change_display=f"+{c} new tickets (new activity)",
        )
    if p > 0 and c == 0:
        return CategoryTrendMetric(
            category=category,
            current_7d=c,
            previous_7d=p,
            change_pct=-100.0,
            change_display=f"-{p} tickets (-100% drop)",
        )
    if p <= 3 and c <= 3 and p != c:
        sign = "+" if diff > 0 else ""
        return CategoryTrendMetric(
            category=category,
            current_7d=c,
            previous_7d=p,
            change_pct=round((diff / p) * 100, 1),
            change_display=f"{sign}{diff} tickets (low volume)",
        )

    pct = round((diff / p) * 100, 1)
    sign = "+" if diff > 0 else ""
    return CategoryTrendMetric(
        category=category,
        current_7d=c,
        previous_7d=p,
        change_pct=pct,
        change_display=f"{sign}{diff} tickets ({sign}{pct}%)",
    )


def _redact_unauthorized_ids(text: str, authorized_ids: set[str]) -> str:
    if not text:
        return ""
    return TKT_PATTERN.sub(
        lambda m: m.group(0) if m.group(0) in authorized_ids else "[unauthorized reference]",
        str(text),
    )


def _map_ticket_row(row: dict[str, Any]) -> TicketSummaryRecord:
    is_dir = row.get("is_direct")
    return TicketSummaryRecord(
        id=str(row["id"]),
        title=str(row.get("title") or "")[:255],
        category=str(row.get("category") or "Others")[:100],
        priority=str(row.get("priority") or "Medium")[:20],
        status=str(row.get("status") or "Open")[:50],
        stage_wait_hours=max(0.0, float(row.get("stage_wait_hours") or 0.0)),
        is_approximate=bool(row.get("is_stage_time_approximate")),
        is_direct=None if is_dir is None else bool(is_dir),
        creator_name=str(row["creator_name"])[:100] if row.get("creator_name") else None,
        creator_dept=str(row["creator_dept"])[:100] if row.get("creator_dept") else None,
    )


def _fetch_scoped_data(employee_id: int, role: str, department: str | None) -> tuple[list[dict], list[dict], dict | None]:
    ticket_rows: list[dict] = []
    trend_rows: list[dict] = []
    approval_stats: dict | None = None

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            if role == "Admin":
                cur.execute(
                    """
                    SELECT t.id, t.title, t.category, t.priority, t.status, t.is_direct, t.is_stage_time_approximate,
                           GREATEST(0, EXTRACT(EPOCH FROM (NOW() - COALESCE(t.stage_entered_at, t.updated_at, t.created_at, NOW()))) / 3600.0) AS stage_wait_hours,
                           e.name AS creator_name, e.department AS creator_dept
                    FROM tickets t
                    LEFT JOIN employees e ON t.created_by = e.employee_id
                    WHERE t.status NOT IN ('Resolved', 'Rejected')
                    ORDER BY COALESCE(t.stage_entered_at, t.created_at) ASC
                    LIMIT 25
                    """
                )
                ticket_rows = cur.fetchall()

                cur.execute(
                    """
                    SELECT COALESCE(category, 'Others') AS category,
                           COUNT(*) FILTER (WHERE created_at >= NOW() - INTERVAL '7 days' AND created_at <= NOW())::int AS current_7d,
                           COUNT(*) FILTER (WHERE created_at >= NOW() - INTERVAL '14 days' AND created_at < NOW() - INTERVAL '7 days')::int AS previous_7d
                    FROM tickets
                    WHERE created_at >= NOW() - INTERVAL '14 days'
                    GROUP BY COALESCE(category, 'Others')
                    ORDER BY current_7d DESC, previous_7d DESC
                    LIMIT 15
                    """
                )
                trend_rows = cur.fetchall()

            elif role == "Approver":
                cur.execute(
                    """
                    SELECT t.id, t.title, t.category, t.priority, t.status, t.is_direct, t.is_stage_time_approximate,
                           GREATEST(0, EXTRACT(EPOCH FROM (NOW() - COALESCE(t.stage_entered_at, t.updated_at, t.created_at, NOW()))) / 3600.0) AS stage_wait_hours,
                           e.name AS creator_name, e.department AS creator_dept
                    FROM tickets t
                    JOIN employees e ON t.created_by = e.employee_id
                    WHERE t.status = 'Pending Approval'
                      AND e.manager_id = %s
                      AND t.created_by != %s
                    ORDER BY COALESCE(t.stage_entered_at, t.created_at) ASC
                    LIMIT 25
                    """,
                    (employee_id, employee_id),
                )
                ticket_rows = cur.fetchall()

                cur.execute(
                    """
                    SELECT
                      COUNT(*) FILTER (
                        WHERE ev->>'action' = 'approve'
                           OR (ev->>'from' = 'Pending Approval' AND ev->>'to' = 'Open' AND (ev->>'note') ILIKE 'Approved by%%')
                      )::int AS approved_30d,
                      COUNT(*) FILTER (
                        WHERE ev->>'action' = 'reject'
                           OR (ev->>'to' = 'Rejected' AND (ev->>'note') ILIKE 'Rejected by%%')
                      )::int AS rejected_30d
                    FROM tickets t,
                    LATERAL jsonb_array_elements(
                      CASE WHEN jsonb_typeof(t.history) = 'array' THEN t.history ELSE '[]'::jsonb END
                    ) AS ev
                    WHERE t.created_by != %s
                      AND (ev->>'by') IS NOT NULL
                      AND (ev->>'by') ~ '^[0-9]+$'
                      AND (ev->>'by')::int = %s
                      AND public.safe_parse_iso_timestamptz(ev->>'iso_at') IS NOT NULL
                      AND public.safe_parse_iso_timestamptz(ev->>'iso_at') >= NOW() - INTERVAL '30 days'
                      AND public.safe_parse_iso_timestamptz(ev->>'iso_at') <= NOW()
                    """,
                    (employee_id, employee_id),
                )
                approval_stats = cur.fetchone() or {"approved_30d": 0, "rejected_30d": 0}

                cur.execute(
                    """
                    SELECT TRIM(
                             COALESCE(
                               NULLIF(TRIM(ev->>'reason'), ''),
                               NULLIF(TRIM(REGEXP_REPLACE(COALESCE(ev->>'note', ''), '^Rejected by [^:.-]+[:.-]?\\s*', '', 'i')), '')
                             )
                           ) AS reason,
                           COUNT(*)::int AS cnt
                    FROM tickets t,
                    LATERAL jsonb_array_elements(
                      CASE WHEN jsonb_typeof(t.history) = 'array' THEN t.history ELSE '[]'::jsonb END
                    ) AS ev
                    WHERE t.created_by != %s
                      AND (ev->>'by') IS NOT NULL
                      AND (ev->>'by') ~ '^[0-9]+$'
                      AND (ev->>'by')::int = %s
                      AND (
                        ev->>'action' = 'reject'
                        OR (ev->>'to' = 'Rejected' AND (ev->>'note') ILIKE 'Rejected by%%')
                      )
                      AND public.safe_parse_iso_timestamptz(ev->>'iso_at') IS NOT NULL
                      AND public.safe_parse_iso_timestamptz(ev->>'iso_at') >= NOW() - INTERVAL '30 days'
                      AND public.safe_parse_iso_timestamptz(ev->>'iso_at') <= NOW()
                    GROUP BY 1
                    HAVING TRIM(
                             COALESCE(
                               NULLIF(TRIM(ev->>'reason'), ''),
                               NULLIF(TRIM(REGEXP_REPLACE(COALESCE(ev->>'note', ''), '^Rejected by [^:.-]+[:.-]?\\s*', '', 'i')), '')
                             )
                           ) IS NOT NULL
                    ORDER BY cnt DESC
                    LIMIT 5
                    """,
                    (employee_id, employee_id),
                )
                rejection_reason_rows = cur.fetchall()

                cur.execute(
                    """
                    SELECT COALESCE(t.category, 'Others') AS category,
                           COUNT(*) FILTER (
                             WHERE ev->>'action' = 'approve'
                                OR (ev->>'from' = 'Pending Approval' AND ev->>'to' = 'Open' AND (ev->>'note') ILIKE 'Approved by%%')
                           )::int AS approved_30d,
                           COUNT(*) FILTER (
                             WHERE ev->>'action' = 'reject'
                                OR (ev->>'to' = 'Rejected' AND (ev->>'note') ILIKE 'Rejected by%%')
                           )::int AS rejected_30d
                    FROM tickets t,
                    LATERAL jsonb_array_elements(
                      CASE WHEN jsonb_typeof(t.history) = 'array' THEN t.history ELSE '[]'::jsonb END
                    ) AS ev
                    WHERE t.created_by != %s
                      AND (ev->>'by') IS NOT NULL
                      AND (ev->>'by') ~ '^[0-9]+$'
                      AND (ev->>'by')::int = %s
                      AND public.safe_parse_iso_timestamptz(ev->>'iso_at') IS NOT NULL
                      AND public.safe_parse_iso_timestamptz(ev->>'iso_at') >= NOW() - INTERVAL '30 days'
                      AND public.safe_parse_iso_timestamptz(ev->>'iso_at') <= NOW()
                    GROUP BY COALESCE(t.category, 'Others')
                    HAVING COUNT(*) FILTER (
                             WHERE ev->>'action' = 'approve'
                                OR (ev->>'from' = 'Pending Approval' AND ev->>'to' = 'Open' AND (ev->>'note') ILIKE 'Approved by%%')
                           ) > 0
                        OR COUNT(*) FILTER (
                             WHERE ev->>'action' = 'reject'
                                OR (ev->>'to' = 'Rejected' AND (ev->>'note') ILIKE 'Rejected by%%')
                           ) > 0
                    ORDER BY (COUNT(*) FILTER (
                                WHERE ev->>'action' = 'approve'
                                   OR (ev->>'from' = 'Pending Approval' AND ev->>'to' = 'Open' AND (ev->>'note') ILIKE 'Approved by%%')
                              ) + COUNT(*) FILTER (
                                WHERE ev->>'action' = 'reject'
                                   OR (ev->>'to' = 'Rejected' AND (ev->>'note') ILIKE 'Rejected by%%')
                              )) DESC
                    LIMIT 10
                    """,
                    (employee_id, employee_id),
                )
                approval_category_rows = cur.fetchall()

                approval_stats["rejection_reasons"] = rejection_reason_rows
                approval_stats["category_breakdown"] = approval_category_rows
                trend_rows = []

            elif role == "Support Team":
                cur.execute(
                    """
                    WITH authorized_categories AS (
                      SELECT 'Others' AS name
                      UNION
                      SELECT c.name
                      FROM category_department_mapping cdm
                      JOIN categories c ON c.category_id = cdm.category_id
                      WHERE %s::varchar IS NOT NULL
                        AND LOWER(TRIM(cdm.department)) = LOWER(TRIM(%s))
                    )
                    SELECT t.id, t.title, t.category, t.priority, t.status, t.is_direct, t.is_stage_time_approximate,
                           GREATEST(0, EXTRACT(EPOCH FROM (NOW() - COALESCE(t.stage_entered_at, t.updated_at, t.created_at, NOW()))) / 3600.0) AS stage_wait_hours,
                           e.name AS creator_name, e.department AS creator_dept
                    FROM tickets t
                    LEFT JOIN employees e ON t.created_by = e.employee_id
                    WHERE t.category IN (SELECT name FROM authorized_categories)
                      AND t.status IN ('Open', 'In Progress')
                      AND t.created_by != %s
                    ORDER BY COALESCE(t.stage_entered_at, t.created_at) ASC
                    LIMIT 25
                    """,
                    (department, department, employee_id),
                )
                ticket_rows = cur.fetchall()

                cur.execute(
                    """
                    WITH authorized_categories AS (
                      SELECT 'Others' AS name
                      UNION
                      SELECT c.name
                      FROM category_department_mapping cdm
                      JOIN categories c ON c.category_id = cdm.category_id
                      WHERE %s::varchar IS NOT NULL
                        AND LOWER(TRIM(cdm.department)) = LOWER(TRIM(%s))
                    )
                    SELECT COALESCE(t.category, 'Others') AS category,
                           COUNT(*) FILTER (WHERE t.created_at >= NOW() - INTERVAL '7 days' AND t.created_at <= NOW())::int AS current_7d,
                           COUNT(*) FILTER (WHERE t.created_at >= NOW() - INTERVAL '14 days' AND t.created_at < NOW() - INTERVAL '7 days')::int AS previous_7d
                    FROM tickets t
                    WHERE t.category IN (SELECT name FROM authorized_categories)
                      AND t.status != 'Pending Approval'
                      AND t.created_at >= NOW() - INTERVAL '14 days'
                    GROUP BY COALESCE(t.category, 'Others')
                    ORDER BY current_7d DESC, previous_7d DESC
                    LIMIT 15
                    """,
                    (department, department),
                )
                trend_rows = cur.fetchall()

            else:
                cur.execute(
                    """
                    SELECT t.id, t.title, t.category, t.priority, t.status, t.is_direct, t.is_stage_time_approximate,
                           GREATEST(0, EXTRACT(EPOCH FROM (NOW() - COALESCE(t.stage_entered_at, t.updated_at, t.created_at, NOW()))) / 3600.0) AS stage_wait_hours,
                           e.name AS creator_name, e.department AS creator_dept
                    FROM tickets t
                    LEFT JOIN employees e ON t.created_by = e.employee_id
                    WHERE t.created_by = %s
                      AND t.status NOT IN ('Resolved', 'Rejected')
                    ORDER BY COALESCE(t.stage_entered_at, t.created_at) ASC
                    LIMIT 25
                    """,
                    (employee_id,),
                )
                ticket_rows = cur.fetchall()

                cur.execute(
                    """
                    SELECT COALESCE(category, 'Others') AS category,
                           COUNT(*) FILTER (WHERE created_at >= NOW() - INTERVAL '7 days' AND created_at <= NOW())::int AS current_7d,
                           COUNT(*) FILTER (WHERE created_at >= NOW() - INTERVAL '14 days' AND created_at < NOW() - INTERVAL '7 days')::int AS previous_7d
                    FROM tickets
                    WHERE created_by = %s
                      AND created_at >= NOW() - INTERVAL '14 days'
                    GROUP BY COALESCE(category, 'Others')
                    ORDER BY current_7d DESC, previous_7d DESC
                    LIMIT 15
                    """,
                    (employee_id,),
                )
                trend_rows = cur.fetchall()

    return ticket_rows, trend_rows, approval_stats


def _build_metrics_summary(
    tickets: list[TicketSummaryRecord],
    trend_rows: list[dict],
    approval_stats: dict | None,
) -> MetricsSummaryPayload:
    longest = max(tickets, key=lambda t: t.stage_wait_hours, default=None)

    approval_rate_pct = None
    approval_patterns = None
    if approval_stats:
        approved = int(approval_stats.get("approved_30d") or 0)
        rejected = int(approval_stats.get("rejected_30d") or 0)
        total_decisions = approved + rejected
        has_sufficient_decisions = total_decisions >= 3
        rejection_rate_pct = None
        if has_sufficient_decisions:
            approval_rate_pct = round((approved / total_decisions) * 100, 1)
            rejection_rate_pct = round((rejected / total_decisions) * 100, 1)
        approval_patterns = ApprovalPatternsSummary(
            approved_30d=approved,
            rejected_30d=rejected,
            total_decisions_30d=total_decisions,
            approval_rate_pct=approval_rate_pct,
            rejection_rate_pct=rejection_rate_pct,
            has_sufficient_data=has_sufficient_decisions,
            common_rejection_reasons=[
                RejectionReasonMetric(
                    reason=str(r["reason"])[:200],
                    count=int(r["cnt"]),
                )
                for r in (approval_stats.get("rejection_reasons") or [])
                if r.get("reason")
            ][:5],
            category_breakdown=[
                ApprovalCategoryMetric(
                    category=str(r["category"])[:100],
                    approved_30d=int(r["approved_30d"] or 0),
                    rejected_30d=int(r["rejected_30d"] or 0),
                )
                for r in (approval_stats.get("category_breakdown") or [])
            ][:10],
        )

    return MetricsSummaryPayload(
        total_active_tickets=len(tickets),
        longest_wait_hours=round(longest.stage_wait_hours, 1) if longest else 0.0,
        longest_waiting_ticket_id=longest.id if longest else None,
        category_trends=[
            _compute_category_trend(r["category"], r["current_7d"], r["previous_7d"])
            for r in trend_rows
        ],
        approval_rate_pct=approval_rate_pct,
        approval_patterns=approval_patterns,
        urgent_count=sum(1 for t in tickets if t.priority in ("Critical", "High")),
        direct_count=sum(1 for t in tickets if t.is_direct is True),
        clarification_count=sum(1 for t in tickets if t.status == "Clarification Needed"),
    )


def _build_fallback_insights(
    role: str,
    tickets: list[TicketSummaryRecord],
    metrics: MetricsSummaryPayload,
) -> list[dict[str, Any]]:
    top_trend = metrics.category_trends[0] if metrics.category_trends else None
    longest = (
        next((t for t in tickets if t.id == metrics.longest_waiting_ticket_id), None)
        or (tickets[0] if tickets else None)
    )
    urgent = next((t for t in tickets if t.priority in ("Critical", "High")), None)

    if role == "Admin":
        return [
            {
                "insight_id": "admin_trends",
                "type": "trends",
                "headline": f"{top_trend.category}: {top_trend.change_display}"
                if top_trend
                else "No recent ticket volume shifts",
                "summary": f"{top_trend.current_7d} tickets created in the last 7 days vs {top_trend.previous_7d} in the previous 7 days."
                if top_trend
                else "No ticket activity recorded in the last 14 days.",
                "metric_tag": top_trend.change_display if top_trend else "0 tickets",
                "referenced_ticket_ids": [],
                "has_sufficient_data": bool(top_trend),
                "suggested_questions": [],
            },
            {
                "insight_id": "admin_bottlenecks",
                "type": "bottleneck",
                "headline": f"{longest.id} is the longest-waiting active ticket"
                if longest
                else "No active bottlenecks detected",
                "summary": f"{longest.title} ({longest.status}) — {_format_wait_duration(longest.stage_wait_hours)}."
                if longest
                else "All tickets are currently resolved or closed.",
                "metric_tag": _format_wait_duration(longest.stage_wait_hours) if longest else "0 active",
                "referenced_ticket_ids": [longest.id] if longest else [],
                "has_sufficient_data": bool(longest),
                "suggested_questions": [],
            },
            {
                "insight_id": "admin_repeated",
                "type": "repeated",
                "headline": f"{metrics.total_active_tickets} active tickets across queue",
                "summary": f"{metrics.urgent_count} high/critical priority tickets currently require attention.",
                "metric_tag": f"{metrics.urgent_count} urgent",
                "referenced_ticket_ids": [urgent.id] if urgent else [],
                "has_sufficient_data": metrics.total_active_tickets > 0,
                "suggested_questions": [],
            },
        ]

    if role == "Approver":
        patterns = metrics.approval_patterns
        top_reason = (
            patterns.common_rejection_reasons[0].reason
            if patterns and patterns.common_rejection_reasons
            else None
        )
        if metrics.approval_rate_pct is not None and patterns is not None:
            reason_note = f" Top rejection reason: {top_reason}." if top_reason else ""
            patterns_summary = (
                f"{patterns.approved_30d} approved ({patterns.approval_rate_pct}%) and "
                f"{patterns.rejected_30d} rejected ({patterns.rejection_rate_pct}%) over the past 30 days.{reason_note}"
            )
        else:
            patterns_summary = "At least 3 dated approval or rejection events in the last 30 days are needed."

        return [
            {
                "insight_id": "appr_wait_time",
                "type": "bottleneck",
                "headline": f"{longest.id} awaiting your approval longest"
                if longest
                else "No pending approvals in your queue",
                "summary": f"Submitted by {longest.creator_name or 'team member'} ({longest.category}) — {_format_wait_duration(longest.stage_wait_hours)}."
                if longest
                else "Your reporting team has no tickets awaiting approval.",
                "metric_tag": _format_wait_duration(longest.stage_wait_hours) if longest else "Queue clear",
                "referenced_ticket_ids": [longest.id] if longest else [],
                "has_sufficient_data": bool(longest),
                "suggested_questions": [],
            },
            {
                "insight_id": "appr_patterns",
                "type": "patterns",
                "headline": f"{metrics.approval_rate_pct}% 30-day approval rate"
                if metrics.approval_rate_pct is not None
                else "Insufficient dated approval decisions in the past 30 days",
                "summary": patterns_summary,
                "metric_tag": f"{metrics.approval_rate_pct}% approved"
                if metrics.approval_rate_pct is not None
                else "Low sample",
                "referenced_ticket_ids": [],
                "has_sufficient_data": metrics.approval_rate_pct is not None,
                "suggested_questions": [],
            },
            {
                "insight_id": "appr_urgent",
                "type": "urgent",
                "headline": f"{metrics.urgent_count} urgent pending approval requests",
                "summary": f"{urgent.id} ({urgent.priority}) is awaiting review."
                if urgent
                else "No High or Critical tickets are currently pending your approval.",
                "metric_tag": f"{metrics.urgent_count} urgent",
                "referenced_ticket_ids": [urgent.id] if urgent else [],
                "has_sufficient_data": metrics.urgent_count > 0,
                "suggested_questions": [],
            },
        ]

    if role == "Support Team":
        direct_ticket = next((t for t in tickets if t.is_direct is True), None)
        return [
            {
                "insight_id": "sup_trends",
                "type": "trends",
                "headline": f"{top_trend.category}: {top_trend.change_display}"
                if top_trend
                else "No recent volume shifts in your scope",
                "summary": f"{top_trend.current_7d} authorized tickets in the last 7 days vs {top_trend.previous_7d} previously."
                if top_trend
                else "No authorized category tickets recorded in the last 14 days.",
                "metric_tag": top_trend.change_display if top_trend else "0 tickets",
                "referenced_ticket_ids": [],
                "has_sufficient_data": bool(top_trend),
                "suggested_questions": [],
            },
            {
                "insight_id": "sup_urgent_wait",
                "type": "urgent",
                "headline": f"{longest.id} waiting longest in support scope"
                if longest
                else "Active support queue is clear",
                "summary": f"{longest.title} ({longest.priority}, {longest.status}) — {_format_wait_duration(longest.stage_wait_hours)}."
                if longest
                else "No Open or In Progress tickets waiting in your mapped categories.",
                "metric_tag": _format_wait_duration(longest.stage_wait_hours) if longest else "Queue clear",
                "referenced_ticket_ids": [longest.id] if longest else [],
                "has_sufficient_data": bool(longest),
                "suggested_questions": [],
            },
            {
                "insight_id": "sup_direct_req",
                "type": "direct",
                "headline": f"{metrics.direct_count} direct-to-support active requests",
                "summary": f"{direct_ticket.id} bypassed approval and is {direct_ticket.status}."
                if direct_ticket
                else "No active direct-to-support requests in your mapped categories.",
                "metric_tag": f"{metrics.direct_count} direct",
                "referenced_ticket_ids": [direct_ticket.id] if direct_ticket else [],
                "has_sufficient_data": metrics.direct_count > 0,
                "suggested_questions": [],
            },
        ]

    clar_ticket = next((t for t in tickets if t.status == "Clarification Needed"), None)
    return [
        {
            "insight_id": "emp_waiting_action",
            "type": "bottleneck",
            "headline": f"{clar_ticket.id} is waiting on your clarification"
            if clar_ticket
            else (f"{longest.id} is in {longest.status}" if longest else "You have no active open tickets"),
            "summary": f"Respond to the reviewer's clarification request on {clar_ticket.id}."
            if clar_ticket
            else (
                f"{longest.title} — {_format_wait_duration(longest.stage_wait_hours)}."
                if longest
                else "All of your submitted tickets are resolved or closed."
            ),
            "metric_tag": f"{metrics.clarification_count} need reply"
            if metrics.clarification_count > 0
            else f"{metrics.total_active_tickets} active",
            "referenced_ticket_ids": [clar_ticket.id] if clar_ticket else ([longest.id] if longest else []),
            "has_sufficient_data": metrics.total_active_tickets > 0,
            "suggested_questions": [],
        },
        {
            "insight_id": "emp_my_trends",
            "type": "trends",
            "headline": f"Your {top_trend.category} requests: {top_trend.change_display}"
            if top_trend
            else "No recent ticket submissions",
            "summary": f"{metrics.total_active_tickets} active tickets ({metrics.clarification_count} waiting on your clarification).",
            "metric_tag": f"{metrics.total_active_tickets} active",
            "referenced_ticket_ids": [],
            "has_sufficient_data": bool(top_trend) or metrics.total_active_tickets > 0,
            "suggested_questions": [],
        },
        {
            "insight_id": "emp_repeated_mine",
            "type": "repeated",
            "headline": f"{metrics.total_active_tickets} active personal tickets in queue"
            if metrics.total_active_tickets > 0
            else "No repeated issues in your tickets",
            "summary": f"{metrics.urgent_count} high/critical priority tickets among your active requests."
            if metrics.total_active_tickets > 0
            else "No recurring patterns detected in your recent tickets.",
            "metric_tag": f"{metrics.urgent_count} urgent" if metrics.urgent_count > 0 else "0 repeated",
            "referenced_ticket_ids": [urgent.id] if urgent else [],
            "has_sufficient_data": metrics.total_active_tickets > 1,
            "suggested_questions": [],
        },
    ]


async def generate_briefing_from_ollama(payload: BriefingGenerateRequest) -> list[BriefingInsight]:
    messages = build_briefing_messages(payload)
    raw_result = await generate_json_chat(messages)

    authorized_ids = {t.id for t in payload.tickets}
    role_slots = ROLE_INSIGHT_SLOTS.get(payload.role, [])
    allowed_slots = {sid: (itype, topic) for sid, itype, topic in role_slots}

    if isinstance(raw_result, list):
        raw_insights = raw_result
    elif isinstance(raw_result, dict):
        raw_insights = raw_result.get("insights")
        if not isinstance(raw_insights, list):
            for key in ("briefing", "items", "data", "results"):
                if isinstance(raw_result.get(key), list):
                    raw_insights = raw_result[key]
                    break
    else:
        raw_insights = None

    if not isinstance(raw_insights, list) or len(raw_insights) == 0:
        raise OllamaUnavailableError("Malformed or empty insights list from Ollama")

    validated_insights: list[BriefingInsight] = []
    for idx_slot, item in enumerate(raw_insights[:4]):
        if not isinstance(item, dict):
            continue
        raw_id = str(item.get("insight_id", "")).strip()[:50]
        if raw_id in allowed_slots:
            insight_id = raw_id
        elif idx_slot < len(role_slots):
            insight_id = role_slots[idx_slot][0]
        else:
            continue

        expected_type, _ = allowed_slots[insight_id]
        has_sufficient_data = bool(item.get("has_sufficient_data", True))
        if not has_sufficient_data or expected_type in ("trends", "patterns"):
            refs = []
        else:
            refs = [
                str(tid)[:50]
                for tid in (item.get("referenced_ticket_ids") or [])
                if str(tid) in authorized_ids
            ][:10]

        raw_questions = item.get("suggested_questions") or []
        questions: list[SuggestedQuestion] = []
        for idx, q in enumerate(raw_questions[:2]):
            if isinstance(q, dict) and q.get("text"):
                hint = q.get("context_hint")
                questions.append(
                    SuggestedQuestion(
                        id=str(q.get("id") or f"q{idx + 1}")[:50],
                        text=str(q.get("text"))[:200],
                        context_hint=str(hint)[:100] if hint else None,
                    )
                )

        validated_insights.append(
            BriefingInsight(
                insight_id=insight_id,
                type=expected_type,
                headline=_redact_unauthorized_ids(
                    str(item.get("headline") or "Operational Insight")[:150],
                    authorized_ids,
                ),
                summary=_redact_unauthorized_ids(
                    str(item.get("summary") or "")[:500],
                    authorized_ids,
                ),
                metric_tag=str(item.get("metric_tag") or "Live")[:50],
                referenced_ticket_ids=refs,
                has_sufficient_data=has_sufficient_data,
                suggested_questions=questions,
            )
        )

    if not validated_insights:
        raise OllamaUnavailableError("No valid insight slots returned by Ollama")

    return validated_insights


async def get_briefing_for_user(
    employee_id: int,
    role: str,
    department: str | None,
    scope: str = "default",
) -> dict[str, Any]:
    effective_role = "Employee" if scope == "my" else role
    cache_key = (employee_id, effective_role, scope)
    lock = _USER_LOCKS.setdefault(employee_id, asyncio.Lock())

    async with lock:
        cached = _BRIEFING_CACHE.get(cache_key)
        if cached and (time.monotonic() - cached[0]) < _CACHE_TTL_SECONDS:
            return cached[1]

        ticket_rows, trend_rows, approval_stats = _fetch_scoped_data(employee_id, effective_role, department)
        tickets = [_map_ticket_row(r) for r in ticket_rows]
        metrics_summary = _build_metrics_summary(tickets, trend_rows, approval_stats)

        request_payload = BriefingGenerateRequest(
            role=effective_role,
            employee_id=employee_id,
            department=department,
            tickets=tickets,
            metrics_summary=metrics_summary,
        )

        try:
            insights = await generate_briefing_from_ollama(request_payload)
            result = {
                "success": True,
                "ai_offline": False,
                "role": effective_role,
                "metrics_summary": metrics_summary.model_dump(),
                "insights": [i.model_dump() for i in insights],
            }
            _BRIEFING_CACHE[cache_key] = (time.monotonic(), result)
            return result
        except OllamaUnavailableError as exc:
            print(f"[AI Briefing] Falling back to live DB data ({exc})")
            return {
                "success": True,
                "ai_offline": True,
                "status_note": "AI reasoning offline - showing live data",
                "fallback_reason": str(exc),
                "role": effective_role,
                "metrics_summary": metrics_summary.model_dump(),
                "insights": _build_fallback_insights(effective_role, tickets, metrics_summary),
            }
