import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

AI_SERVICE_DIR = Path(__file__).resolve().parents[1]
if str(AI_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(AI_SERVICE_DIR))

from schemas.chat import ChatMessage, ChatRequest
from services import chat_service


class AggregateAuthorizationTests(unittest.IsolatedAsyncioTestCase):
    async def _run_chat(self, req: ChatRequest, llm_payload: dict | None = None):
        with patch.object(
            chat_service,
            "generate_json_chat",
            new=AsyncMock(return_value=llm_payload or {}),
        ):
            return await chat_service.generate_chat_reply(req)

    async def test_llm_cannot_inject_unauthorized_names_or_counts_into_aggregate_reply(self):
        # Even if mocked LLM tries to hallucinate an unauthorized employee/resolver,
        # aggregate formatting uses only authorized context_data["metrics"].
        req = ChatRequest(
            role="Employee",
            page="my_dashboard",
            message="Which support member resolved the most tickets?",
            conversation_history=[],
            context_data={
                "scope": "my_dashboard",
                "metrics": {
                    "total_tickets": 1,
                    "active_tickets": 0,
                    "by_status": {"Resolved": 1},
                    "by_resolver": {"Sam Thomas": 1},
                    "resolved_without_history": 0,
                },
                "active_filters": {"statuses": ["Resolved"]},
                "filtered_count": 1,
                "matching_tickets": [{"id": "TKT-1001", "status": "Resolved"}],
            },
        )
        llm_leak = {
            "reply": "David Kim resolved 99 tickets.",
            "referenced_ticket_ids": ["TKT-9999"],
        }
        res = await self._run_chat(req, llm_leak)
        self.assertIn("**Sam Thomas**", res.reply)
        self.assertIn("1 ticket", res.reply)
        self.assertNotIn("David Kim", res.reply)
        self.assertNotIn("99", res.reply)
        self.assertEqual(res.referenced_ticket_ids, [])

    async def test_followup_cannot_expand_scope_beyond_authorized_metrics(self):
        # Employee asks follow-up attempting to broaden ("all departments" / "clear filters"),
        # FastAPI still computes strictly from the Employee's authorized metrics.
        history = [
            ChatMessage(role="user", content="Which department has the most tickets?"),
            ChatMessage(role="assistant", content="**Finance** has the most matching tickets (**2 tickets**)."),
        ]
        req = ChatRequest(
            role="Employee",
            page="my_dashboard",
            message="What about all departments?",
            conversation_history=history,
            context_data={
                "scope": "my_dashboard",
                "metrics": {
                    "total_tickets": 2,
                    "active_tickets": 2,
                    "by_department": {"Finance": 2},
                },
                "active_filters": {},
                "filtered_count": 2,
                "matching_tickets": [
                    {"id": "TKT-1001", "creator_dept": "Finance"},
                    {"id": "TKT-1002", "creator_dept": "Finance"},
                ],
            },
        )
        res = await self._run_chat(req)
        self.assertIn("**Finance**: 2 tickets", res.reply)
        self.assertNotIn("Engineering", res.reply)
        self.assertNotIn("HR", res.reply)

    async def test_all_roles_aggregate_respects_scoped_metrics(self):
        cases = [
            ("Admin", "all_dashboard", {"by_department": {"Finance": 5, "HR": 3}}, "Which department has the most tickets?", "**Finance**", "UnauthorizedDept"),
            ("Admin", "my_dashboard", {"by_department": {"IT Operations": 2}}, "Which department has the most tickets?", "**IT Operations**", "Finance"),
            ("Approver", "all_dashboard", {"by_creator": {"Anita Rao": 2}}, "Who created the most tickets?", "**Anita Rao**", "James Wilson"),
            ("Support Team", "all_dashboard", {"by_category": {"Hardware": 4}}, "Which category has the most tickets?", "**Hardware**", "Finance"),
            ("Employee", "my_dashboard", {"by_priority": {"High": 1}}, "Which priority has the most tickets?", "**High**", "Critical"),
        ]
        for role, page, metrics, msg, expected, forbidden in cases:
            req = ChatRequest(
                role=role,
                page=page,
                message=msg,
                conversation_history=[],
                context_data={
                    "scope": page,
                    "metrics": {"total_tickets": 1, "active_tickets": 1, **metrics},
                    "active_filters": {},
                    "filtered_count": 1,
                    "matching_tickets": [{"id": "TKT-1001"}],
                },
            )
            res = await self._run_chat(req)
            self.assertIn(expected, res.reply)
            self.assertNotIn(forbidden, res.reply)


if __name__ == "__main__":
    unittest.main()
