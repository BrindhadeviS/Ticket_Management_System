import test from "node:test";
import assert from "node:assert/strict";
import {
  resolveCombinedFilters,
  applyCombinedFilters,
  resolveTargetTicketId,
} from "./ai.context.service.js";

const SAMPLE_TICKETS = [
  { id: "TKT-1", priority: "High", status: "Open", category: "Hardware & Devices", creator_dept: "IT Infrastructure" },
  { id: "TKT-2", priority: "High", status: "In Progress", category: "Software & Applications", creator_dept: "Engineering" },
  { id: "TKT-3", priority: "High", status: "Pending Approval", category: "Accounts & Access", creator_dept: "IT Operations" },
  { id: "TKT-4", priority: "High", status: "Clarification Needed", category: "Network & Connectivity", creator_dept: "Finance" },
  { id: "TKT-5", priority: "High", status: "Resolved", category: "Hardware & Devices", creator_dept: "HR" },
  { id: "TKT-6", priority: "Medium", status: "Open", category: "Hardware & Devices", creator_dept: "Finance" },
  { id: "TKT-7", priority: "Medium", status: "Pending Approval", category: "Finance", creator_dept: "Finance" },
  { id: "TKT-8", priority: "Critical", status: "In Progress", category: "Network & Connectivity", creator_dept: "IT Infrastructure" },
];

test("High + Active includes all non-Resolved, non-Rejected High tickets", () => {
  const filters = resolveCombinedFilters([], "Show high-priority active tickets");
  const result = applyCombinedFilters(SAMPLE_TICKETS, filters);
  assert.deepEqual(
    result.map((t) => t.id),
    ["TKT-1", "TKT-2", "TKT-3", "TKT-4"],
  );
});

test("High + Pending Approval returns only High + Pending Approval", () => {
  const filters = resolveCombinedFilters([], "Show high-priority pending approval tickets");
  const result = applyCombinedFilters(SAMPLE_TICKETS, filters);
  assert.deepEqual(
    result.map((t) => t.id),
    ["TKT-3"],
  );
});

test("High + In Progress returns only High + In Progress", () => {
  const filters = resolveCombinedFilters([], "Show high-priority in progress tickets");
  const result = applyCombinedFilters(SAMPLE_TICKETS, filters);
  assert.deepEqual(
    result.map((t) => t.id),
    ["TKT-2"],
  );
});

test("High + Active followed by genuine follow-up Pending Approval preserves High priority", () => {
  const history = [
    { role: "user", content: "Show high-priority active tickets" },
    { role: "assistant", content: "Found 4 high-priority active tickets." },
  ];
  const filters = resolveCombinedFilters(history, "What about pending approval tickets?");
  const result = applyCombinedFilters(SAMPLE_TICKETS, filters);
  assert.deepEqual(
    result.map((t) => t.id),
    ["TKT-3"],
  );
});

test("New independent search clears previous unrelated priority filter", () => {
  const history = [
    { role: "user", content: "Show high-priority active tickets" },
    { role: "assistant", content: "Found 4 high-priority active tickets." },
  ];
  const filters = resolveCombinedFilters(history, "Show pending approval tickets");
  const result = applyCombinedFilters(SAMPLE_TICKETS, filters);
  assert.deepEqual(
    result.map((t) => t.id),
    ["TKT-3", "TKT-7"],
  );
});

test("Multi-turn bug repro: List all the pending approval tickets clears Medium priority", () => {
  const history = [
    { role: "user", content: "Show high-priority active tickets." },
    { role: "assistant", content: "..." },
    { role: "user", content: "Show high-priority pending approval tickets." },
    { role: "assistant", content: "..." },
    { role: "user", content: "Show medium, pending approval tickets." },
    { role: "assistant", content: "..." },
  ];
  const filters = resolveCombinedFilters(history, "List all the pending approval tickets.");
  const result = applyCombinedFilters(SAMPLE_TICKETS, filters);
  assert.deepEqual(
    result.map((t) => t.id),
    ["TKT-3", "TKT-7"],
  );
});

test("Show all high-priority tickets clears prior status filter", () => {
  const history = [{ role: "user", content: "Show medium, pending approval tickets." }];
  const filters = resolveCombinedFilters(history, "Show all high-priority tickets");
  const result = applyCombinedFilters(SAMPLE_TICKETS, filters);
  assert.deepEqual(
    result.map((t) => t.id),
    ["TKT-1", "TKT-2", "TKT-3", "TKT-4", "TKT-5"],
  );
});

test("Show all tickets clears all filters", () => {
  const history = [{ role: "user", content: "Show medium, pending approval tickets." }];
  const filters = resolveCombinedFilters(history, "Show all tickets");
  const result = applyCombinedFilters(SAMPLE_TICKETS, filters);
  assert.equal(result.length, SAMPLE_TICKETS.length);
});

test("Show all pending approval tickets in IT clears priority and filters by IT department", () => {
  const history = [{ role: "user", content: "Show medium, pending approval tickets." }];
  const filters = resolveCombinedFilters(
    history,
    "Show all pending approval tickets in IT",
    [],
    ["IT Operations", "IT Infrastructure", "Finance"],
  );
  const result = applyCombinedFilters(SAMPLE_TICKETS, filters);
  assert.deepEqual(
    result.map((t) => t.id),
    ["TKT-3"],
  );
});

test("Numeric ticket 1234 and TKT-1234 both resolve to TKT-1234", () => {
  assert.equal(resolveTargetTicketId("summary of ticket 1234", []), "TKT-1234");
  assert.equal(resolveTargetTicketId("summary of TKT-1234", []), "TKT-1234");
  assert.equal(resolveTargetTicketId("tell me about 1234 ticket", []), "TKT-1234");
});

test("Give me summary of all tickets does not hijack previous TKT-1059 in history", () => {
  const history = [
    { role: "user", content: "Tell me about TKT-1059" },
    { role: "assistant", content: "TKT-1059 is Open." },
  ];
  assert.equal(resolveTargetTicketId("Give me summary of all tickets", history), null);
  assert.equal(resolveTargetTicketId("What is its priority?", history), "TKT-1059");
  assert.equal(resolveTargetTicketId("What is the pending action?", history), "TKT-1059");
  assert.equal(resolveTargetTicketId("What is the current status?", history), "TKT-1059");
});

test("Show all active tickets excludes Resolved and Rejected consistently", () => {
  const filters = resolveCombinedFilters([], "Show all active tickets");
  const result = applyCombinedFilters(SAMPLE_TICKETS, filters);
  assert.equal(result.some((t) => t.status === "Resolved" || t.status === "Rejected"), false);
  assert.equal(result.length, 7);
});

test("Resolved filter from previous question does not affect new High-priority category-ranking question", () => {
  const history = [
    { role: "user", content: "Which support team member resolved high tickets?" },
    { role: "assistant", content: "Sam Thomas resolved the most matching tickets." },
  ];
  const filters = resolveCombinedFilters(
    history,
    "Which category has the most High-priority tickets?",
    ["Hardware & Devices", "Software & Applications", "Accounts & Access", "Network & Connectivity"],
    ["IT Infrastructure", "Engineering", "IT Operations", "Finance", "HR"],
  );
  assert.deepEqual(filters.priorities, ["High"]);
  assert.equal(filters.statuses, null);
  const result = applyCombinedFilters(SAMPLE_TICKETS, filters);
  assert.deepEqual(
    result.map((t) => t.id),
    ["TKT-1", "TKT-2", "TKT-3", "TKT-4", "TKT-5"],
  );
});

test("Standalone aggregate question resets prior department and status filters", () => {
  const history = [
    { role: "user", content: "Show Open tickets in Finance" },
    { role: "assistant", content: "Found 1 matching ticket." },
  ];
  const filters = resolveCombinedFilters(
    history,
    "Which department has the most tickets?",
    ["Hardware & Devices", "Finance"],
    ["Finance", "HR", "Engineering"],
  );
  assert.equal(filters.statuses, null);
  assert.equal(filters.department, null);
  assert.equal(filters.priorities, null);
  assert.equal(applyCombinedFilters(SAMPLE_TICKETS, filters).length, SAMPLE_TICKETS.length);
});

test("Explicit follow-up refinements preserve existing filters", () => {
  const history = [
    { role: "user", content: "Which category has the most High-priority tickets?" },
    { role: "assistant", content: "Hardware & Devices has the most." },
  ];
  const f1 = resolveCombinedFilters(
    history,
    "What about Open tickets?",
    ["Hardware & Devices", "Software & Applications"],
    ["IT Infrastructure", "Finance"],
  );
  assert.deepEqual(f1.priorities, ["High"]);
  assert.deepEqual(f1.statuses, ["Open"]);
  assert.deepEqual(
    applyCombinedFilters(SAMPLE_TICKETS, f1).map((t) => t.id),
    ["TKT-1"],
  );

  const history2 = [
    ...history,
    { role: "user", content: "What about Open tickets?" },
    { role: "assistant", content: "Hardware & Devices has 1." },
  ];
  const f2 = resolveCombinedFilters(
    history2,
    "Only in Finance?",
    ["Hardware & Devices", "Software & Applications"],
    ["IT Infrastructure", "Finance"],
  );
  assert.deepEqual(f2.priorities, ["High"]);
  assert.deepEqual(f2.statuses, ["Open"]);
  assert.equal(f2.department, "Finance");
});

test("Explicit filter removal in follow-up clears only the specified dimension", () => {
  const history = [
    { role: "user", content: "Show High priority Open tickets in Finance" },
    { role: "assistant", content: "Found matching tickets." },
  ];
  const f1 = resolveCombinedFilters(
    history,
    "Remove priority filter",
    [],
    ["Finance", "IT Operations"],
  );
  assert.equal(f1.priorities, null);
  assert.deepEqual(f1.statuses, ["Open"]);
  assert.equal(f1.department, "Finance");
});

test("Combined OR priorities with AND department filter", () => {
  const filters = resolveCombinedFilters(
    [],
    "Show High or Critical tickets in Finance",
    [],
    ["Finance", "IT Infrastructure", "Engineering"],
  );
  assert.deepEqual(filters.priorities.sort(), ["Critical", "High"]);
  assert.equal(filters.department, "Finance");
  const result = applyCombinedFilters(SAMPLE_TICKETS, filters);
  assert.deepEqual(
    result.map((t) => t.id),
    ["TKT-4"],
  );
});

test("Date, requester, and assignee filters work and reset on new independent search", () => {
  const richTickets = [
    {
      id: "TKT-201",
      priority: "High",
      status: "Open",
      created_at: new Date().toISOString(),
      created_by_name: "Anita Rao",
      assignee_name: "David Kim",
    },
    {
      id: "TKT-202",
      priority: "Low",
      status: "Resolved",
      created_at: "2020-01-01T10:00:00.000Z",
      created_by_name: "James Wilson",
      assignee_name: null,
    },
  ];

  const f1 = resolveCombinedFilters([], "Show tickets created by Anita Rao assigned to David Kim today");
  assert.equal(f1.requester, "Anita Rao");
  assert.equal(f1.assignee, "David Kim");
  assert.ok(f1.dateRange);
  assert.deepEqual(applyCombinedFilters(richTickets, f1).map((t) => t.id), ["TKT-201"]);

  // Follow-up retains requester/assignee/date
  const f2 = resolveCombinedFilters(
    [{ role: "user", content: "Show tickets created by Anita Rao assigned to David Kim today" }],
    "Only Open",
  );
  assert.equal(f2.requester, "Anita Rao");
  assert.deepEqual(f2.statuses, ["Open"]);

  // New independent search clears previous requester, assignee, date, and status
  const f3 = resolveCombinedFilters(
    [
      { role: "user", content: "Show tickets created by Anita Rao assigned to David Kim today" },
      { role: "user", content: "Only Open" },
    ],
    "Show unassigned tickets",
  );
  assert.equal(f3.requester, null);
  assert.equal(f3.dateRange, null);
  assert.equal(f3.statuses, null);
  assert.equal(f3.assignee, "__UNASSIGNED__");
  assert.deepEqual(applyCombinedFilters(richTickets, f3).map((t) => t.id), ["TKT-202"]);
});

test("Show tickets from Hardware & Devices sets category without false department filter", () => {
  const filters = resolveCombinedFilters(
    [],
    "Show tickets from Hardware & Devices.",
    ["Hardware & Devices", "Software & Applications", "Accounts & Access"],
    ["IT Operations", "Engineering", "Finance"],
  );
  assert.equal(filters.category, "Hardware & Devices");
  assert.equal(filters.department, null);
  const result = applyCombinedFilters(SAMPLE_TICKETS, filters);
  assert.deepEqual(
    result.map((t) => t.id),
    ["TKT-1", "TKT-5", "TKT-6"],
  );
});

test("Resolved this week filters by resolution timestamp, not ticket created_at", () => {
  const nowIso = new Date().toISOString();
  const oldIso = "2020-01-01T10:00:00.000Z";
  const tickets = [
    {
      id: "TKT-301",
      status: "Resolved",
      created_at: oldIso,
      updated_at: nowIso,
      history: [{ action: "resolve", to: "Resolved", iso_at: nowIso }],
    },
    {
      id: "TKT-302",
      status: "Resolved",
      created_at: oldIso,
      updated_at: oldIso,
      history: [{ action: "resolve", to: "Resolved", iso_at: oldIso }],
    },
    {
      id: "TKT-303",
      status: "Open",
      created_at: nowIso,
      history: [],
    },
  ];
  const filters = resolveCombinedFilters([], "How many tickets resolved this week?");
  assert.deepEqual(filters.statuses, ["Resolved"]);
  assert.ok(filters.dateRange);
  const matched = applyCombinedFilters(tickets, filters);
  assert.deepEqual(
    matched.map((t) => t.id),
    ["TKT-301"],
  );
});
