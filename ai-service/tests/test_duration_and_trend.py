import asyncio
import unittest
from unittest.mock import AsyncMock, patch
from fastapi import HTTPException
from api.v1.endpoints.chat import chat_stream_endpoint
from schemas.chat import ChatRequest
from prompts.chat_templates import (
    _compact_context_for_json_chat,
    _compact_context_for_streaming,
    build_streaming_chat_messages,
)
from services.chat_service import (
    _build_contextual_ticket_suggestions,
    _ensure_follow_up_questions,
    _format_approved_by_reply,
    _validate_draft_patch,
    _format_catalog_reply,
    _format_catalog_reply_with_followups,
    _format_compact_ticket_summary,
    _format_daily_trend_reply,
    _format_employees_reply,
    _format_employees_reply_with_followups,
    _format_human_date,
    _format_notifications_reply,
    _format_single_ticket_markdown,
    _format_specific_ticket_field_reply,
    _format_ticket_list_reply,
    _format_tickets_detail_reply,
    _normalize_markdown_blocks,
    _replace_decimal_hours,
    _sanitize_user_facing_text,
    _split_and_clean_suggestions,
    format_duration_hours,
    stream_chat_reply,
)
from services.ticket_briefing_service import (
    _build_fallback_insights,
    _concise_single_sentence,
    generate_briefing_from_ollama,
)
from schemas.briefing import (
    BriefingGenerateRequest,
    CategoryTrendMetric,
    MetricsSummaryPayload,
    TicketSummaryRecord,
)


class DurationAndTrendTests(unittest.TestCase):
    def test_format_duration_hours_matches_expected_format(self):
        self.assertEqual(format_duration_hours(407.9), "16d 23h 54m")
        self.assertEqual(format_duration_hours(0.5), "30m")
        self.assertEqual(format_duration_hours(25.25), "1d 1h 15m")

    def test_replace_decimal_hours_normalizes_large_hour_values(self):
        text = "Ticket has been waiting 407.9h in queue, another 2h ago."
        result = _replace_decimal_hours(text)
        self.assertIn("16d 23h 54m", result)
        self.assertIn("2h ago", result)

    def test_format_daily_trend_reply_outputs_tickets_by_date(self):
        trend = {
            "total_7d": 3,
            "daily_groups": [
                {
                    "date": "27-11-2026",
                    "tickets": [
                        {"id": "TKT-1064", "title": "Laptop Slow", "status": "Open"},
                        {"id": "TKT-1065", "title": "Printer Issue", "status": "In Progress"},
                    ],
                },
                {
                    "date": "28-11-2026",
                    "tickets": [],
                },
                {
                    "date": "30-11-2026",
                    "tickets": [
                        {"id": "TKT-1068", "title": "Software Installation", "status": "Pending Approval"},
                    ],
                },
            ],
        }
        reply = _format_daily_trend_reply(trend)
        self.assertIn("**7-Day Ticket Creation Trend**", reply)
        self.assertIn("**27-11-2026**", reply)
        self.assertIn("- TKT-1064 – Laptop Slow – Open", reply)
        self.assertNotIn("28-11-2026", reply)
        self.assertIn("**30-11-2026**", reply)

    def test_format_human_date_uses_dd_mm_yyyy(self):
        self.assertEqual(_format_human_date("2026-11-17T09:15:00.000Z"), "17-11-2026")
        self.assertEqual(_format_human_date("2026-11-18"), "18-11-2026")

    def test_compact_ticket_summary_format(self):
        summary = _format_compact_ticket_summary(
            {
                "id": "TKT-1006",
                "title": "Printer not scanning to email",
                "status": "Open",
                "priority": "High",
                "creator_dept": "IT Operations",
                "stage_wait_duration": "18h 32m",
            }
        )
        self.assertIn("**Ticket Summary: TKT-1006**", summary)
        self.assertIn("**Issue:** Printer not scanning to email", summary)
        self.assertIn("**Current Status:** Open", summary)
        self.assertIn("**Priority:** High", summary)
        self.assertIn("**Department:** IT Operations", summary)
        self.assertIn("**Waiting Duration:** 18h 32m", summary)

    def test_ticket_list_batch_pagination_header(self):
        batch = [{"id": f"TKT-{1000 + i}", "title": f"Item {i}", "status": "Open"} for i in range(10)]
        reply = _format_ticket_list_reply(
            batch,
            24,
            active_filters={"statuses": ["Open", "In Progress", "Pending Approval", "Clarification Needed"]},
            page_offset=10,
            remaining_count=4,
            scope="all_dashboard",
        )
        self.assertIn("Showing Active tickets **11–20** of **24** in **All Tickets** (**4** remaining)", reply)

    def test_format_tickets_detail_reply_formats_multiple_and_missing(self):
        tickets = [
            {
                "id": "TKT-1004",
                "title": "Annual software licence renewal",
                "description": "Please investigate and resolve this issue.",
                "category": "Software & Applications",
                "sub_category": "Software Installation & Updates",
                "item": "Need New Software Installed",
                "priority": "Critical",
                "status": "In Progress",
                "requester": "Priya Kumar",
                "assignee_name": "David Kim",
                "created_at": "2026-11-17T08:00:00.000Z",
                "stage_wait_duration": "17d 2h 23m",
                "total_age_duration": "17d 2h 23m",
                "history": [
                    {"iso_at": "2026-11-17T08:00:00.000Z", "note": "Ticket created by Priya Kumar", "to": "Pending Approval"},
                    {"iso_at": "2026-11-18T10:00:00.000Z", "note": "Approved by Divya Menon", "to": "Open"},
                ],
            }
        ]
        reply = _format_tickets_detail_reply(tickets, ["TKT-9999"])
        self.assertIn("### Ticket: TKT-1004 – Annual software licence renewal", reply)
        self.assertIn("**Description**", reply)
        self.assertIn("**Ticket Information**", reply)
        self.assertIn("- **Category:** Software & Applications", reply)
        self.assertIn("- **Requester:** Priya Kumar", reply)
        self.assertIn("- **Assigned Support:** David Kim", reply)
        self.assertIn("- **Created Date:** 17-11-2026", reply)
        self.assertIn("**Workflow History**", reply)
        self.assertIn("17-11-2026 – Ticket created by Priya Kumar → Pending Approval", reply)
        self.assertIn("**Unavailable or Unauthorized Tickets**", reply)
        self.assertIn("TKT-9999", reply)

    def test_unassigned_ticket_displays_not_assigned_in_table(self):
        reply = _format_tickets_detail_reply(
            [{"id": "TKT-1006", "title": "Printer issue", "status": "Open", "assignee_name": None}]
        )
        self.assertIn("- **Assigned Support:** Unassigned", reply)
        self.assertNotIn("null", reply.lower())

    def test_contextual_ticket_suggestions_for_multiple_tickets(self):
        req = ChatRequest(
            role="Admin",
            page="all_dashboard",
            message="Explain TKT-1004, TKT-1028",
            conversation_history=[],
            context_data={},
        )
        suggestions = _build_contextual_ticket_suggestions(
            [
                {"id": "TKT-1004", "status": "In Progress", "stage_wait_duration": "17d 2h 23m"},
                {"id": "TKT-1028", "status": "Open", "stage_wait_duration": "4d 1h 10m"},
            ],
            req,
        )
        self.assertGreaterEqual(len(suggestions), 2)
        self.assertIn("Which ticket has been waiting longer?", suggestions)


    def test_ticket_list_only_shows_id_title_and_status(self):
        tickets = [
            {
                "id": "TKT-1006",
                "title": "Printer not scanning to email",
                "status": "Open",
                "priority": "High",
                "category": "Hardware & Devices",
                "creator_dept": "IT Operations",
            },
            {
                "id": "TKT-1072",
                "title": "New laptop - urgent request",
                "status": "Pending Approval",
            },
        ]
        reply = _normalize_markdown_blocks(
            _format_ticket_list_reply(
                tickets,
                2,
                active_filters={"priorities": ["High"], "statuses": ["Open"], "department": "IT Operations"},
                scope="my_dashboard",
            )
        )
        self.assertIn("Found **2 High-priority Open in IT Operations tickets** in **My Tickets**:", reply)
        self.assertIn("- **TKT-1006** – Printer not scanning to email – Open", reply)
        self.assertIn("- **TKT-1072** – New laptop - urgent request – Pending Approval", reply)
        self.assertNotIn("Hardware & Devices", reply)

    def test_normalize_markdown_blocks_separates_headings_and_lists(self):
        raw = "Intro text.### 2. Key Findings\n- First point.\n- Second point."
        normalized = _normalize_markdown_blocks(raw)
        self.assertIn("\n\n### 2. Key Findings\n\n- First point.", normalized)

    def test_concise_single_sentence_keeps_only_first_sentence(self):
        s = _concise_single_sentence(
            "Hardware & Devices: 4 tickets, up from 1. This represents a 300% increase over last week."
        )
        self.assertEqual(s, "Hardware & Devices: 4 tickets, up from 1.")

    def test_split_and_clean_suggestions_separates_concatenated_questions(self):
        raw = ["What is the count for each priority level? Which tickets need attention?"]
        cleaned = _split_and_clean_suggestions(raw)
        self.assertEqual(
            cleaned,
            [
                "What is the count for each priority level?",
                "Which tickets need attention?",
            ],
        )

    def test_trends_fallback_insight_uses_same_category_tickets_not_longest_wait(self):
        tickets = [
            TicketSummaryRecord(
                id="TKT-1001",
                title="Unrelated longest wait",
                category="Software & Applications",
                priority="High",
                status="Open",
                stage_wait_hours=400.0,
            ),
            TicketSummaryRecord(
                id="TKT-1064",
                title="Laptop slow",
                category="Hardware & Devices",
                priority="High",
                status="Open",
                stage_wait_hours=10.0,
            ),
        ]
        metrics = MetricsSummaryPayload(
            total_active_tickets=2,
            longest_wait_hours=400.0,
            longest_waiting_ticket_id="TKT-1001",
            category_trends=[
                CategoryTrendMetric(
                    category="Hardware & Devices",
                    current_7d=4,
                    previous_7d=1,
                    change_pct=300.0,
                    change_display="+3 tickets (+300%)",
                )
            ],
        )
        insights = _build_fallback_insights("Admin", tickets, metrics)
        trends = next(i for i in insights if i["type"] == "trends")
        self.assertEqual(trends["referenced_ticket_ids"], ["TKT-1064"])
        self.assertNotIn("TKT-1001", trends["referenced_ticket_ids"])

    def test_specific_ticket_question_intents_return_focused_answers(self):
        ticket = {
            "id": "TKT-1006",
            "title": "Printer not scanning to email",
            "description": "Long description that must not appear in specific answers.",
            "category": "Hardware & Devices",
            "priority": "High",
            "status": "In Progress",
            "assignee_name": "David Kim",
            "stage_wait_duration": "18d 19h 24m",
            "total_age_duration": "25d 4h 10m",
        }

        stage_ans = _format_specific_ticket_field_reply(
            ticket, "How long has this ticket been in its current stage?"
        )
        self.assertIn("TKT-1006", stage_ans)
        self.assertIn("18d 19h 24m", stage_ans)
        self.assertNotIn("25d 4h 10m", stage_ans)
        self.assertNotIn("Long description", stage_ans)

        status_ans = _format_specific_ticket_field_reply(ticket, "What is the current status?")
        self.assertEqual(status_ans, "**Ticket ID:** TKT-1006\n\n**Current Status:** In Progress")

        prio_ans = _format_specific_ticket_field_reply(ticket, "What is the priority?")
        self.assertEqual(prio_ans, "**Ticket ID:** TKT-1006\n\n**Priority:** High")

        pending_ans = _format_specific_ticket_field_reply(ticket, "What is the pending action?")
        self.assertIn("In progress for resolution", pending_ans)
        self.assertIn("David Kim", pending_ans)
        self.assertNotIn("Long description", pending_ans)

    def test_consecutive_suggested_questions_on_same_ticket_do_not_repeat_summary(self):
        ticket = {
            "id": "TKT-1006",
            "title": "Printer not scanning to email",
            "description": "Scanner fails with SMTP timeout.",
            "category": "Hardware & Devices",
            "priority": "High",
            "status": "Open",
            "stage_wait_duration": "18d 19h 24m",
            "total_age_duration": "20d 1h 0m",
        }
        history = [
            {"role": "user", "content": "Summarize TKT-1006"},
            {"role": "assistant", "content": "**Ticket: TKT-1006 – Printer not scanning to email**\n\n**Ticket Information**..."},
        ]

        async def _run(q: str) -> str:
            req = ChatRequest(
                role="Admin",
                page="ticket_detail",
                message=q,
                conversation_history=history,
                context_data={"scope": "ticket_detail", "ticket": ticket},
            )
            done_data = {}
            async for ev in stream_chat_reply(req):
                if ev["type"] == "done":
                    done_data = ev["data"]
            return done_data["reply"]

        r1 = asyncio.run(_run("How long has this ticket been in its current stage?"))
        self.assertIn("18d 19h 24m", r1)
        self.assertNotIn("Ticket Information", r1)

        r2 = asyncio.run(_run("What is the pending action?"))
        self.assertIn("Awaiting support team assignment", r2)
        self.assertNotIn("Ticket Information", r2)

    def test_longest_waiting_ticket_query_including_misspelling(self):
        async def _run(q: str) -> str:
            req = ChatRequest(
                role="Admin",
                page="all_dashboard",
                message=q,
                conversation_history=[],
                context_data={
                    "scope": "all_dashboard",
                    "metrics": {"total_tickets": 10, "active_tickets": 5},
                    "longest_waiting_ticket": {
                        "id": "TKT-1006",
                        "title": "Printer not scanning",
                        "status": "Open",
                        "stage_wait_duration": "18d 19h 24m",
                    },
                },
            )
            done_data = {}
            async for ev in stream_chat_reply(req):
                if ev["type"] == "done":
                    done_data = ev["data"]
            return done_data["reply"]

        for query in ("Which ticket is waiting longest?", "Which ticket is waitng long time?"):
            reply = asyncio.run(_run(query))
            self.assertIn("TKT-1006", reply)
            self.assertIn("18d 19h 24m", reply)
            self.assertNotIn("All Tickets Dashboard", reply)

    def test_resolved_this_week_count_and_missing_date_note(self):
        async def _run() -> str:
            req = ChatRequest(
                role="Admin",
                page="all_dashboard",
                message="How many tickets resolved this week?",
                conversation_history=[],
                context_data={
                    "scope": "all_dashboard",
                    "metrics": {"total_tickets": 1},
                    "active_filters": {"statuses": ["Resolved"], "dateRange": {"label": "this week"}},
                    "filtered_count": 1,
                    "missing_resolved_date_count": 2,
                    "matching_tickets": [{"id": "TKT-1010", "title": "VPN fixed", "status": "Resolved"}],
                },
            )
            done_data = {}
            async for ev in stream_chat_reply(req):
                if ev["type"] == "done":
                    done_data = ev["data"]
            return done_data["reply"]

        reply = asyncio.run(_run())
        self.assertIn("**1 ticket** was resolved this week", reply)
        self.assertIn("TKT-1010", reply)
        self.assertIn("2 resolved tickets lack a valid resolution timestamp", reply)

    def test_longest_waiting_after_scope_selection_returns_ticket_not_dashboard_summary(self):
        for scope_choice, scope_name, expected_id in (
            ("All Tickets", "all_dashboard", "TKT-1006"),
            ("My Tickets", "my_dashboard", "TKT-1012"),
        ):
            history = [
                {"role": "user", "content": "Which ticket is waiting longest?"},
                {"role": "assistant", "content": "Please choose My Tickets or All Tickets."},
            ]
            req = ChatRequest(
                role="Admin",
                page=scope_name,
                message=scope_choice,
                conversation_history=history,
                context_data={
                    "scope": scope_name,
                    "original_query": "Which ticket is waiting longest?",
                    "metrics": {"total_tickets": 20, "active_tickets": 10},
                    "longest_waiting_ticket": {
                        "id": expected_id,
                        "title": "Longest waiting issue",
                        "status": "Open",
                        "stage_wait_duration": "12d 5h 10m",
                    },
                },
            )

            async def _run() -> str:
                done_data = {}
                async for ev in stream_chat_reply(req):
                    if ev["type"] == "done":
                        done_data = ev["data"]
                return done_data["reply"]

            reply = asyncio.run(_run())
            self.assertIn("**Longest-Waiting Ticket**", reply)
            self.assertIn(expected_id, reply)
            self.assertIn("12d 5h 10m", reply)
            self.assertNotIn("Dashboard", reply)

    def test_global_markdown_normalization_separates_bold_headers_and_bullets(self):
        raw = "**Priority breakdown:**\n- High: 3\n- Low: 2\n\n**Status breakdown:**\n- Open: 5"
        normalized = _normalize_markdown_blocks(raw)
        self.assertIn("**Priority breakdown:**\n\n- High: 3", normalized)
        self.assertIn("**Status breakdown:**\n\n- Open: 5", normalized)

    def test_chat_stream_endpoint_returns_503_when_ollama_unreachable(self):
        req = ChatRequest(
            role="Admin",
            page="my_dashboard",
            message="Summarize my tickets",
            conversation_history=[],
            context_data={"scope": "my_dashboard", "metrics": {"total_tickets": 1}},
        )

        async def _run():
            with patch(
                "services.ollama_service.check_ollama_health",
                new=AsyncMock(
                    return_value={
                        "ollama_reachable": False,
                        "model": "gemma4:e2b",
                        "model_ready": False,
                        "error": "All connection attempts failed",
                    }
                ),
            ):
                await chat_stream_endpoint(req)

        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(_run())
        self.assertEqual(ctx.exception.status_code, 503)
        self.assertIn("All connection attempts failed", ctx.exception.detail)

    def test_single_and_compact_ticket_summary_include_requester_and_unassigned(self):
        ticket = {
            "id": "TKT-1080",
            "title": "Laptop battery issue",
            "category": "Hardware & Devices",
            "sub_category": "Laptop",
            "item": "Battery",
            "priority": "High",
            "status": "Open",
            "requester": "Maya",
            "assignee_name": None,
            "created_at": "2026-11-19T10:00:00Z",
        }
        full_md = _format_single_ticket_markdown(ticket)
        self.assertIn("- **Requester:** Maya", full_md)
        self.assertIn("- **Assigned Support:** Unassigned", full_md)
        self.assertNotIn("Ticket Owner", full_md)
        self.assertNotIn("| Field | Value |", full_md)

        compact_md = _format_compact_ticket_summary(ticket)
        self.assertIn("- **Requester:** Maya", compact_md)
        self.assertIn("- **Assigned Support:** Unassigned", compact_md)
        self.assertNotIn("Ticket Owner", compact_md)

    def test_employees_deterministic_lookups_and_zero_ticket_filter(self):
        ctx = {
            "departments": ["IT", "Finance", "HR"],
            "employees_summary": {"total_employees": 4, "active_employees": 3},
            "employees": [
                {
                    "employee_id": 1,
                    "name": "Admin",
                    "role": "Admin",
                    "department": "IT",
                    "email": "admin@example.com",
                    "is_active": True,
                    "manager_name": None,
                    "ticket_count": 2,
                },
                {
                    "employee_id": 12,
                    "name": "Brindha",
                    "role": "Employee",
                    "department": "IT",
                    "email": "brindha@example.com",
                    "is_active": True,
                    "manager_name": "Brindhadevi",
                    "ticket_count": 0,
                },
                {
                    "employee_id": 13,
                    "name": "Maya",
                    "role": "Approver",
                    "department": "Finance",
                    "email": "maya@example.com",
                    "is_active": True,
                    "manager_name": None,
                    "ticket_count": 3,
                },
                {
                    "employee_id": 14,
                    "name": "Ravi",
                    "role": "Employee",
                    "department": "HR",
                    "email": "ravi@example.com",
                    "is_active": False,
                    "manager_name": "Maya",
                    "ticket_count": 0,
                },
            ],
        }
        self.assertIn("Brindhadevi", _format_employees_reply(ctx, "Who is the manager for Brindha?"))
        self.assertIn("no manager assigned", _format_employees_reply(ctx, "Who is the manager for Maya?"))
        self.assertIn("Brindha", _format_employees_reply(ctx, "Whose employee ID is 12?"))
        self.assertIn("**1**", _format_employees_reply(ctx, "Tell me the employee ID of Admin."))
        self.assertEqual("**Maya**'s role is **Approver**.", _format_employees_reply(ctx, "Role of Maya"))
        zero_reply = _format_employees_reply(ctx, "Who has not created any tickets?")
        self.assertIn("Brindha", zero_reply)
        self.assertIn("Ravi", zero_reply)
        self.assertNotIn("Maya", zero_reply)
        dept_reply = _format_employees_reply(ctx, "Which department has the most employees?")
        self.assertIn("**IT**", dept_reply)

    def test_approved_by_uses_actual_approver_counts(self):
        metrics = {
            "by_approver": {"Brindhadevi": 5},
            "by_actual_approver": {"Brindhadevi": 2},
        }
        reply = _format_approved_by_reply(metrics, "How many tickets are approved by Brindhadevi?", "all_dashboard")
        self.assertIn("**2 tickets**", reply)
        self.assertNotIn("5", reply)

    def test_catalog_and_notifications_formatting_and_pagination(self):
        cat_ctx = {
            "catalog": [
                {"category": "Hardware & Devices", "category_id": 1, "sub_categories": []},
                {"category": "Software & Access", "category_id": 2, "sub_categories": []},
            ]
        }
        cat_reply = _format_catalog_reply(cat_ctx, "What categories are present?", "category_catalog")
        self.assertIn("Hardware & Devices", cat_reply)
        self.assertNotIn("category_id", cat_reply)

        notif_ctx = {
            "notifications_summary": {
                "filter_mode": "latest",
                "total_matching": 1,
                "page_offset": 0,
                "remaining_count": 0,
                "items": [
                    {
                        "id": 9,
                        "title": "Ticket Approved",
                        "message": "TKT-1080 was approved.",
                        "is_read": False,
                        "created_at": "2026-11-19T07:35:00Z",
                    }
                ],
            }
        }
        n_reply, n_follow = _format_notifications_reply(notif_ctx)
        self.assertEqual(n_follow, [])
        self.assertIn("**Ticket Approved**\n\nTKT-1080 was approved.\n\n19 Nov, 01:05 pm", n_reply)

        paginated_ctx = {
            "notifications_summary": {
                "filter_mode": "unread",
                "total_matching": 12,
                "page_offset": 0,
                "remaining_count": 2,
                "items": [
                    {"id": i, "title": f"N{i}", "message": f"Msg {i}", "created_at": "2026-11-19T07:35:00Z"}
                    for i in range(10)
                ],
            }
        }
        p_reply, p_follow = _format_notifications_reply(paginated_ctx)
        self.assertIn("Showing 1–10 of 12 unread notifications", p_reply)
        self.assertEqual(p_follow, ["Show remaining notifications"])

    def test_sanitize_user_facing_text_removes_raw_escapes_and_nulls(self):
        raw = "\\* **Status:** True\n- **Assignee:** None"
        cleaned = _sanitize_user_facing_text(raw)
        self.assertNotIn("\\*", cleaned)
        self.assertIn("Active", cleaned)
        self.assertIn("Unassigned", cleaned)

    def test_total_and_filtered_count_questions_return_counts_not_ticket_lists(self):
        async def _run(message, ctx):
            req = ChatRequest(
                role="Admin",
                page="all_dashboard",
                message=message,
                conversation_history=[],
                context_data=ctx,
            )
            events = []
            async for ev in stream_chat_reply(req):
                events.append(ev)
            return events[-1]["data"]

        base_metrics = {
            "total_tickets": 14,
            "active_tickets": 9,
            "by_priority": {"High": 4, "Medium": 7, "Low": 3},
            "by_status": {"Open": 5, "In Progress": 4, "Resolved": 5},
        }
        # 1. Unfiltered total count
        res1 = asyncio.run(
            _run(
                "What is the total number of tickets?",
                {
                    "scope": "all_dashboard",
                    "metrics": base_metrics,
                    "filtered_count": 14,
                    "active_filters": {},
                    "matching_tickets": [{"id": "TKT-1001", "title": "Sample", "status": "Open"}],
                },
            )
        )
        self.assertIn("**14 tickets**", res1["reply"])
        self.assertFalse(res1["is_ticket_list"])
        self.assertNotIn("TKT-1001", res1["reply"])

        # 2. Filtered count (must NOT return ticket list)
        res2 = asyncio.run(
            _run(
                "How many high priority tickets are there?",
                {
                    "scope": "all_dashboard",
                    "metrics": {"total_tickets": 4, "active_tickets": 4, "by_priority": {"High": 4}, "by_status": {"Open": 4}},
                    "filtered_count": 4,
                    "active_filters": {"priorities": ["High"]},
                    "matching_tickets": [{"id": "TKT-1002", "title": "High issue", "status": "Open"}],
                },
            )
        )
        self.assertIn("**4 High-priority tickets**", res2["reply"])
        self.assertFalse(res2["is_ticket_list"])
        self.assertNotIn("TKT-1002", res2["reply"])

        # 3. Zero-result count
        res3 = asyncio.run(
            _run(
                "How many critical tickets in Finance?",
                {
                    "scope": "my_dashboard",
                    "metrics": {"total_tickets": 0, "active_tickets": 0, "by_priority": {}, "by_status": {}},
                    "filtered_count": 0,
                    "active_filters": {"priorities": ["Critical"], "department": "Finance"},
                    "matching_tickets": [],
                },
            )
        )
        self.assertIn("**0 Critical-priority in Finance tickets**", res3["reply"])
        self.assertIn("My Tickets", res3["reply"])

        # 4. Resuming count question after scope selection ("All Tickets")
        res4 = asyncio.run(
            _run(
                "All Tickets",
                {
                    "scope": "all_dashboard",
                    "original_query": "How many tickets are there?",
                    "metrics": base_metrics,
                    "filtered_count": 14,
                    "active_filters": {},
                    "matching_tickets": [],
                },
            )
        )
        self.assertIn("**14 tickets**", res4["reply"])
        self.assertIn("All Tickets", res4["reply"])

    def test_breakdown_and_comparison_phrases_route_deterministically(self):
        async def _run(message):
            req = ChatRequest(
                role="Admin",
                page="all_dashboard",
                message=message,
                conversation_history=[],
                context_data={
                    "scope": "all_dashboard",
                    "metrics": {
                        "total_tickets": 10,
                        "active_tickets": 6,
                        "by_priority": {"High": 4, "Medium": 6},
                        "by_status": {"Open": 6, "Resolved": 4},
                        "by_category": {"Hardware & Devices": 7, "Software & Applications": 3},
                        "by_department": {"IT": 6, "Finance": 4},
                    },
                    "matching_tickets": [],
                },
            )
            events = []
            async for ev in stream_chat_reply(req):
                events.append(ev)
            return events[-1]["data"]["reply"]

        self.assertIn("**Status breakdown:**", asyncio.run(_run("Show status counts")))
        self.assertIn("**Department breakdown:**", asyncio.run(_run("Compare departments")))
        self.assertIn("**Category breakdown:**", asyncio.run(_run("Category-wise ticket count")))

    def test_repeated_card_zero_issues_never_falls_back_to_general_tickets(self):
        tickets = [
            TicketSummaryRecord(
                id="TKT-1021",
                title="Laptop keyboard replacement",
                category="Hardware & Devices",
                priority="High",
                status="Open",
                stage_wait_hours=30.0,
            ),
            TicketSummaryRecord(
                id="TKT-1037",
                title="VPN client crash",
                category="Software & Applications",
                priority="Medium",
                status="In Progress",
                stage_wait_hours=20.0,
            ),
            TicketSummaryRecord(
                id="TKT-1056",
                title="Wi-Fi drops in Building B",
                category="Network & Connectivity",
                priority="Low",
                status="Open",
                stage_wait_hours=10.0,
            ),
        ]
        metrics = MetricsSummaryPayload(
            total_active_tickets=3,
            longest_wait_hours=30.0,
            longest_waiting_ticket_id="TKT-1021",
            category_trends=[
                CategoryTrendMetric(
                    category="Hardware & Devices",
                    current_7d=1,
                    previous_7d=0,
                    change_pct=None,
                    change_display="+1 new tickets (new activity)",
                )
            ],
        )
        payload = BriefingGenerateRequest(
            role="Admin",
            employee_id=1,
            department="IT",
            tickets=tickets,
            metrics_summary=metrics,
        )

        mock_ollama_response = {
            "insights": [
                {
                    "insight_id": "admin_trends",
                    "type": "trends",
                    "headline": "Hardware & Devices volume shift",
                    "summary": "Hardware & Devices: 1 ticket, up from 0.",
                    "metric_tag": "+1 new tickets",
                    "referenced_ticket_ids": [],
                    "has_sufficient_data": True,
                    "suggested_questions": [],
                },
                {
                    "insight_id": "admin_bottlenecks",
                    "type": "bottleneck",
                    "headline": "TKT-1021 has the longest wait",
                    "summary": "TKT-1021 (Open) has been waiting longest.",
                    "metric_tag": "1d 6h 0m",
                    "referenced_ticket_ids": ["TKT-1021"],
                    "has_sufficient_data": True,
                    "suggested_questions": [],
                },
                {
                    "insight_id": "admin_repeated",
                    "type": "repeated",
                    "headline": "No repeated issues detected",
                    "summary": "No recurring issues were found in the current ticket set.",
                    "metric_tag": "0 tickets",
                    "referenced_ticket_ids": [],
                    "has_sufficient_data": True,
                    "suggested_questions": [],
                },
            ]
        }

        with patch(
            "services.ticket_briefing_service.generate_json_chat",
            new=AsyncMock(return_value=mock_ollama_response),
        ):
            insights = asyncio.run(generate_briefing_from_ollama(payload))

        by_type = {i.type: i for i in insights}
        self.assertEqual(by_type["repeated"].referenced_ticket_ids, [])
        self.assertEqual(by_type["bottleneck"].referenced_ticket_ids, ["TKT-1021"])
        self.assertEqual(by_type["trends"].referenced_ticket_ids, ["TKT-1021"])

        # Even if Ollama leaks ticket IDs alongside a 0-count repeated metric, strip them.
        mock_ollama_response["insights"][2]["referenced_ticket_ids"] = ["TKT-1021", "TKT-1037", "TKT-1056"]
        with patch(
            "services.ticket_briefing_service.generate_json_chat",
            new=AsyncMock(return_value=mock_ollama_response),
        ):
            insights_leaked = asyncio.run(generate_briefing_from_ollama(payload))

        repeated_leaked = next(i for i in insights_leaked if i.type == "repeated")
        self.assertEqual(repeated_leaked.referenced_ticket_ids, [])

    def test_repeated_card_returns_only_matching_recurring_ticket_ids(self):
        tickets = [
            TicketSummaryRecord(
                id="TKT-1021",
                title="Software licence renewal",
                category="Software & Applications",
                priority="High",
                status="Open",
                stage_wait_hours=30.0,
            ),
            TicketSummaryRecord(
                id="TKT-1037",
                title="Annual software licence renewal",
                category="Software & Applications",
                priority="Medium",
                status="In Progress",
                stage_wait_hours=20.0,
            ),
            TicketSummaryRecord(
                id="TKT-1056",
                title="Printer jam on floor 2",
                category="Hardware & Devices",
                priority="Low",
                status="Open",
                stage_wait_hours=10.0,
            ),
        ]
        metrics = MetricsSummaryPayload(
            total_active_tickets=3,
            longest_wait_hours=30.0,
            longest_waiting_ticket_id="TKT-1021",
            category_trends=[],
        )
        payload = BriefingGenerateRequest(
            role="Admin",
            employee_id=1,
            department="IT",
            tickets=tickets,
            metrics_summary=metrics,
        )

        mock_ollama_response = {
            "insights": [
                {
                    "insight_id": "admin_repeated",
                    "type": "repeated",
                    "headline": "Recurring Software licence requests",
                    "summary": "Software licence renewal requests recur across 2 tickets.",
                    "metric_tag": "2 tickets",
                    "referenced_ticket_ids": ["TKT-1021", "TKT-1037"],
                    "has_sufficient_data": True,
                    "suggested_questions": [],
                }
            ]
        }

        with patch(
            "services.ticket_briefing_service.generate_json_chat",
            new=AsyncMock(return_value=mock_ollama_response),
        ):
            insights = asyncio.run(generate_briefing_from_ollama(payload))

        repeated = next(i for i in insights if i.type == "repeated")
        self.assertEqual(repeated.referenced_ticket_ids, ["TKT-1021", "TKT-1037"])
        self.assertNotIn("TKT-1056", repeated.referenced_ticket_ids)

    def test_repeated_fallback_insight_zero_and_non_zero(self):
        distinct_tickets = [
            TicketSummaryRecord(
                id="TKT-1021",
                title="Laptop keyboard",
                category="Hardware & Devices",
                priority="High",
                status="Open",
                stage_wait_hours=10.0,
            ),
            TicketSummaryRecord(
                id="TKT-1037",
                title="VPN crash",
                category="Software & Applications",
                priority="Medium",
                status="Open",
                stage_wait_hours=5.0,
            ),
        ]
        metrics_zero = MetricsSummaryPayload(
            total_active_tickets=2,
            longest_wait_hours=10.0,
            longest_waiting_ticket_id="TKT-1021",
            category_trends=[],
        )
        zero_insights = _build_fallback_insights("Admin", distinct_tickets, metrics_zero)
        zero_repeated = next(i for i in zero_insights if i["type"] == "repeated")
        self.assertEqual(zero_repeated["metric_tag"], "0 tickets")
        self.assertFalse(zero_repeated["has_sufficient_data"])
        self.assertEqual(zero_repeated["referenced_ticket_ids"], [])

        recurring_tickets = distinct_tickets + [
            TicketSummaryRecord(
                id="TKT-1056",
                title="IDE license",
                category="Software & Applications",
                priority="Low",
                status="Open",
                stage_wait_hours=2.0,
            ),
        ]
        recurring_insights = _build_fallback_insights("Admin", recurring_tickets, metrics_zero)
        recurring_repeated = next(i for i in recurring_insights if i["type"] == "repeated")
        self.assertEqual(recurring_repeated["referenced_ticket_ids"], ["TKT-1037", "TKT-1056"])
        self.assertNotIn("TKT-1021", recurring_repeated["referenced_ticket_ids"])

    def test_master_data_subcategories_existing_and_missing_with_followups(self):
        ctx = {
            "scope": "master_data",
            "catalog": [
                {
                    "category_id": 1,
                    "category": "Finance",
                    "sub_categories": [
                        {"sub_category_id": 10, "sub_category": "Reimbursements", "items": []},
                        {"sub_category_id": 11, "sub_category": "Payroll", "items": []},
                    ],
                }
            ],
        }
        reply, fqs = _format_catalog_reply_with_followups(ctx, "Give me subcategories for Finance", "master_data")
        self.assertIn("Existing Subcategories under Finance", reply)
        self.assertIn("Reimbursements", reply)
        self.assertTrue(any("suggestions for new subcategories under Finance" in q for q in fqs))

        missing_reply, missing_fqs = _format_catalog_reply_with_followups(
            {"scope": "master_data", "catalog": []},
            "Give me subcategories for Finance",
            "master_data",
        )
        self.assertIn("does not exist as a category", missing_reply)
        self.assertIn("create the **Finance** category first", missing_reply)
        self.assertTrue(len(missing_fqs) >= 1)

    def test_employee_directory_support_team_pagination_and_recent_employees(self):
        support_members = [
            {
                "employee_id": i + 1,
                "name": "Sam Thomas" if i == 11 else f"Support User {i + 1}",
                "role": "Support Team",
                "department": "IT",
                "active": True,
                "created_at": f"2026-11-{10 + i:02d}T09:00:00.000Z",
                "manager_name": "Divya Menon",
                "ticket_count": 0,
            }
            for i in range(12)
        ]
        ctx = {
            "scope": "employees",
            "departments": ["IT", "Engineering"],
            "employees_summary": {"total_employees": 12},
            "employees": support_members,
        }
        reply1, fqs1 = _format_employees_reply_with_followups(ctx, "List support team members", [])
        self.assertIn("**1–6** of **12**", reply1)
        self.assertEqual(fqs1, ["Show remaining employees"])

        history = [
            {"role": "user", "content": "List support team members"},
            {"role": "assistant", "content": reply1},
        ]
        reply2, fqs2 = _format_employees_reply_with_followups(ctx, "Show remaining employees", history)
        self.assertIn("Sam Thomas", reply2)
        self.assertTrue(len(fqs2) >= 1)

        typo_reply, typo_fqs = _format_employees_reply_with_followups(ctx, "List support team mebers", [])
        self.assertIn("**1–6** of **12**", typo_reply)
        self.assertEqual(typo_fqs, ["Show remaining employees"])

        ambig_reply, ambig_fqs = _format_employees_reply_with_followups(ctx, "List employess", [])
        self.assertIn("All employees (all roles)", ambig_reply)
        self.assertEqual(ambig_fqs, ["All employees (all roles)", "Employee role employees"])

        recent_reply, recent_fqs = _format_employees_reply_with_followups(
            ctx, "Display recently added employee", []
        )
        self.assertIn("**1–6** of **12**", recent_reply)
        self.assertIn("Sam Thomas", recent_reply)
        self.assertIn("21-11-2026", recent_reply)
        self.assertEqual(recent_fqs, ["Show remaining employees"])

    def test_employee_role_filter_preserved_in_followup_count(self):
        employees = [
            {
                "employee_id": i + 1,
                "name": f"Emp {i + 1}",
                "role": "Employee" if i < 10 else "Support Team",
                "department": "Engineering",
                "active": True,
                "manager_name": "Riya",
            }
            for i in range(19)
        ]
        ctx = {
            "scope": "employees",
            "departments": ["Engineering"],
            "employees_summary": {"total_employees": 19},
            "employees": employees,
        }
        list_reply, _ = _format_employees_reply_with_followups(
            ctx, "Show me employees having role Employee", []
        )
        self.assertIn("**Employee Role Members (10):**", list_reply)

        history = [
            {"role": "user", "content": "Show me employees having role Employee"},
            {"role": "assistant", "content": list_reply},
        ]
        count_reply, _ = _format_employees_reply_with_followups(
            ctx, "How many employees are there?", history
        )
        self.assertIn("**10**", count_reply)
        self.assertNotIn("19", count_reply)

    def test_manager_and_approver_relationship_lookup(self):
        ctx = {
            "scope": "employees",
            "departments": ["Engineering", "Finance"],
            "employees": [
                {
                    "employee_id": 1,
                    "name": "Arjun",
                    "role": "Employee",
                    "department": "Engineering",
                    "active": True,
                    "manager_name": "Meera Nair",
                },
                {
                    "employee_id": 2,
                    "name": "Riya",
                    "role": "Approver",
                    "department": "Engineering",
                    "active": True,
                    "manager_name": None,
                },
                {
                    "employee_id": 3,
                    "name": "Vikram",
                    "role": "Approver",
                    "department": "Engineering",
                    "active": True,
                    "manager_name": None,
                },
            ],
        }
        arjun_reply, _ = _format_employees_reply_with_followups(ctx, "Who is the approver for Arjun?", [])
        self.assertIn("Meera Nair", arjun_reply)

        eng_reply, _ = _format_employees_reply_with_followups(
            ctx, "Who will be the approver for an employee working under Engineering?", []
        )
        self.assertIn("Riya", eng_reply)
        self.assertIn("Vikram", eng_reply)

        dept_appr_reply, _ = _format_employees_reply_with_followups(
            ctx, "Show approvers on Engineering department.", []
        )
        self.assertIn("Riya", dept_appr_reply)
        self.assertIn("Vikram", dept_appr_reply)

        dept_mgr_reply, _ = _format_employees_reply_with_followups(
            ctx, "Show managers on Engineering department.", []
        )
        self.assertIn("Riya", dept_mgr_reply)
        self.assertIn("Vikram", dept_mgr_reply)

    def test_how_to_create_ticket_and_workflow_draft_assistance(self):
        async def _run_stream(req):
            events = []
            async for ev in stream_chat_reply(req):
                events.append(ev)
            return events[-1]["data"]

        how_req = ChatRequest(
            role="Employee",
            page="new_ticket",
            message="How to create a new ticket?",
            conversation_history=[],
            context_data={"scope": "new_ticket", "catalog": []},
        )
        how_res = asyncio.run(_run_stream(how_req))
        self.assertIn("New Ticket", how_res["reply"])
        self.assertTrue(len(how_res["follow_up_questions"]) >= 1)

        # Workflow draft: Employee not allowed to approve
        deny_req = ChatRequest(
            role="Employee",
            page="ticket_detail",
            message="Draft an approval comment for TKT-1021",
            conversation_history=[],
            context_data={
                "scope": "ticket_detail",
                "ticket": {
                    "id": "TKT-1021",
                    "title": "Keyboard issue",
                    "status": "Pending Approval",
                    "priority": "Medium",
                    "category": "Hardware & Devices",
                },
            },
        )
        deny_res = asyncio.run(_run_stream(deny_req))
        self.assertIsNone(deny_res["workflow_draft"])
        self.assertIn("Only an **Approver**", deny_res["reply"])

        # Workflow draft: Employee drafting clarification response
        clar_req = ChatRequest(
            role="Employee",
            page="ticket_detail",
            message="Draft a clarification response saying I already restarted the laptop and tried a USB port",
            conversation_history=[],
            context_data={
                "scope": "ticket_detail",
                "ticket": {
                    "id": "TKT-1021",
                    "title": "Keyboard issue",
                    "status": "Clarification Needed",
                    "priority": "Medium",
                    "category": "Hardware & Devices",
                    "history": [],
                },
            },
        )
        with patch(
            "services.chat_service.generate_json_chat",
            new=AsyncMock(return_value={"draft_text": "I have restarted the laptop and tested another USB port, and the keyboard issue persists."}),
        ):
            clar_res = asyncio.run(_run_stream(clar_req))
        self.assertIsNotNone(clar_res["workflow_draft"])
        self.assertEqual(clar_res["workflow_draft"]["draft_type"], "clarification_response")
        self.assertEqual(clar_res["workflow_draft"]["ticket_id"], "TKT-1021")

    def test_insight_streaming_compaction_uses_scoped_insight_metrics(self):
        compact = _compact_context_for_streaming(
            {
                "scope": "all_dashboard",
                "is_insight_explain": True,
                "insight_supporting_tickets": [{"id": f"TKT-{1000 + i}"} for i in range(8)],
                "insight_metrics": {"total_tickets": 4, "by_priority": {"High": 2, "Medium": 2}},
                "metrics": {"total_tickets": 50, "by_priority": {"Medium": 8}},
            }
        )
        self.assertEqual(len(compact["insight_supporting_tickets"]), 8)
        self.assertEqual(compact["insight_metrics"]["by_priority"], {"High": 2, "Medium": 2})
        self.assertNotIn("metrics", compact)

    def test_insight_explain_prompts_and_streaming_for_all_three_types(self):
        async def _run_explain(insight_type: str, prompt_msg: str, extra_ctx: dict):
            req = ChatRequest(
                role="Admin",
                page="all_dashboard",
                message=prompt_msg,
                conversation_history=[],
                context_data={
                    "scope": "all_dashboard",
                    "is_insight_explain": True,
                    "insight_metadata": {
                        "type": insight_type,
                        "title": f"{insight_type.title()} Insight",
                        "metric": "2 tickets",
                        "summary": "Summary",
                        "ticketIds": ["TKT-1021"],
                    },
                    "insight_supporting_tickets": [
                        {
                            "id": "TKT-1021",
                            "title": "Laptop keyboard issue",
                            "category": "Hardware & Devices",
                            "priority": "High",
                            "status": "Open",
                            "creator_dept": "Engineering",
                            "requester": "Arjun",
                            "stage_wait_duration": "2d 4h 0m",
                        }
                    ],
                    "insight_metrics": {"total_tickets": 1, "by_priority": {"High": 1}},
                    **extra_ctx,
                },
            )
            msgs = build_streaming_chat_messages(req)
            system_text = msgs[0]["content"]

            async def _fake_stream(_messages, num_predict=900):
                yield f"### 1. What the Insight Indicates\n**TKT-1021** ({insight_type}) details."

            events = []
            with patch("services.chat_service.stream_text_chat", side_effect=_fake_stream):
                async for ev in stream_chat_reply(req):
                    events.append(ev)
            return system_text, events[-1]["data"]

        b_sys, b_res = asyncio.run(_run_explain("bottleneck", "Explain Bottleneck insight.", {}))
        self.assertIn("Bottleneck Ticket Details", b_sys)
        self.assertIn("Latest Progress / Pending Action", b_sys)
        self.assertEqual(b_res["referenced_ticket_ids"], ["TKT-1021"])
        self.assertTrue(len(b_res["follow_up_questions"]) >= 1)

        t_sys, t_res = asyncio.run(
            _run_explain(
                "trends",
                "Explain Trends insight.",
                {"trend_comparison": {"category": "Hardware & Devices", "current_7d": 4, "previous_7d": 1}},
            )
        )
        self.assertIn("Period Comparison & Key Metrics", t_sys)
        self.assertIn("difference between net change", t_sys)
        self.assertEqual(t_res["referenced_ticket_ids"], ["TKT-1021"])
        self.assertTrue(len(t_res["follow_up_questions"]) >= 1)

        r_sys, r_res = asyncio.run(_run_explain("repeated", "Explain Repeated insight.", {}))
        self.assertIn("Recurring Issue Breakdown", r_sys)
        self.assertIn("do NOT invent recurring patterns", r_sys)
        self.assertEqual(r_res["referenced_ticket_ids"], ["TKT-1021"])
        self.assertTrue(len(r_res["follow_up_questions"]) >= 1)

    def test_markdown_normalization_followups_and_no_false_submit(self):
        md = _normalize_markdown_blocks(
            "### 1. Summary\n**Status:**Open. 1. First step. 2. Second step. TKT-1001TKT-1002 in current_7d."
        )
        self.assertIn("**Status:** Open", md)
        self.assertIn("\n2. Second step", md)
        self.assertIn("TKT-1001, TKT-1002", md)
        self.assertIn("current 7-day period", md)
        self.assertNotIn("current_7d", md)

        req = ChatRequest(
            role="Employee",
            page="new_ticket",
            message="Change priority to High",
            conversation_history=[],
            context_data={"scope": "new_ticket", "catalog": []},
        )
        fqs = _ensure_follow_up_questions(["Change priority to High"], req, "new_ticket")
        self.assertNotIn("Change priority to High", fqs)

        async def _run_stream(r):
            events = []
            async for ev in stream_chat_reply(r):
                events.append(ev)
            return events[-1]["data"]

        sub_req = ChatRequest(
            role="Employee",
            page="new_ticket",
            message="Submit the ticket",
            conversation_history=[],
            context_data={"scope": "new_ticket", "catalog": []},
        )
        sub_res = asyncio.run(_run_stream(sub_req))
        self.assertIn("no active ticket draft yet", sub_res["reply"].lower())

        cancel_req = ChatRequest(
            role="Employee",
            page="new_ticket",
            message="Cancel the ticket",
            conversation_history=[],
            context_data={"scope": "new_ticket", "catalog": []},
        )
        cancel_res = asyncio.run(_run_stream(cancel_req))
        self.assertIn("no ticket has been submitted yet", cancel_res["reply"].lower())

        edit_prompt_req = ChatRequest(
            role="Employee",
            page="new_ticket",
            message="Update the ticket title or description",
            conversation_history=[],
            context_data={"scope": "new_ticket", "catalog": []},
        )
        edit_prompt_res = asyncio.run(_run_stream(edit_prompt_req))
        self.assertTrue(edit_prompt_res["needs_more_info"])
        self.assertIsNone(edit_prompt_res["draft_patch"])
        self.assertIn("what would you like the updated", edit_prompt_res["reply"].lower())

    def test_issue_48_markdown_bold_spacing_entities_and_draft_validation(self):
        raw = (
            "### 1. Details\n"
            "#\n"
            "- **TKT-1021**-**Issue/Title**: Keyboard&#x20;&#x77;orkaround\n"
            "- Ticket is **Open**status and **Priority**:**Medium**.\n"
            "**High** priority at start, middle **Medium** word, and end **Low**."
        )
        cleaned = _normalize_markdown_blocks(raw)
        self.assertIn("**TKT-1021** - **Issue/Title**", cleaned)
        self.assertIn("Keyboard workaround", cleaned)
        self.assertIn("**Open** status", cleaned)
        self.assertIn("**Priority:** Medium", cleaned)
        self.assertIn("**High** priority at start, middle **Medium** word, and end **Low**.", cleaned)
        self.assertNotIn("&#x", cleaned)
        self.assertNotRegex(cleaned, r"(?m)^#\s*$")

        # Preserve newlines after _strip_internal_ids_from_text and keep "None found" intact
        from services.chat_service import _strip_internal_ids_from_text
        preserved = _normalize_markdown_blocks(
            _strip_internal_ids_from_text(
                "**Employees by Department:**\n\n- **Finance**: 5 employees\n- **HR**: 2 employees"
            )
        )
        self.assertIn("**Employees by Department:**\n\n- **Finance**", preserved)
        none_kept = _normalize_markdown_blocks("Relevant categories: None found (creator_dept is null)")
        self.assertIn("Relevant categories: None found", none_kept)
        self.assertNotIn("Unassigned found", none_kept)
        self.assertNotIn("creator_dept", none_kept)

        flat_ctx = {
            "scope": "new_ticket",
            "categories": [{"category_id": 1, "name": "Hardware & Devices"}],
            "sub_categories": [{"sub_category_id": 10, "category_id": 1, "name": "Peripherals"}],
            "items": [{"item_id": 100, "sub_category_id": 10, "name": "Keyboard"}],
        }
        compact = _compact_context_for_json_chat(flat_ctx)
        self.assertEqual(compact["catalog"][0]["name"], "Hardware & Devices")
        self.assertEqual(compact["catalog"][0]["subs"][0]["items"][0]["name"], "Keyboard")

        patch_obj = _validate_draft_patch(
            {
                "category_name": "Hardware & Devices",
                "sub_category_name": "Peripherals",
                "item_name": "Keyboard",
                "priority": "Medium",
                "title": "Keyboard Request",
                "description": "User has requested a new keyboard.",
            },
            flat_ctx,
        )
        self.assertIsNotNone(patch_obj)
        self.assertEqual(patch_obj.category_id, 1)
        self.assertEqual(patch_obj.sub_category_id, 10)
        self.assertEqual(patch_obj.item_id, 100)

        # Fallback extraction when Ollama omits draft_patch JSON but writes fields in reply
        req = ChatRequest(
            role="Employee",
            page="new_ticket",
            message="Create a ticket for keyboard",
            conversation_history=[],
            context_data=flat_ctx,
        )
        fake_llm = {
            "reply": "**Suggested Ticket Draft:** Category: Hardware & Devices\n\n**Subcategory:** Peripherals\n\n**Item:** Keyboard\n\n**Priority:** Medium\n\n**Description:** User needs assistance with a keyboard.",
            "draft_patch": None,
            "needs_more_info": False,
        }
        with patch("services.chat_service.generate_json_chat", new=AsyncMock(return_value=fake_llm)):
            from services.chat_service import generate_chat_reply
            res = asyncio.run(generate_chat_reply(req))
        self.assertIsNotNone(res.draft_patch)
        self.assertEqual(res.draft_patch.category_id, 1)
        self.assertEqual(res.draft_patch.sub_category_id, 10)
        self.assertEqual(res.draft_patch.item_id, 100)
        self.assertEqual(res.draft_patch.description, "User needs assistance with a keyboard.")


class InsightExplainFormattingRegressionTests(unittest.TestCase):
    def test_normalize_markdown_blocks_fixes_insight_headings_bullets_and_over_bolding(self):
        raw = (
            "**1. What the Insight Indicates - This bottleneck insight indicates that TKT-1001 "
            "has the longest wait duration among the tickets analyzed.**\n"
            "**2. Bottleneck Ticket Details -**\n"
            "Ticket ID: TKT-1001\n"
            "- Issue/Title: VPN access gateway dropouts -\n"
            "Current Status: Pending Approval\n"
            "- Priority: High\n"
            "- Department: Unassigned - Requester: James Wilson - Current Stage & Waiting Duration: "
            "Pending Approval, with a wait duration of 21d 21h 12m.\n"
            "- Latest Progress / Pending Action: Ticket created.\n"
            "**3. Observations & Actionable Suggestions - The primary observation is the extensive "
            "waiting time (21d 21h 12m) for ticket TKT-1001.**"
        )
        normalized = _normalize_markdown_blocks(raw)

        self.assertIn("### 1. What the Insight Indicates\n\nThis bottleneck insight indicates", normalized)
        self.assertIn("### 2. Bottleneck Ticket Details\n\n- **Ticket ID:** TKT-1001", normalized)
        self.assertIn("\n- **Issue/Title:** VPN access gateway dropouts\n", normalized)
        self.assertIn("\n- **Current Status:** Pending Approval\n", normalized)
        self.assertIn("\n- **Priority:** High\n", normalized)
        self.assertIn("\n- **Department:** Unassigned\n", normalized)
        self.assertIn("\n- **Requester:** James Wilson\n", normalized)
        self.assertIn("\n- **Current Stage & Waiting Duration:** Pending Approval, with a wait duration of 21d 21h 12m.\n", normalized)
        self.assertIn("\n- **Latest Progress / Pending Action:** Ticket created.\n", normalized)
        self.assertIn("### 3. Observations & Actionable Suggestions\n\nThe primary observation is the extensive waiting time", normalized)
        self.assertNotIn("**1. What the Insight Indicates", normalized)
        self.assertNotIn("**3. Observations & Actionable Suggestions", normalized)
        self.assertNotIn("dropouts -", normalized)

    def test_normalize_markdown_blocks_splits_inline_asterisk_bullets_and_bold_sections(self):
        raw = (
            "**Existing** subcategories for Accounts & Access: * Password & Login\n"
            "* Access Requests **Suggested New** subcategories for Accounts & Access: "
            '* You may consider adding a subcategory for "Account Lock/Unlock".\n'
            "Steps: 1. Open Master Data 2. Click Add Subcategory"
        )
        normalized = _normalize_markdown_blocks(raw)

        self.assertIn(
            "**Existing** subcategories for Accounts & Access:\n\n- Password & Login\n- Access Requests\n\n"
            "**Suggested New** subcategories for Accounts & Access:\n\n"
            '- You may consider adding a subcategory for "Account Lock/Unlock".',
            normalized,
        )
        self.assertIn("Steps:\n\n1. Open Master Data\n2. Click Add Subcategory", normalized)

    def test_normalize_markdown_blocks_strips_redundant_under_category_and_splits_colon_bold_headings(self):
        raw = (
            "Here are the existing master data records related to Accounts & Access: **Existing Subcategories:**\n"
            "* Password & Login (under Accounts & Access)\n"
            "* Access Requests (under Accounts & Access) **Suggested New Subcategories for Accounts & Access:** "
            'Since you asked for suggestions, here are some ideas:\n'
            "* Account Creation/Deactivation"
        )
        normalized = _normalize_markdown_blocks(raw)
        self.assertIn(
            "Here are the existing master data records related to Accounts & Access:\n\n"
            "**Existing Subcategories:**\n\n"
            "- Password & Login\n"
            "- Access Requests\n\n"
            "**Suggested New Subcategories for Accounts & Access:**\n\n"
            "Since you asked for suggestions, here are some ideas:\n\n"
            "- Account Creation/Deactivation",
            normalized,
        )
        self.assertNotIn("(under Accounts & Access)", normalized)

    def test_unrelated_classification_change_asks_confirmation_then_allows_confirmed_switch(self):
        from services.chat_service import generate_chat_reply

        catalog = [
            {
                "category_id": 2,
                "category": "Network & Connectivity",
                "sub_categories": [
                    {
                        "sub_category_id": 20,
                        "sub_category": "Wi-Fi",
                        "items": [{"item_id": 200, "item": "Slow Wi-Fi"}],
                    }
                ],
            },
            {
                "category_id": 5,
                "category": "Finance",
                "sub_categories": [
                    {
                        "sub_category_id": 50,
                        "sub_category": "Expense & Billing",
                        "items": [{"item_id": 500, "item": "Reimbursement"}],
                    }
                ],
            },
        ]

        fake_llm = {
            "reply": "Updated category to Finance.",
            "needs_more_info": False,
            "has_sufficient_data": True,
            "referenced_ticket_ids": [],
            "follow_up_questions": [],
            "draft_patch": {
                "title": "Wi-Fi slow",
                "description": "The Wi-Fi connection is very slow.",
                "priority": "Medium",
                "category_id": 5,
                "category_name": "Finance",
                "sub_category_id": 50,
                "sub_category_name": "Expense & Billing",
                "item_id": 500,
                "item_name": "Reimbursement",
            },
        }
        req = ChatRequest(
            role="Admin",
            page="new_ticket",
            message="change category to Finance",
            conversation_history=[],
            context_data={
                "scope": "new_ticket",
                "catalog": catalog,
                "categories": [
                    {"category_id": 2, "name": "Network & Connectivity"},
                    {"category_id": 5, "name": "Finance"},
                ],
                "sub_categories": [
                    {"sub_category_id": 20, "category_id": 2, "name": "Wi-Fi"},
                    {"sub_category_id": 50, "category_id": 5, "name": "Expense & Billing"},
                ],
                "items": [
                    {"item_id": 200, "sub_category_id": 20, "name": "Slow Wi-Fi"},
                    {"item_id": 500, "sub_category_id": 50, "name": "Reimbursement"},
                ],
                "form_state": {
                    "title": "Wi-Fi slow",
                    "desc": "The Wi-Fi connection is very slow.",
                    "cat": "Network & Connectivity",
                    "sub": "Wi-Fi",
                    "item": "Slow Wi-Fi",
                },
            },
        )
        with patch("services.chat_service.generate_json_chat", new=AsyncMock(return_value=fake_llm)):
            res = asyncio.run(generate_chat_reply(req))

        self.assertTrue(res.needs_more_info)
        self.assertIsNone(res.draft_patch)
        self.assertIn("Network & Connectivity → Wi-Fi → Slow Wi-Fi", res.reply)
        self.assertIn("Are you sure you want to switch to **Finance → Expense & Billing → Reimbursement**", res.reply)

        req_confirmed = ChatRequest(
            role="Admin",
            page="new_ticket",
            message="yes switch category to Finance",
            conversation_history=[{"role": "assistant", "content": res.reply}],
            context_data=req.context_data,
        )
        with patch("services.chat_service.generate_json_chat", new=AsyncMock(return_value=fake_llm)):
            res_confirmed = asyncio.run(generate_chat_reply(req_confirmed))

        self.assertFalse(res_confirmed.needs_more_info)
        self.assertIsNotNone(res_confirmed.draft_patch)
        self.assertEqual(res_confirmed.draft_patch.category_name, "Finance")

    def test_inline_item_after_paren_splits_and_description_guard_and_history_mismatch(self):
        from services.chat_service import generate_chat_reply

        inline_raw = (
            "Category: Software & Applications\n"
            "Subcategory: Communication & Meetings (Zoom, Webex, etc.)Item: Cannot join meeting\n"
            "Priority: High"
        )
        cleaned = _normalize_markdown_blocks(inline_raw)
        self.assertIn("Subcategory: Communication & Meetings (Zoom, Webex, etc.)\n\nItem: Cannot join meeting", cleaned)

        catalog = [
            {
                "category_id": 1,
                "category": "Hardware & Devices",
                "sub_categories": [
                    {
                        "sub_category_id": 10,
                        "sub_category": "Peripherals",
                        "items": [{"item_id": 100, "item": "Webcam Not Working"}],
                    }
                ],
            },
            {
                "category_id": 6,
                "category": "Office Facilities",
                "sub_categories": [
                    {
                        "sub_category_id": 60,
                        "sub_category": "Air Conditioning",
                        "items": [{"item_id": 600, "item": "AC Not Cooling"}],
                    }
                ],
            },
        ]
        ctx = {
            "scope": "new_ticket",
            "catalog": catalog,
            "categories": [
                {"category_id": 1, "name": "Hardware & Devices"},
                {"category_id": 6, "name": "Office Facilities"},
            ],
            "sub_categories": [
                {"sub_category_id": 10, "category_id": 1, "name": "Peripherals"},
                {"sub_category_id": 60, "category_id": 6, "name": "Air Conditioning"},
            ],
            "items": [
                {"item_id": 100, "sub_category_id": 10, "name": "Webcam Not Working"},
                {"item_id": 600, "sub_category_id": 60, "name": "AC Not Cooling"},
            ],
        }

        # 1. Description guard when LLM puts "Please provide more details..." in description
        fake_desc_q = {
            "reply": "Updated draft.",
            "needs_more_info": False,
            "has_sufficient_data": True,
            "referenced_ticket_ids": [],
            "follow_up_questions": [],
            "draft_patch": {
                "title": "Webcam Not Working",
                "description": "Please provide more details about why the webcam is not working.",
                "priority": "Medium",
                "category_id": 1,
                "category_name": "Hardware & Devices",
                "sub_category_id": 10,
                "sub_category_name": "Peripherals",
                "item_id": 100,
                "item_name": "Webcam Not Working",
            },
        }
        # 1. Detail expansion without extra facts asks clarification instead of repeating unchanged draft
        req_desc = ChatRequest(
            role="Admin",
            page="new_ticket",
            message="Make the description more detailed",
            conversation_history=[],
            context_data={**ctx, "form_state": {"title": "Webcam Not Working", "desc": "The webcam is not working properly."}},
        )
        with patch("services.chat_service.generate_json_chat", new=AsyncMock(return_value=fake_desc_q)):
            res_desc = asyncio.run(generate_chat_reply(req_desc))
        self.assertTrue(res_desc.needs_more_info)
        self.assertIsNone(res_desc.draft_patch)
        self.assertIn("before updating the description", res_desc.reply.lower())
        self.assertNotIn("can i submit this ticket now", res_desc.reply.lower())

        # 2. Unrelated category detected from conversation_history even when form_state is empty
        fake_office = {
            "reply": "Updated category.",
            "needs_more_info": False,
            "has_sufficient_data": True,
            "referenced_ticket_ids": [],
            "follow_up_questions": [],
            "draft_patch": {
                "title": "AC Not Cooling",
                "description": "",
                "priority": "Medium",
                "category_id": 6,
                "category_name": "Office Facilities",
                "sub_category_id": 60,
                "sub_category_name": "Air Conditioning",
                "item_id": 600,
                "item_name": "AC Not Cooling",
            },
        }
        req_office = ChatRequest(
            role="Admin",
            page="new_ticket",
            message="change the category to office facilities",
            conversation_history=[{"role": "user", "content": "Webcam is not working properly"}],
            context_data=ctx,
        )
        with patch("services.chat_service.generate_json_chat", new=AsyncMock(return_value=fake_office)):
            res_office = asyncio.run(generate_chat_reply(req_office))
        self.assertTrue(res_office.needs_more_info)
        self.assertIsNone(res_office.draft_patch)
        self.assertIn("not suitable", res_office.reply.lower())
        self.assertIn("Hardware & Devices → Peripherals → Webcam Not Working", res_office.reply)

    def test_repeated_groups_detected_beyond_top_6_and_new_ticket_catalog_slimmed(self):
        from prompts.chat_templates import _compact_context_for_json_chat
        from prompts.templates import build_briefing_messages
        from schemas.briefing import BriefingGenerateRequest, TicketSummaryRecord
        from services.ticket_briefing_service import (
            _build_metrics_summary,
            generate_briefing_from_ollama,
        )

        tickets = [
            TicketSummaryRecord(
                id=f"TKT-10{i}",
                title=f"Unique issue {i}",
                category="Hardware & Devices",
                priority="Medium",
                status="Open",
                stage_wait_hours=float(20 - i),
            )
            for i in range(1, 8)
        ] + [
            TicketSummaryRecord(
                id="TKT-1088",
                title="Annual software license renewal",
                category="Software & Applications",
                priority="Medium",
                status="Open",
                stage_wait_hours=1.5,
            ),
            TicketSummaryRecord(
                id="TKT-1089",
                title="Annual software license renewal",
                category="Software & Applications",
                priority="Low",
                status="Pending Approval",
                stage_wait_hours=1.0,
            ),
        ]
        metrics = _build_metrics_summary(tickets, [], None)
        self.assertEqual(len(metrics.repeated_groups), 1)
        self.assertEqual(metrics.repeated_groups[0].issue, "Annual software license renewal")
        self.assertEqual(metrics.repeated_groups[0].count, 2)
        self.assertEqual(metrics.repeated_groups[0].ticket_ids, ["TKT-1088", "TKT-1089"])

        req = BriefingGenerateRequest(
            role="Admin",
            employee_id=1,
            department="IT Operations",
            tickets=tickets,
            metrics_summary=metrics,
        )
        msgs = build_briefing_messages(req)
        self.assertIn("TKT-1088", msgs[1]["content"])
        self.assertIn("TKT-1089", msgs[1]["content"])

        fake_ollama_zero_repeated = {
            "insights": [
                {
                    "insight_id": "admin_trends",
                    "type": "trends",
                    "headline": "No shifts",
                    "summary": "No trend data.",
                    "metric_tag": "0 tickets",
                    "referenced_ticket_ids": [],
                    "has_sufficient_data": False,
                    "suggested_questions": [],
                },
                {
                    "insight_id": "admin_bottlenecks",
                    "type": "bottleneck",
                    "headline": "TKT-101 longest wait",
                    "summary": "TKT-101 has longest wait.",
                    "metric_tag": "19h 0m",
                    "referenced_ticket_ids": ["TKT-101"],
                    "has_sufficient_data": True,
                    "suggested_questions": [],
                },
                {
                    "insight_id": "admin_repeated",
                    "type": "repeated",
                    "headline": "No repeated issues",
                    "summary": "No recurring issues found.",
                    "metric_tag": "0 tickets",
                    "referenced_ticket_ids": [],
                    "has_sufficient_data": False,
                    "suggested_questions": [],
                },
            ]
        }
        with patch(
            "services.ticket_briefing_service.generate_json_chat",
            new=AsyncMock(return_value=fake_ollama_zero_repeated),
        ):
            insights = asyncio.run(generate_briefing_from_ollama(req))
        rep_card = next(i for i in insights if i.type == "repeated")
        self.assertTrue(rep_card.has_sufficient_data)
        self.assertEqual(rep_card.metric_tag, "2 tickets")
        self.assertEqual(rep_card.referenced_ticket_ids, ["TKT-1088", "TKT-1089"])

        # Catalog slimming for new_ticket keeps top 3 matching categories in detail
        large_catalog = [
            {
                "category_id": idx,
                "category": name,
                "sub_categories": [
                    {
                        "sub_category_id": idx * 10,
                        "sub_category": f"{name} Sub",
                        "items": [{"item_id": idx * 100, "item": f"{name} Item"}],
                    }
                ],
            }
            for idx, name in enumerate(
                ["Finance", "HR", "Office Facilities", "Network & Connectivity", "Accounts & Access"],
                start=1,
            )
        ]
        slim = _compact_context_for_json_chat(
            {"scope": "new_ticket", "catalog": large_catalog},
            "network wifi slow",
        )
        net_entry = next(c for c in slim["catalog"] if c["name"] == "Network & Connectivity")
        self.assertIn("subs", net_entry)
        slimmed_others = [c for c in slim["catalog"] if "subs" not in c]
        self.assertEqual(len(slimmed_others), 2)

    def test_repeated_groups_matches_same_subcategory_item_different_titles_and_new_ticket_fallback(self):
        from schemas.briefing import TicketSummaryRecord
        from services.chat_service import generate_chat_reply
        from services.ollama_service import OllamaUnavailableError
        from services.ticket_briefing_service import _compute_repeated_groups

        diff_title_same_type = [
            TicketSummaryRecord(
                id="TKT-2001",
                title="Camera blurry in call",
                category="Hardware & Devices",
                sub_category="Peripherals",
                item="Webcam Not Working",
                priority="Medium",
                status="Resolved",
                stage_wait_hours=2.0,
            ),
            TicketSummaryRecord(
                id="TKT-2002",
                title="Laptop video feed blank",
                category="Hardware & Devices",
                sub_category="Peripherals",
                item="Webcam Not Working",
                priority="High",
                status="Resolved",
                stage_wait_hours=1.0,
            ),
        ]
        groups = _compute_repeated_groups(diff_title_same_type)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0].issue, "Webcam Not Working")
        self.assertEqual(groups[0].count, 2)
        self.assertEqual(groups[0].ticket_ids, ["TKT-2001", "TKT-2002"])

        ctx = {
            "scope": "new_ticket",
            "catalog": [
                {
                    "category_id": 1,
                    "category": "Hardware & Devices",
                    "sub_categories": [
                        {
                            "sub_category_id": 10,
                            "sub_category": "Peripherals",
                            "items": [{"item_id": 100, "item": "Webcam Not Working"}],
                        }
                    ],
                }
            ],
            "categories": [{"category_id": 1, "name": "Hardware & Devices"}],
            "sub_categories": [{"sub_category_id": 10, "category_id": 1, "name": "Peripherals"}],
            "items": [{"item_id": 100, "sub_category_id": 10, "name": "Webcam Not Working"}],
        }
        req = ChatRequest(
            role="Admin",
            page="new_ticket",
            message="create a ticket for web cam not working",
            conversation_history=[],
            context_data=ctx,
        )
        with patch(
            "services.chat_service.generate_json_chat",
            new=AsyncMock(side_effect=OllamaUnavailableError("Ollama returned non-JSON content")),
        ):
            res = asyncio.run(generate_chat_reply(req))
        self.assertIsNotNone(res.draft_patch)
        self.assertEqual(res.draft_patch.category_name, "Hardware & Devices")
        self.assertEqual(res.draft_patch.sub_category_name, "Peripherals")
        self.assertEqual(res.draft_patch.item_name, "Webcam Not Working")
        self.assertIn("Can I submit this ticket now", res.reply)

    def test_flat_catalog_web_cam_and_edit_fallback_preserve_draft(self):
        from services.chat_service import generate_chat_reply
        from services.ollama_service import OllamaUnavailableError

        flat_ctx = {
            "scope": "new_ticket",
            "categories": [
                {"category_id": 1, "name": "Hardware & Devices"},
                {"category_id": 5, "name": "Finance"},
                {"category_id": 9, "name": "Others"},
            ],
            "sub_categories": [
                {"sub_category_id": 10, "category_id": 1, "name": "Peripherals"},
                {"sub_category_id": 50, "category_id": 5, "name": "Expense & Billing"},
                {"sub_category_id": 90, "category_id": 9, "name": "General Request"},
            ],
            "items": [
                {"item_id": 100, "sub_category_id": 10, "name": "Webcam Not Working"},
                {"item_id": 500, "sub_category_id": 50, "name": "Reimbursement"},
                {"item_id": 900, "sub_category_id": 90, "name": "Other"},
            ],
        }
        with patch(
            "services.chat_service.generate_json_chat",
            new=AsyncMock(side_effect=OllamaUnavailableError("timeout")),
        ):
            res1 = asyncio.run(
                generate_chat_reply(
                    ChatRequest(
                        role="Admin",
                        page="new_ticket",
                        message="create a ticket for web cam not working",
                        conversation_history=[],
                        context_data=flat_ctx,
                    )
                )
            )
            self.assertEqual(res1.draft_patch.category_name, "Hardware & Devices")
            self.assertEqual(res1.draft_patch.item_name, "Webcam Not Working")
            self.assertNotIn("User reported an issue:", res1.draft_patch.description)

            edit_ctx = {
                **flat_ctx,
                "current_form": {
                    "title": res1.draft_patch.title,
                    "desc": res1.draft_patch.description,
                    "cat": res1.draft_patch.category_name,
                    "sub": res1.draft_patch.sub_category_name,
                    "item": res1.draft_patch.item_name,
                    "priority": "Medium",
                },
            }
            res2 = asyncio.run(
                generate_chat_reply(
                    ChatRequest(
                        role="Admin",
                        page="new_ticket",
                        message="change category to finance",
                        conversation_history=[{"role": "user", "content": "create a ticket for web cam not working"}],
                        context_data=edit_ctx,
                    )
                )
            )
            self.assertTrue(res2.needs_more_info)
            self.assertIsNone(res2.draft_patch)
            self.assertIn("not suitable", res2.reply.lower())

            res3 = asyncio.run(
                generate_chat_reply(
                    ChatRequest(
                        role="Admin",
                        page="new_ticket",
                        message="Make the description more detailed",
                        conversation_history=[{"role": "user", "content": "create a ticket for web cam not working"}],
                        context_data=edit_ctx,
                    )
                )
            )
            self.assertTrue(res3.needs_more_info)
            self.assertIsNone(res3.draft_patch)
            self.assertIn("before updating the description", res3.reply.lower())
            self.assertNotIn("can i submit this ticket now", res3.reply.lower())

            res4 = asyncio.run(
                generate_chat_reply(
                    ChatRequest(
                        role="Admin",
                        page="new_ticket",
                        message="Started today after restarting, and shows no camera detected in browser",
                        conversation_history=[
                            {"role": "user", "content": "create a ticket for web cam not working"},
                            {"role": "assistant", "content": res3.reply},
                        ],
                        context_data=edit_ctx,
                    )
                )
            )
            self.assertFalse(res4.needs_more_info)
            self.assertIsNotNone(res4.draft_patch)
            self.assertEqual(res4.draft_patch.title, "Webcam Not Working")
            self.assertIn("no camera detected in browser", res4.draft_patch.description.lower())
            self.assertIn("can i submit this ticket now", res4.reply.lower())

    def test_part_a_and_b_detail_clarification_and_classification_relevance_matrix(self):
        from services.chat_service import generate_chat_reply
        from services.ollama_service import OllamaUnavailableError

        ctx = {
            "scope": "new_ticket",
            "categories": [
                {"category_id": 1, "name": "Hardware & Devices"},
                {"category_id": 3, "name": "Software & Applications"},
                {"category_id": 5, "name": "Finance"},
            ],
            "sub_categories": [
                {"sub_category_id": 10, "category_id": 1, "name": "Peripherals"},
                {"sub_category_id": 11, "category_id": 1, "name": "Laptop & Desktop"},
                {"sub_category_id": 30, "category_id": 3, "name": "Communication & Meetings (Zoom, Webex, etc.)"},
                {"sub_category_id": 50, "category_id": 5, "name": "Expense & Billing"},
            ],
            "items": [
                {"item_id": 100, "sub_category_id": 10, "name": "Webcam Not Working"},
                {"item_id": 101, "sub_category_id": 11, "name": "Slow performance"},
                {"item_id": 300, "sub_category_id": 30, "name": "Cannot join meeting"},
                {"item_id": 500, "sub_category_id": 50, "name": "Reimbursement"},
            ],
            "form_state": {
                "title": "Webcam Not Working",
                "desc": "The webcam is not working properly.",
                "cat": "Hardware & Devices",
                "sub": "Peripherals",
                "item": "Webcam Not Working",
                "priority": "High",
            },
        }

        # 1. Relevant category preserves matching subcategory & item and original title/priority/desc
        fake_hw = {
            "reply": "Updated",
            "needs_more_info": False,
            "has_sufficient_data": True,
            "referenced_ticket_ids": [],
            "follow_up_questions": [],
            "draft_patch": {
                "title": "Changed title by mistake",
                "description": "Short",
                "priority": "Low",
                "category_id": 1,
                "category_name": "Hardware & Devices",
                "sub_category_id": 11,
                "sub_category_name": "Laptop & Desktop",
                "item_id": 101,
                "item_name": "Slow performance",
            },
        }
        with patch("services.chat_service.generate_json_chat", new=AsyncMock(return_value=fake_hw)):
            res_hw = asyncio.run(
                generate_chat_reply(
                    ChatRequest(
                        role="Admin",
                        page="new_ticket",
                        message="Change category to Hardware & Devices",
                        conversation_history=[],
                        context_data=ctx,
                    )
                )
            )
        self.assertFalse(res_hw.needs_more_info)
        self.assertEqual(res_hw.draft_patch.category_name, "Hardware & Devices")
        self.assertEqual(res_hw.draft_patch.sub_category_name, "Peripherals")
        self.assertEqual(res_hw.draft_patch.item_name, "Webcam Not Working")
        self.assertEqual(res_hw.draft_patch.title, "Webcam Not Working")
        self.assertEqual(res_hw.draft_patch.priority, "High")

        # 2. Software & Applications when description lacks software info asks confirmation
        fake_sw = {
            "reply": "Updated",
            "needs_more_info": False,
            "has_sufficient_data": True,
            "referenced_ticket_ids": [],
            "follow_up_questions": [],
            "draft_patch": {
                "title": "Webcam Not Working",
                "description": "The webcam is not working properly.",
                "priority": "High",
                "category_id": 3,
                "category_name": "Software & Applications",
                "sub_category_id": 30,
                "sub_category_name": "Communication & Meetings (Zoom, Webex, etc.)",
                "item_id": 300,
                "item_name": "Cannot join meeting",
            },
        }
        with patch("services.chat_service.generate_json_chat", new=AsyncMock(return_value=fake_sw)):
            res_sw_no_ev = asyncio.run(
                generate_chat_reply(
                    ChatRequest(
                        role="Admin",
                        page="new_ticket",
                        message="Change category to Software & Applications",
                        conversation_history=[],
                        context_data=ctx,
                    )
                )
            )
        self.assertTrue(res_sw_no_ev.needs_more_info)
        self.assertIsNone(res_sw_no_ev.draft_patch)
        self.assertIn("software", res_sw_no_ev.reply.lower())

        # 3. Software & Applications when description indicates Zoom problem applies best subcategory/item
        sw_ctx = {
            **ctx,
            "form_state": {
                **ctx["form_state"],
                "desc": "Webcam fails when trying to join Zoom meetings.",
            },
        }
        with patch("services.chat_service.generate_json_chat", new=AsyncMock(return_value=fake_sw)):
            res_sw_ok = asyncio.run(
                generate_chat_reply(
                    ChatRequest(
                        role="Admin",
                        page="new_ticket",
                        message="Change category to Software & Applications",
                        conversation_history=[],
                        context_data=sw_ctx,
                    )
                )
            )
        self.assertFalse(res_sw_ok.needs_more_info)
        self.assertEqual(res_sw_ok.draft_patch.category_name, "Software & Applications")
        self.assertEqual(res_sw_ok.draft_patch.sub_category_name, "Communication & Meetings (Zoom, Webex, etc.)")
        self.assertEqual(res_sw_ok.draft_patch.item_name, "Cannot join meeting")
        self.assertEqual(res_sw_ok.draft_patch.priority, "High")

        # 4. Keep existing vs confirm switch for Finance
        with patch(
            "services.chat_service.generate_json_chat",
            new=AsyncMock(side_effect=OllamaUnavailableError("timeout")),
        ):
            res_fin_prompt = asyncio.run(
                generate_chat_reply(
                    ChatRequest(
                        role="Admin",
                        page="new_ticket",
                        message="Change category to Finance",
                        conversation_history=[],
                        context_data=ctx,
                    )
                )
            )
            self.assertTrue(res_fin_prompt.needs_more_info)
            self.assertIsNone(res_fin_prompt.draft_patch)

            res_keep = asyncio.run(
                generate_chat_reply(
                    ChatRequest(
                        role="Admin",
                        page="new_ticket",
                        message="Keep existing classification",
                        conversation_history=[{"role": "assistant", "content": res_fin_prompt.reply}],
                        context_data=ctx,
                    )
                )
            )
            self.assertFalse(res_keep.needs_more_info)
            self.assertEqual(res_keep.draft_patch.category_name, "Hardware & Devices")
            self.assertEqual(res_keep.draft_patch.item_name, "Webcam Not Working")

            res_confirm = asyncio.run(
                generate_chat_reply(
                    ChatRequest(
                        role="Admin",
                        page="new_ticket",
                        message="Yes, proceed",
                        conversation_history=[{"role": "assistant", "content": res_fin_prompt.reply}],
                        context_data=ctx,
                    )
                )
            )
            self.assertFalse(res_confirm.needs_more_info)
            self.assertEqual(res_confirm.draft_patch.category_name, "Finance")
            self.assertEqual(res_confirm.draft_patch.title, "Webcam Not Working")
            self.assertEqual(res_confirm.draft_patch.priority, "High")

        # 5. Sufficient facts in history expand description directly without asking again
        rich_hist = [
            {"role": "user", "content": "Create a ticket for webcam not working"},
            {"role": "user", "content": "Started yesterday after Windows update and only fails in Zoom calls"},
        ]
        with patch(
            "services.chat_service.generate_json_chat",
            new=AsyncMock(side_effect=OllamaUnavailableError("timeout")),
        ):
            res_rich = asyncio.run(
                generate_chat_reply(
                    ChatRequest(
                        role="Admin",
                        page="new_ticket",
                        message="Make the description more detailed",
                        conversation_history=rich_hist,
                        context_data=ctx,
                    )
                )
            )
            self.assertFalse(res_rich.needs_more_info)
            self.assertIsNotNone(res_rich.draft_patch)
            self.assertIn("only fails in zoom calls", res_rich.draft_patch.description.lower())
            self.assertEqual(res_rich.draft_patch.priority, "High")

    def test_draft_retrieval_single_field_preservation_sub_item_relevance_and_employee_joining_date(self):
        import asyncio
        from unittest.mock import AsyncMock, patch
        from schemas.chat import ChatRequest
        from services.chat_service import (
            OllamaUnavailableError,
            _format_employees_reply_with_followups,
            generate_chat_reply,
        )

        catalog = [
            {
                "category_id": 1,
                "category": "Hardware & Devices",
                "sub_categories": [
                    {
                        "sub_category_id": 10,
                        "sub_category": "Peripherals",
                        "items": [
                            {"item_id": 100, "item": "Webcam Not Working"},
                            {"item_id": 101, "item": "Keyboard Issue"},
                        ],
                    },
                    {
                        "sub_category_id": 11,
                        "sub_category": "Laptop & Desktop",
                        "items": [{"item_id": 110, "item": "Battery Draining Fast"}],
                    },
                ],
            },
            {
                "category_id": 6,
                "category": "Office Facilities",
                "sub_categories": [
                    {
                        "sub_category_id": 60,
                        "sub_category": "Air Conditioning",
                        "items": [{"item_id": 600, "item": "AC Not Cooling"}],
                    }
                ],
            },
        ]
        ctx = {
            "scope": "new_ticket",
            "catalog": catalog,
            "categories": [
                {"category_id": 1, "name": "Hardware & Devices"},
                {"category_id": 6, "name": "Office Facilities"},
            ],
            "sub_categories": [
                {"sub_category_id": 10, "category_id": 1, "name": "Peripherals"},
                {"sub_category_id": 11, "category_id": 1, "name": "Laptop & Desktop"},
                {"sub_category_id": 60, "category_id": 6, "name": "Air Conditioning"},
            ],
            "items": [
                {"item_id": 100, "sub_category_id": 10, "name": "Webcam Not Working"},
                {"item_id": 101, "sub_category_id": 10, "name": "Keyboard Issue"},
                {"item_id": 110, "sub_category_id": 11, "name": "Battery Draining Fast"},
                {"item_id": 600, "sub_category_id": 60, "name": "AC Not Cooling"},
            ],
            "form_state": {
                "cat": "Hardware & Devices",
                "sub": "Peripherals",
                "item": "Webcam Not Working",
                "priority": "High",
                "title": "Webcam Not Working",
                "desc": "Built-in webcam shows a black screen in Zoom.",
            },
        }

        # 1. "Where is my draft?" retrieves existing draft after unrelated conversation turns
        with patch(
            "services.chat_service.generate_json_chat",
            new=AsyncMock(side_effect=OllamaUnavailableError("should not need ollama")),
        ):
            res_draft = asyncio.run(
                generate_chat_reply(
                    ChatRequest(
                        role="Admin",
                        page="all_dashboard",
                        message="Where is my draft?",
                        conversation_history=[
                            {"role": "user", "content": "Show all employees"},
                            {"role": "assistant", "content": "Which group would you like to view?"},
                        ],
                        context_data=ctx,
                    )
                )
            )
            self.assertFalse(res_draft.needs_more_info)
            self.assertIsNotNone(res_draft.draft_patch)
            self.assertEqual(res_draft.draft_patch.title, "Webcam Not Working")
            self.assertEqual(res_draft.draft_patch.priority, "High")
            self.assertEqual(res_draft.draft_patch.category_name, "Hardware & Devices")
            self.assertIn("current ticket draft", res_draft.reply.lower())

        # 2. Single-field updates (title, description, priority) preserve all untouched fields
        with patch(
            "services.chat_service.generate_json_chat",
            new=AsyncMock(side_effect=OllamaUnavailableError("fallback")),
        ):
            res_title = asyncio.run(
                generate_chat_reply(
                    ChatRequest(
                        role="Employee",
                        page="new_ticket",
                        message="Set title to Office webcam black screen",
                        conversation_history=[],
                        context_data=ctx,
                    )
                )
            )
            self.assertEqual(res_title.draft_patch.title, "Office webcam black screen")
            self.assertEqual(res_title.draft_patch.priority, "High")
            self.assertEqual(res_title.draft_patch.category_name, "Hardware & Devices")
            self.assertEqual(res_title.draft_patch.description, "Built-in webcam shows a black screen in Zoom.")

            res_desc = asyncio.run(
                generate_chat_reply(
                    ChatRequest(
                        role="Employee",
                        page="new_ticket",
                        message="Update description to External USB webcam fails to initialize on Windows 11.",
                        conversation_history=[],
                        context_data=ctx,
                    )
                )
            )
            self.assertEqual(
                res_desc.draft_patch.description,
                "External USB webcam fails to initialize on Windows 11.",
            )
            self.assertEqual(res_desc.draft_patch.title, "Webcam Not Working")
            self.assertEqual(res_desc.draft_patch.priority, "High")

            res_prio = asyncio.run(
                generate_chat_reply(
                    ChatRequest(
                        role="Employee",
                        page="new_ticket",
                        message="Change priority to Critical",
                        conversation_history=[],
                        context_data=ctx,
                    )
                )
            )
            self.assertEqual(res_prio.draft_patch.priority, "Critical")
            self.assertEqual(res_prio.draft_patch.title, "Webcam Not Working")
            self.assertEqual(res_prio.draft_patch.item_name, "Webcam Not Working")

        # 3. Unrelated subcategory/item change asks for confirmation instead of silently switching
        with patch(
            "services.chat_service.generate_json_chat",
            new=AsyncMock(side_effect=OllamaUnavailableError("fallback")),
        ):
            res_sub = asyncio.run(
                generate_chat_reply(
                    ChatRequest(
                        role="Admin",
                        page="new_ticket",
                        message="Change item to Battery Draining Fast",
                        conversation_history=[],
                        context_data=ctx,
                    )
                )
            )
            self.assertTrue(res_sub.needs_more_info)
            self.assertIsNone(res_sub.draft_patch)
            self.assertIn("are you sure you want to switch to", res_sub.reply.lower())
            self.assertIn("Battery Draining Fast", res_sub.reply)

        # 4. Employee joining date lookup returns accurate formatted created_at date
        emp_ctx = {
            "scope": "employees",
            "employees": [
                {
                    "employee_id": 7,
                    "name": "Alice Thomas",
                    "role": "Employee",
                    "department": "Engineering",
                    "email": "alice@example.com",
                    "active": True,
                    "created_at": "2026-03-14T09:30:00.000Z",
                    "ticket_count": 3,
                }
            ],
            "departments": ["Engineering"],
            "employees_summary": {"total_employees": 1},
        }
        join_reply, _ = _format_employees_reply_with_followups(emp_ctx, "When did Alice Thomas join?")
        self.assertIsNotNone(join_reply)
        self.assertIn("Alice Thomas", join_reply)
        self.assertIn("14-03-2026", join_reply)

        full_reply, _ = _format_employees_reply_with_followups(emp_ctx, "Full details for Alice Thomas")
        self.assertIsNotNone(full_reply)
        self.assertIn("14-03-2026", full_reply)

    def test_newline_preservation_catalog_subcategories_and_generic_new_ticket_guard(self):
        import asyncio
        from unittest.mock import patch
        from schemas.chat import ChatRequest
        from services.chat_service import (
            _format_catalog_reply_with_followups,
            _redact_unauthorized_ids,
            generate_chat_reply,
            stream_chat_reply,
        )

        # 1. _redact_unauthorized_ids must preserve single and double newlines
        md = "**Suggested Ticket Draft:**\n\n**Title:** Mouse Issue\n\n**Category:** Hardware & Devices\n- **Ticket ID:** TKT-1032"
        redacted = _redact_unauthorized_ids(md, {"TKT-1032"})
        self.assertIn("\n\n**Title:** Mouse Issue\n\n**Category:** Hardware & Devices", redacted)
        self.assertIn("\n- **Ticket ID:** TKT-1032", redacted)

        # 2. "show me sub categories for hardware and devices" matches DB "Hardware & Devices"
        cat_ctx = {
            "scope": "master_data",
            "catalog": [
                {
                    "category_id": 1,
                    "category": "Hardware & Devices",
                    "sub_categories": [
                        {"sub_category_id": 10, "sub_category": "Peripherals", "items": []},
                        {"sub_category_id": 11, "sub_category": "Laptop & Desktop", "items": []},
                    ],
                },
                {"category_id": 2, "category": "Finance", "sub_categories": []},
            ],
        }
        sub_reply, _ = _format_catalog_reply_with_followups(
            cat_ctx, "show me sub categories for hardware and devices", "master_data"
        )
        self.assertIsNotNone(sub_reply)
        self.assertIn("Existing Subcategories under Hardware & Devices", sub_reply)
        self.assertIn("- **Peripherals**", sub_reply)
        self.assertIn("- **Laptop & Desktop**", sub_reply)
        self.assertNotIn("Existing Categories", sub_reply)

        # 3. "suggest me subcategories for hardware and devices" renders exact DB subcategories first
        async def _fake_stream(*_args, **_kwargs):
            yield "- **Audio & Video Accessories**\n- **Docking Stations**"

        async def _run_suggest():
            done_data = None
            with patch("services.chat_service.stream_text_chat", side_effect=_fake_stream):
                async for ev in stream_chat_reply(
                    ChatRequest(
                        role="Admin",
                        page="master_data",
                        message="suggest me subcategories for hardware and devices",
                        conversation_history=[],
                        context_data=cat_ctx,
                    )
                ):
                    if ev.get("type") == "done":
                        done_data = ev.get("data")
            return done_data

        sug_done = asyncio.run(_run_suggest())
        self.assertIsNotNone(sug_done)
        self.assertIn("### Existing Subcategories for Hardware & Devices", sug_done["reply"])
        self.assertIn("- **Peripherals**", sug_done["reply"])
        self.assertIn("- **Laptop & Desktop**", sug_done["reply"])
        self.assertIn("### Suggested New Subcategories for Hardware & Devices", sug_done["reply"])
        self.assertIn("Audio & Video Accessories", sug_done["reply"])

        # 4. Generic "need to create new one" asks what issue to report instead of drafting a dummy ticket
        res_generic = asyncio.run(
            generate_chat_reply(
                ChatRequest(
                    role="Employee",
                    page="new_ticket",
                    message="need to create new one",
                    conversation_history=[],
                    context_data={"scope": "new_ticket", "catalog": cat_ctx["catalog"]},
                )
            )
        )
        self.assertTrue(res_generic.needs_more_info)
        self.assertIsNone(res_generic.draft_patch)
        self.assertIn("what issue", res_generic.reply.lower())

    def test_ok_keep_category_precedence_draft_formatting_and_ticket_summary(self):
        import asyncio
        from schemas.chat import ChatRequest
        from services.chat_service import (
            _build_draft_reply_from_fields,
            _normalize_markdown_blocks,
            generate_chat_reply,
            stream_chat_reply,
        )

        # 1. Draft formatting preserves \n\n between all fields and does NOT turn Priority into a bullet
        raw_draft = _build_draft_reply_from_fields(
            "Slow Wi-Fi Speed",
            "Network & Connectivity",
            "Wi-Fi",
            "Slow speed",
            "Medium",
            "Experiencing slow Wi-Fi speed.",
        )
        norm_draft = _normalize_markdown_blocks(raw_draft)
        self.assertIn("**Suggested Ticket Draft**\n\n**Title:** Slow Wi-Fi Speed", norm_draft)
        self.assertIn("**Category:** Network & Connectivity\n\n**Subcategory:** Wi-Fi\n\n**Item:** Slow speed", norm_draft)
        self.assertIn("\n\n**Priority:** Medium\n\n**Description:** Experiencing slow Wi-Fi speed.", norm_draft)
        self.assertNotIn("- **Priority:**", norm_draft)

        # 2. "ok keep hardware only" and "ok keep existing" must NOT switch to Finance
        catalog = [
            {
                "category_id": 1,
                "category": "Hardware & Devices",
                "sub_categories": [
                    {"sub_category_id": 10, "sub_category": "Laptop & Desktop", "items": [{"item_id": 100, "item": "Slow performance"}]}
                ],
            },
            {
                "category_id": 2,
                "category": "Network & Connectivity",
                "sub_categories": [
                    {"sub_category_id": 20, "sub_category": "Wi-Fi", "items": [{"item_id": 200, "item": "Slow speed"}]}
                ],
            },
            {
                "category_id": 3,
                "category": "Finance",
                "sub_categories": [
                    {"sub_category_id": 30, "sub_category": "Expense & Billing", "items": [{"item_id": 300, "item": "Travel expense claim"}]}
                ],
            },
        ]
        prev_prompt = (
            "**Finance** is unrelated and not suitable for this issue.\n\n"
            "For **Slow Wi-Fi Speed**, the recommended classification is **Network & Connectivity → Wi-Fi → Slow speed**.\n\n"
            "Are you sure you want to switch to **Finance → Expense & Billing → Travel expense claim**, "
            "or should I keep **Network & Connectivity → Wi-Fi → Slow speed**?"
        )
        base_ctx = {
            "scope": "new_ticket",
            "catalog": catalog,
            "categories": [
                {"category_id": 1, "name": "Hardware & Devices"},
                {"category_id": 2, "name": "Network & Connectivity"},
                {"category_id": 3, "name": "Finance"},
            ],
            "sub_categories": [
                {"sub_category_id": 10, "category_id": 1, "name": "Laptop & Desktop"},
                {"sub_category_id": 20, "category_id": 2, "name": "Wi-Fi"},
                {"sub_category_id": 30, "category_id": 3, "name": "Expense & Billing"},
            ],
            "items": [
                {"item_id": 100, "sub_category_id": 10, "name": "Slow performance"},
                {"item_id": 200, "sub_category_id": 20, "name": "Slow speed"},
                {"item_id": 300, "sub_category_id": 30, "name": "Travel expense claim"},
            ],
            "form_state": {
                "cat": "Network & Connectivity",
                "sub": "Wi-Fi",
                "item": "Slow speed",
                "priority": "Medium",
                "title": "Slow Wi-Fi Speed",
                "desc": "Experiencing slow Wi-Fi speed.",
            },
        }
        res_keep_hw = asyncio.run(
            generate_chat_reply(
                ChatRequest(
                    role="Admin",
                    page="all_dashboard",
                    message="ok keep hardware only",
                    conversation_history=[{"role": "assistant", "content": prev_prompt}],
                    context_data=base_ctx,
                )
            )
        )
        self.assertFalse(res_keep_hw.needs_more_info)
        self.assertIsNotNone(res_keep_hw.draft_patch)
        self.assertEqual(res_keep_hw.draft_patch.category_name, "Hardware & Devices")
        self.assertNotEqual(res_keep_hw.draft_patch.category_name, "Finance")

        res_keep_existing = asyncio.run(
            generate_chat_reply(
                ChatRequest(
                    role="Admin",
                    page="all_dashboard",
                    message="ok keep existing",
                    conversation_history=[{"role": "assistant", "content": prev_prompt}],
                    context_data=base_ctx,
                )
            )
        )
        self.assertFalse(res_keep_existing.needs_more_info)
        self.assertIsNotNone(res_keep_existing.draft_patch)
        self.assertEqual(res_keep_existing.draft_patch.category_name, "Network & Connectivity")

        # 3. "summary of ticket 1031" uses deterministic compact ticket summary formatting
        async def _run_summary():
            done_data = None
            async for ev in stream_chat_reply(
                ChatRequest(
                    role="Admin",
                    page="all_dashboard",
                    message="summary of ticket 1031",
                    conversation_history=[],
                    context_data={
                        "scope": "ticket_detail",
                        "ticket": {
                            "id": "TKT-1031",
                            "title": "Outlook not opening",
                            "description": "Outlook crashes on launch.",
                            "status": "Resolved",
                            "priority": "Medium",
                            "requester": "Sarah Chen",
                            "assignee_name": "David Kim",
                            "stage_wait_duration": "0m",
                        },
                    },
                )
            ):
                if ev.get("type") == "done":
                    done_data = ev.get("data")
            return done_data

        sum_done = asyncio.run(_run_summary())
        self.assertIsNotNone(sum_done)
        self.assertIn("**Ticket Summary: TKT-1031**", sum_done["reply"])
        self.assertIn("\n- **Current Status:** Resolved\n- **Priority:** Medium", sum_done["reply"])

        # 4. Single-newline LLM bold field lines become clean paragraph breaks without stray bullets on non-insight responses
        llm_ticket_text = (
            "**Ticket ID:** TKT-1020\n"
            "**Title:** Wi-Fi keeps disconnecting\n"
            "**Priority:** Medium\n"
            "**Status:** Open\n"
            "**Requester:** Meera Nair\n"
            "**Assigned support person:** Unassigned\n"
            "**Created date:** 17-11-2026\n"
            "**Stage Wait Duration:** 20d 23h 50m\n"
            "**Total Age Duration:** 21d 6h 27m"
        )
        norm_llm = _normalize_markdown_blocks(llm_ticket_text)
        self.assertNotIn("- **Ticket ID:**", norm_llm)
        self.assertNotIn("- **Priority:**", norm_llm)
        self.assertIn("**Assigned support person:** Unassigned\n\n**Created date:** 17-11-2026", norm_llm)
        self.assertIn("**Stage Wait Duration:** 20d 23h 50m\n\n**Total Age Duration:** 21d 6h 27m", norm_llm)

        # 5. "summarize the ticket 1020" (with "the") routes to deterministic compact ticket summary
        async def _run_summary_with_the():
            done_data = None
            async for ev in stream_chat_reply(
                ChatRequest(
                    role="Admin",
                    page="all_dashboard",
                    message="summarize the ticket 1020",
                    conversation_history=[],
                    context_data={
                        "scope": "ticket_detail",
                        "ticket": {
                            "id": "TKT-1020",
                            "title": "Wi-Fi keeps disconnecting",
                            "status": "Open",
                            "priority": "Medium",
                            "requester": "Meera Nair",
                        },
                    },
                )
            ):
                if ev.get("type") == "done":
                    done_data = ev.get("data")
            return done_data

        sum_the = asyncio.run(_run_summary_with_the())
        self.assertIsNotNone(sum_the)
        self.assertIn("**Ticket Summary: TKT-1020**", sum_the["reply"])
        self.assertIn("\n- **Current Status:** Open\n- **Priority:** Medium", sum_the["reply"])

        # 6. "show me employees" asks clarification first, then displays n/2 + "Show remaining employees";
        #    and _compact_context_for_streaming preserves employees, departments, and flat master_data catalog
        from prompts.chat_templates import _compact_context_for_streaming
        from services.chat_service import _format_employees_reply_with_followups

        emp_ctx = {
            "scope": "employees",
            "employees": [
                {"employee_id": 1, "name": "Admin User", "role": "Admin", "department": "IT", "active": True},
                {"employee_id": 2, "name": "Alice", "role": "Employee", "department": "Engineering", "active": True},
                {"employee_id": 3, "name": "Bob", "role": "Employee", "department": "Finance", "active": True},
                {"employee_id": 4, "name": "Carol", "role": "Support Team", "department": "IT", "active": True},
            ],
            "departments": ["IT", "Engineering", "Finance"],
            "employees_summary": {"total_employees": 4},
        }
        clar_reply, clar_fups = _format_employees_reply_with_followups(emp_ctx, "show me employees")
        self.assertIsNotNone(clar_reply)
        self.assertIn("Which group would you like to view?", clar_reply)
        self.assertIn("All employees (all roles)", clar_fups)
        self.assertIn("Employee role employees", clar_fups)

        batch_reply, batch_fups = _format_employees_reply_with_followups(emp_ctx, "All employees (all roles)")
        # <= 10 employees: show all directly without n/2 pagination
        self.assertIn("**All Employees (All Roles) (4):**", batch_reply)
        self.assertNotIn("Show remaining employees", batch_fups)

        # > 10 employees: paginate n/2 first, then "Show remaining employees" shows the rest even after Markdown normalization
        large_emp_ctx = {
            "scope": "employees",
            "employees": [
                {"employee_id": i, "name": f"Employee {i}", "role": "Employee", "department": "IT", "active": True}
                for i in range(1, 13)
            ],
            "departments": ["IT"],
            "employees_summary": {"total_employees": 12},
        }
        p1_reply, p1_fups = _format_employees_reply_with_followups(large_emp_ctx, "All employees (all roles)")
        self.assertIn("1–6", p1_reply)
        self.assertIn("**6** remaining", p1_reply)
        self.assertIn("Show remaining employees", p1_fups)

        from services.chat_service import _normalize_markdown_blocks
        norm_p1 = _normalize_markdown_blocks(p1_reply)
        p2_reply, p2_fups = _format_employees_reply_with_followups(
            large_emp_ctx,
            "Show remaining employees",
            conversation_history=[
                {"role": "user", "content": "All employees (all roles)"},
                {"role": "assistant", "content": norm_p1},
            ],
        )
        self.assertIn("Employee 7", p2_reply)
        self.assertIn("Employee 12", p2_reply)
        self.assertNotIn("already been shown", p2_reply)

        compacted_emp = _compact_context_for_streaming(emp_ctx)
        self.assertEqual(len(compacted_emp.get("employees") or []), 4)
        self.assertEqual(compacted_emp.get("departments"), ["IT", "Engineering", "Finance"])

        flat_md_ctx = {
            "scope": "master_data",
            "categories": [{"category_id": 1, "name": "Hardware & Devices"}],
            "sub_categories": [{"sub_category_id": 10, "category_id": 1, "name": "Peripherals"}],
            "items": [{"item_id": 100, "sub_category_id": 10, "name": "Mouse Issue"}],
        }
        compacted_md = _compact_context_for_streaming(flat_md_ctx)
        self.assertTrue(compacted_md.get("catalog"))
        self.assertEqual(compacted_md["catalog"][0]["name"], "Hardware & Devices")

        # 7. _ensure_follow_up_questions still returns relevant suggestions even after "Show all categories" was asked
        from services.chat_service import _ensure_follow_up_questions
        md_req = ChatRequest(
            role="Admin",
            page="master_data",
            message="Would you like suggestions for new subcategories under Finance?",
            conversation_history=[{"role": "user", "content": "Show all categories"}],
            context_data={
                "scope": "master_data",
                "catalog": [
                    {"category_id": 1, "category": "Finance", "sub_categories": []},
                    {"category_id": 2, "category": "Hardware & Devices", "sub_categories": []},
                ],
            },
        )
        fups_md = _ensure_follow_up_questions(["Show all categories"], md_req, "master_data")
        self.assertTrue(len(fups_md) >= 1)
        self.assertIn("Show subcategories for Hardware & Devices", fups_md)


if __name__ == "__main__":
    unittest.main()
