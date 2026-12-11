import asyncio
from datetime import datetime, timedelta, timezone
import html
import json
import re
from typing import Any, AsyncGenerator
try:
    from zoneinfo import ZoneInfo
    IST_TZ = ZoneInfo("Asia/Kolkata")
except Exception:
    IST_TZ = timezone(timedelta(hours=5, minutes=30))
from prompts.chat_templates import build_chat_messages, build_streaming_chat_messages
from schemas.chat import ChatRequest, ChatResponse, TicketDraftPatch, WorkflowDraftPatch
from services.ollama_service import (
    OllamaUnavailableError,
    generate_json_chat,
    stream_text_chat,
)

TKT_PATTERN = re.compile(r"\bTKT-\d+\b")
DECIMAL_HOURS_RE = re.compile(r"\b(\d+\.\d+|\d{2,})\s*(?:h|hrs?|hours?)\b", re.IGNORECASE)


def format_duration_hours(hours: float) -> str:
    total_minutes = max(0, round(float(hours or 0.0) * 60))
    days = total_minutes // (24 * 60)
    rem = total_minutes % (24 * 60)
    hrs = rem // 60
    mins = rem % 60
    parts: list[str] = []
    if days > 0:
        parts.append(f"{days}d")
    if hrs > 0 or days > 0:
        parts.append(f"{hrs}h")
    parts.append(f"{mins}m")
    return " ".join(parts)


def _replace_decimal_hours(text: str) -> str:
    if not text:
        return ""
    def _sub(match: re.Match) -> str:
        val = float(match.group(1))
        if "." not in match.group(1) and val < 24:
            return match.group(0)
        return format_duration_hours(val)
    return DECIMAL_HOURS_RE.sub(_sub, str(text))


def _format_human_date(raw_val: Any) -> str | None:
    if not raw_val:
        return None
    s = str(raw_val).strip()
    if not s:
        return None
    try:
        iso = s.replace("Z", "+00:00") if s.endswith("Z") else s
        dt = datetime.fromisoformat(iso)
        return dt.strftime("%d-%m-%Y")
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d-%m-%Y", "%d %b %Y", "%b %d, %Y"):
        try:
            dt = datetime.strptime(s[:19], fmt)
            return dt.strftime("%d-%m-%Y")
        except ValueError:
            continue
    return None


def _format_single_ticket_markdown(ticket: dict[str, Any]) -> str:
    tid = str(ticket.get("id") or "").strip()
    title = str(ticket.get("title") or "").strip()
    header = f"### Ticket: {tid} – {title}" if title else f"### Ticket: {tid}"
    sections: list[str] = [header]

    if ticket.get("description"):
        sections.append(f"**Description**\n\n{str(ticket['description']).strip()}")

    raw_assignee = ticket.get("assignee_name")
    assignee_display = (
        str(raw_assignee).strip()
        if raw_assignee is not None and str(raw_assignee).strip() and str(raw_assignee).strip().lower() not in ("null", "none")
        else "Unassigned"
    )
    requester = ticket.get("requester") or ticket.get("created_by_name")
    created_str = _format_human_date(ticket.get("created_at"))

    info_lines: list[str] = []
    if ticket.get("category"):
        info_lines.append(f"- **Category:** {str(ticket['category']).strip()}")
    if ticket.get("sub_category"):
        info_lines.append(f"- **Subcategory:** {str(ticket['sub_category']).strip()}")
    if ticket.get("item"):
        info_lines.append(f"- **Item:** {str(ticket['item']).strip()}")
    if ticket.get("priority"):
        info_lines.append(f"- **Priority:** {str(ticket['priority']).strip()}")
    if ticket.get("status"):
        info_lines.append(f"- **Status:** {str(ticket['status']).strip()}")
    if requester:
        info_lines.append(f"- **Requester:** {str(requester).strip()}")
    info_lines.append(f"- **Assigned Support:** {assignee_display}")
    if ticket.get("approver_name"):
        info_lines.append(f"- **Approver:** {str(ticket['approver_name']).strip()}")
    if created_str:
        info_lines.append(f"- **Created Date:** {created_str}")
    if ticket.get("stage_wait_duration"):
        info_lines.append(f"- **Stage Wait Duration:** {_replace_decimal_hours(str(ticket['stage_wait_duration']))}")
    if ticket.get("total_age_duration"):
        info_lines.append(f"- **Total Age:** {_replace_decimal_hours(str(ticket['total_age_duration']))}")

    if info_lines:
        sections.append("**Ticket Information**\n\n" + "\n".join(info_lines))

    raw_history = ticket.get("history") if isinstance(ticket.get("history"), list) else []
    if raw_history:
        def _hist_sort_key(item: dict[str, Any]) -> str:
            return str(item.get("iso_at") or item.get("at") or "")
        sorted_hist = sorted([h for h in raw_history if isinstance(h, dict)], key=_hist_sort_key)
        hist_lines: list[str] = []
        for h in sorted_hist:
            dt_str = _format_human_date(h.get("iso_at") or h.get("at"))
            note = str(h.get("note") or h.get("action") or "").strip()
            to_st = str(h.get("to") or "").strip()
            actor = str(h.get("byName") or h.get("actorName") or "").strip()
            if note and to_st and to_st.lower() not in note.lower():
                desc = f"{note} → {to_st}"
            elif note:
                desc = note
            elif actor and to_st:
                desc = f"Updated by {actor} → {to_st}"
            elif to_st:
                desc = f"Moved to {to_st}"
            else:
                continue
            hist_lines.append(f"- {dt_str} – {desc}" if dt_str else f"- {desc}")
        if hist_lines:
            sections.append("**Workflow History**\n\n" + "\n".join(hist_lines))

    return "\n\n".join(sections)


def _format_tickets_detail_reply(
    tickets: list[dict[str, Any]],
    missing_ids: list[str] | None = None,
) -> str:
    blocks = [_format_single_ticket_markdown(t) for t in tickets if isinstance(t, dict)]
    if missing_ids:
        missing_str = ", ".join(str(m) for m in missing_ids)
        blocks.append(
            f"**Unavailable or Unauthorized Tickets**\n- Could not find or access: {missing_str}"
        )
    return "\n\n---\n\n".join(blocks)


def _build_contextual_ticket_suggestions(
    tickets: list[dict[str, Any]],
    payload: ChatRequest,
) -> list[str]:
    asked_norm = {
        re.sub(r"[^a-z0-9\s]", "", (m.content or "").lower()).strip()
        for m in payload.conversation_history
        if m.role == "user"
    }
    current_norm = re.sub(r"[^a-z0-9\s]", "", (payload.message or "").lower()).strip()
    if current_norm:
        asked_norm.add(current_norm)

    candidates: list[str] = []
    if len(tickets) > 1:
        if any(t.get("stage_wait_duration") for t in tickets):
            candidates.append("Which ticket has been waiting longer?")
        if any(t.get("status") not in ("Resolved", "Rejected") for t in tickets):
            candidates.append("What actions are still pending?")
            candidates.append("What is causing the delay in these tickets?")
    elif len(tickets) == 1:
        t = tickets[0]
        tid = str(t.get("id") or "")
        if tid:
            if t.get("status") not in ("Resolved", "Rejected"):
                candidates.append(f"What is the pending action on {tid}?")
            if t.get("clarification") or (isinstance(t.get("clarifications"), list) and len(t["clarifications"]) > 0):
                candidates.append(f"Summarize the clarifications for {tid}")
            if t.get("stage_wait_duration"):
                candidates.append(f"How long has {tid} been in its current stage?")

    out: list[str] = []
    for c in candidates:
        c_norm = re.sub(r"[^a-z0-9\s]", "", c.lower()).strip()
        if c_norm and c_norm not in asked_norm:
            out.append(c)
        if len(out) >= 3:
            break
    return out


def _format_specific_ticket_field_reply(ticket: dict[str, Any], message: str) -> str | None:
    msg = (message or "").strip()
    if not msg:
        return None
    low = msg.lower()

    # Do not intercept explicit full-summary / full-detail requests (except clarification summaries)
    if re.search(r"\b(?:summar(?:ize|y)|full\s+details|all\s+details|overview|describe)\b", low) and not re.search(
        r"\bclarifications?\b", low
    ):
        return None

    tid = str(ticket.get("id") or "").strip()
    status = str(ticket.get("status") or "").strip()
    priority = str(ticket.get("priority") or "").strip()

    # 1. Stage duration question ("How long has this ticket been in its current stage?")
    if re.search(
        r"\b(?:how\s+long|stage\s+wait|stage\s+duration|current\s+stage|wait(?:ing)?\s+(?:time|duration))\b",
        low,
    ):
        stage_wait = ticket.get("stage_wait_duration")
        dur_text = _replace_decimal_hours(str(stage_wait)) if stage_wait else "Not available"
        lines = [f"**Ticket ID:** {tid}"]
        if status:
            lines.append(f"**Current Stage / Status:** {status}")
        lines.append(f"**Stage Wait Duration:** {dur_text}")
        return "\n\n".join(lines)

    # 2. Pending action question ("What is the pending action?")
    if re.search(
        r"\b(?:pending\s+action|next\s+(?:step|action)|who\s+needs?\s+to\s+act|waiting\s+on)\b",
        low,
    ):
        approver = str(ticket.get("approver_name") or "").strip()
        assignee = str(ticket.get("assignee_name") or "").strip()
        requester = str(ticket.get("requester") or ticket.get("created_by_name") or "").strip()

        if status == "Pending Approval":
            action = "Awaiting approval decision"
            responsible = f"Approver ({approver})" if approver else "Approver"
        elif status == "Clarification Needed":
            action = "Awaiting clarification response from requester"
            responsible = f"Requester ({requester})" if requester else "Requester"
        elif status == "Open":
            action = "Awaiting support team assignment" if not assignee else "Ready for support resolution"
            responsible = f"Support Team ({assignee})" if assignee else "Support Team"
        elif status == "In Progress":
            action = "In progress for resolution"
            responsible = f"Assigned Support ({assignee})" if assignee else "Support Team"
        elif status in ("Resolved", "Rejected"):
            action = f"No pending action (ticket is {status})"
            responsible = None
        else:
            action = f"Current status is {status or 'Unknown'}"
            responsible = None

        lines = [f"**Ticket ID:** {tid}"]
        if status:
            lines.append(f"**Current Status:** {status}")
        lines.append(f"**Pending Action:** {action}")
        if responsible:
            lines.append(f"**Responsible:** {responsible}")
        return "\n\n".join(lines)

    # 3. Current status only ("What is the current status?")
    if re.search(r"\b(?:current\s+)?status\b", low) and not re.search(r"\b(?:priority|history|details?)\b", low):
        return f"**Ticket ID:** {tid}\n\n**Current Status:** {status or 'Not available'}"

    # 4. Priority only ("What is the priority?")
    if re.search(r"\bpriority\b", low) and not re.search(r"\b(?:status|history|details?)\b", low):
        return f"**Ticket ID:** {tid}\n\n**Priority:** {priority or 'Not available'}"

    # 5. Requester only ("Who is the requester?" / "Who created this ticket?")
    if re.search(r"\b(?:requester|who\s+(?:created|raised|submitted|requested))\b", low) and not re.search(
        r"\b(?:assign(?:ed|ee)|approver|status|priority|history|details?)\b", low
    ):
        requester = str(ticket.get("requester") or ticket.get("created_by_name") or "").strip()
        return f"**Ticket ID:** {tid}\n\n**Requester:** {requester or 'Not available'}"

    # 6. Assigned Support only ("Who is assigned to this ticket?")
    if re.search(r"\b(?:assign(?:ed|ee)|assigned\s+support|who\s+is\s+(?:working|handling))\b", low) and not re.search(
        r"\b(?:requester|approver|status|priority|history|details?)\b", low
    ):
        raw_assignee = ticket.get("assignee_name")
        assignee = (
            str(raw_assignee).strip()
            if raw_assignee is not None and str(raw_assignee).strip() and str(raw_assignee).strip().lower() not in ("null", "none")
            else "Unassigned"
        )
        return f"**Ticket ID:** {tid}\n\n**Assigned Support:** {assignee}"

    # 7. Approver only ("Who is the approver?")
    if re.search(r"\bapprover\b", low) and not re.search(
        r"\b(?:requester|assign(?:ed|ee)|status|priority|history|details?)\b", low
    ):
        approver = str(ticket.get("approver_name") or "").strip()
        return f"**Ticket ID:** {tid}\n\n**Approver:** {approver or 'Not assigned'}"

    # 8. Clarifications ("Summarize the clarifications for TKT-...")
    if re.search(r"\bclarifications?\b", low) and not re.search(r"\b(?:full\s+details|history)\b", low):
        clar_list = ticket.get("clarifications") if isinstance(ticket.get("clarifications"), list) else []
        clar_text = str(ticket.get("clarification") or "").strip()
        lines = [f"**Clarifications for {tid}**"]
        if clar_list:
            for c in clar_list:
                if not isinstance(c, dict):
                    continue
                who = str(c.get("byName") or c.get("by") or "User").strip()
                msg_c = str(c.get("message") or c.get("text") or c.get("note") or "").strip()
                if msg_c:
                    lines.append(f"- **{who}:** {msg_c}")
        elif clar_text:
            lines.append(f"- {clar_text}")
        else:
            lines.append("- No clarification messages recorded for this ticket.")
        return "\n\n".join(lines)

    return None


def _format_compact_ticket_summary(ticket: dict[str, Any]) -> str:
    tid = str(ticket.get("id") or "").strip()
    title = str(ticket.get("title") or "").strip()
    desc = str(ticket.get("description") or "").strip()
    status = str(ticket.get("status") or "").strip()
    priority = str(ticket.get("priority") or "").strip()
    dept = str(ticket.get("creator_dept") or "").strip()
    requester = str(ticket.get("requester") or ticket.get("created_by_name") or "").strip()
    raw_assignee = ticket.get("assignee_name")
    assignee = (
        str(raw_assignee).strip()
        if raw_assignee is not None and str(raw_assignee).strip() and str(raw_assignee).strip().lower() not in ("null", "none")
        else "Unassigned"
    )
    wait_dur = str(ticket.get("stage_wait_duration") or "").strip()

    lines = [f"**Ticket Summary: {tid}**"]
    if title:
        lines.append(f"- **Issue:** {title}" + (f" — {desc[:180]}" if desc and desc.lower() != title.lower() else ""))
    if status:
        lines.append(f"- **Current Status:** {status}")
    if priority:
        lines.append(f"- **Priority:** {priority}")
    if requester:
        lines.append(f"- **Requester:** {requester}")
    if dept:
        lines.append(f"- **Department:** {dept}")
    lines.append(f"- **Assigned Support:** {assignee}")

    raw_hist = ticket.get("history") if isinstance(ticket.get("history"), list) else []
    if raw_hist:
        latest = raw_hist[-1] if isinstance(raw_hist[-1], dict) else None
        if latest:
            dt_str = _format_human_date(latest.get("iso_at") or latest.get("at"))
            note = str(latest.get("note") or latest.get("to") or "").strip()
            if note:
                lines.append(f"- **Latest Progress:** {f'{dt_str} – ' if dt_str else ''}{note}")

    if wait_dur:
        lines.append(f"- **Waiting Duration:** {_replace_decimal_hours(wait_dur)}")

    return "\n".join(lines)


def _format_daily_trend_reply(daily_trend: dict[str, Any]) -> str:
    daily_groups = daily_trend.get("daily_groups") or []
    if daily_groups:
        sections = ["**7-Day Ticket Creation Trend**"]
        for grp in daily_groups:
            date_str = str(grp.get("date") or "").strip()
            day_tickets = grp.get("tickets") or []
            if not date_str or not day_tickets:
                continue
            lines = [
                f"- {t.get('id')} – {t.get('title')} – {t.get('status')}"
                for t in day_tickets
                if t.get("id")
            ]
            if lines:
                sections.append(f"**{date_str}**\n" + "\n".join(lines))
        if len(sections) == 1:
            return "No tickets were created in the last 7 days."
        return "\n\n".join(sections)

    return "No tickets were created in the last 7 days."
INTERNAL_ID_PATTERN = re.compile(
    r"\s*\(?\b(?:category_id|sub_category_id|subcategory_id|item_id|department_id)\s*[:=]\s*\d+\)?",
    re.IGNORECASE,
)


SUMMARY_QUESTION_RE = re.compile(
    r"\b(summarize|summary|overview|statistics|stats|ticket\s+activity|dashboard\s+summary|total\s+(?:ticket\s+)?count|active\s+(?:ticket\s+)?count)\b",
    re.IGNORECASE,
)

BREAKDOWN_PATTERNS = {
    "priority": re.compile(
        r"\b(?:priorit(?:y|ies)\s+(?:breakdown|counts?|distribution)|priorit(?:y|ies)-wise|by\s+priorit(?:y|ies)|group(?:\s+tickets)?\s+by\s+priorit(?:y|ies)|tickets?\s+per\s+priorit(?:y|ies)|counts?\s+(?:for\s+each|by|per|of\s+each)\s+priorit(?:y|ies)(?:\s+level)?|compare\s+priorit(?:y|ies))\b",
        re.IGNORECASE,
    ),
    "status": re.compile(
        r"\b(?:status(?:es)?\s+(?:breakdown|counts?|distribution)|status-wise|by\s+status(?:es)?|group(?:\s+tickets)?\s+by\s+status(?:es)?|tickets?\s+per\s+status(?:es)?|counts?\s+(?:for\s+each|by|per|of\s+each)\s+status(?:es)?|compare\s+status(?:es)?)\b",
        re.IGNORECASE,
    ),
    "category": re.compile(
        r"\b(?:categor(?:y|ies)\s+(?:breakdown|counts?|distribution)|categor(?:y|ies)-wise|by\s+categor(?:y|ies)|group(?:\s+tickets)?\s+by\s+categor(?:y|ies)|tickets?\s+per\s+categor(?:y|ies)|counts?\s+(?:for\s+each|by|per|of\s+each)\s+categor(?:y|ies)|compare\s+categor(?:y|ies))\b",
        re.IGNORECASE,
    ),
    "department": re.compile(
        r"\b(?:(?:department|departments|dept|depts)\s+(?:breakdown|counts?|distribution)|(?:department|dept)-wise|by\s+(?:department|departments|dept|depts)|group(?:\s+tickets)?\s+by\s+(?:department|departments|dept|depts)|tickets?\s+per\s+(?:department|departments|dept|depts)|counts?\s+(?:for\s+each|by|per|of\s+each)\s+(?:department|departments|dept|depts)|compare\s+(?:departments?|depts?))\b",
        re.IGNORECASE,
    ),
}

_COUNT_QUESTION_RE = re.compile(
    r"\b(?:how\s+many|total\s+(?:number\s+of\s+)?tickets?|ticket\s+count|number\s+of\s+tickets?|count\s+of\s+(?:all\s+|my\s+)?tickets?)\b",
    re.IGNORECASE,
)


def _detect_requested_breakdowns(message: str) -> list[str]:
    text = str(message or "")
    # If the user asks a ranking question (e.g. "Which department has the most tickets?"), let _detect_aggregate_query handle it.
    if _AGG_RANKING_WORDS_RE.search(text) and not re.search(r"\b(?:breakdown|compare|distribution)\b", text, re.I):
        return []
    return [kind for kind, pattern in BREAKDOWN_PATTERNS.items() if pattern.search(text)]


def _is_count_question(message: str) -> bool:
    text = str(message or "").strip()
    if not text:
        return False
    if _detect_requested_breakdowns(text):
        return False
    return bool(_COUNT_QUESTION_RE.search(text))


_ANALYTICAL_UNPARSED_QUALIFIERS_RE = re.compile(
    r"\b(?:more\s+than|less\s+than|fewer\s+than|greater\s+than|older\s+than|longer\s+than|"
    r"took|average|avg|mean|median|percentage|percent|ratio|rate|why|reason|cause|"
    r"without\s+(?:an?\s+)?(?:update|response|reply|note|clarification|comment)|"
    r"stuck|delayed|overdue|breach|sla|reopened|escalated|first|last\s+ticket)\b",
    re.I,
)

_BARE_ALL_TICKETS_LIST_RE = re.compile(
    r"^(?:please\s+)?(?:(?:show|list|display|view|get|fetch|find|give)(?:\s+me)?\s+|which\s+tickets?\s+(?:are\s+|need\s+|have\s+)?)"
    r"(?:all\s+|the\s+|my\s+|currently\s+)*(?:(?:critical|high|medium|low|urgent)[\s-]*(?:priority\s+)?|active\s+|open\s+|in\s+progress\s+|resolved\s+|rejected\s+|pending(?:\s+approval)?\s+|clarification(?:\s+needed)?\s+|attention\s+)*(?:tickets?|priority|attention|clarification)?"
    r"(?:\s+(?:list|in\s+(?:the\s+)?(?:system|dashboard|queue|pool)|for\s+me))?[?.!]*$",
    re.I,
)

_BARE_TOTAL_COUNT_RE = re.compile(
    r"^(?:please\s+)?(?:how\s+many|what\s+is\s+(?:the\s+)?(?:total\s+)?(?:number|count)\s+of|count(?:\s+of)?|total(?:\s+number\s+of)?)\s+"
    r"(?:all\s+|the\s+|my\s+|active\s+)*tickets?"
    r"(?:\s+(?:are\s+there|do\s+(?:i|we)\s+have|exist|in\s+total|overall|in\s+(?:my|all)\s+(?:tickets|dashboard)))?[?.!]*$",
    re.I,
)


def _is_safe_deterministic_count_question(message: str, active_filters: dict[str, Any] | None) -> bool:
    if not _is_count_question(message):
        return False
    text = str(message or "").strip()
    if _ANALYTICAL_UNPARSED_QUALIFIERS_RE.search(text):
        return False
    af = active_filters or {}
    has_any_filter = any(
        bool(af.get(k))
        for k in (
            "priorities", "statuses", "category", "sub_category", "item", "department",
            "dateRange", "requester", "assignee", "search_topic",
            "exclude_priorities", "exclude_statuses", "exclude_categories",
            "exclude_sub_categories", "exclude_items", "exclude_departments", "exclude_ticket_ids",
        )
    )
    if has_any_filter:
        return True
    return bool(_BARE_TOTAL_COUNT_RE.match(text))


def _format_ticket_count_reply(
    metrics: dict[str, Any],
    active_filters: dict[str, Any] | None,
    total_count: int,
    scope: str,
    message: str,
) -> str:
    filter_desc, scope_label = _describe_filters_and_scope(active_filters, scope)
    low = (message or "").lower()
    has_any_filter = bool(filter_desc)

    if not has_any_filter and re.search(r"\bactive\b", low) and isinstance(metrics.get("active_tickets"), (int, float)):
        active_cnt = int(metrics["active_tickets"])
        noun = "active ticket" if active_cnt == 1 else "active tickets"
        return f"There {'is' if active_cnt == 1 else 'are'} **{active_cnt} {noun}** in **{scope_label}**."

    noun = "ticket" if total_count == 1 else "tickets"
    verb = "is" if total_count == 1 else "are"
    if filter_desc:
        return f"There {verb} **{total_count} {filter_desc} {noun}** in **{scope_label}**."
    return f"There {verb} **{total_count} {noun}** in **{scope_label}**."


def _format_breakdown_reply(metrics: dict[str, Any], kinds: list[str]) -> str | None:
    if not isinstance(metrics, dict) or not kinds:
        return None

    sections: list[str] = []
    for kind in kinds:
        if kind == "priority":
            by_priority = metrics.get("by_priority") or {}
            ordered = ["High", "Medium", "Low", "Critical"]
            lines = [
                f"- {p}: {by_priority[p]}"
                for p in ordered
                if isinstance(by_priority.get(p), int) and by_priority[p] > 0
            ]
            if lines:
                sections.append("**Priority breakdown:**\n" + "\n".join(lines))
            else:
                sections.append("No priority breakdown data is available for the current tickets.")
        elif kind == "status":
            by_status = metrics.get("by_status") or {}
            ordered = [
                "Pending Approval",
                "Open",
                "Clarification Needed",
                "In Progress",
                "Resolved",
                "Rejected",
            ]
            seen = set()
            lines = []
            for st in ordered:
                val = by_status.get(st)
                if isinstance(val, int) and val > 0:
                    lines.append(f"- {st}: {val}")
                    seen.add(st)
            for st, val in by_status.items():
                if st not in seen and isinstance(val, int) and val > 0:
                    lines.append(f"- {st}: {val}")
            if lines:
                sections.append("**Status breakdown:**\n" + "\n".join(lines))
            else:
                sections.append("No status breakdown data is available for the current tickets.")
        elif kind == "category":
            by_cat = metrics.get("by_category") or {}
            lines = [
                f"- {cat}: {cnt}"
                for cat, cnt in sorted(by_cat.items(), key=lambda kv: (-kv[1], kv[0]))
                if isinstance(cnt, int) and cnt > 0
            ]
            if lines:
                sections.append("**Category breakdown:**\n" + "\n".join(lines))
            else:
                sections.append("Category breakdown cannot be generated from the available data.")
        elif kind == "department":
            by_dept = metrics.get("by_department") or {}
            lines = [
                f"- {dept}: {cnt}"
                for dept, cnt in sorted(by_dept.items(), key=lambda kv: (-kv[1], kv[0]))
                if isinstance(cnt, int) and cnt > 0
            ]
            if lines:
                sections.append("**Department breakdown:**\n" + "\n".join(lines))
            else:
                sections.append("Department breakdown cannot be generated from the available data.")

    return "\n\n".join(sections) if sections else None


def _format_dashboard_summary_reply(metrics: dict[str, Any], page: str = "my_dashboard") -> str | None:
    total = metrics.get("total_tickets")
    if not isinstance(total, int):
        return None
    active = int(metrics.get("active_tickets") or 0)
    by_priority = metrics.get("by_priority") or {}
    by_status = metrics.get("by_status") or {}

    intro = (
        "Here is a summary of all tickets in your All Tickets Dashboard. "
        if page == "all_dashboard"
        else "Here is a summary of the tickets in your My Dashboard. "
    )

    if total == 0:
        return f"{intro}You have **0 tickets** in total."

    if total == 1:
        only_status = next((k for k, v in by_status.items() if v > 0), "Open")
        if only_status in ("Resolved", "Rejected"):
            summary = f"{intro}You have **1 ticket** in total. It has **{only_status}** status."
        else:
            summary = f"{intro}You have **1 ticket** in total. It is an active ticket with {only_status} status."
    else:
        resolved = int(by_status.get("Resolved") or 0)
        rejected = int(by_status.get("Rejected") or 0)
        parts = [f"**{active} active {'ticket' if active == 1 else 'tickets'}**"]
        if resolved > 0:
            parts.append(f"**{resolved} resolved {'ticket' if resolved == 1 else 'tickets'}**")
        if rejected > 0:
            parts.append(f"**{rejected} rejected {'ticket' if rejected == 1 else 'tickets'}**")
        summary = f"{intro}You have **{total} tickets** in total, including {' and '.join(parts)}."

    sections = [summary]
    prio_lines = [f"- {k}: {v}" for k, v in by_priority.items() if isinstance(v, int) and v > 0]
    if prio_lines:
        sections.append("**Priority breakdown:**\n" + "\n".join(prio_lines))

    status_lines = [f"- {k}: {v}" for k, v in by_status.items() if isinstance(v, int) and v > 0]
    if status_lines:
        sections.append("**Status breakdown:**\n" + "\n".join(status_lines))

    return "\n\n".join(sections)


UNSUPPORTED_SUGGESTION_RE = re.compile(
    r"\b(investigat(?:e|ion)|troubleshoot(?:ing)?|root\s+cause|timeline|eta|sla|deadline|estimated\s+time)\b",
    re.IGNORECASE,
)
DANGLING_PREPOSITION_RE = re.compile(
    r"\b(?:for|of|to|on|in|at|by|from|with|about)\s*\??$",
    re.IGNORECASE,
)


def _filter_grounded_follow_ups(
    follow_ups: list[str],
    payload: ChatRequest,
    has_sufficient_data: bool,
) -> list[str]:
    if not has_sufficient_data or payload.context_data.get("ticket_lookup_error"):
        return []

    asked_norm = {
        re.sub(r"[^a-z0-9\s]", "", (m.content or "").lower()).strip()
        for m in payload.conversation_history
        if m.role == "user"
    }
    current_norm = re.sub(r"[^a-z0-9\s]", "", (payload.message or "").lower()).strip()
    if current_norm:
        asked_norm.add(current_norm)

    ticket = payload.context_data.get("ticket")
    is_ticket = isinstance(ticket, dict)
    has_resolution = bool(is_ticket and ticket.get("resolution"))
    has_dept = bool(is_ticket and ticket.get("creator_dept"))
    has_assignee = bool(is_ticket and ticket.get("assignee_name"))
    has_approver = bool(is_ticket and ticket.get("approver_name"))
    has_history = bool(is_ticket and isinstance(ticket.get("history"), list) and len(ticket["history"]) > 0)
    has_clarifications = bool(
        is_ticket
        and (
            ticket.get("clarification")
            or (isinstance(ticket.get("clarifications"), list) and len(ticket["clarifications"]) > 0)
        )
    )

    filtered: list[str] = []
    ticket_id = str(ticket.get("id")) if is_ticket and ticket.get("id") else None

    for q in follow_ups:
        if UNSUPPORTED_SUGGESTION_RE.search(q):
            continue
        if DANGLING_PREPOSITION_RE.search(q):
            continue
        if is_ticket:
            if not has_resolution and re.search(r"\bresolution\b|\bhow\s+was\s+it\s+resolved\b", q, re.I):
                continue
            if not has_clarifications and re.search(r"\bclarification", q, re.I):
                continue
            if not has_dept and re.search(r"\bdepartment\b|\bdept\b", q, re.I):
                continue
            if not has_assignee and re.search(r"\bassign(?:ed|ee)\b", q, re.I):
                continue
            if not has_approver and re.search(r"\bapprover\b", q, re.I):
                continue
            if not has_history and re.search(r"\bhistory\b", q, re.I):
                continue
            if ticket_id and ticket_id not in q:
                base = q.rstrip("?").strip()
                q = f"{base} for {ticket_id}?"
        q_norm = re.sub(r"[^a-z0-9\s]", "", q.lower()).strip()
        if not q_norm or q_norm in asked_norm:
            continue
        filtered.append(q)
        if len(filtered) >= 2:
            break
    return filtered


def _build_grounded_dashboard_suggestions(payload: ChatRequest) -> list[str]:
    metrics = payload.context_data.get("metrics")
    if not isinstance(metrics, dict):
        return []
    total = int(metrics.get("total_tickets") or 0)
    if total == 0:
        return []

    asked_norm = {
        re.sub(r"[^a-z0-9\s]", "", (m.content or "").lower()).strip()
        for m in payload.conversation_history
        if m.role == "user"
    }
    current_norm = re.sub(r"[^a-z0-9\s]", "", (payload.message or "").lower()).strip()
    if current_norm:
        asked_norm.add(current_norm)

    by_prio = metrics.get("by_priority") or {}
    by_status = metrics.get("by_status") or {}
    active = int(metrics.get("active_tickets") or 0)

    candidates: list[str] = []
    if active > 0:
        candidates.append("Which tickets are currently active?")
    if int(by_prio.get("High") or 0) > 0:
        candidates.append("Which tickets have high priority?")
    if int(by_status.get("Clarification Needed") or 0) > 0:
        candidates.append("Which tickets need clarification?")
    if len([v for v in by_prio.values() if isinstance(v, int) and v > 0]) > 1:
        candidates.append("What is the count for each priority level?")
    if int(by_status.get("Pending Approval") or 0) > 0:
        candidates.append("Show pending approval tickets")

    out: list[str] = []
    for c in candidates:
        c_norm = re.sub(r"[^a-z0-9\s]", "", c.lower()).strip()
        if c_norm not in asked_norm:
            out.append(c)
        if len(out) >= 2:
            break
    return out


_AGG_RANKING_WORDS_RE = re.compile(
    r"\b(most|least|highest|lowest|top|fewest|largest|smallest|biggest|rank(?:ed|ing)?|compare|comparison)\b",
    re.IGNORECASE,
)
_AGG_ACTOR_QUESTION_RE = re.compile(
    r"\b(?:who|which\s+(?:support(?:\s+team)?(?:\s+member)?|employee|user|creator|requester|approver|manager|department|dept|category|priority|status))\b"
    r".*\b(?:resolved|created|raised|submitted|approved|rejected|handled|assigned|has|have|with)\b",
    re.IGNORECASE,
)
_AGG_COUNT_BY_RE = re.compile(
    r"\b(?:counts?|how\s+many|number\s+of|volume)\b.*\b(?:by|per|for\s+each|across)\b",
    re.IGNORECASE,
)
_AGG_FOLLOWUP_RE = re.compile(
    r"\b(?:what\s+about|how\s+about|and\s+(?:for|in|by)|only\s+(?:in|for)|now\s+for)\b",
    re.IGNORECASE,
)
_EXPLICIT_LIST_RE = re.compile(
    r"^(?:show|list|display|view|find|get|give\s+me|how\s+many|count|summarize|summary|overview)\b|\b(?:show|list|display|view|give\s+me)\s+(?:all|the)\b",
    re.IGNORECASE,
)
_EXPLICIT_NON_AGG_FILTER_RE = re.compile(
    r"\b(?:critical|high|medium|low|urgent|open|in\s+progress|pending\s+approval|clarification\s+needed|resolved|rejected|active)\b",
    re.IGNORECASE,
)
APPROVAL_TRENDS_RE = re.compile(
    r"\b(?:approval\s+(?:trends?|patterns?|stats|statistics|summary|overview|metrics|rate|breakdown)|approved\s+(?:vs|and)\s+rejected)\b",
    re.IGNORECASE,
)

_AGG_DIM_MAP = {
    "department": ("by_department", "department"),
    "category": ("by_category", "category"),
    "priority": ("by_priority", "priority"),
    "status": ("by_status", "status"),
    "creator": ("by_creator", "employee"),
    "approver": ("by_approver", "approver"),
    "support_member": ("by_support_member", "support member"),
    "resolver": ("by_resolver", "support member (resolver)"),
    "rejector": ("by_rejector", "rejector"),
}


def _detect_aggregate_dimension(text: str) -> str | None:
    low = (text or "").lower()
    if re.search(r"\b(?:resolv(?:e|ed|es|ing)|resolver)\b", low) and re.search(
        r"\b(?:who|which|support|member|agent|engineer|person|someone|most|least|highest|lowest|count|by|per|compare)\b",
        low,
    ):
        return "resolver"
    if re.search(r"\b(?:reject(?:ed|s|ing)?|rejector)\b", low) and re.search(
        r"\b(?:who|which|approver|support|member|person|most|least|highest|lowest|count|by|per|compare)\b",
        low,
    ):
        return "rejector"
    if re.search(r"\b(?:support(?:\s+team)?(?:\s+members?)?|assign(?:ee|ed)|agent|engineer|handled)\b", low):
        return "support_member"
    if re.search(r"\b(?:approv(?:er|ed|es|ing)s?|managers?)\b", low):
        return "approver"
    if re.search(r"\b(?:employees?|creators?|created|raised|submitted|requesters?|users?)\b", low):
        return "creator"
    if re.search(r"\b(?:departments?|depts?)\b", low):
        return "department"
    if re.search(r"\b(?:categor(?:y|ies))\b", low):
        return "category"
    if re.search(r"\b(?:priorit(?:y|ies))\b", low):
        return "priority"
    if re.search(r"\b(?:status(?:es)?)\b", low):
        return "status"
    if re.search(r"\bwho\b", low):
        return "creator"
    return None


def _detect_aggregate_query(
    message: str,
    conversation_history: list[Any] | None = None,
) -> dict[str, str] | None:
    msg = (message or "").strip()
    if not msg:
        return None
    if APPROVAL_TRENDS_RE.search(msg):
        return None

    is_agg = bool(
        _AGG_RANKING_WORDS_RE.search(msg)
        or _AGG_ACTOR_QUESTION_RE.search(msg)
        or _AGG_COUNT_BY_RE.search(msg)
    )
    dim = _detect_aggregate_dimension(msg) if is_agg else None

    is_independent_or_filter = bool(
        _EXPLICIT_LIST_RE.search(msg)
        or (
            _EXPLICIT_NON_AGG_FILTER_RE.search(msg)
            and not _AGG_FOLLOWUP_RE.search(msg)
        )
    )

    if not dim and conversation_history and not is_independent_or_filter:
        if _AGG_FOLLOWUP_RE.search(msg) or len(msg.split()) <= 6:
            user_turns = [
                getattr(m, "content", "") if not isinstance(m, dict) else str(m.get("content") or "")
                for m in conversation_history
                if (getattr(m, "role", None) if not isinstance(m, dict) else m.get("role")) == "user"
            ]
            for prev in reversed(user_turns):
                prev_agg = _detect_aggregate_query(prev, None)
                if prev_agg:
                    explicit_dim_match = re.search(
                        r"\b(?:by|per)\s+(departments?|depts?|categor(?:y|ies)|priorit(?:y|ies)|status(?:es)?|employees?|creators?|approvers?|support)\b",
                        msg,
                        re.I,
                    )
                    dim = (
                        _detect_aggregate_dimension(explicit_dim_match.group(1))
                        if explicit_dim_match
                        else prev_agg["dimension"]
                    )
                    order = "asc" if re.search(r"\b(least|lowest|fewest|smallest)\b", msg, re.I) else prev_agg["order"]
                    return {"dimension": dim, "mode": prev_agg["mode"], "order": order}

    if not dim:
        return None

    order = "asc" if re.search(r"\b(least|lowest|fewest|smallest)\b", msg, re.I) else "desc"
    mode = "compare" if re.search(r"\b(compare|comparison|counts?\s+by|how\s+many|volume)\b", msg, re.I) and not re.search(r"\b(most|least|highest|lowest|fewest|top|who|which)\b", msg, re.I) else "rank"
    return {"dimension": dim, "mode": mode, "order": order}


def _format_aggregate_reply(
    metrics: dict[str, Any],
    spec: dict[str, str],
) -> str:
    dim = spec["dimension"]
    mode = spec["mode"]
    order = spec["order"]
    metric_key, label = _AGG_DIM_MAP[dim]
    raw_map = metrics.get(metric_key) if isinstance(metrics, dict) else None
    items = [
        (str(k), int(v))
        for k, v in (raw_map or {}).items()
        if isinstance(v, (int, float)) and int(v) > 0
    ]

    if not items:
        if dim == "resolver" and (
            int(metrics.get("resolved_without_history") or 0) > 0
            or int((metrics.get("by_status") or {}).get("Resolved") or 0) > 0
        ):
            return (
                "Resolved tickets exist in your authorized view, "
                "but resolution history is unavailable to identify which support member resolved them."
            )
        return f"No {label} data is available for matching tickets in your authorized view."

    if order == "asc":
        items.sort(key=lambda kv: (kv[1], kv[0].lower()))
    else:
        items.sort(key=lambda kv: (-kv[1], kv[0].lower()))

    top_val = items[0][1]
    winners = [k for k, v in items if v == top_val]
    winner_str = ", ".join(f"**{w}**" for w in winners)
    noun = "ticket" if top_val == 1 else "tickets"

    lines = [f"- **{k}**: {v} {'ticket' if v == 1 else 'tickets'}" for k, v in items]
    sections: list[str] = []
    if mode == "rank":
        superlative = "fewest" if order == "asc" else "most"
        verb = "have" if len(winners) > 1 else "has"
        sections.append(
            f"{winner_str} {verb} the {superlative} matching tickets (**{top_val} {noun}**)."
        )
    sections.append(f"**Ticket counts by {label}:**\n" + "\n".join(lines))

    if dim == "resolver" and int(metrics.get("resolved_without_history") or 0) > 0:
        unattributed = int(metrics["resolved_without_history"])
        sections.append(
            f"_Note: {unattributed} resolved {'ticket lacks' if unattributed == 1 else 'tickets lack'} "
            "resolver attribution in resolution history and are excluded._"
        )

    return "\n\n".join(sections)


def _split_and_clean_suggestions(raw_list: list[str] | None) -> list[str]:
    if not isinstance(raw_list, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_list:
        if not isinstance(item, str):
            continue
        # Split if multiple questions were concatenated in a single string
        parts = re.findall(r"[^?\n]+\??", item)
        for p in parts:
            q = p.strip().lstrip("-•0123456789.) ").strip()
            if len(q) < 6:
                continue
            key = q.lower()
            if key not in seen:
                seen.add(key)
                out.append(q[:200])
            if len(out) >= 3:
                return out
    return out


def _is_scope_selection_text(text: str) -> bool:
    t = str(text or "").strip()
    return bool(re.match(r"^(?:1\.?\s*)?my\s+tickets?$|^(?:2\.?\s*)?all\s+tickets?$", t, re.I))


_TYPO_EXACT_MAP = {
    "priorty": "priority",
    "proirity": "priority",
    "pirority": "priority",
    "prioriy": "priority",
    "priorties": "priorities",
    "critcal": "critical",
    "crtical": "critical",
    "critial": "critical",
    "medum": "medium",
    "meidum": "medium",
    "mediam": "medium",
    "categry": "category",
    "catgory": "category",
    "categroy": "category",
    "catagory": "category",
    "categries": "categories",
    "catgories": "categories",
    "subcatgory": "subcategory",
    "subcategry": "subcategory",
    "subcatagory": "subcategory",
    "subcategries": "subcategories",
    "departmnt": "department",
    "departemnt": "department",
    "deparment": "department",
    "deptmnt": "department",
    "empoyee": "employee",
    "employe": "employee",
    "emplyee": "employee",
    "employess": "employees",
    "empoyees": "employees",
    "employes": "employees",
    "emplyees": "employees",
    "employs": "employees",
    "memebers": "members",
    "mebers": "members",
    "membrs": "members",
    "memeber": "member",
    "meber": "member",
    "tickt": "ticket",
    "tiket": "ticket",
    "tickts": "tickets",
    "tikets": "tickets",
    "ticktes": "tickets",
    "pendng": "pending",
    "pnding": "pending",
    "aproval": "approval",
    "approvl": "approval",
    "resoved": "resolved",
    "resolv": "resolved",
    "rejeted": "rejected",
    "rejectd": "rejected",
    "activ": "active",
    "recnt": "recent",
    "recntly": "recently",
    "remaning": "remaining",
    "remaing": "remaining",
    "notifictions": "notifications",
    "notifcations": "notifications",
    "summry": "summary",
    "sumary": "summary",
    "summarze": "summarize",
    "sumarize": "summarize",
    "clarifiction": "clarification",
    "clarifcation": "clarification",
    "webcame": "webcam",
    "webcm": "webcam",
    "keybord": "keyboard",
    "keybard": "keyboard",
    "keyborad": "keyboard",
    "laptp": "laptop",
    "labtop": "laptop",
    "lapotp": "laptop",
    "printr": "printer",
    "pritner": "printer",
    "pasword": "password",
    "passwrd": "password",
    "paswrd": "password",
    "netwrok": "network",
    "netwrk": "network",
    "netowrk": "network",
    "sofware": "software",
    "softwre": "software",
    "sftware": "software",
    "hardwre": "hardware",
    "hrdware": "hardware",
    "facilties": "facilities",
    "facilites": "facilities",
    "acounts": "accounts",
    "accunts": "accounts",
    "finace": "finance",
    "fiannce": "finance",
    "internshp": "internship",
    "intership": "internship",
    "duraton": "duration",
    "durtaion": "duration",
    "botleneck": "bottleneck",
    "bottlneck": "bottleneck",
    "insigth": "insight",
    "insght": "insight",
    "insigt": "insight",
    "insigths": "insights",
    "insghts": "insights",
    "repeted": "repeated",
    "repaeted": "repeated",
    "recuring": "recurring",
    "recurrng": "recurring",
    "asigned": "assigned",
    "assignd": "assigned",
    "asignee": "assignee",
    "assigne": "assignee",
    "reqester": "requester",
    "requestr": "requester",
    "attachement": "attachment",
    "atachment": "attachment",
    "attchment": "attachment",
    "desciption": "description",
    "descripton": "description",
    "discription": "description",
    "manger": "manager",
    "managr": "manager",
    "aprover": "approver",
    "apprver": "approver",
    "suport": "support",
    "supprt": "support",
    "staus": "status",
    "statu": "status",
    "detials": "details",
    "deatils": "details",
    "urget": "urgent",
    "urgnt": "urgent",
    "disply": "display",
    "dispaly": "display",
    "craete": "create",
    "creat": "create",
    "crate": "create",
    "submt": "submit",
    "sbmit": "submit",
    "chagne": "change",
    "chnge": "change",
    "updat": "update",
    "updte": "update",
    "rmove": "remove",
    "remve": "remove",
}

_TYPO_DOMAIN_VOCAB = (
    "priority",
    "priorities",
    "critical",
    "medium",
    "category",
    "categories",
    "subcategory",
    "subcategories",
    "department",
    "departments",
    "employee",
    "employees",
    "member",
    "members",
    "ticket",
    "tickets",
    "pending",
    "approval",
    "resolved",
    "rejected",
    "active",
    "clarification",
    "recent",
    "recently",
    "remaining",
    "notifications",
    "summary",
    "summarize",
    "breakdown",
)


def _edit_distance_within(a: str, b: str, max_dist: int) -> bool:
    if abs(len(a) - len(b)) > max_dist:
        return False
    dp = list(range(len(b) + 1))
    for i, ch_a in enumerate(a, start=1):
        prev = dp[0]
        dp[0] = i
        row_min = dp[0]
        for j, ch_b in enumerate(b, start=1):
            temp = dp[j]
            dp[j] = prev if ch_a == ch_b else 1 + min(prev, dp[j], dp[j - 1])
            prev = temp
            if dp[j] < row_min:
                row_min = dp[j]
        if row_min > max_dist:
            return False
    return dp[-1] <= max_dist


_TYPO_SAFE_WORDS = frozenset(
    {
        "approver", "approvers", "manager", "managers", "support", "creator",
        "created", "assigned", "assignee", "status", "statuses", "requester",
        "detail", "details", "overview", "dashboard", "report", "reports",
        "account", "accounts", "access", "laptop", "printer", "server",
        "issues", "request", "requests", "change", "update", "create",
        "submit", "cancel", "delete", "explain", "insight", "insights",
        "trends", "bottleneck", "repeated",
    }
)


def _normalize_typo_keywords(text: str) -> str:
    s = str(text or "")
    if not s:
        return ""

    def _repl(m: re.Match[str]) -> str:
        word = m.group(0)
        low = word.lower()
        if low in _TYPO_EXACT_MAP:
            return _TYPO_EXACT_MAP[low]
        if low in _TYPO_DOMAIN_VOCAB or low in _TYPO_SAFE_WORDS:
            return word
        if len(low) < 6:
            return word
        for target in _TYPO_DOMAIN_VOCAB:
            if target[0] == low[0] and _edit_distance_within(low, target, 1):
                return target
        return word

    return re.sub(r"\b[A-Za-z]{4,20}\b", _repl, s)


def _resolve_effective_message(payload: ChatRequest) -> str:
    msg = _normalize_typo_keywords((payload.message or "").strip())
    if not _is_scope_selection_text(msg):
        return msg
    orig = payload.context_data.get("original_query")
    if isinstance(orig, str) and orig.strip() and not _is_scope_selection_text(orig):
        return _normalize_typo_keywords(orig.strip())
    for turn in reversed(payload.conversation_history):
        if turn.role == "user" and turn.content and not _is_scope_selection_text(turn.content):
            return _normalize_typo_keywords(turn.content.strip())
    return msg


def _sanitize_user_facing_text(text: str) -> str:
    if not text:
        return ""
    out = str(text)
    # Decode any leaked HTML entities (e.g. &#x20;, &#x77;, &amp;)
    out = html.unescape(html.unescape(out))
    # Remove stray backslash escapes like \*, \_, \#
    out = out.replace("\\*", "*").replace("\\_", "_").replace("\\#", "#")
    # Never expose "Ticket Owner"
    out = re.sub(r"\bTicket\s+Owner\b", "Requester", out, flags=re.IGNORECASE)
    # Replace raw internal/metric snake_case labels with readable text
    raw_label_map = {
        "current_7d": "current 7-day period",
        "previous_7d": "previous 7-day period",
        "stage_wait_duration": "wait duration",
        "total_age_duration": "total age",
        "latest_update": "latest update",
        "insight_supporting_tickets": "supporting tickets",
    }
    for raw_lbl, human_lbl in raw_label_map.items():
        out = re.sub(rf"`?\b{raw_lbl}\b`?", human_lbl, out)
    # Remove leaked internal field notes like "(creator_dept is null)"
    out = re.sub(r"\s*\(?\bcreator_dept\s+is\s+(?:null|None)\)?", "", out, flags=re.IGNORECASE)
    # Replace raw null/None/boolean literals only when standalone field values (never inside phrases like "None found")
    out = re.sub(r"(:(?:\*\*|\*)?\s*)(?:null|None)(?=\s*(?:\n|$|\|))", r"\1Unassigned", out)
    out = re.sub(r"\|\s*(?:null|None)\s*\|", "| Unassigned |", out)
    out = re.sub(r"(:(?:\*\*|\*)?\s*)True(?=\s*(?:\n|$|\|))", r"\1Active", out)
    out = re.sub(r"(:(?:\*\*|\*)?\s*)False(?=\s*(?:\n|$|\|))", r"\1Inactive", out)
    return out


_FIELD_LABELS_RE = (
    r"Title|Category|Subcategory|Sub-Category|Item|Priority|Description|"
    r"Ticket\s+ID|Issue|Current\s+Status|Status|Department|Requester|"
    r"Assigned\s+Support|Created\s+Date|Waiting\s+Duration|Wait\s+Duration|"
    r"Wait|Current\s+Stage|Latest\s+Progress|Pending\s+Action"
)


def _normalize_bold_spacing(text: str) -> str:
    # 1. Fix **Label**:**Value** or **Label:** **Value** on the SAME line -> **Label:** Value (never cross newlines!)
    out = re.sub(
        r"\*\*([A-Za-z][^*\n:]{0,40}?):?\*\*:?[^\S\n]*\*\*([^*\n]+?)\*\*",
        r"**\1:** \2",
        text,
    )
    # Fix missing space after **Label**:Value (without altering existing "**Name**: value" spacing)
    out = re.sub(
        r"\*\*([A-Za-z][^*\n:]{0,40})\*\*:(?=[A-Za-z0-9])",
        r"**\1:** ",
        out,
    )
    # 2. Separate adjacent bold spans joined by hyphen/dash on the same line: **A**-**B** -> **A** - **B**
    out = re.sub(
        r"(\*\*[^*\n]+?\*\*)[^\S\n]*-[^\S\n]*(\*\*[^*\n]+?\*\*)",
        r"\1 - \2",
        out,
    )
    # 3. Ensure spaces before/after complete bold spans when adjacent to alphanumeric chars
    def _pad_bold(m: re.Match[str]) -> str:
        pre = m.group(1) or ""
        span = m.group(2)
        post = m.group(3) or ""
        return f"{pre}{' ' if pre else ''}{span}{' ' if post else ''}{post}"

    out = re.sub(
        r"([A-Za-z0-9])?(\*\*[^*\n]+?\*\*)([A-Za-z0-9])?",
        _pad_bold,
        out,
    )
    return out


_INSIGHT_SECTION_HEADINGS_RE = (
    r"What\s+the\s+Insight\s+Indicates|Bottleneck\s+Ticket\s+Details|"
    r"Observations\s*&\s*Actionable\s+Suggestions|Actionable\s+Observations|"
    r"Period\s+Comparison\s*&\s*Key\s+Metrics|Supporting\s+Ticket\s+Details|"
    r"Trend\s+Observations|Recurring\s+Issue\s+Breakdown|Pattern\s+Observations|Key\s+Findings"
)


def _normalize_insight_sections_and_bullets(text: str) -> str:
    # Convert inline numbered section headings like "**1. What the Insight Indicates - This bottleneck...**"
    # or "2. Bottleneck Ticket Details -" into clean ### headings + normal body paragraph.
    def _fix_section_line(m: re.Match[str]) -> str:
        heading = m.group(1).strip().rstrip("*").strip()
        rest = (m.group(2) or "").strip()
        if rest.endswith("**") and rest.count("**") % 2 == 1:
            rest = rest[:-2].strip()
        if rest.startswith("**") and rest.endswith("**") and len(rest) > 60:
            rest = rest[2:-2].strip()
        return f"### {heading}\n\n{rest}" if rest else f"### {heading}"

    out = re.sub(
        rf"(?m)^(?:\*\*)?(\d+\.\s+(?:{_INSIGHT_SECTION_HEADINGS_RE}))(?:\*\*)?\s*[-–:]?\s*(.*)$",
        _fix_section_line,
        text,
    )
    # Remove trailing standalone dash at end of lines (e.g. "dropouts -")
    out = re.sub(r"(?m)\s+[-–]\s*$", "", out)
    # Split inline " - Field:" / "-Field:" inside ticket detail lines onto separate bullets
    detail_fields = (
        r"Ticket\s+ID|Issue/Title|Current\s+Status|Priority|Department|Requester|"
        r"Current\s+Stage(?:\s*&\s*Waiting\s+Duration)?|Waiting\s+Duration|"
        r"Latest\s+Progress(?:\s*/\s*Pending\s+Action)?|Pending\s+Action"
    )
    out = re.sub(
        rf"([^\s*])\s*[-–]\s*(?=(?:{detail_fields}):)",
        r"\1\n- ",
        out,
    )
    # Ensure standalone or bulleted detail field lines start with "- **Field:** " ONLY inside Insight explanations
    if re.search(rf"(?:{_INSIGHT_SECTION_HEADINGS_RE})", out, re.I) and "Suggested Ticket Draft" not in out:
        out = re.sub(
            rf"(?m)^(?:[ \t]*[-*]\s+)?(?:\*\*)?({detail_fields})(?::\*\*|\*\*:|:)\s*",
            r"- **\1:** ",
            out,
        )
    return out


def _normalize_markdown_blocks(text: str) -> str:
    if not text:
        return ""
    out = _sanitize_user_facing_text(str(text).replace("\r\n", "\n"))
    # Remove stray standalone # lines or trailing #
    out = re.sub(r"(?m)^\s*#{1,6}\s*$", "", out)
    out = re.sub(r"(?m)\s+#+\s*$", "", out)
    # Separate concatenated ticket IDs (e.g. TKT-1001TKT-1002 -> TKT-1001, TKT-1002)
    out = re.sub(r"(\bTKT-\d+)(?=TKT-\d+\b)", r"\1, ", out)
    # Normalize insight section headings, inline detail fields, and trailing dashes
    out = _normalize_insight_sections_and_bullets(out)
    # Normalize bold spacing, label-value pairs, and adjacent bold spans
    out = _normalize_bold_spacing(out)
    # Put standalone draft heading on its own line (with or without colon) and bold any unbolded field label after it
    out = re.sub(
        rf"(^|\n)(\*\*Suggested Ticket Draft:?\*\*)\s+(?:\*\*)?({_FIELD_LABELS_RE})(?:\*\*)?:\s*(?:\*\*)?[^\S\n]*",
        r"\1\2\n\n**\3:** ",
        out,
    )
    out = re.sub(
        r"(^|\n)(\*\*Suggested Ticket Draft:?\*\*)\s+(?=\*\*)",
        r"\1\2\n\n",
        out,
    )
    # Put each ticket field label on its own line when inline (except inside a bullet line)
    def _split_inline_fields(line: str) -> str:
        if re.match(r"^[ \t]*[-*]\s", line):
            return re.sub(r"([A-Za-z0-9\)])\s+-\s+(?=\*\*[A-Za-z])", r"\1\n- ", line)
        out_line = re.sub(
            rf"(?<!^)\s*(\*\*(?:{_FIELD_LABELS_RE}):\*\*)",
            r"\n\n\1",
            line,
        )
        return re.sub(
            r"([)\].!?])\s*(?=(?:Title|Category|Subcategory|Sub-Category|Item|Priority|Description):)",
            r"\1\n\n",
            out_line,
        )

    out = "\n".join(_split_inline_fields(ln) for ln in out.split("\n"))
    # Break inline hyphenated field lists like "TKT-1001 -Issue/Title: ... -Priority: High" or "20d 6h 1m - Latest Progress / Pending Action:"
    out = re.sub(
        r"(\S)\s+-([A-Z][A-Za-z /]+?:\s*|\*\*[A-Za-z])",
        r"\1\n- \2",
        out,
    )
    out = re.sub(
        r"(\S)\s+-\s+(?=(?:Latest\s+Progress(?:\s*/\s*Pending\s+Action)?|Pending\s+Action|Current\s+Status|Current\s+Stage|Waiting\s+Duration):)",
        r"\1\n- ",
        out,
    )
    # Ensure blank line before Markdown headings (### ...), without splitting ### into # + ##
    out = re.sub(r"([^\n#])\s*((?<!#)#{1,4}\s+)", r"\1\n\n\2", out)
    # Ensure numbered bold section headings like "1. **What the Insight Indicates**" start on their own block
    out = re.sub(r"([^\n])\s*(\d+\.\s+\*\*[^*\n]+\*\*)", r"\1\n\n\2", out)
    # Break inline section headings after ":" or inside bullet lines (both "**Heading:**" and "**Bold** words:")
    out = re.sub(
        r"(:)\s+(\*\*[A-Z][^*\n]{2,60}:\*\*)",
        r"\1\n\n\2",
        out,
    )
    out = re.sub(
        r"(?m)^([ \t]*[-*]\s+[^\n]+?)\s+(\*\*[A-Z][^*\n]{2,60}:\*\*|\*\*[A-Z][^*\n]{1,40}\*\*[^\n:]{2,60}:)",
        r"\1\n\n\2",
        out,
    )
    out = re.sub(
        r"([.!?\)])\s+(\*\*[A-Z][^*\n]{2,60}:\*\*|\*\*[A-Z][^*\n]{1,40}\*\*[^\n:]{0,60}:)",
        r"\1\n\n\2",
        out,
    )
    # Put multi-word bold section headings ending in ":**" on their own line before following prose
    out = re.sub(
        r"(?m)^(\*\*(?:Existing|Suggested(?:\s+New)?|Recommended|Available|Summary|Overview|Key\s+Findings|Next\s+Steps|Observations)[^*\n]{0,60}:\*\*)\s+(?=\S)",
        r"\1\n\n",
        out,
    )
    # Break inline numbered steps after sentence punctuation, colon, or between numbered items
    out = re.sub(r"([.:!?\)])\s*(\d+\.\s+(?=[A-Za-z*`]))", r"\1\n\2", out)
    out = re.sub(r"(?m)^([ \t]*\d+\.\s+[^\n]+?)\s+(\d+\.\s+(?=[A-Z*`]))", r"\1\n\2", out)
    # Break inline asterisk bullets ("Label: * Item 1 * Item 2") onto separate "- " lines
    out = re.sub(r"([.:!?\)])\s*(?<!\*)\*(?!\*)\s+(?=[A-Za-z0-9*`\"\[])", r"\1\n- ", out)
    out = re.sub(r"([A-Za-z0-9\)\"'\]])\s+(?<!\*)\*(?!\*)\s+(?=[A-Z0-9*`\"\[])", r"\1\n- ", out)
    # Break inline hyphen bullets after sentence punctuation, colon, or closing paren
    out = re.sub(r"([.:!?\)])\s*-\s+(?=[A-Za-z0-9*`\"\[])", r"\1\n- ", out)
    # Normalize leading "* " bullets to "- " for consistent list handling
    out = re.sub(r"(?m)^[ \t]*\*\s+", "- ", out)
    # Ensure blank line after a heading or section label ending in ":" (or ":**") before a bullet or numbered list
    out = re.sub(
        r"^(#{1,4}\s+[^\n]+|(?![ \t]*(?:[-*]|\d+\.)\s)[^\n#]+:(?:\*\*)?)\n([-\d])",
        r"\1\n\n\2",
        out,
        flags=re.MULTILINE,
    )
    # Ensure blank line after a bullet/numbered item before a heading or bold section label
    out = re.sub(r"^([ \t]*(?:[-*]|\d+\.)\s+[^\n]+)\n(#{1,4}\s+|\*\*[^\n]+?:)", r"\1\n\n\2", out, flags=re.MULTILINE)
    # Ensure blank line after Markdown heading before paragraph text
    out = re.sub(r"^(#{1,4}\s+[^\n]+)\n([^\n#\-*\d])", r"\1\n\n\2", out, flags=re.MULTILINE)
    # Promote single newline before any standalone bold field label (**Label:**) to a paragraph break
    # so CommonMark never collapses consecutive **Field:** value lines onto one line
    out = re.sub(r"([^\n])\n(\*\*[A-Za-z][^*\n]{0,45}:\*\*)", r"\1\n\n\2", out)
    # Strip redundant "(under <Category>)" from bullet items when a preceding heading/intro already names <Category>
    seen_intros: list[str] = []
    cleaned_lines: list[str] = []
    for ln in out.split("\n"):
        if re.match(r"^[ \t]*-\s+", ln):
            m_under = re.search(r"\s*\(under\s+([^()\n]+?)\)\s*$", ln, re.IGNORECASE)
            if m_under and any(m_under.group(1).strip().lower() in intro for intro in seen_intros):
                ln = ln[: m_under.start()].rstrip()
        elif ln.strip():
            seen_intros.append(ln.lower())
        cleaned_lines.append(ln)
    out = "\n".join(cleaned_lines)
    # Collapse 3+ newlines to 2
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


def _describe_filters_and_scope(
    active_filters: dict[str, Any] | None,
    scope: str = "my_dashboard",
) -> tuple[str, str]:
    filters = active_filters if isinstance(active_filters, dict) else {}
    scope_label = "All Tickets" if scope == "all_dashboard" else "My Tickets"

    pre_parts: list[str] = []
    priorities = filters.get("priorities")
    if isinstance(priorities, list) and len(priorities) > 0:
        pre_parts.append(f"{'/'.join(str(p) for p in priorities)}-priority")

    statuses = filters.get("statuses")
    if isinstance(statuses, list) and len(statuses) > 0:
        if len(statuses) >= 4 and "Open" in statuses and "In Progress" in statuses:
            pre_parts.append("Active")
        else:
            pre_parts.append(", ".join(str(s) for s in statuses))

    category = filters.get("category")
    if category:
        pre_parts.append(str(category))

    sub_category = filters.get("sub_category")
    if sub_category:
        pre_parts.append(str(sub_category))

    post_parts: list[str] = []
    department = filters.get("department")
    if department:
        post_parts.append(f"in {department}")
    requester = filters.get("requester")
    if requester:
        post_parts.append(f"created by {requester}")
    assignee = filters.get("assignee")
    if assignee:
        post_parts.append("unassigned" if assignee == "__UNASSIGNED__" else f"assigned to {assignee}")
    date_range = filters.get("dateRange")
    if isinstance(date_range, dict) and date_range.get("label"):
        post_parts.append(str(date_range["label"]))
    if filters.get("item"):
        pre_parts.append(str(filters["item"]))
    if filters.get("search_topic"):
        post_parts.append(f'matching "{filters["search_topic"]}"')
    if filters.get("sort_order") == "newest":
        post_parts.append("(most recent first)")
    elif filters.get("sort_order") == "oldest":
        post_parts.append("(oldest first)")
    excl_labels: list[str] = []
    for k in (
        "exclude_priorities",
        "exclude_statuses",
        "exclude_categories",
        "exclude_sub_categories",
        "exclude_items",
        "exclude_departments",
        "exclude_ticket_ids",
    ):
        vals = filters.get(k)
        if isinstance(vals, list) and vals:
            excl_labels.extend(str(v) for v in vals if v)
    if excl_labels:
        post_parts.append(f"excluding {', '.join(excl_labels)}")

    desc = " ".join(pre_parts).strip()
    if post_parts:
        desc = f"{desc} {' '.join(post_parts)}".strip()
    return desc, scope_label


def _format_ticket_list_reply(
    tickets: list[dict[str, Any]],
    total_count: int,
    metrics: dict[str, Any] | None = None,
    active_filters: dict[str, Any] | None = None,
    page_offset: int = 0,
    remaining_count: int | None = None,
    scope: str = "my_dashboard",
) -> str:
    filter_desc, scope_label = _describe_filters_and_scope(active_filters, scope)
    filter_prefix = f"{filter_desc} " if filter_desc else ""

    if total_count == 0 or not tickets:
        return f"No matching {filter_prefix}tickets were found in **{scope_label}**."

    shown = tickets[:10]
    lines = []
    for t in shown:
        tid = str(t.get("id") or "").strip()
        title = re.sub(r"\s+", " ", str(t.get("title") or "")).strip()
        status = re.sub(r"\s+", " ", str(t.get("status") or "")).strip()
        if tid and title and status:
            lines.append(f"- **{tid}** – {title} – {status}")
        elif tid and title:
            lines.append(f"- **{tid}** – {title}")
        elif tid:
            lines.append(f"- **{tid}**")

    rem = (
        int(remaining_count)
        if remaining_count is not None
        else max(0, total_count - (page_offset + len(shown)))
    )
    noun = "ticket" if total_count == 1 else "tickets"
    subject = f"{filter_prefix}{noun}".strip()

    if page_offset > 0:
        start_num = page_offset + 1
        end_num = page_offset + len(shown)
        if rem > 0:
            header = f"Showing {subject} **{start_num}–{end_num}** of **{total_count}** in **{scope_label}** (**{rem}** remaining):"
        else:
            header = f"Showing {subject} **{start_num}–{end_num}** of **{total_count}** in **{scope_label}** (all shown):"
    elif rem > 0:
        header = f"Found **{total_count} {subject}** in **{scope_label}** (showing first {len(lines)}; **{rem}** remaining):"
    else:
        header = f"Found **{total_count} {subject}** in **{scope_label}**:"
    return header + "\n\n" + "\n".join(lines)


def _strip_internal_ids_from_text(text: str) -> str:
    if not text:
        return ""
    cleaned = INTERNAL_ID_PATTERN.sub("", str(text))
    cleaned = re.sub(r"[^\S\n]{2,}", " ", cleaned)
    return cleaned.strip()


def _extract_authorized_ticket_ids(context_data: dict[str, Any]) -> set[str]:
    ids: set[str] = set()
    for key in ("tickets", "matching_tickets", "tickets_detail", "insight_supporting_tickets"):
        items = context_data.get(key)
        if isinstance(items, list):
            for t in items:
                if isinstance(t, dict) and t.get("id"):
                    ids.add(str(t["id"]))
    ticket = context_data.get("ticket")
    if isinstance(ticket, dict) and ticket.get("id"):
        ids.add(str(ticket["id"]))
    return ids


def _redact_unauthorized_ids(text: str, authorized_ids: set[str]) -> str:
    if not text:
        return ""
    cleaned = TKT_PATTERN.sub(
        lambda m: m.group(0) if m.group(0) in authorized_ids else "",
        str(text),
    )
    cleaned = re.sub(r"[^\S\n]{2,}", " ", cleaned)
    cleaned = re.sub(r"[^\S\n]+([.,;:!?])", r"\1", cleaned)
    return cleaned.strip()


def _to_int_or_none(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def _validate_draft_patch(raw_patch: Any, context_data: dict[str, Any]) -> TicketDraftPatch | None:
    if not isinstance(raw_patch, dict):
        return None
    categories = {c.get("category_id"): c for c in (context_data.get("categories") or []) if isinstance(c, dict)}
    subcategories = {s.get("sub_category_id"): s for s in (context_data.get("sub_categories") or []) if isinstance(s, dict)}
    items = {i.get("item_id"): i for i in (context_data.get("items") or []) if isinstance(i, dict)}

    cat_id = _to_int_or_none(raw_patch.get("category_id"))
    sub_id = _to_int_or_none(raw_patch.get("sub_category_id"))
    item_id = _to_int_or_none(raw_patch.get("item_id"))

    if cat_id is None or cat_id not in categories:
        cat_name_q = str(raw_patch.get("category") or raw_patch.get("category_name") or "").strip().lower()
        cat_id = next(
            (cid for cid, c in categories.items() if str(c.get("name") or "").strip().lower() == cat_name_q),
            None,
        )

    if sub_id is None or sub_id not in subcategories or (cat_id is not None and subcategories[sub_id].get("category_id") != cat_id):
        sub_name_q = str(raw_patch.get("sub_category") or raw_patch.get("sub_category_name") or "").strip().lower()
        sub_id = next(
            (
                sid
                for sid, s in subcategories.items()
                if str(s.get("name") or "").strip().lower() == sub_name_q
                and (cat_id is None or s.get("category_id") == cat_id)
            ),
            None,
        )
        if sub_id is not None and cat_id is None:
            cat_id = subcategories[sub_id].get("category_id")

    if item_id is None or item_id not in items or (sub_id is not None and items[item_id].get("sub_category_id") != sub_id):
        item_name_q = str(raw_patch.get("item") or raw_patch.get("item_name") or "").strip().lower()
        item_id = next(
            (
                iid
                for iid, it in items.items()
                if str(it.get("name") or "").strip().lower() == item_name_q
                and (sub_id is None or it.get("sub_category_id") == sub_id)
            ),
            None,
        )
        if item_id is not None and sub_id is None:
            sub_id = items[item_id].get("sub_category_id")
            if sub_id in subcategories and cat_id is None:
                cat_id = subcategories[sub_id].get("category_id")

    priority = raw_patch.get("priority")
    if priority not in ("Low", "Medium", "High", "Critical"):
        priority = None

    title = str(raw_patch["title"])[:255] if raw_patch.get("title") else None
    description = str(raw_patch["description"])[:2000] if raw_patch.get("description") else None

    if not any([cat_id, sub_id, item_id, priority, title, description]):
        return None

    return TicketDraftPatch(
        category_id=cat_id,
        category_name=categories[cat_id].get("name") if cat_id in categories else None,
        sub_category_id=sub_id,
        sub_category_name=subcategories[sub_id].get("name") if sub_id in subcategories else None,
        item_id=item_id,
        item_name=items[item_id].get("name") if item_id in items else None,
        priority=priority,
        title=title,
        description=description,
    )


def _extract_draft_patch_from_reply(
    reply_text: str,
    user_message: str,
) -> dict[str, Any] | None:
    if not reply_text:
        return None

    def _grab(label_pat: str) -> str | None:
        m = re.search(
            rf"(?:^|\n)\s*(?:\*\*)?(?:{label_pat})(?:\*\*)?:\s*(?:\*\*)?([^\n*]+?)(?:\*\*)?\s*(?=\n|$)",
            reply_text,
            re.I,
        )
        return m.group(1).strip() if m and m.group(1).strip() else None

    cat_name = _grab(r"Category")
    sub_name = _grab(r"Subcategory|Sub-Category|Sub Category")
    item_name = _grab(r"Item")
    priority = _grab(r"Priority")
    title = _grab(r"Title|Short Description")
    description = _grab(r"Description")

    if not any([cat_name, sub_name, item_name, title, description]):
        return None

    if not title:
        if item_name:
            title = f"{item_name} issue"
        else:
            cleaned_msg = re.sub(
                r"^(?:please\s+)?(?:create|draft|raise|open|submit)\s+(?:a\s+)?(?:new\s+)?ticket\s+(?:for|about|regarding)?\s*",
                "",
                (user_message or "").strip(),
                flags=re.I,
            ).strip(" .?!")
            if cleaned_msg:
                title = cleaned_msg[:1].upper() + cleaned_msg[1:]

    return {
        "category_name": cat_name,
        "sub_category_name": sub_name,
        "item_name": item_name,
        "priority": priority or "Medium",
        "title": title,
        "description": description,
    }


def _validate_master_data_patch(raw_patch: Any, context_data: dict[str, Any]) -> MasterDataPatch | None:
    if not isinstance(raw_patch, dict):
        return None
    entity_type = raw_patch.get("entity_type")
    if entity_type not in ("category", "subCategory", "item"):
        return None

    name = str(raw_patch.get("name") or "").strip()[:100]
    if len(name) < 2:
        return None

    valid_depts = {str(d.get("name")) for d in (context_data.get("departments") or []) if isinstance(d, dict) and d.get("name")}
    valid_cats = {c.get("category_id") for c in (context_data.get("categories") or []) if isinstance(c, dict)}
    valid_subs = {s.get("sub_category_id") for s in (context_data.get("sub_categories") or []) if isinstance(s, dict)}

    depts = [str(d) for d in (raw_patch.get("departments") or []) if str(d) in valid_depts][:20]
    cat_id = raw_patch.get("category_id") if raw_patch.get("category_id") in valid_cats else None
    sub_id = raw_patch.get("sub_category_id") if raw_patch.get("sub_category_id") in valid_subs else None

    return MasterDataPatch(
        entity_type=entity_type,
        name=name,
        departments=depts if entity_type == "category" else [],
        category_id=cat_id if entity_type in ("subCategory", "item") else None,
        sub_category_id=sub_id if entity_type == "item" else None,
    )


_CATALOG_STOPWORDS = frozenset(
    {
        "the", "a", "an", "is", "are", "was", "were", "be", "been", "being",
        "to", "of", "and", "or", "in", "on", "at", "for", "with", "my", "our",
        "user", "ticket", "issue", "problem", "request", "having", "experiencing",
        "cannot", "cant", "not", "working", "unable", "create", "new", "please",
    }
)


def _tokenize_catalog_text(text: str) -> set[str]:
    norm = re.sub(r"\bwi[\s-]?fi\b", "wifi", (text or "").lower())
    norm = re.sub(r"\bweb[\s-]?cam(?:e|era)?s?\b", "webcam", norm)
    raw_words = re.findall(r"[a-z0-9]+", norm)
    tokens = {
        tok
        for tok in raw_words
        if len(tok) >= 2 and tok not in _CATALOG_STOPWORDS
    }
    # Also include adjacent word pairs joined (e.g., "web cam" -> "webcam", "key board" -> "keyboard")
    for idx in range(len(raw_words) - 1):
        w1, w2 = raw_words[idx], raw_words[idx + 1]
        if w1 not in _CATALOG_STOPWORDS and w2 not in _CATALOG_STOPWORDS:
            tokens.add(f"{w1}{w2}")
    return tokens


def _extract_nested_catalog(context_data: dict[str, Any]) -> list[dict[str, Any]]:
    raw_catalog = context_data.get("catalog")
    if isinstance(raw_catalog, list) and raw_catalog:
        return [c for c in raw_catalog if isinstance(c, dict)]
    flat_cats = [c for c in (context_data.get("categories") or []) if isinstance(c, dict)]
    flat_subs = [s for s in (context_data.get("sub_categories") or []) if isinstance(s, dict)]
    flat_items = [i for i in (context_data.get("items") or []) if isinstance(i, dict)]
    if not flat_cats:
        return []
    items_by_sub: dict[Any, list[dict[str, Any]]] = {}
    for it in flat_items:
        items_by_sub.setdefault(it.get("sub_category_id"), []).append(
            {"item_id": it.get("item_id"), "item": it.get("name")}
        )
    subs_by_cat: dict[Any, list[dict[str, Any]]] = {}
    for sub in flat_subs:
        sid = sub.get("sub_category_id")
        subs_by_cat.setdefault(sub.get("category_id"), []).append(
            {
                "sub_category_id": sid,
                "sub_category": sub.get("name"),
                "items": items_by_sub.get(sid, []),
            }
        )
    return [
        {
            "category_id": cat.get("category_id"),
            "category": cat.get("name"),
            "sub_categories": subs_by_cat.get(cat.get("category_id"), []),
        }
        for cat in flat_cats
    ]


def _recommend_catalog_for_issue(
    issue_text: str,
    catalog: list[dict[str, Any]],
) -> tuple[str, str, str] | None:
    issue_tokens = _tokenize_catalog_text(issue_text)
    if not issue_tokens or not isinstance(catalog, list):
        return None
    best_score = 0
    best_tuple: tuple[str, str, str] | None = None
    for cat in catalog:
        if not isinstance(cat, dict):
            continue
        cat_name = str(cat.get("category") or "").strip()
        cat_tokens = _tokenize_catalog_text(cat_name)
        for sub in cat.get("sub_categories") or []:
            if not isinstance(sub, dict):
                continue
            sub_name = str(sub.get("sub_category") or "").strip()
            sub_tokens = _tokenize_catalog_text(sub_name)
            for item in sub.get("items") or []:
                if not isinstance(item, dict):
                    continue
                item_name = str(item.get("item") or "").strip()
                item_tokens = _tokenize_catalog_text(item_name)
                score = (
                    len(issue_tokens & item_tokens) * 3
                    + len(issue_tokens & sub_tokens) * 2
                    + len(issue_tokens & cat_tokens)
                )
                if score > best_score:
                    best_score = score
                    best_tuple = (cat_name, sub_name, item_name)
    return best_tuple if best_score > 0 else None


_SOFTWARE_INDICATORS = frozenset(
    {
        "software", "app", "apps", "application", "applications", "program", "programs",
        "zoom", "teams", "webex", "meet", "skype", "slack", "browser", "chrome", "edge",
        "firefox", "driver", "drivers", "install", "uninstall", "update", "crash", "crashing",
        "license", "licence", "subscription", "office", "outlook", "excel", "word", "vpn",
        "client", "portal", "login", "bug", "ui", "os", "windows", "macos",
    }
)


def _get_active_new_ticket_state(payload: ChatRequest) -> dict[str, Any]:
    form_state = payload.context_data.get("form_state") or payload.context_data.get("current_form") or {}
    history = payload.conversation_history or []
    prev_assistant_msg = ""
    extracted_from_hist: dict[str, Any] = {}
    history_user_msgs: list[str] = []

    for h in history:
        role = getattr(h, "role", None) or (h.get("role") if isinstance(h, dict) else "")
        content = str(getattr(h, "content", None) or (h.get("content") if isinstance(h, dict) else "") or "").strip()
        if not content:
            continue
        if role == "user":
            history_user_msgs.append(content)
        elif role == "assistant":
            prev_assistant_msg = content
            if "Suggested Ticket Draft" in content and not extracted_from_hist:
                extracted_from_hist = _extract_draft_patch_from_reply(content, "") or {}

    if not extracted_from_hist:
        for h in reversed(history):
            role = getattr(h, "role", None) or (h.get("role") if isinstance(h, dict) else "")
            content = str(getattr(h, "content", None) or (h.get("content") if isinstance(h, dict) else "") or "").strip()
            if role == "assistant" and "Suggested Ticket Draft" in content:
                extracted_from_hist = _extract_draft_patch_from_reply(content, "") or {}
                break

    return {
        "title": str(form_state.get("title") or extracted_from_hist.get("title") or "").strip(),
        "desc": str(form_state.get("desc") or extracted_from_hist.get("description") or "").strip(),
        "cat": str(form_state.get("cat") or extracted_from_hist.get("category_name") or "").strip(),
        "sub": str(form_state.get("sub") or extracted_from_hist.get("sub_category_name") or "").strip(),
        "item": str(form_state.get("item") or extracted_from_hist.get("item_name") or "").strip(),
        "priority": str(form_state.get("priority") or extracted_from_hist.get("priority") or "Medium").strip(),
        "history_user_msgs": history_user_msgs,
        "prev_assistant_msg": prev_assistant_msg,
    }


def _is_detail_expansion_request(msg: str) -> bool:
    return bool(
        re.search(
            r"\b(?:make\s+(?:the\s+)?(?:ticket\s+)?description\s+more\s+detailed|expand\s+(?:the\s+)?description|"
            r"add\s+more\s+details?\s+(?:to\s+(?:the\s+)?description)?|more\s+detailed\s+description)\b",
            (msg or "").strip(),
            re.I,
        )
    )


def _is_awaiting_description_clarification(prev_assistant_msg: str) -> bool:
    return "before updating the description" in (prev_assistant_msg or "").lower()


def _is_boilerplate_desc(desc: str) -> bool:
    low = (desc or "").strip().lower()
    return (
        not low
        or low.startswith("user reported an issue")
        or low.startswith("experiencing an issue with")
        or low.startswith("please provide")
    )


def _collect_user_fact_segments(state: dict[str, Any]) -> list[str]:
    facts: list[str] = []
    seen: set[str] = set()
    # Only consider user turns from the current ticket-drafting segment (skip earlier insight/dashboard queries)
    raw_hist = list(state.get("history_user_msgs", []))
    ticket_segment: list[str] = []
    for item in reversed(raw_hist):
        low_item = str(item or "").strip().lower()
        if re.match(
            r"^(?:explain\b.*\binsight|show\b|list\b|summarize\b|summary\b|how\s+many\b|which\b|what\s+(?:is|are)\b|who\b|submit\b|cancel\b)",
            low_item,
        ):
            break
        ticket_segment.append(item)
    ticket_segment.reverse()

    candidates = [*ticket_segment]
    if state.get("desc") and not _is_boilerplate_desc(state["desc"]):
        candidates.append(state["desc"])

    for raw_txt in candidates:
        txt = str(raw_txt or "").strip()
        if not txt:
            continue
        if _is_detail_expansion_request(txt):
            continue
        if re.match(
            r"^(?:change|switch|set|update|move|keep|yes|ok|okay|no|confirm|proceed|submit|explain|show|list|summarize)\b",
            txt,
            re.I,
        ):
            continue
        cleaned = re.sub(
            r"^(?:please\s+)?(?:create|raise|open|draft|submit|log|make)\s+(?:a\s+)?(?:new\s+)?ticket\s*(?:for|about|regarding|on)?\s*",
            "",
            txt,
            flags=re.I,
        ).strip()
        if not cleaned or len(cleaned) < 4:
            continue
        key = cleaned.lower().rstrip(".")
        if key not in seen:
            seen.add(key)
            facts.append(cleaned.rstrip(".") + ".")
    return facts


def _has_sufficient_description_facts(state: dict[str, Any], facts: list[str]) -> bool:
    if len(facts) >= 2:
        return True
    if len(facts) == 1:
        words = [w for w in re.findall(r"[A-Za-z0-9]+", facts[0]) if len(w) >= 2]
        if len(words) >= 14 and facts[0].lower().rstrip(".") != (state.get("desc") or "").strip().lower().rstrip("."):
            return True
    return False


def _build_detail_clarification_reply(state: dict[str, Any]) -> str:
    title = state.get("title") or "your ticket"
    return (
        f"Before updating the description for **{title}**, could you share a few more details?\n\n"
        "1. When did the issue start, and does it happen consistently or intermittently?\n"
        "2. What exact symptoms or error message do you see?\n"
        "3. Which application(s), device, or task is affected?"
    )


def _build_draft_reply_from_fields(
    title: str,
    cat_name: str,
    sub_name: str,
    item_name: str,
    priority: str,
    desc: str,
    lead_in: str = "",
) -> str:
    prefix = f"{lead_in}\n\n" if lead_in else ""
    return (
        f"{prefix}**Suggested Ticket Draft**\n\n"
        f"**Title:** {title}\n\n"
        f"**Category:** {cat_name}\n\n"
        f"**Subcategory:** {sub_name}\n\n"
        f"**Item:** {item_name}\n\n"
        f"**Priority:** {priority}\n\n"
        f"**Description:** {desc}\n\n"
        "---\n\n"
        "Can I submit this ticket now, or would you like to change any field or add an attachment?"
    )


def _match_catalog_category(target_text: str, catalog: list[dict[str, Any]]) -> dict[str, Any] | None:
    low = re.sub(r"[^a-z0-9\s&]", " ", (target_text or "").lower()).strip()
    low = re.sub(r"\s+", " ", low)
    if not low:
        return None
    # Exact match first
    for c in catalog:
        cname = str(c.get("category") or "").strip().lower()
        if cname == low:
            return c
    # Whole-phrase or token overlap match
    target_tokens = {w for w in re.findall(r"[a-z0-9]+", low) if len(w) >= 3 and w not in {"and", "the", "category"}}
    for c in catalog:
        cname = str(c.get("category") or "").strip().lower()
        if low in cname or cname in low:
            return c
        c_tokens = {w for w in re.findall(r"[a-z0-9]+", cname) if len(w) >= 3 and w not in {"and", "the"}}
        if target_tokens and (target_tokens & c_tokens):
            return c
    return None


def _pick_best_sub_and_item_in_category(
    issue_text: str,
    cat_obj: dict[str, Any],
) -> tuple[str, str]:
    rec = _recommend_catalog_for_issue(issue_text, [cat_obj])
    if rec:
        return rec[1], rec[2]
    subs = cat_obj.get("sub_categories") or []
    first_sub = subs[0] if subs and isinstance(subs[0], dict) else {}
    sub_name = str(first_sub.get("sub_category") or "").strip()
    items = first_sub.get("items") or []
    first_item = items[0] if items and isinstance(items[0], dict) else {}
    item_name = str(first_item.get("item") or "").strip()
    return sub_name, item_name


def _assess_category_relevance(
    issue_text: str,
    req_cat_obj: dict[str, Any],
    catalog: list[dict[str, Any]],
) -> tuple[bool, str]:
    req_cat_name = str(req_cat_obj.get("category") or "").strip()
    recommended = _recommend_catalog_for_issue(issue_text, catalog)
    if recommended and recommended[0].lower() == req_cat_name.lower():
        return True, ""

    issue_tokens = _tokenize_catalog_text(issue_text)
    if "software" in req_cat_name.lower() or "application" in req_cat_name.lower():
        if issue_tokens & _SOFTWARE_INDICATORS:
            return True, ""
        return (
            False,
            f"The current title and description do not indicate a software, application, or meeting-tool problem, so **{req_cat_name}** does not match the issue.",
        )

    rec_in_cat = _recommend_catalog_for_issue(issue_text, [req_cat_obj])
    if rec_in_cat:
        return True, ""

    return False, f"**{req_cat_name}** is unrelated and not suitable for this issue."


def _is_draft_retrieval_request(msg: str) -> bool:
    return bool(
        re.search(
            r"\b(?:where\s+is\s+(?:my\s+|the\s+)?(?:ticket\s+)?draft|"
            r"(?:show|view|open|resume|get|display|return\s+to|back\s+to|continue|find)\s+"
            r"(?:my\s+|the\s+)?(?:current\s+|active\s+|ticket\s+)?draft|"
            r"my\s+(?:current\s+|active\s+)?(?:ticket\s+)?draft)\b",
            (msg or "").strip(),
            re.I,
        )
    )


def _extract_single_field_edit(msg: str) -> tuple[str | None, str]:
    """Detect explicit single-field updates for priority, title, or description."""
    text = (msg or "").strip()
    if not text:
        return None, ""
    m_pr = re.search(
        r"\b(?:change|set|update|make|switch)\s+(?:the\s+)?(?:ticket\s+|draft\s+)?priority\s+(?:to\s+)?(critical|high|medium|low)\b",
        text,
        re.I,
    )
    if m_pr:
        return "priority", m_pr.group(1).capitalize()
    m_title = re.search(
        r"\b(?:change|set|update|edit|rename)\s+(?:the\s+)?(?:ticket\s+|draft\s+)?title\s+(?:to\s+|:\s*)(.+)$",
        text,
        re.I,
    )
    if m_title:
        val = m_title.group(1).strip().strip("\"'").strip()
        if val:
            return "title", val[:120]
    m_desc = re.search(
        r"\b(?:change|set|update|edit|replace)\s+(?:the\s+)?(?:ticket\s+|draft\s+)?description\s+(?:to\s+|:\s*)(.+)$",
        text,
        re.I,
    )
    if m_desc:
        val = m_desc.group(1).strip().strip("\"'").strip()
        if val:
            return "description", val[:2000]
    return None, ""


def _match_catalog_sub_or_item(
    target_text: str,
    catalog: list[dict[str, Any]],
    prefer_kind: str = "",
) -> tuple[dict[str, Any] | None, str, str]:
    """Find a matching (category_obj, sub_category_name, item_name) by subcategory or item name."""
    cleaned = re.sub(
        r"\b(?:please|instead|now|thanks|thank\s+you|for\s+this\s+ticket)\b",
        "",
        (target_text or "").strip(),
        flags=re.IGNORECASE,
    )
    raw = re.sub(r"[?.!,\"']+$", "", cleaned.strip()).strip().lower()
    if not raw:
        return None, "", ""

    def _match_item() -> tuple[dict[str, Any] | None, str, str]:
        for cat in catalog:
            if not isinstance(cat, dict):
                continue
            for sub in cat.get("sub_categories") or []:
                if not isinstance(sub, dict):
                    continue
                s_name = str(sub.get("sub_category") or "").strip()
                for it in sub.get("items") or []:
                    i_name = str(it.get("item") if isinstance(it, dict) else it or "").strip()
                    if i_name and (i_name.lower() == raw or raw in i_name.lower() or i_name.lower() in raw):
                        return cat, s_name, i_name
        return None, "", ""

    def _match_sub() -> tuple[dict[str, Any] | None, str, str]:
        for cat in catalog:
            if not isinstance(cat, dict):
                continue
            for sub in cat.get("sub_categories") or []:
                if not isinstance(sub, dict):
                    continue
                s_name = str(sub.get("sub_category") or "").strip()
                if s_name and (s_name.lower() == raw or raw in s_name.lower() or s_name.lower() in raw):
                    items = sub.get("items") or []
                    first_item = ""
                    if items:
                        first_item = str(items[0].get("item") if isinstance(items[0], dict) else items[0] or "").strip()
                    return cat, s_name, first_item
        return None, "", ""

    if prefer_kind.startswith("sub"):
        res = _match_sub()
        if res[0] is not None:
            return res
        res = _match_item()
        if res[0] is not None:
            return res
    else:
        res = _match_item()
        if res[0] is not None:
            return res
        res = _match_sub()
        if res[0] is not None:
            return res

    # Token-overlap fallback for slightly reworded subcategory or item names
    raw_tokens = set(_tokenize_catalog_text(raw))
    if raw_tokens:
        best_score = 0
        best_match: tuple[dict[str, Any] | None, str, str] = (None, "", "")
        for cat in catalog:
            if not isinstance(cat, dict):
                continue
            for sub in cat.get("sub_categories") or []:
                if not isinstance(sub, dict):
                    continue
                s_name = str(sub.get("sub_category") or "").strip()
                items = sub.get("items") or []
                first_item = (
                    str(items[0].get("item") if isinstance(items[0], dict) else items[0] or "").strip()
                    if items
                    else ""
                )
                sub_overlap = len(raw_tokens & set(_tokenize_catalog_text(s_name)))
                if sub_overlap > best_score:
                    best_score = sub_overlap
                    best_match = (cat, s_name, first_item)
                for it in items:
                    i_name = str(it.get("item") if isinstance(it, dict) else it or "").strip()
                    item_overlap = len(raw_tokens & set(_tokenize_catalog_text(i_name)))
                    if item_overlap > best_score or (
                        item_overlap == best_score and item_overlap > 0 and not prefer_kind.startswith("sub")
                    ):
                        best_score = item_overlap
                        best_match = (cat, s_name, i_name)
        if best_score > 0:
            return best_match

    return None, "", ""


def _build_draft_retrieval_response(payload: ChatRequest) -> ChatResponse:
    nt_state = _get_active_new_ticket_state(payload)
    if nt_state["title"] or nt_state["desc"] or nt_state["cat"]:
        validated = _validate_draft_patch(
            {
                "category_name": nt_state["cat"],
                "sub_category_name": nt_state["sub"],
                "item_name": nt_state["item"],
                "priority": nt_state["priority"] or "Medium",
                "title": nt_state["title"],
                "description": nt_state["desc"],
            },
            payload.context_data,
        )
        cat_v = (validated.category_name if validated else None) or nt_state["cat"]
        sub_v = (validated.sub_category_name if validated else None) or nt_state["sub"]
        item_v = (validated.item_name if validated else None) or nt_state["item"]
        prio_v = (validated.priority if validated else None) or nt_state["priority"] or "Medium"
        title_v = (validated.title if validated else None) or nt_state["title"]
        desc_v = (validated.description if validated else None) or nt_state["desc"]
        reply = _build_draft_reply_from_fields(
            title_v,
            cat_v,
            sub_v,
            item_v,
            prio_v,
            desc_v,
            lead_in="Here is your current ticket draft:",
        )
        return ChatResponse(
            reply=reply,
            needs_more_info=False,
            draft_patch=validated,
            follow_up_questions=_ensure_follow_up_questions([], payload, "new_ticket", draft_patch=validated),
        )
    return ChatResponse(
        reply=(
            "You don't have an active ticket draft yet. Describe the issue you want to report, "
            "and I will prepare a ticket draft for you."
        ),
        needs_more_info=False,
        draft_patch=None,
        follow_up_questions=_ensure_follow_up_questions([], payload, "new_ticket"),
    )


def _check_unrelated_classification_change(
    payload: ChatRequest,
    draft_patch: TicketDraftPatch,
) -> tuple[str | None, TicketDraftPatch | None, bool | None]:
    """Validate category/subcategory/item modifications against the issue context.
    Returns (override_reply, override_patch, override_needs_more_info).
    When no override is needed, returns (None, None, None).
    """
    msg = (payload.message or "").strip()
    state = _get_active_new_ticket_state(payload)
    catalog = _extract_nested_catalog(payload.context_data)
    prev_asst = state["prev_assistant_msg"]

    # Handle reply to a prior classification mismatch prompt
    if "Are you sure you want to switch to" in prev_asst:
        m_pending = re.search(
            r"Are you sure you want to switch to \*\*([^*]+?)\*\*",
            prev_asst,
        )
        pending_label = m_pending.group(1).strip() if m_pending else ""
        low_msg = msg.lower()
        pending_cat_low = pending_label.split("→")[0].strip().lower() if pending_label else ""
        wants_keep = bool(
            re.search(r"\b(?:keep|preserve|original|existing|recommended|cancel|stay|no|don'?t\s+switch)\b", low_msg)
        )
        wants_switch = (
            not wants_keep
            and bool(
                re.search(r"^(?:yes|yeah|yep|ok|okay|sure|proceed|confirm|switch)\b", low_msg)
                or (pending_cat_low and pending_cat_low in low_msg)
            )
        )
        if wants_keep:
            # Check if the user explicitly named a specific catalog category alongside "keep" (e.g., "ok keep hardware only")
            named_cat_obj = None
            for c_obj in catalog:
                if not isinstance(c_obj, dict):
                    continue
                c_nm = str(c_obj.get("category") or "").strip()
                c_low = c_nm.lower()
                if not c_low or c_low == pending_cat_low:
                    continue
                c_first = re.split(r"[\s&/]+", c_low)[0]
                if c_low in low_msg or (len(c_first) >= 4 and re.search(rf"\b{re.escape(c_first)}\b", low_msg)):
                    named_cat_obj = c_obj
                    break

            issue_blob = f"{state['title']} {state['desc']} {' '.join(state['history_user_msgs'])}"
            if named_cat_obj and str(named_cat_obj.get("category") or "").strip().lower() != (state["cat"] or "").strip().lower():
                k_cat = str(named_cat_obj.get("category") or "")
                k_sub, k_item = _pick_best_sub_and_item_in_category(issue_blob, named_cat_obj)
                keep_lead = f"Kept **{k_cat} → {k_sub} → {k_item}** as requested."
            else:
                rec = _recommend_catalog_for_issue(issue_blob, catalog)
                k_cat = state["cat"] or (rec[0] if rec else draft_patch.category_name or "")
                k_sub = state["sub"] or (rec[1] if rec else draft_patch.sub_category_name or "")
                k_item = state["item"] or (rec[2] if rec else draft_patch.item_name or "")
                keep_lead = "Kept the existing relevant classification."

            validated = _validate_draft_patch(
                {
                    "category_name": k_cat,
                    "sub_category_name": k_sub,
                    "item_name": k_item,
                    "priority": state["priority"],
                    "title": state["title"] or draft_patch.title,
                    "description": state["desc"] or draft_patch.description,
                },
                payload.context_data,
            )
            if validated:
                reply = _build_draft_reply_from_fields(
                    validated.title or state["title"],
                    validated.category_name or k_cat,
                    validated.sub_category_name or k_sub,
                    validated.item_name or k_item,
                    validated.priority or state["priority"],
                    validated.description or state["desc"],
                    lead_in=keep_lead,
                )
                return reply, validated, False

        if wants_switch and pending_label:
            pending_parts = [p.strip() for p in pending_label.split("→") if p.strip()]
            p_cat = pending_parts[0] if pending_parts else ""
            cat_obj = _match_catalog_category(p_cat, catalog)
            if cat_obj:
                c_name = str(cat_obj.get("category") or p_cat)
                issue_blob = f"{state['title']} {state['desc']}"
                s_name = pending_parts[1] if len(pending_parts) > 1 else ""
                i_name = pending_parts[2] if len(pending_parts) > 2 else ""
                if not s_name or not i_name:
                    best_s, best_i = _pick_best_sub_and_item_in_category(issue_blob, cat_obj)
                    s_name = s_name or best_s
                    i_name = i_name or best_i
                validated = _validate_draft_patch(
                    {
                        "category_name": c_name,
                        "sub_category_name": s_name,
                        "item_name": i_name,
                        "priority": state["priority"],
                        "title": state["title"] or draft_patch.title,
                        "description": state["desc"] or draft_patch.description,
                    },
                    payload.context_data,
                )
                if validated:
                    reply = _build_draft_reply_from_fields(
                        validated.title or state["title"],
                        validated.category_name or c_name,
                        validated.sub_category_name or s_name,
                        validated.item_name or i_name,
                        validated.priority or state["priority"],
                        validated.description or state["desc"],
                        lead_in=f"Updated the classification to **{validated.category_name} → {validated.sub_category_name} → {validated.item_name}** as confirmed.",
                    )
                    return reply, validated, False
        return None, None, None

    if not re.search(
        r"\b(?:change|switch|set|update|move|use)\b.*\b(?:sub[\s-]*categor(?:y|ies)|categor(?:y|ies)|items?)\b",
        msg,
        re.I,
    ):
        return None, None, None

    prior_parts = [
        state["title"],
        state["desc"],
        *[
            um
            for um in state["history_user_msgs"]
            if not re.search(r"\b(?:change|switch|set|update|move|use)\b.*\b(?:sub[\s-]*categor|categor|item|priority)\b", um, re.I)
        ],
    ]
    prior_text = " ".join(p for p in prior_parts if p)
    issue_text = prior_text or " ".join(
        part
        for part in [
            str(draft_patch.title or "").strip(),
            str(draft_patch.description or "").strip(),
        ]
        if part
    )
    if not catalog:
        return None, None, None

    recommended = _recommend_catalog_for_issue(issue_text, catalog)
    req_cat = (draft_patch.category_name or "").strip()
    req_sub = (draft_patch.sub_category_name or "").strip()
    req_item = (draft_patch.item_name or "").strip()
    explicit_sub_or_item = False
    target_kind = ""
    m_cat_msg = re.search(
        r"\b(?:change|switch|set|update|move|use)\b.*?\b(sub[\s-]*categor(?:y|ies)|categor(?:y|ies)|items?)\s+(?:to\s+)?(.+)$",
        msg,
        re.I,
    )
    req_cat_obj = None
    if m_cat_msg:
        target_kind = m_cat_msg.group(1).lower()
        target_val = m_cat_msg.group(2).strip()
        if target_kind.startswith(("sub", "item")):
            sub_cat_obj, matched_sub, matched_item = _match_catalog_sub_or_item(
                target_val, catalog, prefer_kind=target_kind
            )
            if sub_cat_obj:
                req_cat_obj = sub_cat_obj
                req_cat = str(sub_cat_obj.get("category") or "")
                req_sub = matched_sub
                req_item = matched_item
                explicit_sub_or_item = True
        if not req_cat_obj:
            req_cat_obj = _match_catalog_category(target_val, catalog)
            if req_cat_obj:
                req_cat = str(req_cat_obj.get("category") or "")
                req_sub = ""
                req_item = ""
    if not req_cat_obj:
        req_cat_obj = _match_catalog_category(req_cat, catalog)
    if not req_cat_obj:
        return None, None, None

    is_rel, mismatch_reason = _assess_category_relevance(issue_text, req_cat_obj, catalog)
    if is_rel and explicit_sub_or_item and (req_sub or req_item):
        issue_tokens = set(_tokenize_catalog_text(issue_text))
        if target_kind.startswith("item") and req_item:
            target_tokens = set(_tokenize_catalog_text(req_item))
        else:
            target_tokens = set(_tokenize_catalog_text(f"{req_sub} {req_item}"))
        rec_in_cat = _recommend_catalog_for_issue(issue_text, [req_cat_obj])
        rec_sub_in_cat = rec_in_cat[1] if rec_in_cat else ""
        rec_item_in_cat = rec_in_cat[2] if rec_in_cat else ""
        matches_rec = (
            (req_sub and rec_sub_in_cat and req_sub.lower() == rec_sub_in_cat.lower())
            and (not req_item or not rec_item_in_cat or req_item.lower() == rec_item_in_cat.lower())
        )
        if not matches_rec and not (issue_tokens & target_tokens):
            is_rel = False
            chosen_lbl = " → ".join(p for p in (req_cat, req_sub, req_item) if p)
            mismatch_reason = f"**{chosen_lbl}** does not match the current ticket title and description."

    if not is_rel:
        rec_cat = state["cat"] or (recommended[0] if recommended else "Hardware & Devices")
        rec_sub = state["sub"] or (recommended[1] if recommended else "")
        rec_item = state["item"] or (recommended[2] if recommended else "")
        rec_parts = [p for p in (rec_cat, rec_sub, rec_item) if p]
        rec_label = " → ".join(rec_parts)
        issue_label = str(state["title"] or draft_patch.title or "this issue").strip()
        if not req_sub or not req_item:
            best_s, best_i = _pick_best_sub_and_item_in_category(issue_text, req_cat_obj)
            req_sub = req_sub or best_s
            req_item = req_item or best_i
        req_parts = [p for p in (req_cat, req_sub, req_item) if p]
        req_label = " → ".join(req_parts) if req_parts else req_cat
        prompt_text = (
            f"{mismatch_reason}\n\n"
            f"For **{issue_label}**, the recommended classification is **{rec_label}**.\n\n"
            f"Are you sure you want to switch to **{req_label}**, or should I keep **{rec_label}**?"
        )
        return prompt_text, None, True

    # Category/subcategory/item IS relevant: preserve explicit sub/item if provided, else pick best; preserve title/priority/description
    best_sub, best_item = _pick_best_sub_and_item_in_category(issue_text, req_cat_obj)
    final_sub = req_sub if explicit_sub_or_item and req_sub else (best_sub or req_sub)
    final_item = req_item if explicit_sub_or_item and req_item else (best_item or req_item)
    preserved = _validate_draft_patch(
        {
            "category_name": str(req_cat_obj.get("category") or req_cat),
            "sub_category_name": final_sub,
            "item_name": final_item,
            "priority": state["priority"] or draft_patch.priority,
            "title": state["title"] or draft_patch.title,
            "description": state["desc"] or draft_patch.description,
        },
        payload.context_data,
    )
    if preserved:
        reply = _build_draft_reply_from_fields(
            preserved.title or "",
            preserved.category_name or req_cat,
            preserved.sub_category_name or final_sub,
            preserved.item_name or final_item,
            preserved.priority or "Medium",
            preserved.description or "",
        )
        return reply, preserved, False
    return None, None, None


def _build_new_ticket_fallback_raw(payload: ChatRequest) -> dict[str, Any] | None:
    msg = (payload.message or "").strip()
    if not msg:
        return None
    state = _get_active_new_ticket_state(payload)
    catalog = _extract_nested_catalog(payload.context_data)

    existing_title = state["title"]
    existing_desc = state["desc"]
    existing_cat = state["cat"]
    existing_sub = state["sub"]
    existing_item = state["item"]
    existing_pr = state["priority"] or "Medium"

    is_detail_req = _is_detail_expansion_request(msg)
    single_field_kind, single_field_val = _extract_single_field_edit(msg)
    is_prio_req = single_field_kind == "priority"
    is_title_or_desc_req = single_field_kind in ("title", "description")
    is_cat_req = bool(re.search(r"\b(?:change|switch|set|update|move|use)\b.*\b(?:categor(?:y|ies)|subcategor(?:y|ies)|sub-categor(?:y|ies)|items?)\b", msg, re.I))
    is_clarif_answer = _is_awaiting_description_clarification(state["prev_assistant_msg"]) and not (is_prio_req or is_cat_req or is_title_or_desc_req)
    is_switch_reply = "Are you sure you want to switch to" in state["prev_assistant_msg"]

    if is_switch_reply and existing_title:
        dummy_patch = TicketDraftPatch(
            category_name=existing_cat or None,
            sub_category_name=existing_sub or None,
            item_name=existing_item or None,
            priority=existing_pr if existing_pr in ("Low", "Medium", "High", "Critical") else "Medium",
            title=existing_title,
            description=existing_desc,
        )
        ov_reply, ov_patch, ov_needs = _check_unrelated_classification_change(payload, dummy_patch)
        if ov_reply and ov_patch:
            return {
                "reply": ov_reply,
                "needs_more_info": bool(ov_needs),
                "has_sufficient_data": True,
                "referenced_ticket_ids": [],
                "follow_up_questions": [],
                "draft_patch": ov_patch.model_dump(),
            }

    if is_detail_req and existing_title:
        facts = _collect_user_fact_segments(state)
        if not _has_sufficient_description_facts(state, facts):
            return {
                "reply": _build_detail_clarification_reply(state),
                "needs_more_info": True,
                "has_sufficient_data": True,
                "referenced_ticket_ids": [],
                "follow_up_questions": [],
                "draft_patch": None,
            }
        revised_desc = " ".join(facts)
        return {
            "reply": _build_draft_reply_from_fields(
                existing_title, existing_cat, existing_sub, existing_item, existing_pr, revised_desc
            ),
            "needs_more_info": False,
            "has_sufficient_data": True,
            "referenced_ticket_ids": [],
            "follow_up_questions": [],
            "draft_patch": {
                "title": existing_title,
                "description": revised_desc,
                "priority": existing_pr,
                "category_name": existing_cat,
                "sub_category_name": existing_sub,
                "item_name": existing_item,
            },
        }

    if is_clarif_answer and existing_title:
        user_detail = msg.rstrip(".") + "."
        base_facts = [
            f
            for f in _collect_user_fact_segments(state)
            if f.lower().rstrip(".") != user_detail.lower().rstrip(".")
        ]
        if base_facts:
            revised_desc = f"{' '.join(base_facts)} {user_detail}".strip()
        elif not _is_boilerplate_desc(existing_desc):
            revised_desc = f"{existing_desc.rstrip('.')} {user_detail}".strip()
        else:
            revised_desc = f"{existing_title}: {user_detail}"
        rec = _recommend_catalog_for_issue(f"{existing_title} {revised_desc}", catalog)
        cat_name = rec[0] if rec else existing_cat
        sub_name = rec[1] if rec else existing_sub
        item_name = rec[2] if rec else existing_item
        return {
            "reply": _build_draft_reply_from_fields(
                existing_title, cat_name, sub_name, item_name, existing_pr, revised_desc
            ),
            "needs_more_info": False,
            "has_sufficient_data": True,
            "referenced_ticket_ids": [],
            "follow_up_questions": [],
            "draft_patch": {
                "title": existing_title,
                "description": revised_desc,
                "priority": existing_pr,
                "category_name": cat_name,
                "sub_category_name": sub_name,
                "item_name": item_name,
            },
        }

    if (is_prio_req or is_cat_req or is_title_or_desc_req) and existing_title:
        title = existing_title
        cat_name, sub_name, item_name = existing_cat, existing_sub, existing_item
        priority = existing_pr
        desc = existing_desc or f"Experiencing an issue with {title}."

        if is_prio_req:
            priority = single_field_val
        elif single_field_kind == "title":
            title = single_field_val
        elif single_field_kind == "description":
            desc = single_field_val
        elif is_cat_req:
            m_cat = re.search(
                r"\b(?:change|switch|set|update|move|use)\b.*\b(categor(?:y|ies)|subcategor(?:y|ies)|sub-categor(?:y|ies)|items?)\s+(?:to\s+)?(.+)$",
                msg,
                re.I,
            )
            if m_cat:
                t_kind = m_cat.group(1).lower()
                t_val = m_cat.group(2).strip()
                if t_kind.startswith(("sub", "item")):
                    sub_cat_obj, m_sub, m_item = _match_catalog_sub_or_item(t_val, catalog)
                    if sub_cat_obj:
                        cat_name = str(sub_cat_obj.get("category") or cat_name)
                        sub_name = m_sub or sub_name
                        item_name = m_item or item_name
                else:
                    matched_cat = _match_catalog_category(t_val, catalog)
                    if matched_cat:
                        cat_name = str(matched_cat.get("category") or cat_name)
                        sub_name, item_name = _pick_best_sub_and_item_in_category(f"{title} {desc}", matched_cat)
    else:
        issue_seed = re.sub(
            r"^(?:please\s+)?(?:create|raise|open|draft|submit|log|make)\s+(?:a\s+)?(?:new\s+)?ticket\s*(?:for|about|regarding|on)?\s*",
            "",
            msg,
            flags=re.I,
        ).strip() or existing_title
        if not issue_seed:
            return None
        rec = _recommend_catalog_for_issue(issue_seed, catalog)
        if rec:
            cat_name, sub_name, item_name = rec
        else:
            others_cat = next(
                (c for c in catalog if isinstance(c, dict) and str(c.get("category") or "").strip().lower() == "others"),
                None,
            )
            if others_cat:
                cat_name = str(others_cat.get("category") or "Others").strip()
                subs = others_cat.get("sub_categories") or []
                first_sub = subs[0] if subs and isinstance(subs[0], dict) else {}
                sub_name = str(first_sub.get("sub_category") or "General Request").strip()
                items = first_sub.get("items") or []
                first_item = items[0] if items and isinstance(items[0], dict) else {}
                item_name = str(first_item.get("item") or "Other").strip()
            else:
                cat_name, sub_name, item_name = ("Others", "General Request", "Other")
        title = (item_name if rec and item_name else issue_seed.rstrip(".!?").capitalize())[:120]
        priority = "Medium"
        if re.search(r"\bcritical\b", msg, re.I):
            priority = "Critical"
        elif re.search(r"\bhigh\b", msg, re.I):
            priority = "High"
        elif re.search(r"\blow\b", msg, re.I):
            priority = "Low"
        desc = existing_desc if len(existing_desc) >= 10 else (
            f"Experiencing an issue with {issue_seed.rstrip('.')}, affecting normal work and requiring support assistance."
        )

    return {
        "reply": _build_draft_reply_from_fields(title, cat_name, sub_name, item_name, priority, desc),
        "needs_more_info": False,
        "has_sufficient_data": True,
        "referenced_ticket_ids": [],
        "follow_up_questions": [],
        "draft_patch": {
            "title": title,
            "description": desc,
            "priority": priority,
            "category_name": cat_name,
            "sub_category_name": sub_name,
            "item_name": item_name,
        },
    }


async def generate_chat_reply(payload: ChatRequest) -> ChatResponse:
    is_new_ticket = (
        payload.page == "new_ticket"
        or payload.context_data.get("scope") == "new_ticket"
    )
    if is_new_ticket:
        raw_msg_fast = (payload.message or "").strip()
        if _is_draft_retrieval_request(raw_msg_fast):
            return _build_draft_retrieval_response(payload)

        if re.match(
            r"^(?:i\s+)?(?:need\s+to\s+|want\s+to\s+|would\s+like\s+to\s+|please\s+)?(?:create|raise|open|draft|log|submit|make)\s+(?:a\s+)?(?:new\s+)?(?:one|ticket)\s*[.!?]*$",
            raw_msg_fast,
            re.I,
        ):
            return ChatResponse(
                reply=(
                    "Sure — what issue or request would you like to create a ticket for? "
                    "Please describe the problem briefly, and I will draft the ticket for you."
                ),
                needs_more_info=True,
                draft_patch=None,
                follow_up_questions=[],
            )

        nt_fast = _get_active_new_ticket_state(payload)
        if nt_fast["title"]:
            base_fast_patch = _validate_draft_patch(
                {
                    "category_name": nt_fast["cat"],
                    "sub_category_name": nt_fast["sub"],
                    "item_name": nt_fast["item"],
                    "priority": nt_fast["priority"] or "Medium",
                    "title": nt_fast["title"],
                    "description": nt_fast["desc"],
                },
                payload.context_data,
            )

            # Fast-path 1: pending classification-switch confirmation ("Yes, proceed" / "Keep existing")
            if "Are you sure you want to switch to" in nt_fast["prev_assistant_msg"] and base_fast_patch:
                ov_reply, ov_patch, ov_needs = _check_unrelated_classification_change(payload, base_fast_patch)
                if ov_reply is not None:
                    return ChatResponse(
                        reply=_normalize_markdown_blocks(ov_reply),
                        needs_more_info=bool(ov_needs),
                        draft_patch=ov_patch,
                        follow_up_questions=[]
                        if ov_needs
                        else _ensure_follow_up_questions([], payload, "new_ticket", draft_patch=ov_patch),
                    )

            # Fast-path 2: unambiguous single-field edits (priority, title, description)
            sf_kind_fast, sf_val_fast = _extract_single_field_edit(raw_msg_fast)
            if sf_kind_fast:
                upd_fields = {
                    "category_name": nt_fast["cat"],
                    "sub_category_name": nt_fast["sub"],
                    "item_name": nt_fast["item"],
                    "priority": nt_fast["priority"] or "Medium",
                    "title": nt_fast["title"],
                    "description": nt_fast["desc"],
                }
                if sf_kind_fast == "priority":
                    upd_fields["priority"] = sf_val_fast
                elif sf_kind_fast == "title":
                    upd_fields["title"] = sf_val_fast
                elif sf_kind_fast == "description":
                    upd_fields["description"] = sf_val_fast
                validated_fast = _validate_draft_patch(upd_fields, payload.context_data)
                if validated_fast:
                    fast_reply = _build_draft_reply_from_fields(
                        validated_fast.title or upd_fields["title"],
                        validated_fast.category_name or upd_fields["category_name"],
                        validated_fast.sub_category_name or upd_fields["sub_category_name"],
                        validated_fast.item_name or upd_fields["item_name"],
                        validated_fast.priority or upd_fields["priority"],
                        validated_fast.description or upd_fields["description"],
                    )
                    return ChatResponse(
                        reply=_normalize_markdown_blocks(fast_reply),
                        needs_more_info=False,
                        draft_patch=validated_fast,
                        follow_up_questions=_ensure_follow_up_questions([], payload, "new_ticket", draft_patch=validated_fast),
                    )

            # Fast-path 3: detail expansion follow-up ("Make the description more detailed")
            if _is_detail_expansion_request(raw_msg_fast):
                facts_fast = _collect_user_fact_segments(nt_fast)
                if not _has_sufficient_description_facts(nt_fast, facts_fast):
                    return ChatResponse(
                        reply=_normalize_markdown_blocks(_build_detail_clarification_reply(nt_fast)),
                        needs_more_info=True,
                        draft_patch=None,
                        follow_up_questions=[],
                    )
                factual_desc_fast = " ".join(facts_fast)[:2000]
                validated_det_fast = _validate_draft_patch(
                    {
                        "category_name": nt_fast["cat"],
                        "sub_category_name": nt_fast["sub"],
                        "item_name": nt_fast["item"],
                        "priority": nt_fast["priority"] or "Medium",
                        "title": nt_fast["title"],
                        "description": factual_desc_fast,
                    },
                    payload.context_data,
                )
                if validated_det_fast:
                    det_reply = _build_draft_reply_from_fields(
                        validated_det_fast.title or nt_fast["title"],
                        validated_det_fast.category_name or nt_fast["cat"],
                        validated_det_fast.sub_category_name or nt_fast["sub"],
                        validated_det_fast.item_name or nt_fast["item"],
                        validated_det_fast.priority or nt_fast["priority"] or "Medium",
                        validated_det_fast.description or factual_desc_fast,
                    )
                    return ChatResponse(
                        reply=_normalize_markdown_blocks(det_reply),
                        needs_more_info=False,
                        draft_patch=validated_det_fast,
                        follow_up_questions=_ensure_follow_up_questions([], payload, "new_ticket", draft_patch=validated_det_fast),
                    )

            # Fast-path 4: explicit category/subcategory/item change matching catalog
            if (
                base_fast_patch
                and re.search(
                    r"\b(?:change|switch|set|update|move|use)\b.*\b(?:sub[\s-]*categor(?:y|ies)|categor(?:y|ies)|items?)\b",
                    raw_msg_fast,
                    re.I,
                )
            ):
                ov_reply, ov_patch, ov_needs = _check_unrelated_classification_change(payload, base_fast_patch)
                if ov_reply is not None:
                    return ChatResponse(
                        reply=_normalize_markdown_blocks(ov_reply),
                        needs_more_info=bool(ov_needs),
                        draft_patch=ov_patch,
                        follow_up_questions=[]
                        if ov_needs
                        else _ensure_follow_up_questions([], payload, "new_ticket", draft_patch=ov_patch),
                    )

    messages = build_chat_messages(payload)
    try:
        raw = await generate_json_chat(
            messages,
            num_predict=220 if is_new_ticket else 750,
        )
    except OllamaUnavailableError:
        if is_new_ticket:
            fallback_raw = _build_new_ticket_fallback_raw(payload)
            if fallback_raw is not None:
                raw = fallback_raw
            else:
                raise
        else:
            raise
    if not isinstance(raw, dict):
        raise OllamaUnavailableError("Malformed chat JSON from Ollama")

    authorized_ids = _extract_authorized_ticket_ids(payload.context_data)
    raw_reply_field = str(raw.get("reply") or raw.get("clarification_question") or "").strip()
    reply_text = _strip_internal_ids_from_text(
        _redact_unauthorized_ids(
            (raw_reply_field or "I could not generate a response from the available data.")[:2500],
            authorized_ids,
        )
    )

    refs: list[str] = []
    seen_refs: set[str] = set()
    for raw_tid in raw.get("referenced_ticket_ids") or []:
        for tid in TKT_PATTERN.findall(str(raw_tid)):
            if tid in authorized_ids and tid not in seen_refs:
                seen_refs.add(tid)
                refs.append(tid[:50])
                if len(refs) >= 10:
                    break
        if len(refs) >= 10:
            break

    needs_more_info = bool(raw.get("needs_more_info", False))
    has_sufficient_data = bool(raw.get("has_sufficient_data", True))

    if needs_more_info and payload.page in ("new_ticket", "master_data"):
        follow_ups = []
    else:
        follow_ups = []
        seen_fq: set[str] = set()
        for raw_q in raw.get("follow_up_questions") or []:
            if not isinstance(raw_q, str):
                continue
            for part in raw_q.splitlines():
                q = _strip_internal_ids_from_text(
                    _redact_unauthorized_ids(part.strip()[:200], authorized_ids)
                )
                if q and q not in seen_fq:
                    seen_fq.add(q)
                    follow_ups.append(q)
                    if len(follow_ups) >= 3:
                        break
            if len(follow_ups) >= 3:
                break
        follow_ups = _filter_grounded_follow_ups(follow_ups, payload, has_sufficient_data)

    requested_breakdowns = _detect_requested_breakdowns(payload.message or "")
    aggregate_spec = (
        None
        if (SUMMARY_QUESTION_RE.search(payload.message or "") or requested_breakdowns)
        else _detect_aggregate_query(payload.message or "", payload.conversation_history)
    )
    total_matching_count: int | None = None
    remaining_ticket_ids: list[str] = []
    is_ticket_list = False

    if payload.context_data.get("ticket_lookup_error"):
        reply_text = "I could not find that ticket, or you do not have permission to view it."
        refs = []
        follow_ups = []
        has_sufficient_data = False
    elif (
        payload.page in ("my_dashboard", "all_dashboard")
        and payload.context_data.get("scope") != "ticket_detail"
        and not payload.context_data.get("ticket")
        and not TKT_PATTERN.search(payload.message or "")
        and isinstance(payload.context_data.get("metrics"), dict)
    ):
        effective_scope = str(payload.context_data.get("scope") or payload.page)
        if APPROVAL_TRENDS_RE.search(payload.message or "") and isinstance(
            payload.context_data.get("approval_summary"), dict
        ):
            reply_text = _format_approval_trends_reply(
                payload.context_data["approval_summary"], effective_scope
            )
            refs = []
            follow_ups = []
            is_ticket_list = False
        elif LONGEST_WAIT_RE.search(payload.message or ""):
            reply_text = _format_longest_waiting_reply(
                payload.context_data.get("longest_waiting_ticket"),
                tickets=payload.context_data.get("longest_waiting_tickets"),
                message=payload.message or "",
                active_filters=payload.context_data.get("active_filters") or {},
            )
            lwt = payload.context_data.get("longest_waiting_ticket")
            tid = str(lwt["id"]) if isinstance(lwt, dict) and lwt.get("id") else None
            refs = [tid] if tid else []
            follow_ups = []
            is_ticket_list = False
        elif SUMMARY_QUESTION_RE.search(payload.message or ""):
            formatted = _format_dashboard_summary_reply(payload.context_data["metrics"], effective_scope)
            if formatted:
                reply_text = formatted
                refs = []
                follow_ups = _build_grounded_dashboard_suggestions(payload)
        elif requested_breakdowns:
            formatted = _format_breakdown_reply(payload.context_data["metrics"], requested_breakdowns)
            if formatted:
                reply_text = formatted
                refs = []
                follow_ups = []
        elif aggregate_spec:
            reply_text = _format_aggregate_reply(payload.context_data["metrics"], aggregate_spec)
            refs = []
            remaining_ticket_ids = []
            is_ticket_list = False
            follow_ups = []
        elif _is_safe_deterministic_count_question(
            payload.message or "", payload.context_data.get("active_filters")
        ):
            raw_fc = payload.context_data.get("filtered_count")
            total_cnt = (
                int(raw_fc)
                if raw_fc is not None
                else int((payload.context_data.get("metrics") or {}).get("total_tickets") or 0)
            )
            reply_text = _format_ticket_count_reply(
                payload.context_data["metrics"],
                payload.context_data.get("active_filters") or {},
                total_cnt,
                effective_scope,
                payload.message or "",
            )
            refs = []
            remaining_ticket_ids = []
            is_ticket_list = False
            total_matching_count = total_cnt
            follow_ups = _ensure_follow_up_questions(
                _build_grounded_dashboard_suggestions(payload),
                payload,
                effective_scope,
            )
        elif isinstance(payload.context_data.get("matching_tickets"), list):
            matching = [t for t in payload.context_data["matching_tickets"] if isinstance(t, dict) and t.get("id")]
            raw_fc = payload.context_data.get("filtered_count")
            total_matching_count = int(raw_fc) if raw_fc is not None else len(matching)
            page_offset = int(payload.context_data.get("page_offset") or 0)
            raw_rem_cnt = payload.context_data.get("remaining_count")
            remaining_count = (
                int(raw_rem_cnt)
                if raw_rem_cnt is not None
                else max(0, total_matching_count - (page_offset + len(matching[:10])))
            )
            active_filters = payload.context_data.get("active_filters") or {}
            has_filter = bool(
                active_filters.get("priorities")
                or active_filters.get("statuses")
                or active_filters.get("category")
                or active_filters.get("sub_category")
                or active_filters.get("item")
                or active_filters.get("department")
                or active_filters.get("dateRange")
                or active_filters.get("requester")
                or active_filters.get("assignee")
                or active_filters.get("exclude_priorities")
                or active_filters.get("exclude_statuses")
                or active_filters.get("exclude_categories")
                or active_filters.get("exclude_sub_categories")
                or active_filters.get("exclude_items")
                or active_filters.get("exclude_departments")
                or active_filters.get("exclude_ticket_ids")
                or active_filters.get("search_topic")
                or active_filters.get("sort_order")
            )
            msg_stripped = (payload.message or "").strip()
            has_unparsed_analytical = bool(_ANALYTICAL_UNPARSED_QUALIFIERS_RE.search(msg_stripped))
            if not has_unparsed_analytical and (
                has_filter or _BARE_ALL_TICKETS_LIST_RE.match(msg_stripped)
            ):
                is_ticket_list = True
                reply_text = _format_ticket_list_reply(
                    matching,
                    total_matching_count,
                    payload.context_data["metrics"],
                    active_filters,
                    page_offset=page_offset,
                    remaining_count=remaining_count,
                    scope=effective_scope,
                )
                refs = []
                if total_matching_count > 10:
                    detailed_set = {str(t["id"]) for t in matching[:10]}
                    raw_rem = payload.context_data.get("remaining_ticket_ids")
                    candidates = (
                        [str(x) for x in raw_rem if x]
                        if isinstance(raw_rem, list) and len(raw_rem) > 0
                        else [str(t["id"]) for t in matching[10:]]
                    )
                    seen_rem: set[str] = set()
                    for tid in candidates:
                        if tid not in detailed_set and tid not in seen_rem:
                            seen_rem.add(tid)
                            remaining_ticket_ids.append(tid[:50])
                            if len(remaining_ticket_ids) >= 200:
                                break
            else:
                refs = [str(t["id"]) for t in matching[:15]]
            follow_ups = _ensure_follow_up_questions(
                ["Show remaining tickets"]
                if is_ticket_list and remaining_count > 0
                else _build_grounded_dashboard_suggestions(payload),
                payload,
                effective_scope,
            )

    draft_patch = None
    is_new_ticket_scope = (
        payload.page == "new_ticket"
        or payload.context_data.get("scope") == "new_ticket"
    )
    if is_new_ticket_scope:
        nt_state = _get_active_new_ticket_state(payload)
        catalog = _extract_nested_catalog(payload.context_data)
        raw_msg = (payload.message or "").strip()

        if not needs_more_info:
            draft_patch = _validate_draft_patch(raw.get("draft_patch"), payload.context_data)
            if draft_patch is None:
                fallback_raw = _extract_draft_patch_from_reply(
                    _normalize_markdown_blocks(reply_text),
                    payload.message or "",
                )
                if fallback_raw:
                    draft_patch = _validate_draft_patch(fallback_raw, payload.context_data)

        # 0. Explicit draft retrieval ("Where is my draft?", "Show my draft", "Resume my draft")
        if _is_draft_retrieval_request(raw_msg):
            return _build_draft_retrieval_response(payload)

        # 0b. Single-field edit preservation (priority, title, description): never reset untouched fields
        sf_kind, sf_val = _extract_single_field_edit(raw_msg)
        if sf_kind and (nt_state["title"] or draft_patch):
            base_title = nt_state["title"] or (draft_patch.title if draft_patch else "")
            base_desc = nt_state["desc"] or (draft_patch.description if draft_patch else "")
            base_cat = nt_state["cat"] or (draft_patch.category_name if draft_patch else "")
            base_sub = nt_state["sub"] or (draft_patch.sub_category_name if draft_patch else "")
            base_item = nt_state["item"] or (draft_patch.item_name if draft_patch else "")
            base_prio = nt_state["priority"] or (draft_patch.priority if draft_patch else "Medium")
            if sf_kind == "priority":
                base_prio = sf_val
            elif sf_kind == "title":
                base_title = sf_val
            elif sf_kind == "description":
                base_desc = sf_val
            validated_sf = _validate_draft_patch(
                {
                    "category_name": base_cat,
                    "sub_category_name": base_sub,
                    "item_name": base_item,
                    "priority": base_prio,
                    "title": base_title,
                    "description": base_desc,
                },
                payload.context_data,
            )
            if validated_sf:
                draft_patch = validated_sf
                reply_text = _build_draft_reply_from_fields(
                    validated_sf.title or base_title,
                    validated_sf.category_name or base_cat,
                    validated_sf.sub_category_name or base_sub,
                    validated_sf.item_name or base_item,
                    validated_sf.priority or base_prio,
                    validated_sf.description or base_desc,
                )
                needs_more_info = False

        # 1. Detail expansion follow-up: ask clarification if facts are insufficient, else expand strictly from facts
        if _is_detail_expansion_request(raw_msg) and (nt_state["title"] or draft_patch):
            merged_state = {
                **nt_state,
                "title": nt_state["title"] or (draft_patch.title if draft_patch else ""),
                "desc": nt_state["desc"] or (draft_patch.description if draft_patch else ""),
            }
            facts = _collect_user_fact_segments(merged_state)
            if not _has_sufficient_description_facts(merged_state, facts):
                reply_text = _build_detail_clarification_reply(merged_state)
                draft_patch = None
                needs_more_info = True
            else:
                factual_desc = " ".join(facts)[:2000]
                t_val = nt_state["title"] or (draft_patch.title if draft_patch else "")
                c_val = nt_state["cat"] or (draft_patch.category_name if draft_patch else "")
                s_val = nt_state["sub"] or (draft_patch.sub_category_name if draft_patch else "")
                i_val = nt_state["item"] or (draft_patch.item_name if draft_patch else "")
                p_val = nt_state["priority"] or (draft_patch.priority if draft_patch else "Medium")
                validated_det = _validate_draft_patch(
                    {
                        "category_name": c_val,
                        "sub_category_name": s_val,
                        "item_name": i_val,
                        "priority": p_val,
                        "title": t_val,
                        "description": factual_desc,
                    },
                    payload.context_data,
                )
                if validated_det:
                    draft_patch = validated_det
                    reply_text = _build_draft_reply_from_fields(
                        validated_det.title or t_val,
                        validated_det.category_name or c_val,
                        validated_det.sub_category_name or s_val,
                        validated_det.item_name or i_val,
                        validated_det.priority or p_val,
                        validated_det.description or factual_desc,
                    )
                    needs_more_info = False

        # 2. Classification change & confirmation handling
        if not (_is_detail_expansion_request(raw_msg) and needs_more_info):
            eval_patch = draft_patch or _validate_draft_patch(
                {
                    "category_name": nt_state["cat"],
                    "sub_category_name": nt_state["sub"],
                    "item_name": nt_state["item"],
                    "priority": nt_state["priority"],
                    "title": nt_state["title"],
                    "description": nt_state["desc"],
                },
                payload.context_data,
            )
            if eval_patch:
                ov_reply, ov_patch, ov_needs = _check_unrelated_classification_change(payload, eval_patch)
                if ov_reply is not None:
                    reply_text = ov_reply
                    draft_patch = ov_patch
                    needs_more_info = bool(ov_needs)

        if not needs_more_info and draft_patch:
            if not draft_patch.description:
                desc_m = re.search(
                    r"(?:\*\*Description:\*\*|Description:)\s*(.+?)(?:\n|$)",
                    reply_text,
                    re.I,
                )
                extracted_desc = desc_m.group(1).strip() if desc_m else ""
                if len(extracted_desc) >= 10:
                    draft_patch.description = extracted_desc[:2000]
                elif draft_patch.title:
                    draft_patch.description = f"Experiencing an issue with {draft_patch.title}."[:2000]

            # Format user-facing draft reply deterministically when compact JSON omitted `reply`
            if not raw_reply_field:
                reply_text = _build_draft_reply_from_fields(
                    draft_patch.title or nt_state["title"] or "",
                    draft_patch.category_name or nt_state["cat"] or "",
                    draft_patch.sub_category_name or nt_state["sub"] or "",
                    draft_patch.item_name or nt_state["item"] or "",
                    draft_patch.priority or nt_state["priority"] or "Medium",
                    draft_patch.description or nt_state["desc"] or "",
                )

            desc_val = (draft_patch.description or "").strip()
            if re.match(
                r"^(?:please\s+(?:provide|share|give|describe|enter)|can\s+you\s+(?:provide|share|describe)|tell\s+me|what\s+is\s+the)\b",
                desc_val,
                re.I,
            ):
                prior_desc = str(nt_state["desc"] or "").strip()
                fallback_desc = (
                    prior_desc
                    if len(prior_desc) >= 10
                    else (
                        f"Experiencing an issue with {draft_patch.title}."
                        if draft_patch.title
                        else ""
                    )
                )
                draft_patch.description = fallback_desc[:2000]
                reply_text = desc_val
                draft_patch = None
                needs_more_info = True
            elif _is_awaiting_description_clarification(nt_state["prev_assistant_msg"]) and catalog:
                # Reassess classification relevance when new description details arrive
                rec_updated = _recommend_catalog_for_issue(
                    f"{draft_patch.title or nt_state['title']} {draft_patch.description or ''}",
                    catalog,
                )
                if rec_updated and rec_updated[0].lower() != (draft_patch.category_name or "").lower():
                    reassessed = _validate_draft_patch(
                        {
                            "category_name": rec_updated[0],
                            "sub_category_name": rec_updated[1],
                            "item_name": rec_updated[2],
                            "priority": draft_patch.priority or nt_state["priority"],
                            "title": draft_patch.title or nt_state["title"],
                            "description": draft_patch.description,
                        },
                        payload.context_data,
                    )
                    if reassessed:
                        draft_patch = reassessed
                        reply_text = _build_draft_reply_from_fields(
                            reassessed.title or "",
                            reassessed.category_name or "",
                            reassessed.sub_category_name or "",
                            reassessed.item_name or "",
                            reassessed.priority or "Medium",
                            reassessed.description or "",
                        )

        follow_ups = []
        refs = []

    master_data_patch = None

    scope_choices = (
        []
        if is_new_ticket_scope
        else [
            str(x)[:100]
            for x in (payload.context_data.get("scope_choices") or [])
            if isinstance(x, str) and x.strip()
        ][:4]
    )

    return ChatResponse(
        reply=_normalize_markdown_blocks(_replace_decimal_hours(_strip_internal_ids_from_text(reply_text))),
        referenced_ticket_ids=refs,
        remaining_ticket_ids=remaining_ticket_ids,
        is_ticket_list=is_ticket_list,
        total_matching_count=total_matching_count,
        follow_up_questions=follow_ups,
        scope_choices=scope_choices,
        needs_more_info=needs_more_info,
        has_sufficient_data=has_sufficient_data,
        draft_patch=draft_patch,
        master_data_patch=master_data_patch,
    )


LONGEST_WAIT_RE = re.compile(
    r"\b(?:longest[\s-]*wait(?:ing|ng)?|wait(?:ing|ng)?\b(?:\s+\w+){0,4}?\s+\b(?:longest|longet|longst|long\s+time)|most\s+delayed|oldest\s+active)\b",
    re.IGNORECASE,
)


def _format_longest_waiting_reply(
    ticket: dict[str, Any] | None,
    tickets: list[dict[str, Any]] | None = None,
    message: str = "",
    active_filters: dict[str, Any] | None = None,
) -> str:
    statuses = (active_filters or {}).get("statuses") if isinstance(active_filters, dict) else None
    is_pending_approval_filter = isinstance(statuses, list) and statuses == ["Pending Approval"]
    valid_list = [t for t in (tickets or []) if isinstance(t, dict) and t.get("id")]
    wants_plural = bool(re.search(r"\btickets\b", message or "", re.I)) or len(valid_list) > 1

    if is_pending_approval_filter and not valid_list and not (isinstance(ticket, dict) and ticket.get("id")):
        return "There are no Pending Approval tickets waiting in your authorized view."

    if valid_list and (wants_plural or is_pending_approval_filter):
        heading = (
            "**Longest-Waiting Pending Approval Tickets:**"
            if is_pending_approval_filter
            else "**Longest-Waiting Active Tickets:**"
        )
        lines = []
        for idx, t in enumerate(valid_list[:10], start=1):
            dur = _replace_decimal_hours(str(t.get("stage_wait_duration") or "Not available"))
            lines.append(
                f"{idx}. **{t['id']}** – {t.get('title') or 'Untitled'} – {t.get('status') or 'Unknown'} (Waiting: {dur})"
            )
        return f"{heading}\n\n" + "\n".join(lines)

    if not isinstance(ticket, dict) or not ticket.get("id"):
        return "There are no active tickets waiting in your authorized view."
    dur = _replace_decimal_hours(str(ticket.get("stage_wait_duration") or "Not available"))
    return (
        f"**Longest-Waiting Ticket**\n\n"
        f"- **Ticket ID:** {ticket['id']}\n"
        f"- **Title:** {ticket.get('title') or 'Untitled'}\n"
        f"- **Current Status:** {ticket.get('status') or 'Unknown'}\n"
        f"- **Stage Wait Duration:** {dur}"
    )


def _format_approval_trends_reply(
    approval_summary: dict[str, Any] | None,
    scope: str = "all_dashboard",
) -> str:
    if not isinstance(approval_summary, dict):
        return "No approval trend data is available in your authorized view."

    scope_label = "All Tickets" if scope == "all_dashboard" else "My Tickets"
    pending_cnt = int(approval_summary.get("pending_approval_count") or 0)
    approved_cnt = int(approval_summary.get("approved_count") or 0)
    rejected_cnt = int(approval_summary.get("rejected_count") or 0)
    rate = approval_summary.get("approval_rate_pct")

    if pending_cnt == 0 and approved_cnt == 0 and rejected_cnt == 0:
        return f"No approval or rejection activity was found in **{scope_label}**."

    sections = [
        f"**Approval Trends ({scope_label})**\n\n"
        f"- **Pending Approval:** {pending_cnt}\n"
        f"- **Approved:** {approved_cnt}\n"
        f"- **Rejected:** {rejected_cnt}"
        + (f"\n- **Approval Rate (of decided):** {rate}%" if rate is not None else "")
    ]

    by_actual = approval_summary.get("by_actual_approver") or {}
    if isinstance(by_actual, dict) and any(int(v) > 0 for v in by_actual.values()):
        lines = [
            f"- **{k}**: {v} {'approval' if v == 1 else 'approvals'}"
            for k, v in sorted(by_actual.items(), key=lambda kv: (-int(kv[1]), str(kv[0])))
            if int(v) > 0
        ]
        sections.append("**Approvals by Approver:**\n" + "\n".join(lines))

    by_rej = approval_summary.get("by_rejector") or {}
    if isinstance(by_rej, dict) and any(int(v) > 0 for v in by_rej.values()):
        lines = [
            f"- **{k}**: {v} {'rejection' if v == 1 else 'rejections'}"
            for k, v in sorted(by_rej.items(), key=lambda kv: (-int(kv[1]), str(kv[0])))
            if int(v) > 0
        ]
        sections.append("**Rejections by Approver:**\n" + "\n".join(lines))

    pending_by_dept = approval_summary.get("pending_by_department") or {}
    if isinstance(pending_by_dept, dict) and any(int(v) > 0 for v in pending_by_dept.values()):
        lines = [
            f"- **{k}**: {v} pending"
            for k, v in sorted(pending_by_dept.items(), key=lambda kv: (-int(kv[1]), str(kv[0])))
            if int(v) > 0
        ]
        sections.append("**Pending Approval by Department:**\n" + "\n".join(lines))

    reasons = approval_summary.get("rejection_reasons") or {}
    if isinstance(reasons, dict) and any(int(v) > 0 for v in reasons.values()):
        lines = [
            f"- {r} ({cnt})"
            for r, cnt in sorted(reasons.items(), key=lambda kv: (-int(kv[1]), str(kv[0])))[:5]
            if int(cnt) > 0
        ]
        sections.append("**Rejection Reasons:**\n" + "\n".join(lines))

    longest = approval_summary.get("longest_pending_approval")
    if isinstance(longest, dict) and longest.get("id"):
        dur = _replace_decimal_hours(str(longest.get("stage_wait_duration") or "Not available"))
        sections.append(
            f"**Longest-Waiting Pending Approval:**\n"
            f"- **{longest['id']}** – {longest.get('title') or 'Untitled'} (Waiting: {dur})"
        )

    return "\n\n".join(sections)


def _format_resolved_count_reply(
    tickets: list[dict[str, Any]],
    total_count: int,
    missing_date_count: int = 0,
    date_label: str = "this week",
) -> str:
    if total_count == 0:
        msg = f"**0 tickets** were resolved {date_label} in your authorized view."
    else:
        noun = "ticket" if total_count == 1 else "tickets"
        verb = "was" if total_count == 1 else "were"
        lines = [
            f"- {t.get('id')} – {t.get('title')} – {t.get('status')}"
            for t in tickets[:10]
            if t.get("id")
        ]
        msg = f"**{total_count} {noun}** {verb} resolved {date_label} in your authorized view:\n\n" + "\n".join(lines)
    if missing_date_count > 0:
        msg += (
            f"\n\n_Note: {missing_date_count} resolved "
            f"{'ticket lacks' if missing_date_count == 1 else 'tickets lack'} a valid resolution timestamp and could not be matched._"
        )
    return msg


def _match_employees_by_name(employees: list[dict[str, Any]], query_name: str) -> list[dict[str, Any]]:
    q = re.sub(r"[^a-z0-9\s]", " ", (query_name or "").lower()).strip()
    q = re.sub(r"\s+", " ", q)
    if not q:
        return []
    exact = [
        e for e in employees
        if re.sub(r"\s+", " ", str(e.get("name") or "").lower()).strip() == q
    ]
    if exact:
        return exact
    partial = [
        e for e in employees
        if q in str(e.get("name") or "").lower()
        or any(tok == q for tok in str(e.get("name") or "").lower().split())
    ]
    return partial


def _extract_person_target(message: str) -> str | None:
    patterns = [
        r"(?:manager|approver|role|department|dept|email|status|employee\s*id|id|details?|joining\s+date|date\s+of\s+joining)\s+(?:of|for)\s+([a-zA-Z][a-zA-Z0-9 ._-]{1,50})",
        r"([a-zA-Z][a-zA-Z0-9 ._-]{1,40})'s\s+(?:manager|approver|role|department|dept|email|status|employee\s*id|id|joining\s+date|date\s+of\s+joining)",
        r"(?:full|all)\s+details\s+(?:of|for)\s+([a-zA-Z][a-zA-Z0-9 ._-]{1,50})",
        r"\bwhen\s+did\s+([a-zA-Z][a-zA-Z0-9 ._-]{1,40})\s+(?:join|start|onboard)\b",
    ]
    for pat in patterns:
        m = re.search(pat, message or "", re.I)
        if m:
            candidate = re.sub(r"[?.!,]+$", "", m.group(1)).strip()
            candidate = re.sub(r"^(?:the|employee|user)\s+", "", candidate, flags=re.I).strip()
            if candidate:
                return candidate
    return None


def _is_emp_active(emp: dict[str, Any]) -> bool:
    if "active" in emp:
        return bool(emp.get("active"))
    return bool(emp.get("is_active", True))


def _resolve_employee_page_offset(
    message: str,
    conversation_history: list[Any] | None = None,
) -> tuple[bool, int, str]:
    low = (message or "").strip().lower()
    is_remaining = bool(
        re.match(
            r"^(?:show|list|view|get)\s+(?:the\s+)?(?:remaining|next|more)\s+(?:employees?|members?|staff)\b",
            low,
        )
    )
    if not is_remaining or not conversation_history:
        return is_remaining, 0, message

    # Walk backwards to find the last assistant pagination header ("Showing ... 1–6 of 12")
    # and the original employee query before "Show remaining employees".
    offset: int | None = None
    original_query = message
    for msg in reversed(conversation_history):
        role = getattr(msg, "role", None) or (msg.get("role") if isinstance(msg, dict) else None)
        content = getattr(msg, "content", None) or (msg.get("content") if isinstance(msg, dict) else "")
        if role == "assistant" and content:
            m = re.search(r"(?:\*\*)?(\d+)[–-](\d+)(?:\*\*)?\s+of\s+(?:\*\*)?(\d+)(?:\*\*)?", content)
            if m and offset is None:
                offset = int(m.group(2))
        elif role == "user" and content:
            c_low = content.strip().lower()
            if not re.match(
                r"^(?:show|list|view|get)\s+(?:the\s+)?(?:remaining|next|more)\s+(?:employees?|members?|staff)\b",
                c_low,
            ):
                original_query = content
                break
    return True, (offset if offset is not None else 0), original_query


def _detect_employee_role_filter(low: str) -> str | None:
    if re.search(r"\bsupport\s+team\b|\bsupport\s+members?\b|\bsupport\s+staff\b", low):
        return "Support Team"
    if re.search(r"\bapprovers?\b", low) and not re.search(r"\bwho\s+(?:is|will\s+be)\s+(?:the\s+)?approver\b|\bapprover\s+(?:for|of)\b|\b's\s+approver\b", low):
        return "Approver"
    if re.search(r"\badmins?\b|\badministrators?\b", low):
        return "Admin"
    if re.search(r"\brole\s*(?:is|=|:)?\s*employee\b|\bonly\s+employees?\b|\bemployee\s+role\b", low):
        return "Employee"
    return None


def _format_employee_list_batch(
    matched: list[dict[str, Any]],
    label: str,
    page_offset: int = 0,
    page_size: int | None = None,
    show_created_at: bool = False,
) -> tuple[str, list[str]]:
    total = len(matched)
    if total == 0:
        return f"No **{label.lower()}** were found.", ["All employees (all roles)"]
    effective_page_size = (
        page_size
        if page_size is not None
        else ((total + 1) // 2 if total > 10 else total)
    )
    batch = matched[page_offset : page_offset + effective_page_size]
    if not batch:
        return f"All **{total}** matching {label.lower()} have already been shown.", ["All employees (all roles)"]
    start_num = page_offset + 1
    end_num = page_offset + len(batch)
    remaining = max(0, total - end_num)
    lines = []
    for e in batch:
        dept = f", {e.get('department')}" if e.get("department") else ""
        status_note = "" if _is_emp_active(e) else " [Inactive]"
        added_note = ""
        if show_created_at:
            added_dt = _format_human_date(e.get("created_at"))
            if added_dt:
                added_note = f" (Added: {added_dt})"
        lines.append(f"- **{e.get('name')}** — {e.get('role') or 'Employee'}{dept}{added_note}{status_note}")
    header = (
        f"Showing **{label}** **{start_num}–{end_num}** of **{total}** (**{remaining}** remaining):"
        if remaining > 0
        else f"**{label} ({total}):**"
    )
    follow_ups = (
        ["Show remaining employees"]
        if remaining > 0
        else ["How many employees are there?", "Which department has the most employees?"]
    )
    return f"{header}\n\n" + "\n".join(lines), follow_ups


def _resolve_active_employee_role_from_history(
    conversation_history: list[Any] | None,
    current_low: str,
) -> str | None:
    # Explicit reset phrases clear any prior role filter
    if re.search(
        r"\b(?:all\s+roles|everyone\s+in\s+the\s+organization|across\s+all\s+roles|entire\s+directory)\b",
        current_low,
    ):
        return None
    explicit_now = _detect_employee_role_filter(current_low)
    if explicit_now:
        return explicit_now
    if not conversation_history:
        return None

    for msg in reversed(conversation_history):
        role = getattr(msg, "role", None) or (msg.get("role") if isinstance(msg, dict) else None)
        content = getattr(msg, "content", None) or (msg.get("content") if isinstance(msg, dict) else "")
        if not content:
            continue
        c_low = content.strip().lower()
        if role == "assistant":
            if re.search(r"\*\*employee\s+role\s+members\b|\*\*employees?\s+\(employee\s+role\)", c_low):
                return "Employee"
            if re.search(r"\*\*support\s+team\s+members\b", c_low):
                return "Support Team"
            if re.search(r"\*\*approver\s+members\b", c_low):
                return "Approver"
            if re.search(r"\*\*admin\s+members\b", c_low):
                return "Admin"
            if re.search(r"\*\*all\s+employees\s*\(all\s+roles\)", c_low):
                return None
        elif role == "user":
            if re.search(
                r"\b(?:all\s+roles|everyone\s+in\s+the\s+organization|across\s+all\s+roles)\b",
                c_low,
            ):
                return None
            hist_role = _detect_employee_role_filter(c_low)
            if hist_role:
                return hist_role
    return None


def _format_employees_reply_with_followups(
    context_data: dict[str, Any],
    message: str,
    conversation_history: list[Any] | None = None,
) -> tuple[str | None, list[str]]:
    is_remaining, page_offset, effective_msg = _resolve_employee_page_offset(message, conversation_history)
    msg = _normalize_typo_keywords((effective_msg or "").strip())
    low = msg.lower()
    employees = [e for e in (context_data.get("employees") or []) if isinstance(e, dict)]
    departments = [str(d).strip() for d in (context_data.get("departments") or []) if str(d).strip()]
    summary = context_data.get("employees_summary") or {}
    prior_role_filter = _resolve_active_employee_role_from_history(conversation_history, low)

    # 0. Recently added employees (word-order-independent; excludes bulk initial seed date when newer additions exist)
    has_emp_noun = bool(re.search(r"\b(?:employees?|staff|users?|members?|people|who)\b", low))
    has_recency_cue = bool(
        re.search(
            r"\b(?:recent(?:ly)?\s*(?:added|created|joined|hired|onboarded)?|"
            r"(?:added|created|joined|hired|onboarded)\s+recent(?:ly)?|"
            r"newly\s+(?:added|created|joined|hired|onboarded)|"
            r"(?:latest|newest)\s+(?:added\s+|joined\s+)?(?:employees?|staff|users?|members?)|"
            r"(?:employees?|staff|users?|members?)\s+(?:who\s+)?(?:were\s+|are\s+)?(?:recent(?:ly)?|newly)\s+(?:added|created|joined|hired|onboarded))\b",
            low,
        )
    )
    if (has_emp_noun and has_recency_cue) and not re.search(r"\btickets?\b", low):
        with_created = [e for e in employees if e.get("created_at")]
        if not with_created:
            return (
                "**Creation-date (`created_at`) information is unavailable** in the current employee records. "
                "Which group of employees would you like to view instead?",
                ["All employees (all roles)", "Employee role employees"],
            )
        # Filter out bulk initial seed baseline date if >= 5 users share the exact oldest YYYY-MM-DD and newer dates exist
        day_counts: dict[str, int] = {}
        for e in with_created:
            day_key = str(e.get("created_at") or "")[:10]
            if len(day_key) == 10:
                day_counts[day_key] = day_counts.get(day_key, 0) + 1
        filtered_recent = with_created
        if len(day_counts) > 1:
            oldest_day = min(day_counts.keys())
            if day_counts[oldest_day] >= 5:
                newer_only = [e for e in with_created if str(e.get("created_at") or "")[:10] > oldest_day]
                if newer_only:
                    filtered_recent = newer_only

        sorted_recent = sorted(
            filtered_recent,
            key=lambda e: str(e.get("created_at") or ""),
            reverse=True,
        )
        m_top_n = re.search(r"\b(?:top|last|latest|newest)\s+(\d{1,2})\b", low)
        if m_top_n:
            n_lim = max(1, int(m_top_n.group(1)))
            sorted_recent = sorted_recent[:n_lim]
        elif re.search(r"\b(?:latest|newest|most\s+recent(?:ly)?(?:\s+added)?)\s+employee\b", low) and not re.search(r"\bemployees\b", low):
            sorted_recent = sorted_recent[:1]

        return _format_employee_list_batch(
            sorted_recent,
            "Recently Added Employees",
            page_offset=page_offset if is_remaining else 0,
            show_created_at=True,
        )

    # 0a. Direct reports lookup ("Who reports to Sarah Chen?", "Show employees under Arun Menon")
    m_reports = re.search(
        r"(?:\b(?:who|which\s+(?:employees?|staff|members?|people))\s+reports?\s+to\b|"
        r"\b(?:employees?|staff|members?|people|team)\s+(?:reporting\s+to|under|managed\s+by)\b|"
        r"\bdirect\s+reports?\s+(?:of|for|under)\b)\s*(?:manager\s+|approver\s+)?([A-Za-z][A-Za-z.\s]{1,40}?)[?.!]*$",
        msg,
        re.I,
    )
    if m_reports:
        mgr_target = m_reports.group(1).strip()
        mgr_candidates = _match_employees_by_name(employees, mgr_target)
        mgr_name = str(mgr_candidates[0].get("name")) if len(mgr_candidates) == 1 else mgr_target
        direct_reports = [
            e for e in employees
            if mgr_name.lower() in str(e.get("manager_name") or "").strip().lower()
        ]
        if not direct_reports:
            return (
                f"No employees are currently listed as reporting directly to **{mgr_name}**.",
                ["Show Approvers", "How many employees are there?"],
            )
        return _format_employee_list_batch(
            direct_reports,
            f"Employees Reporting to {mgr_name}",
            page_offset=page_offset if is_remaining else 0,
        )

    # 0b. Multi-dimension combined & exclusion employee filters (role, department, active/inactive status)
    excl_emp_m = re.search(
        r"\b(?:excluding|exclude|except(?:\s+for)?|other\s+than|but\s+not|without|not\s+including)\b(.*)$",
        low,
    )
    inc_low = low[: excl_emp_m.start()].strip() if excl_emp_m else low
    exc_low = (excl_emp_m.group(1) or "").strip() if excl_emp_m else ""

    combo_role = _detect_employee_role_filter(inc_low)
    combo_dept = None
    for d in sorted(departments, key=len, reverse=True):
        if re.search(rf"\b{re.escape(d.lower())}\b", inc_low):
            combo_dept = d
            break
    combo_status = None
    if re.search(r"\binactive\b", inc_low):
        combo_status = "inactive"
    elif re.search(r"\bactive\b", inc_low):
        combo_status = "active"

    exc_role = _detect_employee_role_filter(exc_low) if exc_low else None
    exc_depts = [
        d for d in departments if exc_low and re.search(rf"\b{re.escape(d.lower())}\b", exc_low)
    ]
    exc_status = None
    if exc_low and re.search(r"\binactive\b", exc_low):
        exc_status = "inactive"
    elif exc_low and re.search(r"\bactive\b", exc_low):
        exc_status = "active"

    has_emp_excl = bool(exc_role or exc_depts or exc_status)
    if (
        (has_emp_excl or sum(1 for x in (combo_role, combo_dept, combo_status) if x) >= 2)
        and not re.search(r"\b(?:how\s+many|count|number\s+of|most|least|manager)\b", inc_low)
    ):
        filtered_emps = list(employees)
        label_parts: list[str] = []
        if combo_status == "active":
            filtered_emps = [e for e in filtered_emps if _is_emp_active(e)]
            label_parts.append("Active")
        elif combo_status == "inactive":
            filtered_emps = [e for e in filtered_emps if not _is_emp_active(e)]
            label_parts.append("Inactive")
        if combo_role:
            filtered_emps = [
                e for e in filtered_emps
                if str(e.get("role") or "").strip().lower() == combo_role.lower()
            ]
            label_parts.append(f"{combo_role} Employees")
        else:
            label_parts.append("Employees")
        if combo_dept:
            filtered_emps = [
                e for e in filtered_emps
                if str(e.get("department") or "").strip().lower() == combo_dept.lower()
            ]
            label_parts.append(f"in {combo_dept}")
        if exc_status == "inactive":
            filtered_emps = [e for e in filtered_emps if _is_emp_active(e)]
            label_parts.append("excluding Inactive")
        elif exc_status == "active":
            filtered_emps = [e for e in filtered_emps if not _is_emp_active(e)]
            label_parts.append("excluding Active")
        if exc_role:
            filtered_emps = [
                e for e in filtered_emps
                if str(e.get("role") or "").strip().lower() != exc_role.lower()
            ]
            label_parts.append(f"excluding {exc_role}")
        if exc_depts:
            exc_dept_lows = {d.lower() for d in exc_depts}
            filtered_emps = [
                e for e in filtered_emps
                if str(e.get("department") or "").strip().lower() not in exc_dept_lows
            ]
            label_parts.append(f"excluding {', '.join(exc_depts)}")
        return _format_employee_list_batch(
            filtered_emps,
            " ".join(label_parts),
            page_offset=page_offset if is_remaining else 0,
        )

    # 1. Add employee guidance
    if re.search(r"\b(?:how\s+(?:can|do|to)\s+(?:i|we)\s+(?:add|create)|add\s+an?\s+employee|create\s+an?\s+employee)\b", low):
        return (
            "To add a new employee:\n\n"
            "1. Open the **Employees** page from the sidebar.\n"
            "2. Click **Add Employee**.\n"
            "3. Enter the employee's **Name**, **Email**, **Role**, **Department**, and optional **Manager**, then save.",
            ["How many employees are there?", "What departments are present?"],
        )

    # 2. Manager recommendation for a new employee
    if re.search(r"\b(?:suggest|recommend|who\s+should\s+be)\b.*\bmanager\b", low):
        target_dept = None
        for d in departments:
            if d.lower() in low:
                target_dept = d
                break
        dept_emps = (
            [e for e in employees if str(e.get("department") or "").lower() == target_dept.lower()]
            if target_dept
            else employees
        )
        mgr_counts: dict[str, int] = {}
        for e in dept_emps:
            mgr = str(e.get("manager_name") or "").strip()
            if mgr:
                mgr_counts[mgr] = mgr_counts.get(mgr, 0) + 1
        if mgr_counts:
            ranked = sorted(mgr_counts.items(), key=lambda kv: (-kv[1], kv[0].lower()))
            top_mgr, top_cnt = ranked[0]
            dept_label = f" in **{target_dept}**" if target_dept else ""
            return (
                f"Based on existing employee records{dept_label}, **{top_mgr}** is currently assigned as manager for "
                f"**{top_cnt}** {'employee' if top_cnt == 1 else 'employees'} and would be a consistent choice.\n\n"
                "_Note: This recommendation is inferred from existing employee-manager records rather than an automatic assignment rule._",
                ["What departments are present?", "Show Approvers"],
            )
        return (
            "No existing manager assignments were found in the matching records to base a recommendation on. "
            "You can choose any active **Approver** or **Admin** on the **Employees** page.",
            ["Show Approvers", "What departments are present?"],
        )

    # 3. Zero-ticket employees
    if re.search(r"\b(?:not\s+created\s+any\s+tickets?|no\s+tickets?|zero\s+tickets?|0\s+tickets?|without\s+(?:any\s+)?tickets?|haven'?t\s+created\s+(?:any\s+)?tickets?)\b", low):
        zero_emps = [e for e in employees if int(e.get("ticket_count") or 0) == 0]
        if not zero_emps:
            return "All employees in the directory have created at least one ticket.", ["How many employees are there?"]
        lines = [
            f"- **{e.get('name')}** ({e.get('role') or 'Employee'}{', ' + str(e.get('department')) if e.get('department') else ''})"
            for e in zero_emps[:10]
        ]
        noun = "employee has" if len(zero_emps) == 1 else "employees have"
        return (
            f"**{len(zero_emps)} {noun}** not created any tickets:\n\n" + "\n".join(lines),
            ["How many employees are there?", "Which department has the most employees?"],
        )

    # 4. Department with most / least employees
    if re.search(r"\b(?:which|what)\s+departments?\b.*\b(?:most|highest|largest|least|fewest|lowest|smallest)\b.*\bemployees?\b", low):
        dept_counts: dict[str, int] = {}
        for d in departments:
            dept_counts[d] = 0
        for e in employees:
            d = str(e.get("department") or "").strip()
            if d:
                dept_counts[d] = dept_counts.get(d, 0) + 1
        if not dept_counts:
            return "No department employee data is available.", ["What departments are present?"]
        is_least = bool(re.search(r"\b(?:least|fewest|lowest|smallest)\b", low))
        items = sorted(dept_counts.items(), key=lambda kv: (kv[1], kv[0].lower()) if is_least else (-kv[1], kv[0].lower()))
        top_val = items[0][1]
        winners = [k for k, v in items if v == top_val]
        winner_str = ", ".join(f"**{w}**" for w in winners)
        superlative = "fewest" if is_least else "most"
        verb = "have" if len(winners) > 1 else "has"
        noun = "employee" if top_val == 1 else "employees"
        lines = [f"- **{k}**: **{v}** {'employee' if v == 1 else 'employees'}" for k, v in items]
        return (
            f"{winner_str} {verb} the {superlative} employees (**{top_val} {noun}**).\n\n**Employees by Department:**\n\n" + "\n".join(lines),
            ["How many employees are there?", "Show Support Team"],
        )

    # 5. List departments only
    if re.search(r"\b(?:what|which|list|show)\b.*\bdepartments?\b", low) and not re.search(r"\b(?:employees?|approvers?|managers?)\b", low):
        if not departments:
            return "No departments are currently configured.", ["How many employees are there?"]
        return "**Departments:**\n\n" + "\n".join(f"- **{d}**" for d in departments), [
            "Which department has the most employees?",
            "Everyone in the organization (all roles)",
        ]

    # 6. Employee count (supports role + department + active/inactive filters, and defers complex conditions to LLM)
    if re.search(
        r"\b(?:how\s+many\s+(?:active\s+|inactive\s+)?(?:employees?|users?|people|members?|staff|approvers?|admins?|administrators?|support\s+team(?:\s+members?)?)|"
        r"total\s+(?:number\s+of\s+)?(?:active\s+|inactive\s+)?(?:employees?|approvers?|admins?|support\s+team)|"
        r"employee\s+count|how\s+many\s+are\s+there)\b",
        low,
    ):
        if re.search(r"\b(?:more\s+than|less\s+than|fewer\s+than|tickets?|created|resolved|joined|added|before|after|since|without\s+manager|no\s+manager|report)\b", low):
            return None, []
        cnt_role = _detect_employee_role_filter(low) or prior_role_filter
        cnt_dept = None
        for d in sorted(departments, key=len, reverse=True):
            if re.search(rf"\b{re.escape(d.lower())}\b", low):
                cnt_dept = d
                break
        cnt_status = "inactive" if re.search(r"\binactive\b", low) else ("active" if re.search(r"\bactive\b", low) else None)
        if cnt_role or cnt_dept or cnt_status:
            pool_emps = list(employees)
            qual_parts: list[str] = []
            if cnt_status == "active":
                pool_emps = [e for e in pool_emps if _is_emp_active(e)]
                qual_parts.append("active")
            elif cnt_status == "inactive":
                pool_emps = [e for e in pool_emps if not _is_emp_active(e)]
                qual_parts.append("inactive")
            if cnt_role:
                pool_emps = [e for e in pool_emps if str(e.get("role") or "").strip().lower() == cnt_role.lower()]
            if cnt_dept:
                pool_emps = [e for e in pool_emps if str(e.get("department") or "").strip().lower() == cnt_dept.lower()]
            cnt = len(pool_emps)
            status_prefix = f"{qual_parts[0]} " if qual_parts else ""
            role_part = f" with the **{cnt_role}** role" if cnt_role else ""
            dept_part = f" in **{cnt_dept}**" if cnt_dept else ""
            return (
                f"There {'is' if cnt == 1 else 'are'} **{cnt}** {status_prefix}{'employee' if cnt == 1 else 'employees'}{role_part}{dept_part}.",
                ["Everyone in the organization (all roles)", "Which department has the most employees?"],
            )
        total = int(summary.get("total_employees") or len(employees))
        return f"There are **{total}** {'employee' if total == 1 else 'employees'} across all roles.", [
            "Only users with the Employee role",
            "Show Support Team",
        ]

    # 7. List active / inactive employees
    if re.search(r"\b(?:list|show|who\s+are)\b.*\b(active|inactive)\s+employees?\b", low):
        want_inactive = "inactive" in low
        matched = [e for e in employees if _is_emp_active(e) is (not want_inactive)]
        label = "Inactive Employees" if want_inactive else "Active Employees"
        return _format_employee_list_batch(matched, label, page_offset=page_offset if is_remaining else 0)

    # 8. Reverse Employee ID lookup: "Whose employee ID is 12?"
    m_rev_id = re.search(r"\b(?:whose|who\s+has)\s+(?:the\s+)?employee\s*id\s+(?:is\s+)?#?(\d+)\b", low)
    if m_rev_id:
        target_id = m_rev_id.group(1)
        matched = [
            e for e in employees
            if str(e.get("employee_id") if e.get("employee_id") is not None else e.get("id") or "") == target_id
        ]
        if not matched:
            return f"No employee was found with Employee ID **{target_id}**.", ["How many employees are there?"]
        emp = matched[0]
        return f"Employee ID **{target_id}** belongs to **{emp.get('name')}**.", [
            f"Full details for {emp.get('name')}",
        ]

    # 9. Forward Employee ID lookup: "Tell me the employee ID of Admin."
    if re.search(r"\b(?:employee\s*id|id)\s+(?:of|for)\b|\b's\s+employee\s*id\b", low):
        person = _extract_person_target(msg)
        if person:
            matched = _match_employees_by_name(employees, person)
            if not matched:
                return f"I could not find an employee matching **{person}**.", ["How many employees are there?"]
            if len(matched) > 1:
                opts = "\n".join(f"- **{e.get('name')}** ({e.get('department') or 'No department'})" for e in matched[:8])
                return f"Multiple employees match **{person}**. Which one did you mean?\n\n{opts}", []
            emp = matched[0]
            eid = emp.get("employee_id") if emp.get("employee_id") is not None else emp.get("id")
            return f"The Employee ID of **{emp.get('name')}** is **{eid}**.", [
                f"Full details for {emp.get('name')}",
            ]

    # 10. Department-based Approver / Manager lookup (BEFORE generic role filter so "Show approvers on Engineering department" uses department!)
    if re.search(r"\b(?:manager|managers|approver|approvers)\b", low):
        asks_approver = bool(re.search(r"\bapprovers?\b", low))
        asks_manager = bool(re.search(r"\bmanagers?\b", low))
        matched_dept = None
        for d in departments:
            if re.search(rf"\b{re.escape(d.lower())}\b", low):
                matched_dept = d
                break
        if not matched_dept:
            dept_m = re.search(
                r"\b(?:under|in|on|for|of)\s+(?:the\s+)?([a-zA-Z][a-zA-Z0-9 &_-]{1,35}?)(?:\s+(?:department|dept|employees?|team|staff))?(?:\?|\.|$)",
                msg,
                re.I,
            )
            if dept_m:
                cand = dept_m.group(1).strip()
                for e in employees:
                    ed = str(e.get("department") or "").strip()
                    if ed and ed.lower() == cand.lower():
                        matched_dept = ed
                        break

        if matched_dept:
            dept_emps = [
                e for e in employees
                if str(e.get("department") or "").strip().lower() == matched_dept.lower()
                and _is_emp_active(e)
            ]
            # Retrieve approvers/managers directly assigned to the selected department
            dept_approvers = [
                e for e in dept_emps
                if str(e.get("role") or "").strip().lower() == "approver"
            ]
            if asks_manager and not asks_approver:
                # For "Show managers on <Department> department", include Approvers in that department
                # plus any active employees in the directory who manage people in that department.
                dept_mgr_names = {
                    str(e.get("manager_name") or "").strip()
                    for e in dept_emps
                    if str(e.get("manager_name") or "").strip()
                }
                seen_names: set[str] = set()
                managers_list: list[dict[str, Any]] = []
                for e in dept_approvers:
                    nm = str(e.get("name") or "").strip()
                    if nm and nm.lower() not in seen_names:
                        seen_names.add(nm.lower())
                        managers_list.append(e)
                for e in employees:
                    nm = str(e.get("name") or "").strip()
                    if nm and nm in dept_mgr_names and nm.lower() not in seen_names:
                        seen_names.add(nm.lower())
                        managers_list.append(e)
                if not managers_list:
                    return (
                        f"No managers are currently assigned to the **{matched_dept}** department.",
                        ["Show Approvers", "What departments are present?"],
                    )
                lines = [
                    f"- **{e.get('name')}** — {e.get('role') or 'Approver'} ({e.get('department') or matched_dept})"
                    for e in managers_list
                ]
                return (
                    f"**Managers assigned to {matched_dept} ({len(managers_list)}):**\n\n" + "\n".join(lines),
                    ["Which department has the most employees?", "How many employees are there?"],
                )

            if not dept_approvers:
                return (
                    f"No active **Approver** is currently assigned to the **{matched_dept}** department.",
                    ["Show Approvers", "What departments are present?"],
                )
            lines = [
                f"- **{e.get('name')}** — **Approver** ({matched_dept})"
                for e in dept_approvers
            ]
            return (
                f"**Approvers assigned to {matched_dept} ({len(dept_approvers)}):**\n\n"
                + "\n".join(lines)
                + "\n\nYou can choose any of the above approvers for an employee in this department.",
                ["Which department has the most employees?", "How many employees are there?"],
            )

        person = _extract_person_target(msg)
        if person:
            matched = _match_employees_by_name(employees, person)
            if not matched:
                return f"I could not find an employee matching **{person}**.", ["How many employees are there?"]
            if len(matched) > 1:
                opts = "\n".join(f"- **{e.get('name')}** ({e.get('department') or 'No department'})" for e in matched[:8])
                return f"Multiple employees match **{person}**. Which employee would you like to check?\n\n{opts}", []
            emp = matched[0]
            emp_name = emp.get("name")
            emp_role = emp.get("role") or "Employee"
            mgr = str(emp.get("manager_name") or "").strip()
            if asks_approver:
                if emp_role != "Employee":
                    mgr_note = f" (Their assigned manager is **{mgr}**.)" if mgr else ""
                    return (
                        f"**{emp_name}** has the **{emp_role}** role, so tickets they submit go **directly to the Support Team** without an approval step.{mgr_note}",
                        [f"Full details for {emp_name}"],
                    )
                if mgr:
                    return (
                        f"The approver for **{emp_name}** is their assigned manager, **{mgr}**.",
                        [f"Full details for {emp_name}", f"Full details for {mgr}"],
                    )
                return (
                    f"**{emp_name}** (**Employee**) currently has **no manager/approver assigned** in the directory, so an approver is not established.",
                    [f"Full details for {emp_name}", "Show Approvers"],
                )
            if mgr:
                return f"**{emp_name}**'s manager is **{mgr}**.", [f"Full details for {emp_name}"]
            return f"**{emp_name}** currently has **no manager assigned**.", [f"Full details for {emp_name}"]

    # 11. Role-wise employee listing (e.g., Support Team, Approvers, Admins, Employee role)
    explicit_all_roles = bool(
        re.search(
            r"\b(?:all\s+employees\s*\(all\s+roles\)|everyone\s+in\s+the\s+organization|all\s+roles|across\s+all\s+roles)\b",
            low,
        )
    )
    only_employee_role = bool(
        re.search(
            r"\b(?:employee\s+role\s+employees?|only\s+(?:users\s+with\s+(?:the\s+)?)?employee\s+role|having\s+role\s+employee|with\s+(?:the\s+)?employee\s+role)\b",
            low,
        )
    )
    has_unhandled_emp_qualifier = bool(
        re.search(
            r"\b(?:most|least|fewest|highest|lowest|more\s+than|less\s+than|fewer\s+than|"
            r"tickets?|created|resolved|joined|added|recent(?:ly)?|latest|newest|oldest|"
            r"before|after|since|between|without\s+manager|no\s+manager|reports?|under|why|compare|average)\b",
            low,
        )
    )
    role_filter = "Employee" if only_employee_role else _detect_employee_role_filter(low)
    if (
        role_filter
        and not has_unhandled_emp_qualifier
        and re.search(r"\b(?:list|show|display|who\s+(?:are|is)|get|all|members?|team|employees?|users?|staff|remaining|next|more|having|with|only|role)\b", low)
    ):
        matched = [e for e in employees if str(e.get("role") or "").strip().lower() == role_filter.lower()]
        label = "Employee Role Members" if role_filter == "Employee" else f"{role_filter} Members"
        return _format_employee_list_batch(matched, label, page_offset=page_offset if is_remaining else 0)

    # 12. Explicit "All employees (all roles)" or paginated all-employees
    if explicit_all_roles or (is_remaining and not role_filter and not prior_role_filter):
        return _format_employee_list_batch(employees, "All Employees (All Roles)", page_offset=page_offset if is_remaining else 0)
    if is_remaining and prior_role_filter:
        matched = [e for e in employees if str(e.get("role") or "").strip().lower() == prior_role_filter.lower()]
        label = "Employee Role Members" if prior_role_filter == "Employee" else f"{prior_role_filter} Members"
        return _format_employee_list_batch(matched, label, page_offset=page_offset)

    # 13. Ambiguous bare "Show all employees" / "Show me employees" / "List employees" ONLY (anchored so qualified queries are never hijacked)
    if (
        re.search(
            r"^(?:(?:please\s+)?(?:list|show|get|display|view|give)(?:\s+me)?|who\s+are)\s+(?:the\s+)?(?:all\s+)?(?:employees?|staff|directory|users?)(?:\s+(?:in\s+(?:the\s+)?(?:directory|organization|company|system)|list))?[?.!]*$"
            r"|^(?:please\s+)?(?:all\s+)?employee\s+(?:list|directory)[?.!]*$",
            low.strip(),
        )
        and not _extract_person_target(msg)
    ):
        total = int(summary.get("total_employees") or len(employees))
        return (
            f"There are **{total}** total users in the directory. Which group would you like to view?\n\n"
            "1. **All employees (all roles)**\n"
            "2. **Employee role employees**",
            ["All employees (all roles)", "Employee role employees"],
        )

    # 14. Specific employee single-field vs full details
    person = _extract_person_target(msg)
    if person:
        matched = _match_employees_by_name(employees, person)
        if not matched:
            return f"I could not find an employee matching **{person}**.", ["Show all employees"]
        if len(matched) > 1:
            opts = "\n".join(f"- **{e.get('name')}** ({e.get('department') or 'No department'})" for e in matched[:8])
            return f"Multiple employees match **{person}**. Which one did you mean?\n\n{opts}", []
        emp = matched[0]
        is_full = bool(re.search(r"\b(?:full\s+details|all\s+details|details|overview|profile)\b", low))
        if not is_full:
            if re.search(r"\brole\b", low):
                return f"**{emp.get('name')}**'s role is **{emp.get('role') or 'Employee'}**.", [f"Full details for {emp.get('name')}"]
            if re.search(r"\b(?:department|dept)\b", low):
                return f"**{emp.get('name')}**'s department is **{emp.get('department') or 'Unassigned'}**.", [f"Full details for {emp.get('name')}"]
            if re.search(r"\bemail\b", low):
                return f"**{emp.get('name')}**'s email is **{emp.get('email') or 'Not available'}**.", [f"Full details for {emp.get('name')}"]
            if re.search(r"\bstatus\b|\bactive\b", low):
                status_txt = "Active" if _is_emp_active(emp) else "Inactive"
                return f"**{emp.get('name')}** is currently **{status_txt}**.", [f"Full details for {emp.get('name')}"]
            if re.search(r"\b(?:join(?:ed|ing)?|date\s+of\s+joining|added|onboard(?:ed)?|start(?:ed)?)\b", low):
                joined_dt = _format_human_date(emp.get("created_at"))
                if joined_dt:
                    return f"**{emp.get('name')}** joined on **{joined_dt}**.", [f"Full details for {emp.get('name')}"]
                return f"No joining date is recorded for **{emp.get('name')}**.", [f"Full details for {emp.get('name')}"]
        eid = emp.get("employee_id") if emp.get("employee_id") is not None else emp.get("id")
        mgr = str(emp.get("manager_name") or "").strip() or "No manager assigned"
        status_txt = "Active" if _is_emp_active(emp) else "Inactive"
        joined_dt = _format_human_date(emp.get("created_at"))
        detail_lines = [
            f"**Employee Details: {emp.get('name')}**",
            f"- **Employee ID:** {eid}",
            f"- **Role:** {emp.get('role') or 'Employee'}",
            f"- **Department:** {emp.get('department') or 'Unassigned'}",
            f"- **Email:** {emp.get('email') or 'Not available'}",
            f"- **Status:** {status_txt}",
            f"- **Manager:** {mgr}",
        ]
        if joined_dt:
            detail_lines.append(f"- **Joined / Added:** {joined_dt}")
        detail_lines.append(f"- **Tickets Created:** **{int(emp.get('ticket_count') or 0)}**")
        return "\n".join(detail_lines), [f"Who is the manager for {emp.get('name')}?"]

    # 15. Combined employee filters (role + department + active/inactive status)
    combo_role = _detect_employee_role_filter(low)
    combo_dept = None
    for d in sorted(departments, key=len, reverse=True):
        if re.search(rf"\b{re.escape(d.lower())}\b", low):
            combo_dept = d
            break
    combo_status = None
    if re.search(r"\binactive\b", low):
        combo_status = "inactive"
    elif re.search(r"\bactive\b", low):
        combo_status = "active"

    if (combo_role or combo_dept or combo_status) and not has_unhandled_emp_qualifier:
        filtered_emps = list(employees)
        label_parts: list[str] = []
        if combo_status == "active":
            filtered_emps = [e for e in filtered_emps if _is_emp_active(e)]
            label_parts.append("Active")
        elif combo_status == "inactive":
            filtered_emps = [e for e in filtered_emps if not _is_emp_active(e)]
            label_parts.append("Inactive")
        if combo_role:
            filtered_emps = [
                e for e in filtered_emps
                if str(e.get("role") or "").strip().lower() == combo_role.lower()
            ]
            label_parts.append(f"{combo_role} Employees")
        else:
            label_parts.append("Employees")
        if combo_dept:
            filtered_emps = [
                e for e in filtered_emps
                if str(e.get("department") or "").strip().lower() == combo_dept.lower()
            ]
            label_parts.append(f"in {combo_dept}")
        label = " ".join(label_parts)
        return _format_employee_list_batch(
            filtered_emps,
            label,
            page_offset=page_offset if is_remaining else 0,
        )

    return None, []


def _format_employees_reply(context_data: dict[str, Any], message: str) -> str | None:
    reply, _ = _format_employees_reply_with_followups(context_data, message)
    return reply


def _format_approved_by_reply(metrics: dict[str, Any], message: str, scope: str) -> str | None:
    m = re.search(
        r"\b(?:approved\s+by|approve\s+by)\s+([a-zA-Z][a-zA-Z0-9 ._-]{1,50})",
        message or "",
        re.I,
    )
    if not m:
        return None
    target = re.sub(r"[?.!,]+$", "", m.group(1)).strip()
    target_low = target.lower()
    by_actual = metrics.get("by_actual_approver") or {}
    scope_label = "All Tickets" if scope == "all_dashboard" else "My Tickets"

    matched = [
        (str(name), int(cnt))
        for name, cnt in by_actual.items()
        if target_low in str(name).lower() or str(name).lower() in target_low
    ]
    if not matched:
        return f"**0 tickets** have been approved by **{target}** in **{scope_label}**."
    if len(matched) == 1:
        name, cnt = matched[0]
        noun = "ticket" if cnt == 1 else "tickets"
        verb = "has" if cnt == 1 else "have"
        return f"**{cnt} {noun}** {verb} been approved by **{name}** in **{scope_label}**."
    lines = [f"- **{name}**: {cnt} {'ticket' if cnt == 1 else 'tickets'}" for name, cnt in matched]
    return f"Tickets approved matching **{target}** in **{scope_label}**:\n\n" + "\n".join(lines)


def _norm_cat_text(text: str) -> str:
    s = str(text or "").lower().replace("&", " and ")
    return re.sub(r"\s+", " ", s).strip()


def _find_db_category_and_subcategories(
    context_data: dict[str, Any],
    message: str,
) -> tuple[str | None, list[str]]:
    catalog = [c for c in (context_data.get("catalog") or []) if isinstance(c, dict)]
    flat_categories = [c for c in (context_data.get("categories") or []) if isinstance(c, dict)]
    flat_subs = [s for s in (context_data.get("sub_categories") or []) if isinstance(s, dict)]
    norm_msg = _norm_cat_text(message)
    cat_names = (
        [str(c.get("category") or "").strip() for c in catalog if c.get("category")]
        if catalog
        else [str(c.get("name") or "").strip() for c in flat_categories if c.get("name")]
    )
    matched_cat = next(
        (cn for cn in cat_names if _norm_cat_text(cn) and _norm_cat_text(cn) in norm_msg),
        None,
    )
    if not matched_cat:
        return None, []
    if catalog:
        cat_obj = next(
            (c for c in catalog if str(c.get("category") or "").strip().lower() == matched_cat.lower()),
            {},
        )
        subs = [
            str(s.get("sub_category") or "").strip()
            for s in (cat_obj.get("sub_categories") or [])
            if isinstance(s, dict) and s.get("sub_category")
        ]
    else:
        cat_obj = next(
            (c for c in flat_categories if str(c.get("name") or "").strip().lower() == matched_cat.lower()),
            {},
        )
        cid = cat_obj.get("category_id")
        subs = [
            str(s.get("name") or "").strip()
            for s in flat_subs
            if s.get("category_id") == cid and s.get("name")
        ]
    return matched_cat, subs


def _format_catalog_reply_with_followups(
    context_data: dict[str, Any],
    message: str,
    scope: str,
) -> tuple[str | None, list[str]]:
    msg = (message or "").strip()
    low = msg.lower()
    catalog = [c for c in (context_data.get("catalog") or []) if isinstance(c, dict)]
    flat_categories = [c for c in (context_data.get("categories") or []) if isinstance(c, dict)]
    flat_subs = [s for s in (context_data.get("sub_categories") or []) if isinstance(s, dict)]

    # Admin master data department creation is not supported
    if scope == "master_data" and re.search(r"\b(?:add|create|new|delete|edit)\s+(?:a\s+)?departments?\b", low):
        return (
            "Master Data AI only supports **Categories**, **Subcategories**, and **Items**. "
            "Department creation or modification is not supported here.",
            ["Show all categories"],
        )

    # Admin master data how-to guidance
    if (
        scope == "master_data"
        and re.search(r"\b(?:how\s+(?:can|do|to)|edit|update|manage)\b", low)
        and not re.search(r"\b(?:suggest|recommend|which\s+category|give\s+me|sub[\s-]*categor|items?)\b", low)
    ):
        return (
            "To manage Master Data (**Categories**, **Subcategories**, and **Items**):\n\n"
            "1. Open the **Master Data** page from the sidebar.\n"
            "2. Select the **Categories**, **Subcategories**, or **Items** tab.\n"
            "3. Click **Add** to create a new entry (or edit/toggle an existing entry), fill in the details, and save.",
            ["Show all categories"],
        )

    # List categories only (when not asking for subcategories/items or a recommendation)
    if (
        re.search(r"\b(?:what|which|show|list)\b.*\bcategor(?:y|ies)\b", low)
        and not re.search(r"\b(?:sub[\s-]*categor(?:y|ies)?|items?|suggest|recommend|should\s+i|can\s+i\s+create)\b", low)
    ):
        cat_names = (
            [str(c.get("category") or "").strip() for c in catalog if c.get("category")]
            if catalog
            else [str(c.get("name") or "").strip() for c in flat_categories if c.get("name")]
        )
        if not cat_names:
            return "No active categories are currently available.", ["Suggest new categories for IT support"]
        return (
            f"**Existing Categories ({len(cat_names)}):**\n\n" + "\n".join(f"- **{name}**" for name in cat_names),
            [f"Show subcategories for {cat_names[0]}"],
        )

    # Lookup subcategories under a specific category (whether existing or missing)
    if (
        re.search(r"\bsub[\s-]*categor", low)
        and not re.search(r"\b(?:suggest|suggestions|recommend|new\s+sub[\s-]*categor)\b", low)
    ):
        matched_cat, subs = _find_db_category_and_subcategories(context_data, msg)
        if matched_cat:
            if not subs:
                return (
                    f"**{matched_cat}** exists as a category, but it currently has **0 subcategories**.",
                    [f"Would you like suggestions for new subcategories under {matched_cat}?"],
                )
            return (
                f"**Existing Subcategories under {matched_cat} ({len(subs)}):**\n\n" + "\n".join(f"- **{s}**" for s in subs),
                [f"Would you like suggestions for new subcategories under {matched_cat}?"],
            )

        # Category name mentioned after for/under/in does not exist
        m_target = re.search(r"\b(?:for|under|in)\s+([a-zA-Z][a-zA-Z0-9 &_-]{1,40}?)(?:\?|$)", msg, re.I)
        if m_target:
            missing_name = m_target.group(1).strip()
            if missing_name.lower() not in ("all", "each", "every", "this", "a", "the"):
                return (
                    f"**{missing_name}** does not exist as a category in Master Data yet.\n\n"
                    f"Please create the **{missing_name}** category first on the **Master Data** page before adding subcategories under it.",
                    [f"Suggest a new category and subcategories for {missing_name}", "Show all categories"],
                )

    return None, []


def _format_catalog_reply(context_data: dict[str, Any], message: str, scope: str) -> str | None:
    reply, _ = _format_catalog_reply_with_followups(context_data, message, scope)
    return reply


def _format_notif_timestamp(raw_val: Any) -> str:
    if not raw_val:
        return ""
    s = str(raw_val).strip()
    try:
        iso = s.replace("Z", "+00:00") if s.endswith("Z") else s
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        local_dt = dt.astimezone(IST_TZ)
        ampm = "am" if local_dt.hour < 12 else "pm"
        hr12 = local_dt.strftime("%I")
        return f"{local_dt.strftime('%d %b')}, {hr12}:{local_dt.strftime('%M')} {ampm}"
    except Exception:
        return s


def _format_notifications_reply(context_data: dict[str, Any]) -> tuple[str, list[str]]:
    ns = context_data.get("notifications_summary") or {}
    items = [n for n in (ns.get("notifications") or ns.get("items") or []) if isinstance(n, dict)]
    mode = str(ns.get("filter_mode") or "all")
    total_matching = int(ns.get("total_matching") if ns.get("total_matching") is not None else len(items))
    page_offset = int(ns.get("page_offset") or 0)
    remaining = int(ns.get("remaining_count") or 0)

    if not items:
        if mode == "unread":
            return "You have no unread notifications.", []
        if mode == "read":
            return "You have no read notifications.", []
        return "You have no notifications.", []

    if mode == "latest":
        n = items[0]
        title = str(n.get("title") or "Notification").strip()
        msg_body = str(n.get("message") or "").strip()
        ts = _format_notif_timestamp(n.get("created_at"))
        parts = [f"**{title}**"]
        if msg_body:
            parts.append(msg_body)
        if ts:
            parts.append(ts)
        return "\n\n".join(parts), []

    blocks: list[str] = []
    for n in items[:10]:
        title = str(n.get("title") or "Notification").strip()
        msg_body = str(n.get("message") or "").strip()
        ts = _format_notif_timestamp(n.get("created_at"))
        entry = [f"**{title}**"]
        if msg_body:
            entry.append(msg_body)
        if ts:
            entry.append(ts)
        blocks.append("\n\n".join(entry))

    start_num = page_offset + 1
    end_num = page_offset + len(items[:10])
    mode_label = f"{mode} " if mode in ("unread", "read") else ""
    header = (
        f"Showing {start_num}–{end_num} of {total_matching} {mode_label}notifications:"
        if page_offset > 0 or remaining > 0
        else f"**{total_matching} {mode_label}{'notification' if total_matching == 1 else 'notifications'}:**"
    )
    reply = header + "\n\n---\n\n".join(blocks)
    if header:
        reply = header + "\n\n" + "\n\n---\n\n".join(blocks)
    follow_ups = ["Show remaining notifications"] if remaining > 0 else []
    return reply, follow_ups


async def _yield_text_chunks(text: str, chunk_size: int = 48) -> AsyncGenerator[str, None]:
    for i in range(0, len(text), chunk_size):
        yield text[i : i + chunk_size]
        await asyncio.sleep(0)


def _ensure_follow_up_questions(
    follow_ups: list[str] | None,
    payload: ChatRequest,
    effective_scope: str,
    draft_patch: TicketDraftPatch | None = None,
) -> list[str]:
    asked_texts = {
        re.sub(r"[?.!]+$", "", (payload.message or "").strip().lower())
    }
    for m in payload.conversation_history or []:
        if getattr(m, "role", None) == "user" and getattr(m, "content", None):
            asked_texts.add(re.sub(r"[?.!]+$", "", m.content.strip().lower()))

    def _not_repeated(q: str) -> bool:
        norm = re.sub(r"[?.!]+$", "", q.strip().lower())
        if not norm:
            return False
        # Pagination prompts ("Show remaining tickets/employees/notifications") are only
        # passed when remaining > 0, so they must remain clickable across multiple pages.
        if re.match(r"^show\s+remaining\b", norm):
            return True
        if norm in asked_texts:
            return False
        if "change priority to high" in norm and (
            any("priority" in a and "high" in a for a in asked_texts)
            or (draft_patch is not None and draft_patch.priority == "High")
        ):
            return False
        if "change priority to low" in norm and (
            any("priority" in a and "low" in a for a in asked_texts)
            or (draft_patch is not None and draft_patch.priority == "Low")
        ):
            return False
        if effective_scope == "new_ticket" and "description more detailed" in norm:
            return False
        return True

    cleaned = [q for q in _split_and_clean_suggestions(follow_ups) if _not_repeated(q)]
    if cleaned:
        return cleaned[:2]

    msg_low = (payload.message or "").lower()
    candidates: list[str] = []
    if payload.context_data.get("is_insight_explain"):
        insight_type = str(
            ((payload.context_data.get("insight_metadata") or {}).get("type")) or ""
        ).lower()
        if insight_type == "repeated":
            candidates = ["Show ticket breakdown by category", "Explain Bottleneck insight."]
        elif insight_type == "trends":
            candidates = ["Show 7-day ticket creation trend", "Explain Bottleneck insight."]
        else:
            candidates = _build_grounded_dashboard_suggestions(payload) or [
                "Show ticket breakdown by status",
                "Show my ticket summary",
            ]
    elif effective_scope in ("my_dashboard", "all_dashboard"):
        summary_q = (
            "Summarize all ticket activity"
            if effective_scope == "all_dashboard"
            else "Summarize my ticket activity"
        )
        candidates = list(_build_grounded_dashboard_suggestions(payload) or []) + [
            summary_q,
            "Which tickets need attention?",
            "Show ticket breakdown by priority",
            "Show ticket breakdown by status",
            "Show 7-day ticket creation trend",
        ]
    elif effective_scope == "ticket_detail":
        t = payload.context_data.get("ticket")
        if isinstance(t, dict) and t.get("id"):
            tid = t["id"]
            candidates = [
                f"Show full details for {tid}",
                f"What is the workflow history of {tid}?",
                f"What is the pending action on {tid}?",
                f"How long has {tid} been in its current stage?",
            ]
        else:
            candidates = [
                "What is the workflow history of this ticket?",
                "Summarize my ticket activity",
            ]
    elif effective_scope == "employees":
        if "approver" in msg_low:
            candidates = [
                "How many employees are there?",
                "Which department has the most employees?",
                "Show Support Team",
                "What departments are present?",
                "Show recently added employees",
            ]
        else:
            candidates = [
                "How many employees are there?",
                "Which department has the most employees?",
                "Show Support Team",
                "Show Approvers",
                "What departments are present?",
                "Show recently added employees",
            ]
    elif effective_scope in ("master_data", "category_catalog"):
        raw_cat = payload.context_data.get("catalog") or []
        flat_cat = payload.context_data.get("categories") or []
        db_cat_names = (
            [str(c.get("category") or "").strip() for c in raw_cat if isinstance(c, dict) and c.get("category")]
            if raw_cat
            else [str(c.get("name") or "").strip() for c in flat_cat if isinstance(c, dict) and c.get("name")]
        )
        candidates = ["Show all categories"]
        for cn in db_cat_names:
            if cn.lower() not in msg_low:
                candidates.append(f"Show subcategories for {cn}")
            if len(candidates) >= 4:
                break
        if effective_scope == "master_data":
            candidates.append("How can I manage Master Data?")
        candidates.append("Summarize my ticket activity")
    elif effective_scope == "notifications":
        candidates = [
            "Show my unread notifications",
            "Show my latest notification",
            "Show all notifications",
            "Summarize my ticket activity",
        ]
    elif effective_scope == "new_ticket":
        if re.search(r"\bhow\b", msg_low):
            candidates = ["Create a ticket for keyboard", "Show all categories"]
        elif draft_patch is not None:
            if draft_patch.priority != "High":
                candidates.append("Change priority to High")
            if draft_patch.priority != "Low":
                candidates.append("Change priority to Low")
            if not candidates:
                candidates.append("Change priority to Medium")
        else:
            candidates = ["Create a ticket for keyboard", "Show all categories"]
    else:
        candidates = ["Summarize my ticket activity", "Which tickets need attention?"]

    fresh = [q for q in candidates if _not_repeated(q)]
    if fresh:
        return fresh[:2]

    # Final safety fallback so every normal response still offers relevant follow-up questions
    current_norm = re.sub(r"[?.!]+$", "", (payload.message or "").strip().lower())
    fallback = [
        q for q in candidates
        if q.strip() and re.sub(r"[?.!]+$", "", q.strip().lower()) != current_norm
    ]
    return fallback[:2]


def _detect_workflow_draft_type(message: str, role: str, ticket: dict[str, Any]) -> str | None:
    low = (message or "").lower()
    asks_draft = bool(
        re.search(
            r"\b(?:draft|write|compose|prepare|suggest|shorten|rewrite|revise|refine|rephrase|"
            r"help\s+me\s+(?:write|draft|reply|respond)|"
            r"make\s+(?:this|the|it)\b.*\b(?:shorter|concise|brief|longer|detailed|formal|politer))\b",
            low,
        )
    )
    if not asks_draft:
        return None

    if re.search(r"\b(?:internal\s+note|internal\s*/\s*resolution\s+note|work\s+note|resolution\s+note|resolution\s+comment|progress\s+note)\b", low):
        return "internal_note"
    if re.search(r"\b(?:clarification\s+request|request\s+clarification|ask\s+(?:for\s+)?clarification)\b", low):
        return "clarification_request"
    if re.search(r"\b(?:clarification\s+(?:response|reply|answer)|respond\s+to\s+clarification|reply\s+to\s+clarification)\b", low):
        return "clarification_response"
    if re.search(r"\b(?:approv(?:al|e)\s+(?:comment|note|reason|response|message)|comment\s+to\s+approve)\b", low):
        return "approval_comment"
    if re.search(r"\b(?:reject(?:ion)?\s+(?:reason|comment|note|message)|reason\s+to\s+reject)\b", low):
        return "rejection_reason"

    status = str(ticket.get("status") or "")
    if re.search(r"\b(?:response|reply|comment|note)\b", low):
        if role == "Employee" and status == "Clarification Needed":
            return "clarification_response"
        if role == "Approver" and status == "Pending Approval":
            return "approval_comment"
        if role in ("Support Team", "Admin") and status in ("Open", "In Progress"):
            return "internal_note"
    return None


def _validate_workflow_draft_permission(
    draft_type: str,
    role: str,
    ticket: dict[str, Any],
) -> str | None:
    tid = str(ticket.get("id") or "this ticket")
    status = str(ticket.get("status") or "Open")

    if draft_type == "clarification_response":
        if status != "Clarification Needed":
            return (
                f"**{tid}** is currently **{status}**, not **Clarification Needed**. "
                "A clarification response can only be submitted when a reviewer has requested clarification."
            )
        return None

    if draft_type == "clarification_request":
        if role == "Approver" and status == "Pending Approval":
            return None
        if role in ("Support Team", "Admin") and status in ("Open", "In Progress"):
            return None
        return (
            f"You cannot request clarification on **{tid}** with role **{role}** while its status is **{status}**."
        )

    if draft_type == "approval_comment":
        if role != "Approver":
            return f"Only an **Approver** can approve **{tid}** (your role is **{role}**)."
        if status != "Pending Approval":
            return f"**{tid}** is currently **{status}**, so it is not awaiting approval."
        return None

    if draft_type == "rejection_reason":
        if role == "Approver" and status == "Pending Approval":
            return None
        if role in ("Support Team", "Admin") and status in ("Open", "In Progress"):
            return None
        return (
            f"You cannot reject **{tid}** with role **{role}** while its status is **{status}**."
        )

    if draft_type == "internal_note":
        if role not in ("Support Team", "Admin", "Approver"):
            return f"Internal or resolution notes are only available for **Support Team**, **Approver**, or **Admin** roles (your role is **{role}**)."
        if status in ("Resolved", "Rejected"):
            return f"**{tid}** is already **{status}**, so workflow notes are closed."
        return None

    return None


async def _handle_workflow_draft(
    payload: ChatRequest,
    ticket: dict[str, Any],
    draft_type: str,
) -> ChatResponse:
    tid = str(ticket.get("id") or "")
    perm_error = _validate_workflow_draft_permission(draft_type, payload.role, ticket)
    if perm_error:
        return ChatResponse(
            reply=perm_error,
            referenced_ticket_ids=[tid] if tid else [],
            follow_up_questions=[f"Show full details for {tid}"] if tid else [],
            has_sufficient_data=False,
        )

    msg = (payload.message or "").strip()
    low = msg.lower()
    has_user_details = bool(
        re.search(
            r"\b(?:because|since|that|saying|stating|about|regarding|for|due\s+to|already|restarted|checked|confirmed|verified|missing|need|please)\b",
            low,
        )
        and len(msg.split()) >= 7
    )
    if draft_type in ("rejection_reason", "clarification_response") and not has_user_details:
        prompt_hint = (
            "what information or update you would like to share in the clarification response"
            if draft_type == "clarification_response"
            else "the reason for rejecting this ticket"
        )
        return ChatResponse(
            reply=(
                f"Before I draft a **{draft_type.replace('_', ' ')}** for **{tid}** ({ticket.get('title')}), "
                f"please tell me {prompt_hint} so I do not invent any details."
            ),
            referenced_ticket_ids=[tid] if tid else [],
            needs_more_info=True,
            follow_up_questions=[f"Show workflow history for {tid}"] if tid else [],
        )

    history_items = [
        {
            "at": h.get("iso_at") or h.get("at"),
            "note": h.get("note"),
            "from": h.get("from"),
            "to": h.get("to"),
        }
        for h in (ticket.get("history") or [])[-5:]
        if isinstance(h, dict)
    ]
    compact_ticket = {
        "id": tid,
        "title": ticket.get("title"),
        "description": str(ticket.get("description") or "")[:400],
        "category": ticket.get("category"),
        "priority": ticket.get("priority"),
        "status": ticket.get("status"),
        "requester": ticket.get("requester"),
        "history": history_items,
    }
    label_map = {
        "clarification_response": "Clarification Response",
        "clarification_request": "Clarification Request",
        "approval_comment": "Approval Comment",
        "rejection_reason": "Rejection Reason",
        "internal_note": "Internal / Resolution Note",
    }
    draft_label = label_map.get(draft_type, "Workflow Draft")
    wants_shorter = bool(re.search(r"\b(?:shorter|shorten|concise|brief)\b", msg, re.I))
    length_rule = (
        "4. Keep draft_text very brief: 1 short, polite sentence (under 20 words), ready to paste into the ticket form."
        if wants_shorter
        else "4. Keep draft_text clear, polite, 1-3 sentences, ready to paste into the ticket form."
    )
    messages = [
        {
            "role": "system",
            "content": (
                "You are the Ladera TMS Workflow Draft Assistant.\n"
                "Generate a concise, professional draft for the requested ticket workflow action.\n"
                "RULES:\n"
                "1. Ground every detail ONLY in <ticket_context> and <user_request>.\n"
                "2. NEVER invent technical findings, completed work, dates, or clarification facts.\n"
                "3. Output compact valid JSON ONLY: {\"draft_text\": \"...\"}\n"
                f"{length_rule}"
            ),
        },
        {
            "role": "user",
            "content": (
                f"<action>{draft_label}</action>\n"
                f"<role>{payload.role}</role>\n"
                f"<ticket_context>{json.dumps(compact_ticket, ensure_ascii=False)}</ticket_context>\n"
                f"<user_request>{msg}</user_request>"
            ),
        },
    ]

    try:
        raw = await generate_json_chat(messages, num_predict=400)
        draft_text = str((raw or {}).get("draft_text") or "").strip()[:1500]
    except OllamaUnavailableError:
        draft_text = ""

    if not draft_text:
        draft_text = f"Regarding {tid} ({ticket.get('title')}): {msg}"[:1500]

    reply = (
        f"Here is a **{draft_label}** draft for **{tid}**:\n\n"
        f"> {draft_text}\n\n"
        "You can edit it below or click **Apply to Form** to review and submit it in the ticket workflow."
    )
    return ChatResponse(
        reply=reply,
        referenced_ticket_ids=[tid] if tid else [],
        follow_up_questions=[f"Make this {draft_label.lower()} shorter for {tid}"],
        workflow_draft=WorkflowDraftPatch(
            draft_type=draft_type,
            ticket_id=tid,
            text=draft_text,
        ),
    )


async def stream_chat_reply(payload: ChatRequest) -> AsyncGenerator[dict[str, Any], None]:
    authorized_ids = _extract_authorized_ticket_ids(payload.context_data)
    effective_scope = str(payload.context_data.get("scope") or payload.page)
    effective_message = _resolve_effective_message(payload)
    scope_choices = [
        str(x)[:100]
        for x in (payload.context_data.get("scope_choices") or [])
        if isinstance(x, str) and x.strip()
    ][:4]

    # 0. Scope clarification for Admin / Approver / Support Team before retrieving tickets
    if effective_scope == "clarify_scope" or payload.context_data.get("needs_scope_clarification"):
        reply = "Please choose which ticket scope you would like to view:\n\n1. **My Tickets**\n2. **All Tickets**"
        async for chunk in _yield_text_chunks(reply):
            yield {"type": "delta", "content": chunk}
        yield {
            "type": "done",
            "data": ChatResponse(
                reply=reply,
                scope_choices=scope_choices or ["My Tickets", "All Tickets"],
            ).model_dump(),
        }
        return

    # 1. Ticket lookup error or unauthorized module
    if payload.context_data.get("ticket_lookup_error"):
        missing = payload.context_data.get("missing_ticket_ids") or []
        reply = (
            f"Could not find or access the requested ticket(s): {', '.join(str(m) for m in missing)}."
            if missing
            else "I could not find that ticket, or you do not have permission to view it."
        )
        async for chunk in _yield_text_chunks(reply):
            yield {"type": "delta", "content": chunk}
        yield {
            "type": "done",
            "data": ChatResponse(
                reply=reply,
                has_sufficient_data=False,
            ).model_dump(),
        }
        return

    if payload.context_data.get("unauthorized_module"):
        reply = str(
            payload.context_data.get("message")
            or "You do not have permission to access this module."
        )
        async for chunk in _yield_text_chunks(reply):
            yield {"type": "delta", "content": chunk}
        yield {
            "type": "done",
            "data": ChatResponse(
                reply=reply,
                has_sufficient_data=False,
            ).model_dump(),
        }
        return

    # 1b. Structured Detailed Ticket Responses (single or multiple authorized tickets)
    single_ticket = payload.context_data.get("ticket")
    multi_tickets = payload.context_data.get("tickets_detail")
    detail_tickets = (
        multi_tickets
        if isinstance(multi_tickets, list) and len(multi_tickets) > 0
        else ([single_ticket] if isinstance(single_ticket, dict) else [])
    )
    if effective_scope == "ticket_detail" and len(detail_tickets) > 0:
        is_pill_compact_summary = (
            len(detail_tickets) == 1
            and bool(
                re.match(
                    r"^(?:(?:please\s+)?(?:give\s+(?:me\s+)?(?:a\s+)?)?(?:summary|summarize)\s+(?:of\s+)?(?:the\s+)?(?:ticket\s+)?(?:TKT-)?\d+|summarize\s+(?:the\s+)?ticket\s+TKT-\d+)\b",
                    (payload.message or "").strip(),
                    re.I,
                )
            )
        )
        if is_pill_compact_summary:
            t = detail_tickets[0]
            tid = str(t.get("id") or "")
            reply = _format_compact_ticket_summary(t)
            follow_ups = [
                f"Show full details for {tid}",
                f"What is the workflow history of {tid}?",
            ]
            async for chunk in _yield_text_chunks(reply):
                yield {"type": "delta", "content": chunk}
            yield {
                "type": "done",
                "data": ChatResponse(
                    reply=reply,
                    referenced_ticket_ids=[tid] if tid else [],
                    follow_up_questions=follow_ups,
                ).model_dump(),
            }
            return

        if len(detail_tickets) == 1:
            draft_type = _detect_workflow_draft_type(
                payload.message or "",
                payload.role,
                detail_tickets[0],
            )
            if draft_type:
                wf_res = await _handle_workflow_draft(payload, detail_tickets[0], draft_type)
                async for chunk in _yield_text_chunks(wf_res.reply):
                    yield {"type": "delta", "content": chunk}
                yield {"type": "done", "data": wf_res.model_dump()}
                return

            specific_reply = _format_specific_ticket_field_reply(detail_tickets[0], payload.message or "")
            if specific_reply:
                tid = str(detail_tickets[0].get("id") or "")
                follow_ups = _build_contextual_ticket_suggestions(detail_tickets, payload)
                async for chunk in _yield_text_chunks(specific_reply):
                    yield {"type": "delta", "content": chunk}
                yield {
                    "type": "done",
                    "data": ChatResponse(
                        reply=specific_reply,
                        referenced_ticket_ids=[tid] if tid else [],
                        follow_up_questions=follow_ups,
                    ).model_dump(),
                }
                return

        is_general_detail_query = (
            len(detail_tickets) > 1
            or bool(
                re.search(
                    r"\b(full\s+details|all\s+details|details|summar|overview|describe)\b",
                    payload.message or "",
                    re.I,
                )
            )
        )
        if is_general_detail_query:
            missing_ids = payload.context_data.get("missing_ticket_ids") or []
            reply = _format_tickets_detail_reply(detail_tickets, missing_ids)
            refs = [str(t["id"]) for t in detail_tickets if t.get("id")][:10]
            follow_ups = _build_contextual_ticket_suggestions(detail_tickets, payload)
            async for chunk in _yield_text_chunks(reply):
                yield {"type": "delta", "content": chunk}
            yield {
                "type": "done",
                "data": ChatResponse(
                    reply=reply,
                    referenced_ticket_ids=refs,
                    follow_up_questions=follow_ups,
                ).model_dump(),
            }
            return

    # 1c. Deterministic Employees, Notifications, and Master-Data / Catalog handlers
    if effective_scope == "employees":
        emp_reply, emp_follow_ups = _format_employees_reply_with_followups(
            payload.context_data,
            effective_message,
            payload.conversation_history,
        )
        if emp_reply:
            cleaned = _normalize_markdown_blocks(_strip_internal_ids_from_text(emp_reply))
            async for chunk in _yield_text_chunks(cleaned):
                yield {"type": "delta", "content": chunk}
            yield {
                "type": "done",
                "data": ChatResponse(
                    reply=cleaned,
                    follow_up_questions=_ensure_follow_up_questions(emp_follow_ups, payload, effective_scope),
                ).model_dump(),
            }
            return

    if effective_scope == "notifications":
        notif_reply, notif_follow_ups = _format_notifications_reply(payload.context_data)
        cleaned = _normalize_markdown_blocks(notif_reply)
        async for chunk in _yield_text_chunks(cleaned):
            yield {"type": "delta", "content": chunk}
        yield {
            "type": "done",
            "data": ChatResponse(
                reply=cleaned,
                follow_up_questions=_ensure_follow_up_questions(notif_follow_ups, payload, effective_scope),
            ).model_dump(),
        }
        return

    if effective_scope in ("category_catalog", "master_data"):
        cat_reply, cat_follow_ups = _format_catalog_reply_with_followups(
            payload.context_data,
            effective_message,
            effective_scope,
        )
        if cat_reply:
            cleaned = _normalize_markdown_blocks(_strip_internal_ids_from_text(cat_reply))
            async for chunk in _yield_text_chunks(cleaned):
                yield {"type": "delta", "content": chunk}
            yield {
                "type": "done",
                "data": ChatResponse(
                    reply=cleaned,
                    follow_up_questions=_ensure_follow_up_questions(cat_follow_ups, payload, effective_scope),
                ).model_dump(),
            }
            return

        # Grounded hybrid for subcategory suggestions: render exact DB subcategories first, then stream only NEW ideas from Ollama
        if re.search(r"\b(?:suggest|suggestions|recommend)\b", effective_message, re.I) and re.search(
            r"\bsub[\s-]*categor", effective_message, re.I
        ):
            matched_cat, db_subs = _find_db_category_and_subcategories(payload.context_data, effective_message)
            if matched_cat:
                existing_block = (
                    f"### Existing Subcategories for {matched_cat}\n\n"
                    + ("\n".join(f"- **{s}**" for s in db_subs) if db_subs else "- None currently configured.")
                )
                sug_heading = f"\n\n### Suggested New Subcategories for {matched_cat}\n\n"
                prefix_cat = existing_block + sug_heading
                async for chunk in _yield_text_chunks(prefix_cat):
                    yield {"type": "delta", "content": chunk}

                sug_messages = [
                    {
                        "role": "system",
                        "content": (
                            "You are the TMS Master Data Assistant. Output ONLY 3-5 concise Markdown bullet items (`- **Name**`) "
                            "of genuinely NEW subcategory suggestions for the given category that do NOT duplicate any existing subcategory. "
                            "Do NOT output headings or repeat existing subcategories."
                        ),
                    },
                    {
                        "role": "user",
                        "content": (
                            f"Category: {matched_cat}\n"
                            f"Existing subcategories in DB: {', '.join(db_subs) if db_subs else 'None'}\n"
                            f"User request: {effective_message}"
                        ),
                    },
                ]
                sug_chunks: list[str] = []
                try:
                    async for token in stream_text_chat(sug_messages, num_predict=180):
                        sug_chunks.append(token)
                        yield {"type": "delta", "content": token}
                except OllamaUnavailableError:
                    pass

                sug_text = "".join(sug_chunks).strip()
                if not sug_text:
                    sug_text = "- Additional specialized subcategories can be added on the **Master Data** page."
                    async for chunk in _yield_text_chunks(sug_text):
                        yield {"type": "delta", "content": chunk}
                full_cat_reply = _normalize_markdown_blocks(f"{prefix_cat}{sug_text}")
                yield {
                    "type": "done",
                    "data": ChatResponse(
                        reply=full_cat_reply,
                        follow_up_questions=_ensure_follow_up_questions(
                            ["Give more suggestions", "Show all categories"], payload, effective_scope
                        ),
                    ).model_dump(),
                }
                return

        # Grounded hybrid for item suggestions ("suggest items under/for <subcategory>" or "give more")
        is_more_sug_req = bool(
            re.match(
                r"^(?:give\s+me\s+|show\s+|suggest\s+)?more(?:\s+(?:items?|suggestions?|ideas?))?[.!]*$",
                effective_message.strip(),
                re.I,
            )
        )
        is_item_sug_req = bool(
            re.search(r"\b(?:suggest|suggestions|recommend|give\s+me)\b", effective_message, re.I)
            and re.search(r"\bitems?\b", effective_message, re.I)
        )
        if is_item_sug_req or is_more_sug_req:
            nested_cat = _extract_nested_catalog(payload.context_data)
            target_sub_name = ""
            db_items: list[str] = []
            prev_suggested: list[str] = []

            search_text = effective_message
            if is_more_sug_req and payload.conversation_history:
                for hm in reversed(payload.conversation_history):
                    if hm.role == "assistant" and hm.content:
                        m_hdr = re.search(r"Suggested New Items for ([^\n]+)", hm.content, re.I)
                        if m_hdr:
                            search_text = m_hdr.group(1).strip()
                            prev_suggested = re.findall(r"-\s+\*\*([^*]+)\*\*", hm.content)
                            break

            search_low = search_text.lower()
            for c_obj in nested_cat:
                if not isinstance(c_obj, dict):
                    continue
                for s_obj in c_obj.get("sub_categories") or []:
                    if not isinstance(s_obj, dict):
                        continue
                    s_nm = str(s_obj.get("sub_category") or "").strip()
                    if s_nm and (
                        s_nm.lower() in search_low
                        or re.search(rf"\b{re.escape(s_nm.lower())}\b", search_low)
                    ):
                        target_sub_name = s_nm
                        db_items = [
                            str(it.get("item") if isinstance(it, dict) else it or "").strip()
                            for it in (s_obj.get("items") or [])
                            if str(it.get("item") if isinstance(it, dict) else it or "").strip()
                        ]
                        break
                if target_sub_name:
                    break

            if target_sub_name:
                existing_block = (
                    f"### Existing Items for {target_sub_name}\n\n"
                    + ("\n".join(f"- **{it}**" for it in db_items) if db_items else "- None currently configured.")
                )
                sug_heading = f"\n\n### Suggested New Items for {target_sub_name}\n\n"
                prefix_item = existing_block + sug_heading if not is_more_sug_req else f"### More Suggested New Items for {target_sub_name}\n\n"
                async for chunk in _yield_text_chunks(prefix_item):
                    yield {"type": "delta", "content": chunk}

                exclude_list = list(dict.fromkeys(db_items + prev_suggested))
                item_sug_messages = [
                    {
                        "role": "system",
                        "content": (
                            "You are the TMS Master Data Assistant. Output ONLY 3-4 concise Markdown bullet items (`- **Item Name**`) "
                            "of genuinely NEW item suggestions for the given subcategory. "
                            "You MUST output at least 2 distinct bullet items and NEVER duplicate any existing or previously suggested item. "
                            "Do NOT output headings or repeat existing items."
                        ),
                    },
                    {
                        "role": "user",
                        "content": (
                            f"Subcategory: {target_sub_name}\n"
                            f"Existing / already suggested items to avoid: {', '.join(exclude_list) if exclude_list else 'None'}\n"
                            f"User request: {effective_message}"
                        ),
                    },
                ]
                item_chunks: list[str] = []
                try:
                    async for token in stream_text_chat(item_sug_messages, num_predict=180):
                        item_chunks.append(token)
                        yield {"type": "delta", "content": token}
                except OllamaUnavailableError:
                    pass

                item_sug_text = "".join(item_chunks).strip()
                bullet_count = len(re.findall(r"(?m)^\s*-\s+", item_sug_text))
                if bullet_count < 2:
                    fallback_items = [
                        f"- **{target_sub_name} configuration issue**",
                        f"- **{target_sub_name} access or authentication issue**",
                        f"- **{target_sub_name} performance or stability issue**",
                    ]
                    extra = "\n".join(fallback_items[: max(2, 2 - bullet_count)])
                    item_sug_text = f"{item_sug_text}\n{extra}".strip() if item_sug_text else extra
                    async for chunk in _yield_text_chunks(extra):
                        yield {"type": "delta", "content": chunk}

                full_item_reply = _normalize_markdown_blocks(f"{prefix_item}{item_sug_text}")
                yield {
                    "type": "done",
                    "data": ChatResponse(
                        reply=full_item_reply,
                        follow_up_questions=_ensure_follow_up_questions(
                            ["Give more", "Show all categories"], payload, effective_scope
                        ),
                    ).model_dump(),
                }
                return

    # 2. 7-day daily trend (direct user trend question, not Explain Insight)
    if isinstance(payload.context_data.get("daily_trend_7d"), dict) and not payload.context_data.get("is_insight_explain"):
        reply = _format_daily_trend_reply(payload.context_data["daily_trend_7d"])
        async for chunk in _yield_text_chunks(reply):
            yield {"type": "delta", "content": chunk}
        yield {
            "type": "done",
            "data": ChatResponse(
                reply=reply,
                follow_up_questions=_build_grounded_dashboard_suggestions(payload),
                scope_choices=scope_choices,
            ).model_dump(),
        }
        return

    # 3. Deterministic dashboard / filter / aggregate queries (fast, zero-hallucination)
    if (
        effective_scope in ("my_dashboard", "all_dashboard")
        and not payload.context_data.get("is_insight_explain")
        and not payload.context_data.get("ticket")
        and not TKT_PATTERN.search(effective_message)
        and isinstance(payload.context_data.get("metrics"), dict)
    ):
        is_remaining_batch = bool(payload.context_data.get("is_remaining_batch"))

        if not is_remaining_batch and APPROVAL_TRENDS_RE.search(effective_message) and isinstance(
            payload.context_data.get("approval_summary"), dict
        ):
            reply = _normalize_markdown_blocks(
                _format_approval_trends_reply(
                    payload.context_data["approval_summary"], effective_scope
                )
            )
            async for chunk in _yield_text_chunks(reply):
                yield {"type": "delta", "content": chunk}
            yield {
                "type": "done",
                "data": ChatResponse(
                    reply=reply,
                    follow_up_questions=_ensure_follow_up_questions([], payload, effective_scope),
                    scope_choices=scope_choices,
                ).model_dump(),
            }
            return

        if not is_remaining_batch and LONGEST_WAIT_RE.search(effective_message):
            reply = _normalize_markdown_blocks(
                _format_longest_waiting_reply(
                    payload.context_data.get("longest_waiting_ticket"),
                    tickets=payload.context_data.get("longest_waiting_tickets"),
                    message=effective_message,
                    active_filters=payload.context_data.get("active_filters") or {},
                )
            )
            lwt = payload.context_data.get("longest_waiting_ticket")
            tid = str(lwt["id"]) if isinstance(lwt, dict) and lwt.get("id") else None
            async for chunk in _yield_text_chunks(reply):
                yield {"type": "delta", "content": chunk}
            yield {
                "type": "done",
                "data": ChatResponse(
                    reply=reply,
                    referenced_ticket_ids=[tid] if tid else [],
                    follow_up_questions=_ensure_follow_up_questions([], payload, effective_scope),
                    scope_choices=scope_choices,
                ).model_dump(),
            }
            return

        if not is_remaining_batch and re.search(
            r"\bhow\s+many\b.*\bresolved\b|\bresolved\b.*\bthis\s+week\b",
            effective_message,
            re.I,
        ):
            matching = [
                t for t in (payload.context_data.get("matching_tickets") or [])
                if isinstance(t, dict) and t.get("id")
            ]
            raw_fc = payload.context_data.get("filtered_count")
            total_matching_count = int(raw_fc) if raw_fc is not None else len(matching)
            missing_dt = int(payload.context_data.get("missing_resolved_date_count") or 0)
            date_lbl = ((payload.context_data.get("active_filters") or {}).get("dateRange") or {}).get("label") or "this week"
            reply = _normalize_markdown_blocks(
                _format_resolved_count_reply(matching, total_matching_count, missing_dt, date_lbl)
            )
            async for chunk in _yield_text_chunks(reply):
                yield {"type": "delta", "content": chunk}
            yield {
                "type": "done",
                "data": ChatResponse(
                    reply=reply,
                    total_matching_count=total_matching_count,
                    follow_up_questions=_ensure_follow_up_questions([], payload, effective_scope),
                    scope_choices=scope_choices,
                ).model_dump(),
            }
            return

        if not is_remaining_batch and re.search(r"\b(?:approved\s+by|approve\s+by)\b", effective_message, re.I):
            approved_reply = _format_approved_by_reply(
                payload.context_data["metrics"], effective_message, effective_scope
            )
            if approved_reply:
                reply = _normalize_markdown_blocks(approved_reply)
                async for chunk in _yield_text_chunks(reply):
                    yield {"type": "delta", "content": chunk}
                yield {
                    "type": "done",
                    "data": ChatResponse(
                        reply=reply,
                        follow_up_questions=_ensure_follow_up_questions([], payload, effective_scope),
                        scope_choices=scope_choices,
                    ).model_dump(),
                }
                return

        requested_breakdowns = _detect_requested_breakdowns(effective_message)
        aggregate_spec = (
            None
            if (SUMMARY_QUESTION_RE.search(effective_message) or requested_breakdowns)
            else _detect_aggregate_query(effective_message, payload.conversation_history)
        )
        if SUMMARY_QUESTION_RE.search(effective_message) and not is_remaining_batch:
            reply = _normalize_markdown_blocks(
                _format_dashboard_summary_reply(payload.context_data["metrics"], effective_scope) or ""
            )
            if reply:
                async for chunk in _yield_text_chunks(reply):
                    yield {"type": "delta", "content": chunk}
                yield {
                    "type": "done",
                    "data": ChatResponse(
                        reply=reply,
                        follow_up_questions=_ensure_follow_up_questions(
                            _build_grounded_dashboard_suggestions(payload), payload, effective_scope
                        ),
                        scope_choices=scope_choices,
                    ).model_dump(),
                }
                return
        elif requested_breakdowns and not is_remaining_batch:
            reply = _normalize_markdown_blocks(
                _format_breakdown_reply(payload.context_data["metrics"], requested_breakdowns) or ""
            )
            if reply:
                async for chunk in _yield_text_chunks(reply):
                    yield {"type": "delta", "content": chunk}
                yield {
                    "type": "done",
                    "data": ChatResponse(
                        reply=reply,
                        follow_up_questions=_ensure_follow_up_questions([], payload, effective_scope),
                        scope_choices=scope_choices,
                    ).model_dump(),
                }
                return
        elif aggregate_spec and not is_remaining_batch:
            reply = _normalize_markdown_blocks(
                _format_aggregate_reply(payload.context_data["metrics"], aggregate_spec)
            )
            async for chunk in _yield_text_chunks(reply):
                yield {"type": "delta", "content": chunk}
            yield {
                "type": "done",
                "data": ChatResponse(
                    reply=reply,
                    follow_up_questions=_ensure_follow_up_questions([], payload, effective_scope),
                    scope_choices=scope_choices,
                ).model_dump(),
            }
            return
        elif _is_safe_deterministic_count_question(
            effective_message, payload.context_data.get("active_filters")
        ) and not is_remaining_batch:
            raw_fc = payload.context_data.get("filtered_count")
            total_cnt = (
                int(raw_fc)
                if raw_fc is not None
                else int((payload.context_data.get("metrics") or {}).get("total_tickets") or 0)
            )
            reply = _normalize_markdown_blocks(
                _format_ticket_count_reply(
                    payload.context_data["metrics"],
                    payload.context_data.get("active_filters") or {},
                    total_cnt,
                    effective_scope,
                    effective_message,
                )
            )
            async for chunk in _yield_text_chunks(reply):
                yield {"type": "delta", "content": chunk}
            yield {
                "type": "done",
                "data": ChatResponse(
                    reply=reply,
                    total_matching_count=total_cnt,
                    follow_up_questions=_ensure_follow_up_questions(
                        _build_grounded_dashboard_suggestions(payload),
                        payload,
                        effective_scope,
                    ),
                    scope_choices=scope_choices,
                ).model_dump(),
            }
            return
        elif isinstance(payload.context_data.get("matching_tickets"), list):
            matching = [
                t for t in payload.context_data["matching_tickets"] if isinstance(t, dict) and t.get("id")
            ]
            raw_fc = payload.context_data.get("filtered_count")
            total_matching_count = int(raw_fc) if raw_fc is not None else len(matching)
            page_offset = int(payload.context_data.get("page_offset") or 0)
            raw_rem_cnt = payload.context_data.get("remaining_count")
            remaining_count = (
                int(raw_rem_cnt)
                if raw_rem_cnt is not None
                else max(0, total_matching_count - (page_offset + len(matching[:10])))
            )
            active_filters = payload.context_data.get("active_filters") or {}
            has_filter = bool(
                active_filters.get("priorities")
                or active_filters.get("statuses")
                or active_filters.get("category")
                or active_filters.get("sub_category")
                or active_filters.get("item")
                or active_filters.get("department")
                or active_filters.get("dateRange")
                or active_filters.get("requester")
                or active_filters.get("assignee")
                or active_filters.get("exclude_priorities")
                or active_filters.get("exclude_statuses")
                or active_filters.get("exclude_categories")
                or active_filters.get("exclude_sub_categories")
                or active_filters.get("exclude_items")
                or active_filters.get("exclude_departments")
                or active_filters.get("exclude_ticket_ids")
                or active_filters.get("search_topic")
                or active_filters.get("sort_order")
            )
            eff_stripped = (effective_message or "").strip()
            has_unparsed_analytical = bool(_ANALYTICAL_UNPARSED_QUALIFIERS_RE.search(eff_stripped))
            if is_remaining_batch or (
                not has_unparsed_analytical
                and (has_filter or _BARE_ALL_TICKETS_LIST_RE.match(eff_stripped))
            ):
                reply = _normalize_markdown_blocks(
                    _format_ticket_list_reply(
                        matching,
                        total_matching_count,
                        payload.context_data["metrics"],
                        active_filters,
                        page_offset=page_offset,
                        remaining_count=remaining_count,
                        scope=effective_scope,
                    )
                )
                follow_ups = _ensure_follow_up_questions(
                    ["Show remaining tickets"]
                    if remaining_count > 0
                    else _build_grounded_dashboard_suggestions(payload),
                    payload,
                    effective_scope,
                )
                async for chunk in _yield_text_chunks(reply):
                    yield {"type": "delta", "content": chunk}
                yield {
                    "type": "done",
                    "data": ChatResponse(
                        reply=reply,
                        is_ticket_list=True,
                        total_matching_count=total_matching_count,
                        remaining_ticket_ids=[],
                        follow_up_questions=follow_ups,
                        scope_choices=scope_choices,
                    ).model_dump(),
                }
                return

    # 4. New Ticket drafting needs structured draft_patch JSON from Ollama, then stream reply text
    if effective_scope == "new_ticket":
        if re.search(
            r"^\s*how\s+(?:(?:can|do)\s+(?:i|we|you)\s+|to\s+)(?:create|raise|submit|open)\s+(?:a\s+)?(?:new\s+)?ticket\b",
            effective_message,
            re.I,
        ):
            how_to_reply = (
                "To create a new ticket:\n\n"
                "1. Open **New Ticket** from the sidebar (or describe your issue right here in **Ask AI** to auto-draft it).\n"
                "2. Select the **Category**, **Subcategory**, **Item**, and **Priority** (**Low**, **Medium**, **High**, or **Critical**).\n"
                "3. Enter a **Title** and **Description** (plus an optional attachment), then click **Submit Ticket**."
            )
            async for chunk in _yield_text_chunks(how_to_reply):
                yield {"type": "delta", "content": chunk}
            yield {
                "type": "done",
                "data": ChatResponse(
                    reply=how_to_reply,
                    follow_up_questions=_ensure_follow_up_questions([], payload, effective_scope),
                ).model_dump(),
            }
            return

        if re.search(r"\b(?:cancel|delete|discard|drop|abort|withdraw)\s+(?:the\s+|this\s+|my\s+)?(?:ticket|draft)\b", effective_message, re.I):
            nt_cancel_state = _get_active_new_ticket_state(payload)
            if nt_cancel_state["title"] or nt_cancel_state["cat"] or nt_cancel_state["desc"]:
                cancel_reply = "Are you sure you want to delete this ticket draft?"
                async for chunk in _yield_text_chunks(cancel_reply):
                    yield {"type": "delta", "content": chunk}
                yield {
                    "type": "done",
                    "data": ChatResponse(
                        reply=cancel_reply,
                        needs_more_info=True,
                        follow_up_questions=[],
                        scope_choices=["Yes", "No"],
                    ).model_dump(),
                }
                return
            cancel_reply = (
                "No ticket has been submitted yet, so there is no created ticket to cancel. "
                "Describe the issue you want to report if you'd like to create a new ticket draft."
            )
            async for chunk in _yield_text_chunks(cancel_reply):
                yield {"type": "delta", "content": chunk}
            yield {
                "type": "done",
                "data": ChatResponse(
                    reply=cancel_reply,
                    follow_up_questions=_ensure_follow_up_questions([], payload, effective_scope),
                ).model_dump(),
            }
            return

        if re.search(r"^(?:please\s+)?(?:submit|confirm|send)\s+(?:the\s+|this\s+|my\s+)?(?:ticket|draft)?\s*$", effective_message.strip(), re.I):
            submit_guard_reply = (
                "There is no active ticket draft yet. Describe the issue you want to report, "
                "and I will prepare the draft and ask for your confirmation to submit it."
            )
            async for chunk in _yield_text_chunks(submit_guard_reply):
                yield {"type": "delta", "content": chunk}
            yield {
                "type": "done",
                "data": ChatResponse(
                    reply=submit_guard_reply,
                    follow_up_questions=_ensure_follow_up_questions([], payload, effective_scope),
                ).model_dump(),
            }
            return

        if re.search(
            r"^(?:please\s+)?(?:update|change|edit|modify)\s+(?:the\s+)?(?:ticket\s+)?(?:title|description|title\s+(?:or|and)\s+description)\s*$",
            effective_message.strip(),
            re.I,
        ):
            clarify_edit_reply = (
                "What would you like the updated **Title** or **Description** to be? "
                "For example: *\"Set title to Internship duration extension request\"*."
            )
            async for chunk in _yield_text_chunks(clarify_edit_reply):
                yield {"type": "delta", "content": chunk}
            yield {
                "type": "done",
                "data": ChatResponse(
                    reply=clarify_edit_reply,
                    needs_more_info=True,
                    follow_up_questions=_ensure_follow_up_questions([], payload, effective_scope),
                ).model_dump(),
            }
            return

        if _is_draft_retrieval_request(effective_message):
            draft_res = _build_draft_retrieval_response(payload)
            async for chunk in _yield_text_chunks(draft_res.reply):
                yield {"type": "delta", "content": chunk}
            yield {"type": "done", "data": draft_res.model_dump()}
            return

        res = await generate_chat_reply(payload)
        if re.search(r"\b(?:has\s+been\s+submitted|ticket\s+submitted|successfully\s+created)\b", res.reply, re.I):
            res.reply = (
                "I have prepared your ticket draft — it has **not** been submitted yet.\n\n"
                "Can I submit this ticket now, or would you like to change any field or add an attachment?"
            )
        res.follow_up_questions = (
            []
            if res.needs_more_info
            else _ensure_follow_up_questions(
                res.follow_up_questions, payload, effective_scope, draft_patch=res.draft_patch
            )
        )
        async for chunk in _yield_text_chunks(res.reply):
            yield {"type": "delta", "content": chunk}
        yield {"type": "done", "data": res.model_dump()}
        return

    # 5. Live LLM token streaming (Hybrid fast-path for Insight Explain, full stream for others)
    is_insight = bool(payload.context_data.get("is_insight_explain"))
    is_explain_cmd = bool(
        is_insight
        and re.match(r"^Explain(?:\s+the)?\s+.+\s+insight(?:\s+in\s+detail)?\.?$", effective_message, re.I)
    )
    if is_explain_cmd:
        meta = payload.context_data.get("insight_metadata") or {}
        ins_type = str(meta.get("type") or "trends").strip().lower()
        ins_title = str(meta.get("title") or "Operational Insight").strip()
        ins_metric = str(meta.get("metric") or "").strip()
        ins_summary = str(meta.get("summary") or "").strip()
        supp_tickets = [
            t
            for t in (payload.context_data.get("insight_supporting_tickets") or [])
            if isinstance(t, dict) and t.get("id")
        ]
        trend_cmp = payload.context_data.get("trend_comparison") or {}

        sections: list[str] = []
        intro_metric = f" (**{ins_metric}**)" if ins_metric else ""
        sections.append(
            f"### 1. What the Insight Indicates\n\n**{ins_title}**{intro_metric}: {ins_summary}".strip()
        )

        if ins_type == "trends":
            cur_7 = trend_cmp.get("current_7d")
            prev_7 = trend_cmp.get("previous_7d")
            cat_lbl = str(
                trend_cmp.get("category")
                or payload.context_data.get("insight_category")
                or "the analyzed category"
            ).strip()
            if cur_7 is not None and prev_7 is not None:
                net_diff = int(cur_7) - int(prev_7)
                sign = "+" if net_diff > 0 else ""
                sections.append(
                    "### 2. Period Comparison & Key Metrics\n\n"
                    f"- **Category:** {cat_lbl}\n"
                    f"- **Current 7-day period:** **{cur_7}** tickets\n"
                    f"- **Previous 7-day period:** **{prev_7}** tickets\n"
                    f"- **Net change:** **{sign}{net_diff}** tickets"
                )
            else:
                sections.append(
                    f"### 2. Period Comparison & Key Metrics\n\n- **Metric:** **{ins_metric or 'N/A'}**"
                )

            if supp_tickets:
                t_lines = [
                    f"- **{t.get('id')}** – {t.get('title') or 'Untitled'} – **{t.get('status') or 'Open'}** (Priority: **{t.get('priority') or 'Medium'}**, Wait: **{t.get('stage_wait_duration') or '0m'}**)"
                    for t in supp_tickets[:5]
                ]
                sections.append("### 3. Supporting Ticket Details\n\n" + "\n".join(t_lines))
            else:
                sections.append("### 3. Supporting Ticket Details\n\nNo supporting tickets in the current 7-day window.")
            obs_heading = "### 4. Trend Observations\n\n"
        elif ins_type == "bottleneck":
            if supp_tickets:
                detail_blocks: list[str] = []
                for t in supp_tickets[:3]:
                    hist = t.get("history") if isinstance(t.get("history"), list) else []
                    latest_hist = hist[-1] if hist and isinstance(hist[-1], dict) else None
                    latest_prog = (
                        str(latest_hist.get("note") or latest_hist.get("to") or "").strip()
                        if latest_hist
                        else "Pending next action"
                    )
                    detail_blocks.append(
                        f"- **Ticket ID:** **{t.get('id')}**\n"
                        f"- **Issue/Title:** {t.get('title') or 'Untitled'}\n"
                        f"- **Current Status:** **{t.get('status') or 'Open'}**\n"
                        f"- **Priority:** **{t.get('priority') or 'Medium'}**\n"
                        f"- **Department:** {t.get('creator_dept') or 'Unassigned'}\n"
                        f"- **Requester:** {t.get('requester') or 'Unknown'}\n"
                        f"- **Current Stage & Waiting Duration:** **{t.get('status') or 'Open'}**, waiting **{t.get('stage_wait_duration') or '0m'}**\n"
                        f"- **Latest Progress / Pending Action:** {latest_prog}"
                    )
                sections.append("### 2. Bottleneck Ticket Details\n\n" + "\n\n".join(detail_blocks))
            else:
                sections.append("### 2. Bottleneck Ticket Details\n\nNo supporting bottleneck tickets available.")
            obs_heading = "### 3. Observations & Actionable Suggestions\n\n"
        else:
            if supp_tickets:
                t_lines = [
                    f"- **{t.get('id')}** – {t.get('title') or 'Untitled'} – **{t.get('status') or 'Open'}** (Priority: **{t.get('priority') or 'Medium'}**)"
                    for t in supp_tickets[:5]
                ]
                sections.append("### 2. Supporting Ticket Details\n\n" + "\n".join(t_lines))
            else:
                sections.append("### 2. Supporting Ticket Details\n\nNo recurring tickets found.")
            obs_heading = "### 3. Pattern Observations & Actionable Suggestions\n\n"

        prefix_text = "\n\n".join(sections) + f"\n\n{obs_heading}"
        async for chunk in _yield_text_chunks(prefix_text):
            yield {"type": "delta", "content": chunk}

        obs_prompt = (
            f"Insight: {ins_title} ({ins_metric}). {ins_summary}\n"
            + (
                "Tickets: "
                + "; ".join(
                    f"{t.get('id')} ({t.get('title')}, {t.get('status')}, {t.get('priority')}, wait {t.get('stage_wait_duration') or '0m'})"
                    for t in supp_tickets[:3]
                )
                if supp_tickets
                else ""
            )
        )
        obs_messages = [
            {
                "role": "system",
                "content": (
                    "You are the TMS AI Assistant. Write ONLY 2 concise bullet points (`- ...`) of grounded observations "
                    "and practical next steps for the insight below. Do NOT repeat headings or ticket field lists, and never invent ticket IDs."
                ),
            },
            {"role": "user", "content": obs_prompt},
        ]
        obs_chunks: list[str] = []
        obs_lead_buf = ""
        obs_lead_flushed = False
        try:
            async for token in stream_text_chat(obs_messages, num_predict=200):
                obs_chunks.append(token)
                if not obs_lead_flushed:
                    obs_lead_buf += token
                    if "\n" in obs_lead_buf or len(obs_lead_buf) >= 70:
                        cleaned_lead = re.sub(
                            rf"^(?:#{{1,4}}\s+)?(?:\*\*)?(?:\d+\.\s+)?(?:{_INSIGHT_SECTION_HEADINGS_RE})(?:\*\*)?\s*[-–:]?\s*",
                            "",
                            obs_lead_buf.lstrip(),
                            flags=re.I,
                        )
                        if cleaned_lead and not re.match(r"^[-*]\s+", cleaned_lead):
                            cleaned_lead = f"- {cleaned_lead}"
                        if cleaned_lead:
                            yield {"type": "delta", "content": cleaned_lead}
                        obs_lead_flushed = True
                else:
                    yield {"type": "delta", "content": token}
        except OllamaUnavailableError:
            pass
        if not obs_lead_flushed and obs_lead_buf.strip():
            cleaned_lead = re.sub(
                rf"^(?:#{{1,4}}\s+)?(?:\*\*)?(?:\d+\.\s+)?(?:{_INSIGHT_SECTION_HEADINGS_RE})(?:\*\*)?\s*[-–:]?\s*",
                "",
                obs_lead_buf.lstrip(),
                flags=re.I,
            )
            if cleaned_lead and not re.match(r"^[-*]\s+", cleaned_lead):
                cleaned_lead = f"- {cleaned_lead}"
            if cleaned_lead:
                yield {"type": "delta", "content": cleaned_lead}

        obs_text = "".join(obs_chunks).strip()
        # Strip any repeated heading (e.g. "3. Observations & Actionable Suggestions -") and format each line as a bullet
        obs_text = re.sub(
            rf"^(?:#{{1,4}}\s+)?(?:\*\*)?(?:\d+\.\s+)?(?:{_INSIGHT_SECTION_HEADINGS_RE})(?:\*\*)?\s*[-–:]?\s*",
            "",
            obs_text,
            flags=re.I,
        ).strip()
        if obs_text:
            obs_lines = []
            for ln in obs_text.splitlines():
                s = ln.strip()
                if not s:
                    continue
                if not re.match(r"^[-*]\s+", s):
                    s = f"- {s}"
                obs_lines.append(s)
            obs_text = "\n".join(obs_lines)
        if not obs_text:
            obs_text = (
                f"- Review the referenced ticket(s) and prioritize follow-up based on current status and wait duration."
                if supp_tickets
                else "- Monitor incoming tickets in this category over the next few days."
            )
            async for chunk in _yield_text_chunks(obs_text):
                yield {"type": "delta", "content": chunk}

        raw_reply = f"{prefix_text}{obs_text}"
    else:
        messages = build_streaming_chat_messages(payload)
        stream_num_predict = 700
        full_chunks: list[str] = []
        async for token in stream_text_chat(messages, num_predict=stream_num_predict):
            full_chunks.append(token)
            yield {"type": "delta", "content": token}

        raw_reply = "".join(full_chunks).strip()
        if not raw_reply:
            try:
                recovered_json = await generate_json_chat(build_chat_messages(payload), num_predict=700)
                recovered_text = str((recovered_json or {}).get("reply") or "").strip()
                if recovered_text:
                    raw_reply = recovered_text
                    async for chunk in _yield_text_chunks(raw_reply):
                        yield {"type": "delta", "content": chunk}
            except OllamaUnavailableError:
                pass
        if not raw_reply:
            raw_reply = "I could not generate a response from the available data."
    cleaned_reply = _normalize_markdown_blocks(
        _replace_decimal_hours(
            _strip_internal_ids_from_text(_redact_unauthorized_ids(raw_reply[:3800], authorized_ids))
        )
    )
    refs = [tid for tid in TKT_PATTERN.findall(cleaned_reply) if tid in authorized_ids]
    dedup_refs = list(dict.fromkeys(refs))[:10]

    follow_ups = (
        _build_contextual_ticket_suggestions(detail_tickets, payload)
        if detail_tickets
        else (
            _build_grounded_dashboard_suggestions(payload)
            if payload.context_data.get("is_insight_explain")
            else []
        )
    )

    yield {
        "type": "done",
        "data": ChatResponse(
            reply=cleaned_reply,
            referenced_ticket_ids=dedup_refs,
            follow_up_questions=_ensure_follow_up_questions(follow_ups, payload, effective_scope),
            scope_choices=scope_choices,
        ).model_dump(),
    }
