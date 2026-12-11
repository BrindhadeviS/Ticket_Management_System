import json
from schemas.briefing import BriefingGenerateRequest

ROLE_INSIGHT_SLOTS = {
    "Admin": [
        ("admin_trends", "trends", "Ticket Trends"),
        ("admin_bottlenecks", "bottleneck", "Approval Bottlenecks"),
        ("admin_repeated", "repeated", "Repeated Issues"),
    ],
    "Approver": [
        ("appr_wait_time", "bottleneck", "Approval Waiting Time"),
        ("appr_patterns", "patterns", "Approval Patterns"),
        ("appr_urgent", "urgent", "Urgent Approval Cases"),
    ],
    "Support Team": [
        ("sup_trends", "trends", "Ticket Trends"),
        ("sup_repeated", "repeated", "Repeated Issues"),
        ("sup_urgent_wait", "urgent", "High-Priority Waiting Longest"),
    ],
    "Employee": [
        ("emp_waiting_action", "bottleneck", "Tickets Waiting for Action"),
        ("emp_my_trends", "trends", "My Ticket Trends"),
        ("emp_repeated_mine", "repeated", "Repeated Issues in My Tickets"),
    ],
}


def build_briefing_messages(payload: BriefingGenerateRequest) -> list[dict[str, str]]:
    slots = ROLE_INSIGHT_SLOTS.get(payload.role, [])
    slot_spec = "\n".join(
        f'- insight_id="{sid}", type="{itype}", topic="{topic}"'
        for sid, itype, topic in slots
    )

    system_prompt = (
        "You are the TMS Operational Briefing Analyst.\n"
        "You must analyze ONLY the pre-authorized XML data provided by the user.\n"
        "STRICT GROUNDING RULES:\n"
        "1. Never invent ticket IDs, employee names, counts, percentages, or durations.\n"
        "2. Only cite ticket IDs that appear verbatim in <tickets>.\n"
        "3. Output compact valid JSON ONLY (no markdown fences, no extra indentation) matching this exact structure:\n"
        "{\n"
        '  "insights": [\n'
        "    {\n"
        '      "insight_id": "...",\n'
        '      "type": "...",\n'
        '      "headline": "short 4-8 word heading",\n'
        '      "summary": "ONE concise sentence (max 95 chars) matching the slot type only",\n'
        '      "metric_tag": "short metric e.g. +300%, 18d 19h 0m, or 2 tickets",\n'
        '      "referenced_ticket_ids": ["TKT-..."],\n'
        '      "has_sufficient_data": true,\n'
        '      "suggested_questions": [\n'
        '        {"id": "q1", "text": "short follow-up question", "context_hint": "optional ticket ID or category"}\n'
        "      ]\n"
        "    }\n"
        "  ]\n"
        "}\n"
        "4. Generate one insight object for each required slot below. Each card MUST match its own slot type ONLY:\n"
        "   - For trends: metric_tag = percentage or count shift (e.g. '+300%' or '+3 tickets'); summary = ONE short sentence on the top category shift (e.g. 'Hardware & Devices: 4 tickets, up from 1.').\n"
        "   - For bottleneck: metric_tag = longest wait duration (Xd Yh Zm); summary = ONE short sentence naming the ticket (e.g. 'TKT-1006 has the longest wait.'). Do NOT repeat the duration in summary.\n"
        "   - For repeated: check metrics.repeated_groups first; if non-empty, use the top recurring group's count and ticket_ids (e.g. metric_tag = '2 tickets', summary = ONE short sentence naming the recurring issue). If metrics.repeated_groups is empty and no recurring issues are found, set metric_tag to '0 tickets' and referenced_ticket_ids to [] (never include unrelated ticket IDs). NEVER put urgent-ticket counts in a repeated card.\n"
        "   - If data for a slot is empty or insufficient, set has_sufficient_data to false, summary to 'Not enough ticket data to generate this insight.', referenced_ticket_ids to [].\n"
        "5. Keep summary strictly ONE short sentence (no multi-sentence paragraphs). Provide at most 2 concise suggested_questions per insight.\n"
        "6. For Approver slot appr_patterns (Approval Patterns): analyze ONLY metrics.approval_patterns (approval_rate_pct, rejection_rate_pct, approved_30d, rejected_30d, common_rejection_reasons, category_breakdown). NEVER report ticket volume changes or category-wise ticket volume trends under appr_patterns. If metrics.approval_patterns.has_sufficient_data is false, set has_sufficient_data to false, headline to 'Insufficient dated approval decisions in the past 30 days', summary to 'At least 3 dated approval or rejection events in the last 30 days are needed.', metric_tag to 'Low sample', and referenced_ticket_ids to [].\n"
        f"Required slots for role {payload.role}:\n{slot_spec}"
    )

    def _fmt_hours(h: float) -> str:
        mins_total = max(0, round(float(h or 0.0) * 60))
        d, rem = divmod(mins_total, 24 * 60)
        hr, mn = divmod(rem, 60)
        parts = []
        if d > 0:
            parts.append(f"{d}d")
        if hr > 0 or d > 0:
            parts.append(f"{hr}h")
        parts.append(f"{mn}m")
        return " ".join(parts)

    metrics_json = json.dumps(payload.metrics_summary.model_dump(), ensure_ascii=False)
    repeated_ids = {
        tid
        for grp in (payload.metrics_summary.repeated_groups or [])
        for tid in (grp.ticket_ids or [])
    }
    selected_tickets = list(payload.tickets[:6])
    seen_ids = {t.id for t in selected_tickets}
    for t in payload.tickets:
        if t.id in repeated_ids and t.id not in seen_ids:
            selected_tickets.append(t)
            seen_ids.add(t.id)
            if len(selected_tickets) >= 12:
                break
    compact_tickets = [
        {
            "id": t.id,
            "title": t.title[:80],
            "category": t.category,
            "priority": t.priority,
            "status": t.status,
            "wait_duration": _fmt_hours(t.stage_wait_hours),
        }
        for t in selected_tickets
    ]
    tickets_json = json.dumps(compact_tickets, ensure_ascii=False)

    user_prompt = (
        f"<role>{payload.role}</role>\n"
        f"<department>{payload.department or 'N/A'}</department>\n"
        f"<metrics>{metrics_json}</metrics>\n"
        f"<tickets>{tickets_json}</tickets>\n"
        "Generate the JSON operational briefing now."
    )

    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
