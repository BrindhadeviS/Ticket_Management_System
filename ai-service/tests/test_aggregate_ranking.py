import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

AI_SERVICE_DIR = Path(__file__).resolve().parents[1]
if str(AI_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(AI_SERVICE_DIR))

from schemas.chat import ChatMessage, ChatRequest
from services import chat_service


def _build_request(
    role: str,
    page: str,
    message: str,
    metrics: dict,
    matching: list[dict] | None = None,
    active_filters: dict | None = None,
    history: list[ChatMessage] | None = None,
) -> ChatRequest:
    tickets = matching if matching is not None else [
        {"id": "TKT-1001", "title": "VPN issue", "priority": "High", "status": "Open", "category": "Network"}
    ]
    return ChatRequest(
        role=role,
        page=page,
        message=message,
        conversation_history=history or [],
        context_data={
            "user_role": role,
            "metrics": metrics,
            "active_filters": active_filters or {},
            "filtered_count": len(tickets),
            "matching_tickets": tickets,
        },
    )


class AggregateRankingTests(unittest.IsolatedAsyncioTestCase):
    async def _run_chat(self, req: ChatRequest):
        with patch.object(chat_service, "generate_json_chat", new=AsyncMock(return_value={})):
            return await chat_service.generate_chat_reply(req)

    async def test_support_member_resolved_high_tickets_is_not_ticket_list(self):
        metrics = {
            "total_tickets": 4,
            "active_tickets": 0,
            "by_status": {"Resolved": 4},
            "by_priority": {"High": 4},
            "by_resolver": {"Sam Thomas": 3, "David Kim": 1},
            "by_support_member": {"David Kim": 4},
            "resolved_without_history": 0,
        }
        req = _build_request(
            "Admin",
            "all_dashboard",
            "Which support team member resolved high tickets?",
            metrics,
            active_filters={"priorities": ["High"], "statuses": ["Resolved"]},
        )
        res = await self._run_chat(req)
        self.assertFalse(res.is_ticket_list)
        self.assertEqual(res.referenced_ticket_ids, [])
        self.assertIn("**Sam Thomas**", res.reply)
        self.assertIn("3 tickets", res.reply)
        self.assertIn("- **David Kim**: 1 ticket", res.reply)

    async def test_resolver_never_assumes_assignee_when_history_missing(self):
        metrics = {
            "total_tickets": 2,
            "active_tickets": 0,
            "by_status": {"Resolved": 2},
            "by_resolver": {},
            "by_support_member": {"David Kim": 2},
            "resolved_without_history": 2,
        }
        req = _build_request(
            "Support Team",
            "all_dashboard",
            "Which support member resolved the most tickets?",
            metrics,
            active_filters={"statuses": ["Resolved"]},
        )
        res = await self._run_chat(req)
        self.assertFalse(res.is_ticket_list)
        self.assertNotIn("David Kim", res.reply)
        self.assertIn("resolution history is unavailable", res.reply.lower())

    async def test_combined_filter_department_most_high_priority(self):
        metrics = {
            "total_tickets": 6,
            "active_tickets": 6,
            "by_department": {"Finance": 4, "Engineering": 2},
        }
        req = _build_request(
            "Approver",
            "all_dashboard",
            "Which department has the most High-priority tickets?",
            metrics,
            active_filters={"priorities": ["High"]},
        )
        res = await self._run_chat(req)
        self.assertIn("**Finance**", res.reply)
        self.assertIn("4 tickets", res.reply)
        self.assertEqual(res.referenced_ticket_ids, [])

    async def test_employee_created_most_active_and_least_category(self):
        metrics = {
            "total_tickets": 5,
            "active_tickets": 5,
            "by_creator": {"James Wilson": 3, "Anita Rao": 2},
            "by_category": {"Hardware": 4, "Software": 1},
        }
        r_emp = await self._run_chat(
            _build_request(
                "Admin",
                "all_dashboard",
                "Which employee created the most active tickets?",
                metrics,
                active_filters={"statuses": ["Open", "In Progress"]},
            )
        )
        self.assertIn("**James Wilson**", r_emp.reply)
        self.assertIn("3 tickets", r_emp.reply)

        r_cat = await self._run_chat(
            _build_request(
                "Support Team",
                "my_dashboard",
                "Which category has the least Open tickets?",
                metrics,
                active_filters={"statuses": ["Open"]},
            )
        )
        self.assertIn("**Software**", r_cat.reply)
        self.assertIn("fewest", r_cat.reply)

    async def test_all_four_roles_and_other_dimensions(self):
        metrics = {
            "total_tickets": 4,
            "active_tickets": 2,
            "by_approver": {"Sarah Chen": 3, "Arun Menon": 1},
            "by_rejector": {"Sarah Chen": 2},
            "by_priority": {"High": 2, "Low": 2},
            "by_status": {"Open": 3, "Resolved": 1},
        }
        for role, page, msg, expected in [
            ("Employee", "my_dashboard", "Count by status", "Open: 3"),
            ("Approver", "my_dashboard", "Who rejected the most tickets?", "**Sarah Chen**"),
            ("Support Team", "all_dashboard", "Compare ticket counts by priority", "High: 2"),
            ("Admin", "all_dashboard", "Count by approver", "**Sarah Chen**: 3 tickets"),
        ]:
            res = await self._run_chat(_build_request(role, page, msg, metrics))
            self.assertFalse(res.is_ticket_list)
            self.assertIn(expected, res.reply)

    async def test_followup_preserves_aggregate_dimension_and_order(self):
        metrics = {
            "total_tickets": 3,
            "active_tickets": 3,
            "by_department": {"HR": 1, "Finance": 2},
        }
        history = [
            ChatMessage(role="user", content="Which department has the most tickets?"),
            ChatMessage(role="assistant", content="Finance has the most matching tickets."),
        ]
        res = await self._run_chat(
            _build_request(
                "Admin",
                "all_dashboard",
                "What about High priority?",
                metrics,
                active_filters={"priorities": ["High"]},
                history=history,
            )
        )
        self.assertFalse(res.is_ticket_list)
        self.assertIn("**Finance**", res.reply)
        self.assertIn("Ticket counts by department", res.reply)

    async def test_unavailable_dimension_data_explains_limitation(self):
        metrics = {"total_tickets": 2, "active_tickets": 2, "by_department": {}}
        res = await self._run_chat(
            _build_request("Employee", "my_dashboard", "Which department has the highest ticket volume?", metrics)
        )
        self.assertIn("no department data is available", res.reply.lower())

    async def test_unrelated_ticket_list_summary_breakdown_unchanged(self):
        metrics = {
            "total_tickets": 2,
            "active_tickets": 2,
            "by_priority": {"High": 2},
            "by_status": {"Open": 2},
        }
        r_list = await self._run_chat(
            _build_request("Admin", "all_dashboard", "Show all High priority tickets", metrics)
        )
        self.assertTrue(r_list.is_ticket_list)

        r_sum = await self._run_chat(
            _build_request("Admin", "all_dashboard", "Give me a summary of all tickets", metrics)
        )
        self.assertFalse(r_sum.is_ticket_list)
        self.assertIn("Here is a summary", r_sum.reply)

        r_brk = await self._run_chat(
            _build_request("Admin", "all_dashboard", "Show tickets by priority", metrics)
        )
        self.assertFalse(r_brk.is_ticket_list)
        self.assertIn("Priority breakdown", r_brk.reply)


if __name__ == "__main__":
    unittest.main()
