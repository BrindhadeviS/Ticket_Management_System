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
        '      "headline": "max 120 chars concise factual headline",\n'
        '      "summary": "max 180 chars concise factual summary grounded in the provided data",\n'
        '      "metric_tag": "short tag e.g. 4d 6h waiting or +3 tickets",\n'
        '      "referenced_ticket_ids": ["TKT-..."],\n'
        '      "has_sufficient_data": true,\n'
        '      "suggested_questions": [\n'
        '        {"id": "q1", "text": "short follow-up question", "context_hint": "optional ticket ID or category"}\n'
        "      ]\n"
        "    }\n"
        "  ]\n"
        "}\n"
        "4. Generate one insight object for each required slot below. If data for a slot is empty or insufficient, set has_sufficient_data to false, set referenced_ticket_ids to [], and state clearly that there is no notable activity.\n"
        "5. For trends or patterns slots, set referenced_ticket_ids to []. Only include ticket IDs in referenced_ticket_ids when that card is about specific tickets. Provide at most 2 concise suggested_questions per insight.\n"
        "6. For Approver slot appr_patterns (Approval Patterns): analyze ONLY metrics.approval_patterns (approval_rate_pct, rejection_rate_pct, approved_30d, rejected_30d, common_rejection_reasons, category_breakdown). NEVER report ticket volume changes or category-wise ticket volume trends under appr_patterns. If metrics.approval_patterns.has_sufficient_data is false, set has_sufficient_data to false, headline to 'Insufficient dated approval decisions in the past 30 days', summary to 'At least 3 dated approval or rejection events in the last 30 days are needed.', metric_tag to 'Low sample', and referenced_ticket_ids to [].\n"
        f"Required slots for role {payload.role}:\n{slot_spec}"
    )

    metrics_json = json.dumps(payload.metrics_summary.model_dump(), ensure_ascii=False)
    compact_tickets = [
        {
            "id": t.id,
            "title": t.title[:80],
            "category": t.category,
            "priority": t.priority,
            "status": t.status,
            "wait_h": round(t.stage_wait_hours, 1),
        }
        for t in payload.tickets[:6]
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
