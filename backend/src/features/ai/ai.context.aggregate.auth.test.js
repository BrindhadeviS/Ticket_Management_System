import test from "node:test";
import assert from "node:assert/strict";
import {
  buildAuthorizedContext,
  ContextAccessError,
  resolveTargetTicketIds,
} from "./ai.context.service.js";
import * as ticketService from "../tickets/ticket.service.js";

const SAMPLE_TICKETS = [
  {
    id: "TKT-1001",
    title: "Admin own ticket",
    created_by: 1,
    created_by_name: "Admin",
    creator_dept: "IT Operations",
    approver_id: 2,
    approver_name: "Priya",
    assignee_id: 3,
    assignee_name: "Sam Thomas",
    category: "Hardware",
    priority: "High",
    status: "Resolved",
    history: [{ action: "resolve", by: 3, byName: "Sam Thomas", to: "Resolved" }],
  },
  {
    id: "TKT-1002",
    title: "Employee Finance ticket",
    created_by: 4,
    created_by_name: "Anita Rao",
    creator_dept: "Finance",
    approver_id: 13,
    approver_name: "Sarah Chen",
    assignee_id: 14,
    assignee_name: "David Kim",
    category: "Software",
    priority: "High",
    status: "Resolved",
    history: [{ action: "resolve", by: 14, byName: "David Kim", to: "Resolved" }],
  },
  {
    id: "TKT-1003",
    title: "Engineering Open ticket",
    created_by: 12,
    created_by_name: "James Wilson",
    creator_dept: "Engineering",
    approver_id: 5,
    approver_name: "Arun Menon",
    assignee_id: null,
    assignee_name: null,
    category: "Others",
    priority: "Low",
    status: "Open",
    history: [],
  },
];

function mockGetAllTickets(t, fn) {
  const original = ticketService.getAllTickets;
  // Note: ES module namespace exports may be read-only depending on Node loader;
  // this test documents the role-scoping contract when run with a mockable loader or integration DB.
  return { original };
}

test("Employee is blocked from all_dashboard aggregate context", async () => {
  await assert.rejects(
    () =>
      buildAuthorizedContext({
        user: { employeeId: 4, role: "Employee" },
        page: "all_dashboard",
        message: "Which department has the most tickets?",
        conversationHistory: [],
      }),
    (err) => err instanceof ContextAccessError && err.status === 403,
  );
});

test("Admin/Approver/Support ambiguous ticket query asks for scope before retrieving tickets", async () => {
  for (const role of ["Admin", "Approver", "Support Team"]) {
    const ctx = await buildAuthorizedContext({
      user: { employeeId: 1, role },
      page: "my_dashboard",
      message: "Show high-priority tickets",
      conversationHistory: [],
    });
    assert.equal(ctx.scope, "clarify_scope");
    assert.equal(ctx.needs_scope_clarification, true);
    assert.deepEqual(ctx.scope_choices, ["My Tickets", "All Tickets"]);
    assert.equal(ctx.matching_tickets, undefined);
  }
});

test("resolveTargetTicketIds extracts multiple ticket IDs", () => {
  const ids = resolveTargetTicketIds("Explain details for TKT-1004 and TKT-1028", []);
  assert.deepEqual(ids, ["TKT-1004", "TKT-1028"]);
});

test("Scope is retained for related follow-up, then asked again on new independent ticket search", async () => {
  const historyWithScope = [
    { role: "user", content: "Show high-priority tickets" },
    { role: "assistant", content: "Please choose My Tickets or All Tickets." },
    { role: "user", content: "My Tickets" },
    { role: "assistant", content: "Found matching high-priority tickets." },
  ];

  // Related follow-up retains My Tickets scope
  const followUpCtx = await buildAuthorizedContext({
    user: { employeeId: 1, role: "Admin" },
    page: "my_dashboard",
    message: "What about pending approval?",
    conversationHistory: historyWithScope,
  });
  assert.equal(followUpCtx.scope, "my_dashboard");

  // New independent ticket-search request asks for scope again
  const newSearchCtx = await buildAuthorizedContext({
    user: { employeeId: 1, role: "Admin" },
    page: "my_dashboard",
    message: "Show critical tickets",
    conversationHistory: historyWithScope,
  });
  assert.equal(newSearchCtx.scope, "clarify_scope");
  assert.equal(newSearchCtx.needs_scope_clarification, true);
  assert.deepEqual(newSearchCtx.scope_choices, ["My Tickets", "All Tickets"]);
});

test("New priority-count or ticket-search question after Explain Insight clears stale insight context", async () => {
  const insightCtx = {
    type: "trends",
    title: "Hardware & Devices volume shift",
    metric: "+300%",
    summary: "Hardware & Devices: 4 tickets, from 1 previously.",
    ticketIds: ["TKT-1006"],
  };
  const historyAfterInsight = [
    {
      role: "user",
      content:
        "Explain the Hardware & Devices volume shift insight in detail using the relevant authorized ticket data.",
    },
    { role: "assistant", content: "### 1. What the Insight Indicates\nHardware & Devices increased." },
  ];

  // Genuine follow-up to the same insight retains insight context
  const genuineFollowUp = await buildAuthorizedContext({
    user: { employeeId: 1, role: "Admin" },
    page: "all_dashboard",
    insightContext: insightCtx,
    message: "Why are those delayed?",
    conversationHistory: historyAfterInsight,
  });
  assert.equal(genuineFollowUp.is_insight_explain, true);
  assert.equal(genuineFollowUp.insight_metadata.title, "Hardware & Devices volume shift");

  // New priority-count question clears stale insight context
  const priorityQuestion = await buildAuthorizedContext({
    user: { employeeId: 4, role: "Employee" },
    page: "my_dashboard",
    insightContext: insightCtx,
    message: "What is the count for each priority level?",
    conversationHistory: historyAfterInsight,
  });
  assert.equal(priorityQuestion.is_insight_explain, false);
  assert.equal(priorityQuestion.insight_metadata, undefined);
  assert.equal(priorityQuestion.scope, "my_dashboard");

  // New independent ticket-search question after Explain Insight clears insight context and asks for scope
  const newSearch = await buildAuthorizedContext({
    user: { employeeId: 1, role: "Admin" },
    page: "all_dashboard",
    insightContext: insightCtx,
    message: "Show open tickets",
    conversationHistory: historyAfterInsight,
  });
  assert.equal(newSearch.scope, "clarify_scope");
  assert.equal(newSearch.is_insight_explain, undefined);
});

test("Master-data/category queries, new_ticket flow, and employee authorization routing", async () => {
  // Employee asking for categories gets category_catalog (not clarify_scope or unauthorized_module)
  const catCtx = await buildAuthorizedContext({
    user: { employeeId: 4, role: "Employee" },
    page: "my_dashboard",
    message: "Show me the categories present",
    conversationHistory: [],
  });
  assert.equal(catCtx.scope, "category_catalog");
  assert.equal(catCtx.unauthorized_module, undefined);
  assert.ok(Array.isArray(catCtx.categories));

  // Admin asking how to manage master data gets master_data
  const mdAdmin = await buildAuthorizedContext({
    user: { employeeId: 1, role: "Admin" },
    page: "all_dashboard",
    message: "How can I add a category in master data?",
    conversationHistory: [],
  });
  assert.equal(mdAdmin.scope, "master_data");

  // Ticket creation intent and follow-up stay in new_ticket without asking scope
  const startCreate = await buildAuthorizedContext({
    user: { employeeId: 1, role: "Admin" },
    page: "all_dashboard",
    message: "Create a ticket for my broken monitor",
    conversationHistory: [],
  });
  assert.equal(startCreate.scope, "new_ticket");

  const followCreate = await buildAuthorizedContext({
    user: { employeeId: 1, role: "Admin" },
    page: "all_dashboard",
    message: "It is high priority and flickering continuously",
    conversationHistory: [
      { role: "user", content: "Create a ticket for my broken monitor" },
      { role: "assistant", content: "Could you share the priority or more details?" },
    ],
  });
  assert.equal(followCreate.scope, "new_ticket");

  // Non-admin asking about employees remains unauthorized
  const empDenied = await buildAuthorizedContext({
    user: { employeeId: 4, role: "Employee" },
    page: "my_dashboard",
    message: "List all employees",
    conversationHistory: [],
  });
  assert.equal(empDenied.unauthorized_module, "employees");
});

test("Department ticket ranking, category listing, post-new-ticket count, and scope resume", async () => {
  // "Which department has the most tickets?" must route to ticket analytics (all_dashboard), NOT employees
  const deptMostTickets = await buildAuthorizedContext({
    user: { employeeId: 1, role: "Admin" },
    page: "all_dashboard",
    message: "Which department has the most tickets?",
    conversationHistory: [],
  });
  assert.equal(deptMostTickets.scope, "all_dashboard");
  assert.ok(deptMostTickets.metrics && deptMostTickets.metrics.by_department);

  // "List all categories" routes to category_catalog without clarify_scope
  const listCats = await buildAuthorizedContext({
    user: { employeeId: 4, role: "Employee" },
    page: "my_dashboard",
    message: "List all categories",
    conversationHistory: [],
  });
  assert.equal(listCats.scope, "category_catalog");

  // Count question after a new_ticket conversation exits new_ticket cleanly
  const countAfterDraft = await buildAuthorizedContext({
    user: { employeeId: 1, role: "Admin" },
    page: "all_dashboard",
    message: "What is the total number of tickets?",
    conversationHistory: [
      { role: "user", content: "Create a ticket for my mouse" },
      { role: "assistant", content: "Here is your ticket draft." },
    ],
  });
  assert.equal(countAfterDraft.scope, "clarify_scope");

  // Selecting "All Tickets" restores the original count question
  const resumedCount = await buildAuthorizedContext({
    user: { employeeId: 1, role: "Admin" },
    page: "all_dashboard",
    message: "All Tickets",
    conversationHistory: [
      { role: "user", content: "What is the total number of tickets?" },
      { role: "assistant", content: "Please choose My Tickets or All Tickets." },
    ],
  });
  assert.equal(resumedCount.scope, "all_dashboard");
  assert.equal(resumedCount.original_query, "What is the total number of tickets?");
  assert.equal(typeof resumedCount.metrics.total_tickets, "number");
});

test("Issues 43, 44, 46 and ticket_detail general query override", async () => {
  // Issue 43: Approver and Admin asking "Which employees have created the most tickets?" must NOT be blocked by employees directory
  for (const user of [
    { employeeId: 2, role: "Approver" },
    { employeeId: 1, role: "Admin" },
  ]) {
    const empTicketsCtx = await buildAuthorizedContext({
      user,
      page: "all_dashboard",
      message: "Which employees have created the most tickets?",
      conversationHistory: [],
    });
    assert.equal(empTicketsCtx.unauthorized_module, undefined);
    assert.equal(empTicketsCtx.scope, "all_dashboard");
    assert.ok(empTicketsCtx.metrics && typeof empTicketsCtx.metrics.by_creator === "object");
  }

  // Issue 44: "waiting for approval the longest" filters strictly to Pending Approval
  const waitApprovalCtx = await buildAuthorizedContext({
    user: { employeeId: 1, role: "Admin" },
    page: "all_dashboard",
    message: "Which all tickets are waiting for approval the longest?",
    conversationHistory: [],
  });
  assert.equal(waitApprovalCtx.scope, "all_dashboard");
  assert.deepEqual(waitApprovalCtx.active_filters.statuses, ["Pending Approval"]);
  if (Array.isArray(waitApprovalCtx.longest_waiting_tickets)) {
    for (const t of waitApprovalCtx.longest_waiting_tickets) {
      assert.equal(t.status, "Pending Approval");
    }
  }

  // Issue 46: "Show approval trends." returns approval_summary in all_dashboard
  const approvalTrendsCtx = await buildAuthorizedContext({
    user: { employeeId: 1, role: "Admin" },
    page: "all_dashboard",
    message: "Show approval trends.",
    conversationHistory: [],
  });
  assert.equal(approvalTrendsCtx.scope, "all_dashboard");
  assert.ok(approvalTrendsCtx.approval_summary);
  assert.equal(typeof approvalTrendsCtx.approval_summary.pending_approval_count, "number");
  assert.equal(typeof approvalTrendsCtx.approval_summary.approved_count, "number");
  assert.equal(typeof approvalTrendsCtx.approval_summary.rejected_count, "number");

  // Asking a general priority query while on ticket_detail must not lock onto the single ticket
  const critFromDetail = await buildAuthorizedContext({
    user: { employeeId: 4, role: "Employee" },
    page: "ticket_detail",
    ticketId: "TKT-1001",
    message: "Show Critical priority tickets.",
    conversationHistory: [],
  });
  assert.notEqual(critFromDetail.scope, "ticket_detail");
  assert.deepEqual(critFromDetail.active_filters.priorities, ["Critical"]);

  // "Where is my draft?" and "Show my draft" must route to new_ticket even after unrelated queries
  const activeDraftState = {
    cat: "Hardware & Devices",
    sub: "Peripherals",
    item: "Webcam Not Working",
    priority: "High",
    title: "Webcam Not Working",
    desc: "Built-in webcam shows a black screen.",
  };
  const whereDraftCtx = await buildAuthorizedContext({
    user: { employeeId: 1, role: "Admin" },
    page: "employees",
    message: "Where is my draft?",
    formState: activeDraftState,
    conversationHistory: [
      { role: "user", content: "Show all employees" },
      { role: "assistant", content: "Which group would you like to view?" },
    ],
  });
  assert.equal(whereDraftCtx.scope, "new_ticket");

  const editDraftCtx = await buildAuthorizedContext({
    user: { employeeId: 4, role: "Employee" },
    page: "my_dashboard",
    message: "Change priority to Critical",
    formState: activeDraftState,
    conversationHistory: [],
  });
  assert.equal(editDraftCtx.scope, "new_ticket");

  // Single-employee joining date query routes to employees for Admin and unauthorized for Employee
  const joinAdminCtx = await buildAuthorizedContext({
    user: { employeeId: 1, role: "Admin" },
    page: "all_dashboard",
    message: "When did Alice join?",
    conversationHistory: [],
  });
  assert.equal(joinAdminCtx.scope, "employees");

  const joinEmpCtx = await buildAuthorizedContext({
    user: { employeeId: 4, role: "Employee" },
    page: "my_dashboard",
    message: "When did Alice join?",
    conversationHistory: [],
  });
  assert.equal(joinEmpCtx.scope, "unauthorized");

  // "Show Approvers" must route to employees (Admin) from any page, and be unauthorized for non-Admin, never a ticket draft
  for (const page of ["all_dashboard", "employees", "new_ticket"]) {
    const apprCtx = await buildAuthorizedContext({
      user: { employeeId: 1, role: "Admin" },
      page,
      message: "Show Approvers",
      conversationHistory: [],
    });
    assert.equal(apprCtx.scope, "employees", `Show Approvers on ${page} must route to employees`);
  }
  const apprEmp = await buildAuthorizedContext({
    user: { employeeId: 4, role: "Employee" },
    page: "new_ticket",
    message: "Show Approvers",
    conversationHistory: [],
  });
  assert.equal(apprEmp.scope, "unauthorized");

  // All 3 insight explain prompts must route to insight explanation even with an active New Ticket draft in history/formState
  const activeDraftHistory = [
    { role: "user", content: "Create a ticket for mouse not working" },
    { role: "assistant", content: "**Suggested Ticket Draft:**\n\n**Title:** Mouse Issue" },
  ];
  for (const [prompt, expectedType] of [
    ["Explain Trends insight", "trends"],
    ["Explain Bottleneck insight", "bottleneck"],
    ["Explain Repeated insight", "repeated"],
  ]) {
    const insightCtx = await buildAuthorizedContext({
      user: { employeeId: 1, role: "Admin" },
      page: "all_dashboard",
      message: prompt,
      formState: activeDraftState,
      conversationHistory: activeDraftHistory,
    });
    assert.notEqual(insightCtx.scope, "new_ticket", `${prompt} must not route to new_ticket`);
    assert.equal(insightCtx.is_insight_explain, true, `${prompt} must set is_insight_explain=true`);
    assert.equal(insightCtx.insight_metadata?.type, expectedType, `${prompt} type mismatch`);
  }
});
