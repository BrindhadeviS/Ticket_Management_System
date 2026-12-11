import asyncio
import unittest
from schemas.chat import ChatMessage, ChatRequest
from services.chat_service import (
    _detect_aggregate_query,
    _format_approval_trends_reply,
    _format_catalog_reply,
    _format_longest_waiting_reply,
    _format_specific_ticket_field_reply,
    _validate_draft_patch,
    stream_chat_reply,
)


async def _collect_stream(payload: ChatRequest) -> tuple[str, dict]:
    chunks: list[str] = []
    done_data: dict = {}
    async for ev in stream_chat_reply(payload):
        if ev.get("type") == "delta":
            chunks.append(ev.get("content", ""))
        elif ev.get("type") == "done":
            done_data = ev.get("data") or {}
    return "".join(chunks), done_data


class TestAskAIIssues1To46(unittest.TestCase):
    def test_issue_43_employee_ticket_count_ranking(self):
        payload = ChatRequest(
            role="Admin",
            page="all_dashboard",
            message="Which employees have created the most tickets?",
            context_data={
                "scope": "all_dashboard",
                "metrics": {
                    "total_tickets": 13,
                    "active_tickets": 7,
                    "by_creator": {"Alice": 6, "Bob": 4, "Charlie": 3},
                },
                "matching_tickets": [],
            },
        )
        _, done = asyncio.run(_collect_stream(payload))
        reply = done.get("reply", "")
        self.assertIn("**Alice**", reply)
        self.assertIn("6 tickets", reply)
        self.assertIn("**Bob**: 4 tickets", reply)
        self.assertFalse(done.get("is_ticket_list"))

    def test_issue_44_longest_waiting_approval_only_pending_approval(self):
        payload = ChatRequest(
            role="Approver",
            page="all_dashboard",
            message="Which tickets are waiting for approval the longest?",
            context_data={
                "scope": "all_dashboard",
                "metrics": {"total_tickets": 2, "active_tickets": 2},
                "active_filters": {"statuses": ["Pending Approval"]},
                "longest_waiting_ticket": {
                    "id": "TKT-1002",
                    "title": "VPN access",
                    "status": "Pending Approval",
                    "stage_wait_duration": "3d 2h 0m",
                },
                "longest_waiting_tickets": [
                    {
                        "id": "TKT-1002",
                        "title": "VPN access",
                        "status": "Pending Approval",
                        "stage_wait_duration": "3d 2h 0m",
                    },
                    {
                        "id": "TKT-1005",
                        "title": "Laptop upgrade",
                        "status": "Pending Approval",
                        "stage_wait_duration": "1d 4h 0m",
                    },
                ],
                "matching_tickets": [],
            },
        )
        _, done = asyncio.run(_collect_stream(payload))
        reply = done.get("reply", "")
        self.assertIn("Longest-Waiting Pending Approval Tickets", reply)
        self.assertIn("TKT-1002", reply)
        self.assertIn("TKT-1005", reply)
        self.assertLess(reply.index("TKT-1002"), reply.index("TKT-1005"))

    def test_issue_44_longest_waiting_approval_empty_state(self):
        reply = _format_longest_waiting_reply(
            None,
            tickets=[],
            message="Which tickets are waiting for approval the longest?",
            active_filters={"statuses": ["Pending Approval"]},
        )
        self.assertEqual(
            reply,
            "There are no Pending Approval tickets waiting in your authorized view.",
        )

    def test_issue_45_critical_priority_does_not_inherit_employee_aggregation(self):
        history = [
            ChatMessage(role="user", content="Which employees have created the most tickets?"),
            ChatMessage(role="assistant", content="**Alice** has the most matching tickets (**6 tickets**)."),
        ]
        self.assertIsNone(_detect_aggregate_query("Show Critical priority tickets.", history))

        payload = ChatRequest(
            role="Admin",
            page="all_dashboard",
            message="Show Critical priority tickets.",
            conversation_history=history,
            context_data={
                "scope": "all_dashboard",
                "metrics": {
                    "total_tickets": 2,
                    "active_tickets": 2,
                    "by_creator": {"Alice": 6, "Bob": 4},
                },
                "active_filters": {"priorities": ["Critical"]},
                "filtered_count": 2,
                "matching_tickets": [
                    {"id": "TKT-1010", "title": "Prod DB down", "status": "Open"},
                    {"id": "TKT-1011", "title": "Auth outage", "status": "In Progress"},
                ],
            },
        )
        _, done = asyncio.run(_collect_stream(payload))
        reply = done.get("reply", "")
        self.assertTrue(done.get("is_ticket_list"))
        self.assertIn("TKT-1010", reply)
        self.assertIn("TKT-1011", reply)
        self.assertNotIn("Alice", reply)

    def test_issue_46_approval_trends_returns_approval_stats_not_ticket_list(self):
        payload = ChatRequest(
            role="Admin",
            page="all_dashboard",
            message="Show approval trends.",
            context_data={
                "scope": "all_dashboard",
                "metrics": {"total_tickets": 10, "active_tickets": 4},
                "approval_summary": {
                    "total_tickets": 10,
                    "pending_approval_count": 2,
                    "approved_count": 6,
                    "rejected_count": 2,
                    "approval_rate_pct": 75.0,
                    "by_actual_approver": {"Priya": 6},
                    "by_rejector": {"Priya": 2},
                    "pending_by_department": {"Finance": 2},
                    "rejection_reasons": {"Missing budget approval": 2},
                    "longest_pending_approval": {
                        "id": "TKT-1009",
                        "title": "Monitor request",
                        "status": "Pending Approval",
                        "stage_wait_duration": "2d 0h 0m",
                    },
                },
                "matching_tickets": [
                    {"id": "TKT-1001", "title": "Unrelated", "status": "Open"},
                ],
            },
        )
        _, done = asyncio.run(_collect_stream(payload))
        reply = done.get("reply", "")
        self.assertFalse(done.get("is_ticket_list"))
        self.assertIn("Approval Trends (All Tickets)", reply)
        self.assertIn("**Pending Approval:** 2", reply)
        self.assertIn("**Approved:** 6", reply)
        self.assertIn("**Rejected:** 2", reply)
        self.assertIn("75.0%", reply)
        self.assertIn("Missing budget approval", reply)
        self.assertNotIn("TKT-1001", reply)

    def test_approval_trends_empty_state(self):
        reply = _format_approval_trends_reply(
            {
                "pending_approval_count": 0,
                "approved_count": 0,
                "rejected_count": 0,
            },
            "my_dashboard",
        )
        self.assertEqual(reply, "No approval or rejection activity was found in **My Tickets**.")

    def test_ticket_detail_requester_and_unassigned_support(self):
        ticket = {
            "id": "TKT-1020",
            "status": "Open",
            "priority": "High",
            "requester": "Deepa",
            "assignee_name": None,
            "approver_name": "Priya",
            "clarifications": [{"byName": "Priya", "message": "Which model?"}],
        }
        req_reply = _format_specific_ticket_field_reply(ticket, "Who is the requester?")
        self.assertIn("**Requester:** Deepa", req_reply)
        self.assertNotIn("Ticket Owner", req_reply)

        asg_reply = _format_specific_ticket_field_reply(ticket, "Who is assigned to this ticket?")
        self.assertIn("**Assigned Support:** Unassigned", asg_reply)

        clar_reply = _format_specific_ticket_field_reply(ticket, "Summarize the clarifications for TKT-1020")
        self.assertIn("**Priya:** Which model?", clar_reply)

    def test_new_ticket_priority_only_followup_patch_preserved(self):
        patch = _validate_draft_patch(
            {"priority": "Critical"},
            {"categories": [], "sub_categories": [], "items": []},
        )
        self.assertIsNotNone(patch)
        self.assertEqual(patch.priority, "Critical")

    def test_master_data_department_creation_rejected_cleanly(self):
        reply = _format_catalog_reply({}, "Create a new department", "master_data")
        self.assertIsNotNone(reply)
        self.assertIn("Categories", reply)
        self.assertIn("Department creation or modification is not supported", reply)

    def test_pagination_and_continuous_followups_for_tickets_employees_notifications(self):
        import asyncio
        from schemas.chat import ChatMessage, ChatRequest
        from services.chat_service import _ensure_follow_up_questions, stream_chat_reply

        async def _collect_done(payload: ChatRequest):
            done_data = None
            async for ev in stream_chat_reply(payload):
                if ev.get("type") == "done":
                    done_data = ev.get("data")
            return done_data

        # 1. Tickets: remaining_count > 0 -> "Show remaining tickets", even on page 2
        tickets_page2 = ChatRequest(
            role="Admin",
            page="all_dashboard",
            message="Show remaining tickets",
            conversation_history=[
                ChatMessage(role="user", content="Show all tickets"),
                ChatMessage(role="user", content="Show remaining tickets"),
            ],
            context_data={
                "scope": "all_dashboard",
                "is_remaining_batch": True,
                "filtered_count": 25,
                "page_offset": 10,
                "remaining_count": 5,
                "metrics": {"total_tickets": 25, "active_tickets": 10, "by_priority": {"High": 5, "Low": 5}, "by_status": {}},
                "matching_tickets": [{"id": f"TKT-{i}", "title": f"Issue {i}", "status": "Open"} for i in range(11, 21)],
            },
        )
        done_p2 = asyncio.run(_collect_done(tickets_page2))
        self.assertEqual(done_p2["follow_up_questions"], ["Show remaining tickets"])

        # 2. Tickets: remaining_count == 0 AND all grounded suggestions already asked -> still returns non-empty alternatives
        all_asked_history = [
            ChatMessage(role="user", content="Which tickets are currently active?"),
            ChatMessage(role="user", content="Which tickets have high priority?"),
            ChatMessage(role="user", content="Which tickets need clarification?"),
            ChatMessage(role="user", content="What is the count for each priority level?"),
            ChatMessage(role="user", content="Show pending approval tickets"),
            ChatMessage(role="user", content="Summarize all ticket activity"),
            ChatMessage(role="user", content="Which tickets need attention?"),
            ChatMessage(role="user", content="Show ticket breakdown by priority"),
        ]
        tickets_final = ChatRequest(
            role="Admin",
            page="all_dashboard",
            message="Show remaining tickets",
            conversation_history=all_asked_history,
            context_data={
                "scope": "all_dashboard",
                "is_remaining_batch": True,
                "filtered_count": 25,
                "page_offset": 20,
                "remaining_count": 0,
                "metrics": {"total_tickets": 25, "active_tickets": 10, "by_priority": {"High": 5, "Low": 5}, "by_status": {}},
                "matching_tickets": [{"id": f"TKT-{i}", "title": f"Issue {i}", "status": "Open"} for i in range(21, 26)],
            },
        )
        done_final = asyncio.run(_collect_done(tickets_final))
        self.assertTrue(len(done_final["follow_up_questions"]) > 0)
        self.assertNotIn("Show remaining tickets", done_final["follow_up_questions"])

        # 3. Notifications: page 2 with remaining > 0 keeps "Show remaining notifications"; final page suggests alternatives
        notif_p2 = ChatRequest(
            role="Admin",
            page="notifications",
            message="Show remaining notifications",
            conversation_history=[ChatMessage(role="user", content="Show all notifications")],
            context_data={
                "scope": "notifications",
                "notifications_summary": {
                    "filter_mode": "all",
                    "total_matching": 25,
                    "page_offset": 10,
                    "remaining_count": 5,
                    "notifications": [{"ticket_id": f"TKT-{i}", "title": "Update", "message": "Msg", "is_read": False} for i in range(10)],
                },
            },
        )
        done_np2 = asyncio.run(_collect_done(notif_p2))
        self.assertEqual(done_np2["follow_up_questions"], ["Show remaining notifications"])

        notif_final = ChatRequest(
            role="Admin",
            page="notifications",
            message="Show remaining notifications",
            conversation_history=[
                ChatMessage(role="user", content="Show all notifications"),
                ChatMessage(role="user", content="Show my unread notifications"),
                ChatMessage(role="user", content="Show my latest notification"),
                ChatMessage(role="user", content="Summarize my ticket activity"),
            ],
            context_data={
                "scope": "notifications",
                "notifications_summary": {
                    "filter_mode": "all",
                    "total_matching": 15,
                    "page_offset": 10,
                    "remaining_count": 0,
                    "notifications": [{"ticket_id": f"TKT-{i}", "title": "Update", "message": "Msg", "is_read": False} for i in range(5)],
                },
            },
        )
        done_nf = asyncio.run(_collect_done(notif_final))
        self.assertTrue(len(done_nf["follow_up_questions"]) > 0)
        self.assertNotIn("Show remaining notifications", done_nf["follow_up_questions"])

        # 4. Employees: pagination prompt preserved on page 2 when remaining > 0
        emp_followups = _ensure_follow_up_questions(
            ["Show remaining employees"],
            ChatRequest(
                role="Admin",
                page="employees",
                message="Show remaining employees",
                conversation_history=[ChatMessage(role="user", content="Show remaining employees")],
                context_data={"scope": "employees"},
            ),
            "employees",
        )
        self.assertEqual(emp_followups, ["Show remaining employees"])

    def test_unrelated_subcategory_and_item_change_asks_confirmation(self):
        from schemas.chat import ChatMessage, ChatRequest, TicketDraftPatch
        from services.chat_service import _check_unrelated_classification_change

        catalog = [
            {
                "category": "Hardware & Devices",
                "sub_categories": [
                    {"sub_category": "Peripherals", "items": ["Keyboard / Mouse", "Monitor", "Webcam"]},
                    {"sub_category": "Laptops & Desktops", "items": ["Laptop"]},
                ],
            },
            {
                "category": "Finance",
                "sub_categories": [
                    {"sub_category": "Expense & Billing", "items": ["Travel expense claim"]},
                ],
            },
        ]
        base_patch = TicketDraftPatch(
            category_name="Hardware & Devices",
            sub_category_name="Peripherals",
            item_name="Keyboard / Mouse",
            priority="Medium",
            title="Request for Keyboard",
            description="Need a new keyboard for my workstation peripherals.",
        )
        base_ctx = {
            "scope": "new_ticket",
            "catalog": catalog,
            "form_state": {
                "cat": "Hardware & Devices",
                "sub": "Peripherals",
                "item": "Keyboard / Mouse",
                "priority": "Medium",
                "title": "Request for Keyboard",
                "desc": "Need a new keyboard for my workstation peripherals.",
            },
        }

        # 1. "change sub category to Expense & Billing" (with space) -> asks confirmation
        req_sub = ChatRequest(
            role="Employee",
            page="new_ticket",
            message="change sub category to Expense & Billing",
            conversation_history=[ChatMessage(role="user", content="Create a ticket for keyboard")],
            context_data=base_ctx,
        )
        reply_sub, patch_sub, needs_sub = _check_unrelated_classification_change(req_sub, base_patch)
        self.assertIsNotNone(reply_sub)
        self.assertTrue(needs_sub)
        self.assertIsNone(patch_sub)
        self.assertIn("Are you sure you want to switch to **Finance → Expense & Billing → Travel expense claim**", reply_sub)
        self.assertIn("Hardware & Devices → Peripherals → Keyboard / Mouse", reply_sub)

        # 2. "change item to Monitor please" (same subcategory, unrelated item, with filler word) -> asks confirmation
        req_item = ChatRequest(
            role="Employee",
            page="new_ticket",
            message="change item to Monitor please",
            conversation_history=[ChatMessage(role="user", content="Create a ticket for keyboard")],
            context_data=base_ctx,
        )
        reply_item, patch_item, needs_item = _check_unrelated_classification_change(req_item, base_patch)
        self.assertIsNotNone(reply_item)
        self.assertTrue(needs_item)
        self.assertIsNone(patch_item)
        self.assertIn("Are you sure you want to switch to **Hardware & Devices → Peripherals → Monitor**", reply_item)

        # 3. "change item to Travel expense claim" (cross-category item) -> asks confirmation
        req_cross_item = ChatRequest(
            role="Employee",
            page="new_ticket",
            message="change item to Travel expense claim",
            conversation_history=[ChatMessage(role="user", content="Create a ticket for keyboard")],
            context_data=base_ctx,
        )
        reply_ci, patch_ci, needs_ci = _check_unrelated_classification_change(req_cross_item, base_patch)
        self.assertIsNotNone(reply_ci)
        self.assertTrue(needs_ci)
        self.assertIsNone(patch_ci)
        self.assertIn("Are you sure you want to switch to **Finance → Expense & Billing → Travel expense claim**", reply_ci)

        # 4. Replying "keep wifi only" after mismatch prompt keeps existing draft
        wifi_catalog = [
            {
                "category": "Network & Connectivity",
                "sub_categories": [
                    {"sub_category": "Wi-Fi", "items": ["Slow speed"]},
                    {"sub_category": "VPN", "items": ["Cannot connect"]},
                ],
            }
        ]
        wifi_patch = TicketDraftPatch(
            category_name="Network & Connectivity",
            sub_category_name="Wi-Fi",
            item_name="Slow speed",
            priority="Medium",
            title="Slow Wi-Fi Speed Reported",
            description="Wi-Fi speed is very slow.",
        )
        req_keep_wifi = ChatRequest(
            role="Employee",
            page="new_ticket",
            message="keep wifi only",
            conversation_history=[
                ChatMessage(role="user", content="wifi slow"),
                ChatMessage(role="user", content="change sub category to VPN"),
                ChatMessage(
                    role="assistant",
                    content=(
                        "**Network & Connectivity → VPN → Cannot connect** does not match the current ticket title and description.\n\n"
                        "For **Slow Wi-Fi Speed Reported**, the recommended classification is **Network & Connectivity → Wi-Fi → Slow speed**.\n\n"
                        "Are you sure you want to switch to **Network & Connectivity → VPN → Cannot connect**, or should I keep **Network & Connectivity → Wi-Fi → Slow speed**?"
                    ),
                ),
            ],
            context_data={
                "scope": "new_ticket",
                "catalog": wifi_catalog,
                "form_state": {
                    "cat": "Network & Connectivity",
                    "sub": "Wi-Fi",
                    "item": "Slow speed",
                    "priority": "Medium",
                    "title": "Slow Wi-Fi Speed Reported",
                    "desc": "Wi-Fi speed is very slow.",
                },
            },
        )
        reply_kw, patch_kw, needs_kw = _check_unrelated_classification_change(req_keep_wifi, wifi_patch)
        self.assertIsNotNone(reply_kw)
        self.assertFalse(needs_kw)
        self.assertIsNotNone(patch_kw)
        self.assertIn("**Suggested Ticket Draft**", reply_kw)
        self.assertIn("Wi-Fi", reply_kw)
        self.assertIn("Slow speed", reply_kw)

    def test_combination_filters_for_tickets_and_employees(self):
        import asyncio
        from schemas.chat import ChatRequest
        from services.chat_service import _format_employees_reply_with_followups, stream_chat_reply

        async def _collect_done(payload: ChatRequest):
            done_data = None
            async for ev in stream_chat_reply(payload):
                if ev.get("type") == "done":
                    done_data = ev.get("data")
            return done_data

        # 1. Ticket combination filter: High priority + Hardware & Devices + Engineering
        ticket_combo = ChatRequest(
            role="Employee",
            page="my_dashboard",
            message="Show High priority Hardware & Devices tickets in Engineering",
            context_data={
                "scope": "my_dashboard",
                "active_filters": {
                    "priorities": ["High"],
                    "category": "Hardware & Devices",
                    "department": "Engineering",
                },
                "filtered_count": 1,
                "remaining_count": 0,
                "metrics": {"total_tickets": 1, "active_tickets": 1, "by_priority": {"High": 1}, "by_status": {"Open": 1}},
                "matching_tickets": [{"id": "TKT-2001", "title": "Laptop issue", "status": "Open"}],
            },
        )
        done_tc = asyncio.run(_collect_done(ticket_combo))
        self.assertIn("TKT-2001", done_tc["reply"])
        self.assertNotIn("I could not generate a response", done_tc["reply"])

        # 2. Employee combination filter: active + Support Team + Engineering
        emp_ctx = {
            "scope": "employees",
            "departments": ["Engineering", "Finance"],
            "employees": [
                {"name": "Alice", "role": "Support Team", "department": "Engineering", "is_active": True},
                {"name": "Bob", "role": "Support Team", "department": "Engineering", "is_active": False},
                {"name": "Carol", "role": "Support Team", "department": "Finance", "is_active": True},
            ],
        }
        emp_reply, _ = _format_employees_reply_with_followups(
            emp_ctx,
            "Show active Support Team employees in Engineering",
        )
        self.assertIsNotNone(emp_reply)
        self.assertIn("Alice", emp_reply)
        self.assertNotIn("Bob", emp_reply)
        self.assertNotIn("Carol", emp_reply)

        # 3. Employee exclusion filter: excluding Engineering
        emp_excl_reply, _ = _format_employees_reply_with_followups(
            emp_ctx,
            "Show employees excluding Engineering",
        )
        self.assertIsNotNone(emp_excl_reply)
        self.assertIn("Carol", emp_excl_reply)
        self.assertNotIn("Alice", emp_excl_reply)
        self.assertNotIn("Bob", emp_excl_reply)

    def test_workflow_draft_shorter_followup_detected_with_role_permissions(self):
        from services.chat_service import _detect_workflow_draft_type, _validate_workflow_draft_permission

        t_pending = {"id": "TKT-1077", "status": "Pending Approval", "title": "VPN issue"}
        t_open = {"id": "TKT-1078", "status": "Open", "title": "Laptop issue"}

        self.assertEqual(
            _detect_workflow_draft_type("Make this approval comment shorter for TKT-1077", "Approver", t_pending),
            "approval_comment",
        )
        self.assertEqual(
            _detect_workflow_draft_type("Make this rejection reason shorter for TKT-1077", "Approver", t_pending),
            "rejection_reason",
        )
        self.assertEqual(
            _detect_workflow_draft_type("Make this clarification request shorter for TKT-1077", "Approver", t_pending),
            "clarification_request",
        )
        self.assertEqual(
            _detect_workflow_draft_type("Make this internal / resolution note shorter for TKT-1078", "Support Team", t_open),
            "internal_note",
        )
        # Role permission still enforced
        self.assertIsNone(_validate_workflow_draft_permission("approval_comment", "Approver", t_pending))
        self.assertIsNotNone(_validate_workflow_draft_permission("approval_comment", "Employee", t_pending))

    def test_natural_question_comprehension_employees_and_tickets(self):
        from services.chat_service import (
            _BARE_ALL_TICKETS_LIST_RE,
            _format_employees_reply_with_followups,
            _is_safe_deterministic_count_question,
        )

        # Simulate real DB: 15 baseline seeded users on 2026-11-17 + 4 genuinely added later
        seeded = [
            {
                "employee_id": i + 1,
                "name": "Sarah Chen" if i == 0 else f"Seeded User {i + 1}",
                "role": "Approver" if i == 0 else "Employee",
                "department": "Finance" if i < 5 else "Engineering",
                "active": True,
                "created_at": "2026-11-17T08:00:00.000Z",
                "manager_name": "Admin" if i == 0 else ("Sarah Chen" if i in (1, 2) else "Arun Menon"),
                "ticket_count": i,
            }
            for i in range(15)
        ]
        added_later = [
            {"employee_id": 16, "name": "Suba", "role": "Employee", "department": "IT Infrastructure", "active": True, "created_at": "2026-11-18T10:00:00.000Z", "manager_name": "Arun Menon", "ticket_count": 1},
            {"employee_id": 17, "name": "Nithyadevi", "role": "Employee", "department": "IT Operations", "active": True, "created_at": "2026-11-18T11:00:00.000Z", "manager_name": "Arun Menon", "ticket_count": 0},
            {"employee_id": 18, "name": "Abinaya", "role": "Approver", "department": "IT Operations", "active": True, "created_at": "2026-11-23T09:00:00.000Z", "manager_name": "Admin", "ticket_count": 2},
            {"employee_id": 19, "name": "Nathiya", "role": "Employee", "department": "Finance", "active": True, "created_at": "2026-11-24T14:00:00.000Z", "manager_name": "Sarah Chen", "ticket_count": 4},
        ]
        ctx = {
            "scope": "employees",
            "departments": ["Finance", "Engineering", "IT Infrastructure", "IT Operations"],
            "employees_summary": {"total_employees": 19},
            "employees": seeded + added_later,
        }

        # 1. Both "show recently added employees" and "show employess added recently" return ONLY the 4 recent additions (never group prompt or all 19)
        r1, _ = _format_employees_reply_with_followups(ctx, "show recently added employees")
        r2, _ = _format_employees_reply_with_followups(ctx, "show employess added recently")
        for rep in (r1, r2):
            self.assertIsNotNone(rep)
            self.assertNotIn("Which group would you like to view?", rep)
            self.assertIn("Recently Added Employees (4)", rep)
            self.assertIn("Nathiya", rep)
            self.assertNotIn("Seeded User 2", rep)

        # 2. Direct reports ("Who reports to manager Sarah Chen?") lists direct reports, NOT Sarah's manager
        rep_direct, _ = _format_employees_reply_with_followups(ctx, "Who reports to manager Sarah Chen?")
        self.assertIsNotNone(rep_direct)
        self.assertIn("Employees Reporting to Sarah Chen", rep_direct)
        self.assertIn("Nathiya", rep_direct)
        self.assertNotIn("Sarah Chen's manager is", rep_direct)

        # 3. Filtered employee count ("How many employees are in Finance?") does not return total 19
        rep_cnt, _ = _format_employees_reply_with_followups(ctx, "How many employees are in Finance?")
        self.assertIsNotNone(rep_cnt)
        self.assertIn("**6**", rep_cnt)
        self.assertIn("**Finance**", rep_cnt)

        # 4. Complex analytical employee query defers to LLM (returns None) instead of dumping wrong partial-keyword list
        rep_complex, _ = _format_employees_reply_with_followups(
            ctx, "Show employees in Finance who created more than 2 tickets"
        )
        self.assertIsNone(rep_complex)

        # 5. Ticket count & list guards do not hijack analytical questions
        self.assertFalse(_is_safe_deterministic_count_question("How many tickets took longer than 3 days?", {}))
        self.assertTrue(_is_safe_deterministic_count_question("How many tickets are there?", {}))
        self.assertIsNotNone(_BARE_ALL_TICKETS_LIST_RE.match("Show all tickets"))
        self.assertIsNone(_BARE_ALL_TICKETS_LIST_RE.match("Which tickets were rejected after clarification?"))


if __name__ == "__main__":
    unittest.main()
