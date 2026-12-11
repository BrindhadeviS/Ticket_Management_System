# TMS Workflow, Role Access, and Authorization Reference

> **Inspection Basis:** Direct audit of the Express backend (`backend/`), FastAPI AI service (`ai-service/`), Next.js frontend (`frontend/`), PostgreSQL schema/migrations (`backend/sql/`, `backend/src/migrations/`), existing documentation (`README.md`, `ASK_AI_IMPLEMENTATION_PLAN.md`), and automated tests. No source code was modified.

---

## 1. Complete Ticket Lifecycle & Status Transitions

### 1.1 Ticket Statuses in Use
The codebase recognizes **7 status strings** across database queries, workflow services, and UI badges (`frontend/components/Dashboard.jsx`, `backend/src/features/workflow/workflow.service.js`, `backend/src/features/dashboard/dashboard.service.js`):

| Status | Meaning | Terminal? | Notes |
| :--- | :--- | :---: | :--- |
| `Pending Approval` | Default initial status for tickets raised by `Employee`. | No | Awaits manager (`approver_id`) or Admin approval. |
| `Open` | Approved ticket (or directly created by `Admin`, `Approver`, `Support Team`) in the unassigned Support Pool. | No | `assignee_id` is `NULL` when in pool. |
| `In Progress` | Ticket taken/claimed from the pool by a Support Team member (or Admin). | No | `assignee_id` is set. |
| `Pending` | Legacy/secondary in-progress status. | No | No workflow endpoint sets `Pending`, but `releaseTicket`, `resolveTicket`, `rejectTicket`, `requestClarification`, and dashboard KPIs treat it alongside `In Progress`. |
| `Clarification Needed` | Reviewer (Approver, Support Team, or Admin) requested more information from the submitter. | No | Recorded in `tickets.clarification` and `ticket_clarifications`. |
| `Resolved` | Ticket completed with resolution notes. | Yes | Blocks further workflow transitions. |
| `Rejected` | Ticket rejected with reason (`approver_reason` or `resolution`). | Yes | Blocks further workflow transitions. |

### 1.2 Actual State Transition Matrix (Express `workflow.service.js` & `ticket.service.js`)

| From Status | Action / Endpoint | To Status | Triggered By (Route Middleware + Service Check) | Side Effects |
| :--- | :--- | :--- | :--- | :--- |
| *(New)* | `POST /api/tickets` | `Pending Approval` | `Employee` (`is_direct = false`) | Resolves `approver_id` from `employees.manager_id`. Notifies `approver_id` (or all Approvers if none). |
| *(New)* | `POST /api/tickets` | `Open` | `Admin`, `Approver`, `Support Team` (`is_direct = true`) | Bypasses approval. Notifies Support Team for category. |
| *Any non-closed* (`!= Resolved`, `!= Rejected`) | `POST /api/workflow/:id/approve` | `Open` | `Approver` (if `approver_id` matches or is null), `Admin` | Clears `clarification`, resets `assignee_id = NULL`, sets `approver_id` & `approver_reason`. Notifies creator & category Support Team. |
| `Pending Approval` or (`Clarification Needed` & unassigned) | `POST /api/workflow/:id/reject` | `Rejected` | `Approver` (if designated approver & not creator), `Admin` | Requires `reason`. Saves to `approver_reason`. Notifies creator. |
| `Open`, `In Progress`, `Pending`, or assigned `Clarification Needed` | `POST /api/workflow/:id/reject` | `Rejected` | `Support Team` (if not creator; see Section 7 for logic bug), `Admin` | Requires `reason`. Saves to `resolution` (Support) or `approver_reason` (Admin). Notifies creator. |
| `Pending Approval` (Approver) / `In Progress` or `Pending` (Support) / Any non-closed (Admin) | `POST /api/workflow/:id/clarify-request` (or legacy `/clarification`) | `Clarification Needed` | `Approver` (designated), `Support Team` (assigned), `Admin` (not creator unless Admin) | Inserts row in `ticket_clarifications`, updates `tickets.clarification`. Notifies creator. |
| `Clarification Needed` | `POST /api/workflow/:id/clarify-respond` | `Open` (if `is_direct = true`) or `Pending Approval` (if `is_direct = false`) | Ticket creator (`created_by`) or `Admin` | Updates `ticket_clarifications.answer`. **Always clears `assignee_id = NULL`**. Notifies Support Team (`is_direct`) or Approver (`!is_direct`). |
| `Open` (and `assignee_id IS NULL`) | `POST /api/workflow/:id/take` | `In Progress` | `Support Team`, `Admin` | Sets `assignee_id` & `assignee_name` to caller. Notifies creator. |
| `In Progress` or `Pending` | `POST /api/workflow/:id/release` | `Open` | Assigned engineer (`assignee_id`) or `Admin` | Clears `assignee_id = NULL`, `assignee_name = NULL`. Notifies category Support Team. |
| `In Progress` or `Pending` | `POST /api/workflow/:id/resolve` | `Resolved` | Assigned engineer (`assignee_id`) or `Admin` | Requires `resolution` text. Notifies creator. |
| *Any* | `PUT /api/tickets/:id` *(Legacy)* | *Arbitrary* | **Any authenticated user** (no role/ownership/state guard) | Overwrites `status`, `assignee_id`, `approver_id`, `resolution`, `history`, etc. directly. |

> **Reopening:** There is **no** ticket reopening workflow endpoint in `workflow.routes.js` or `workflow.service.js`, and no Reopen button in `TicketDetailView.jsx`. `Resolved` and `Rejected` are strictly terminal in the workflow service (only bypassable via the unguarded legacy `PUT /api/tickets/:id`).

---

## 2. Role Permissions & Access Restrictions

The system defines 4 roles (`frontend/lib/constants.js`, `employees.role`): **Employee**, **Approver**, **Support Team**, and **Admin**.

| Capability | Employee | Approver | Support Team | Admin |
| :--- | :---: | :---: | :---: | :---: |
| **Create Ticket** | Yes (`Pending Approval`) | Yes (`Open`, direct) | Yes (`Open`, direct) | Yes (`Open`, direct) |
| **Edit / Delete Own Ticket** (`PATCH /:id/details`, `DELETE /:id`) | Only while `Pending Approval` | While `Pending Approval` or `Open` | While `Pending Approval` or `Open` | While `Pending Approval` or `Open` |
| **Approve Ticket** | No | Yes (if designated `approver_id` or unassigned) | No | Yes (any non-closed) |
| **Reject Ticket** | No | Yes (`Pending Approval` / unassigned `Clarification Needed`, not own) | Yes (non-own; see Section 7 bug) | Yes (any non-closed, including own) |
| **Request Clarification** | No | Yes (`Pending Approval`, designated) | Yes (`In Progress`/`Pending`, assigned) | Yes (any non-closed) |
| **Respond to Clarification** | Yes (own ticket) | Yes (own ticket) | Yes (own ticket) | Yes (any ticket) |
| **Take Ticket from Pool** | No | No | Yes (UI checks dept mapping; backend does not) | Backend allows; UI hides button |
| **Release / Resolve Ticket** | No | No | Yes (if `assignee_id` matches) | Yes (any `In Progress`/`Pending`) |
| **View Ticket Pool (`/pool`) & Assigned (`/assigned`)** | No (403) | No (403) | Yes | No (403 on routes) |
| **Manage Employees (`/api/employees`)** | No (403) | No (403) | No (403) | Yes (CRUD, activate/deactivate, reset password) |
| **Manage Master Data (Categories/Subcategories/Items/Depts)** | Read-only (`GET`) | Read-only (`GET`) | Read-only (`GET`) | Full create/delete (`POST`/`DELETE`) |
| **Ask AI: All Tickets Dashboard** | No (403) | Yes (scoped) | Yes (scoped) | Yes (global) |
| **Ask AI: Employees & Master Data** | No (403) | No (403) | No (403) | Yes |

---

## 3. Core Ticket Workflows

1. **Ticket Creation (`POST /api/tickets` -> `ticket.service.js:createTicket`)**
   - Always derives `created_by`, `name`, `email`, and `role` from PostgreSQL using `req.user.employeeId`.
   - Auto-generates `TKT-<seq>` ID if missing or colliding.
   - `Employee` -> `status = 'Pending Approval'`, `is_direct = false`, `approver_id` auto-populated from `employees.manager_id`.
   - `Admin` / `Approver` / `Support Team` -> `status = 'Open'`, `is_direct = true`, `approver_id = NULL`.
   - Single optional attachment stored in `backend/uploads/tickets/` and `ticket_attachments`.
   - Sends in-app DB notification + optional background SMTP email (to `process.env.SMTP_USER`).

2. **Editing & Deletion (`PATCH /api/tickets/:id/details`, `DELETE /api/tickets/:id` -> `ticket.manage.service.js`)**
   - Uses `SELECT ... FOR UPDATE` inside a transaction.
   - Strictly restricted to `created_by === req.user.employeeId`.
   - Allowed only in `Pending Approval` (all roles) or `Open` (direct roles: `Admin`, `Approver`, `Support Team`).
   - Category, sub-category, and item are locked on edit; only `title`, `description`, `priority`, and the single attachment can change.

3. **Approval (`POST /api/workflow/:id/approve`)**
   - Locks ticket row (`FOR UPDATE`), sets `status = 'Open'`, clears `clarification` and `assignee_id`, records `approver_id`/`approver_name`/`approver_reason`, appends history, and notifies creator + category-mapped Support Team.

4. **Assignment (`take` / `release`)**
   - `take`: Requires `status === 'Open'` and `assignee_id IS NULL`. Sets `status = 'In Progress'` and `assignee_id = req.user.employeeId`.
   - `release`: Requires `assignee_id === req.user.employeeId` (or `Admin`) and status `In Progress` or `Pending`. Returns ticket to `Open` with `assignee_id = NULL`.

5. **Clarification (`clarify-request` / `clarify-respond`)**
   - Request moves ticket to `Clarification Needed` and inserts into `ticket_clarifications`.
   - Response (by owner or Admin) updates `ticket_clarifications.answer`, clears `assignee_id = NULL`, and transitions to `Open` if `is_direct` is true, or `Pending Approval` if `is_direct` is false.

6. **Rejection (`POST /api/workflow/:id/reject`) & Resolution (`POST /api/workflow/:id/resolve`)**
   - Both require non-empty reason/resolution text, move ticket to terminal state (`Rejected` / `Resolved`), append history, and notify creator.

7. **Reopening**
   - **Not implemented** in workflow endpoints or UI.

---

## 4. Dashboard Visibility & Ticket Filtering Rules

### 4.1 Frontend Navigation (`frontend/lib/constants.js` -> `ROLE_NAV`)
- **Employee:** `Dashboard` (own tickets), `New Ticket`, `Notifications`.
- **Approver:** `Dashboard` (approver scope), `My Dashboard` (own tickets), `Awaiting Approval`, `New Ticket`, `Notifications`.
- **Support Team:** `All Tickets Dashboard` (support scope), `My Dashboard` (own tickets), `Ticket Pool`, `New Ticket`, `Notifications`.
- **Admin:** `All Tickets Dashboard` (global), `My Dashboard` (own tickets), `Employees`, `Master Data`, `New Ticket`, `Notifications`.

### 4.2 Ticket List Scoping (`GET /api/tickets` -> `ticket.service.js:getAllTickets`)
- **Admin:** All tickets.
- **Approver:** `approver_id = me OR created_by = me OR creator.manager_id = me`.
- **Employee:** `created_by = me`.
- **Support Team:** `assignee_id = me OR created_by = me OR (status != 'Pending Approval' AND (LOWER(TRIM(category)) = 'others' OR category IN category_department_mapping for supportDept))`.

### 4.3 Support Pool Scoping (`GET /api/tickets/pool` -> `ticket.service.js:getTicketPool`)
- `status = 'Open' AND assignee_id IS NULL`, filtered to `category = 'others'` OR categories mapped to the Support Team member's `department` in `category_department_mapping` (if `department` is null, only `'others'`).

### 4.4 Frontend Table Filtering (`frontend/components/views/TicketListView.jsx`)
- Client-side search across ID, title, category, raised-by, assigned-to, status, priority.
- Column filters: `id`, `title`, `category`, `priority`, `status`, `raisedBy`, `assignedTo`, `date`.
- `Raised By` column/filter is hidden in "My Dashboard" / "My Tickets" mode.
- `Assigned To` column/filter is hidden in `Awaiting Approval` (Approver) and certain Support Team views.
- `Status` filter is automatically hidden when the current dataset has `<= 1` distinct status.

---

## 5. Existing API Authorization & Database Access Restrictions

### 5.1 Authentication Layer
- **Express (`backend/src/middleware/auth.middleware.js`):** Reads JWT from `req.cookies.token` or `Authorization: Bearer <token>`, verifies with `JWT_SECRET`, and queries PostgreSQL `employees` on **every request** to confirm `active = true` and load authoritative `role` and `employeeId`.
- **FastAPI (`ai-service/core/security.py`):**
  - `GET /v1/briefing`: Uses `get_current_user` (same JWT cookie/Bearer verification + PostgreSQL `employees.active` check).
  - `POST /v1/briefing/generate`, `POST /v1/chat`, `POST /v1/chat/stream`: Protected by `verify_internal_key` (`X-Internal-Service-Key` header via constant-time `secrets.compare_digest`), intended for Express-to-FastAPI calls only.

### 5.2 Express Route Protection Summary (`backend/src/app.js`)
- **Public (No Auth):**
  - `GET /api/health`
  - `POST /api/auth/login`, `POST /api/auth/logout`
  - `GET /api/categories`, `GET /api/subcategories`, `GET /api/items`, `GET /api/departments`
  - `GET /uploads/*` (`express.static(uploadsRoot)` — **unauthenticated static file serving of all ticket attachments**)
- **Authenticated Only (No Role Guard):**
  - `GET /api/tickets/:id`, `PUT /api/tickets/:id` (**no ownership or role check**)
  - `POST /api/emails/send` (**any authenticated user can send arbitrary emails**)
  - `POST /api/workflow/:id/clarification` (legacy alias; relies on service-level checks)
  - `GET /api/dashboard/summary`, `/api/notifications/*`, `/api/attachments/:ticketId/view|download`, `/api/ai/*`
- **Role-Guarded:**
  - `/api/employees/*` -> `Admin`
  - `PUT /api/auth/reset-password/:id` -> `Admin`
  - `POST /api/categories`, `POST /api/subcategories`, `POST /api/items`, `POST/DELETE /api/departments` -> `Admin`
  - `GET /api/tickets/pool`, `GET /api/tickets/assigned` -> `Support Team`
  - `/api/workflow/*` -> per-endpoint `roleMiddleware(...)` + service checks

### 5.3 Database Access Restrictions
- Both Express (`pg.Pool`) and FastAPI (`psycopg`) connect directly to PostgreSQL using a single application DB user.
- There is **no PostgreSQL Row-Level Security (RLS)**; all data isolation is enforced in application SQL `WHERE` clauses (`ticket.service.js`, `dashboard.service.js`, `ai.context.service.js`, `ticket_briefing_service.py`).

---

## 6. Existing Documentation, Acceptance Tests & Business Rules

### 6.1 Documentation
- `README.md`: High-level feature list, local setup instructions, and data-retention note (deleting an employee preserves tickets/attachments and invalidates tokens).
- `ASK_AI_IMPLEMENTATION_PLAN.md`: Detailed architecture and implementation plan for the Ask AI drawer (`Next.js -> Express -> FastAPI -> Ollama`), including role-scoping rules.
- `frontend/README.md`: Default Next.js boilerplate.

### 6.2 Automated Tests
- **Express (`backend/src/features/ai/`):**
  - `ai.context.aggregate.auth.test.js`: Verifies Employee is blocked (403) from `all_dashboard`, scope disambiguation for Admin/Approver/Support, and role-scoped context building.
  - `ai.context.filter.test.js`: Verifies Ask AI natural-language filter parsing.
- **FastAPI (`ai-service/tests/`):**
  - `test_aggregate_authorization.py`: Verifies LLM cannot inject unauthorized names/counts or expand scope in follow-up turns.
  - `test_aggregate_ranking.py`, `test_ask_ai_issues.py`, `test_duration_and_trend.py`: Verifies deterministic ranking, duration formatting, and trend calculations.
- **Missing Tests:** There are **no** automated unit/integration/acceptance tests for core ticket CRUD, workflow state transitions, role authorization on `/api/tickets` or `/api/workflow`, or dashboard summary scoping.

---

## 7. Missing Documentation, Conflicting Rules & Implementation Discrepancies

### 7.1 Critical Security & Authorization Gaps
1. **Unprotected `GET /api/tickets/:id` (`ticket.controller.js:63-76`):** `canViewTicket` (`backend/src/utils/ticketAccess.js`) is **never called** here. Any authenticated Employee can fetch any ticket by ID.
2. **Unprotected Legacy `PUT /api/tickets/:id` (`ticket.routes.js:38-43`, `ticket.controller.js:133-165`):** Any authenticated user can overwrite any ticket's `status`, `assignee_id`, `approver_id`, `resolution`, or `history` without role, ownership, or state-transition checks.
3. **Unauthenticated Static `/uploads` (`app.js:36`):** Although `/api/attachments/:ticketId/view` checks `canViewTicket`, Express also mounts `app.use('/uploads', express.static(uploadsRoot))`, allowing unauthenticated direct download of any attachment if the filename is known.
4. **Unrestricted `POST /api/emails/send` (`app.js:50`, `email.routes.js`):** Any authenticated user (including `Employee`) can send arbitrary emails via the server's SMTP account.
5. **Global Data Leak in `GET /api/dashboard/summary` (`dashboard.service.js`):** For `Employee` and `Support Team`, `totalTickets`, `statusCounts`, `byCategory`, `byDepartment`, `deptStatus`, `weeklyTrend`, and `awaitingApprovalCount` query **all tickets globally** without role scoping. Additionally, if a `Support Team` member has `department = NULL`, `recentTickets` and `poolCount` fall through to the global Admin query.

### 7.2 Workflow Logic Bugs & Rule Conflicts
6. **Admin allowed to approve/resolve/reject/request clarification (Conflicts with Business Rule):**
   - **Intended Rule:** `Admin` **cannot** approve, resolve, reject, or request clarification on tickets.
   - **Actual Implementation:**
     - `backend/src/features/workflow/workflow.routes.js` includes `"Admin"` in `roleMiddleware(...)` for `/:id/approve`, `/:id/reject`, `/:id/take`, `/:id/release`, `/:id/resolve`, and `/:id/clarify-request`.
     - `backend/src/features/workflow/workflow.service.js` explicitly bypasses ownership/assignee/status restrictions when `user.role === "Admin"` in `approveTicket`, `rejectTicket`, `requestClarification`, `respondClarification`, `releaseTicket`, and `resolveTicket`.
     - `frontend/components/views/TicketDetailView.jsx` (line 232) sets `const isApprover = me?.role === "Approver" || me?.role === "Admin"`, exposing Approver actions to Admin in the UI.
7. **`approveTicket` allows approving non-pending tickets (`workflow.service.js:90-93`):** Only blocks `Resolved` and `Rejected`. An Approver or Admin can approve an `Open` or `In Progress` ticket, wiping `assignee_id` and resetting it to `Open`.
7. **`rejectTicket` Support Team condition bug (`workflow.service.js:144`):** Uses `&&` across status checks and `assignee_id !== employeeId`, meaning **any** Support Team member can reject an `Open`, `In Progress`, or `Pending` ticket even if it is not assigned to them.
8. **`respondClarification` resets `In Progress` Employee tickets to `Pending Approval` (`workflow.service.js:257-298`):** Because routing depends solely on `is_direct`, if a Support Team engineer requests clarification on an already-approved Employee ticket (`is_direct = false`), the Employee's response clears `assignee_id` and sends the ticket back to `Pending Approval` instead of returning it to Support.
9. **Support Team `takeTicket` department check mismatch:** `TicketDetailView.jsx` (`canTakeByDeptMapping`) restricts `Support Team` from taking tickets outside their mapped department, but `workflow.service.js:takeTicket` performs **no department check** and does not block self-assignment.
10. **Admin `takeTicket` UI vs. Backend mismatch:** `workflow.routes.js` allows `Admin` to call `POST /api/workflow/:id/take`, but `TicketDetailView.jsx` (`if (!isSupport) return false`) hides the Take button from Admin.
11. **`ticketAccess.js` vs. `ticket.service.js` conflict:** `canViewTicket` allows `Approver` to view **all** tickets and restricts `Support Team` to assigned or unassigned `Open` tickets (ignoring department mapping and `created_by`), contradicting `getAllTickets` in `ticket.service.js`.
12. **SQL syntax bug in `dashboard.service.js` for Approver (`lines 157-158, 203-204`):** `approverWhere` starts with `WHERE`, immediately followed by another `WHERE` clause, causing those queries to throw and silently fall back to the `catch` block.

### 7.3 Documentation vs. Implementation Discrepancies
13. **`README.md` vs. actual implementation:**
    - Claims "Employee account ... deletion" is a feature, but `employee.routes.js` only has `POST`, `GET`, `PUT`, and `PATCH/PUT /:id/active` (soft deactivation) — no `DELETE /api/employees/:id` route exists.
    - Omits the `Clarification Needed` workflow, `is_direct` bypass for non-Employee roles, `category_department_mapping`, and the entire FastAPI `ai-service` / Ask AI / Operational Briefing subsystem.
14. **`ASK_AI_IMPLEMENTATION_PLAN.md` vs. actual code:**
    - States `getTicketById(...)` already encodes exact visibility rules (Section 2.2), which is **false** — `ticket.service.js:getTicketById` has no visibility filtering at all (Ask AI had to implement its own scoping in `ai.context.service.js`).
15. **Missing Documentation:**
    - No formal specification of the ticket state machine, role permission matrix, department-to-category routing rules, or `Pending` vs. `In Progress` status semantics.
