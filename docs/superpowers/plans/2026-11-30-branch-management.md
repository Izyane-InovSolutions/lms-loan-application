# Branch Management and Performance Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An administrators-only Branches page: manage branches, see each branch's staff, and its performance for a period.

**Architecture:** Generalise the Agents report's figure queries (`api/_handlers/reports.js`) to group by any column, add two admin-only report endpoints keyed by `applications.branch_id`, and build a list page and a branch page in the admin app that reuse the Agents page's period picker and table patterns. Branch edits keep going through `PUT /settings/branches`.

**Tech Stack:** Node API handlers, drizzle + Postgres (PGlite in tests), Vitest, React + Vite, react-router, Tailwind/shadcn components.

**Spec:** `docs/superpowers/specs/2026-11-30-branch-management-design.md`

## Global Constraints

- Administrators only (`viewer.role === 'admin'`): endpoints return 403 `forbidden` to anyone else; the nav item and routes are hidden from others.
- A branch's figures count applications with `applications.branch_id` = that branch, whoever sourced them; each figure by its own date, with the same definitions as the Agents report.
- The unbranched bucket's id is `none` (label "No branch").
- Periods: `src/config/reportPeriods.js` (`DEFAULT_PERIOD`, `isPeriod`, `periodRange`, `periodLabel`, `periodDates`); an invalid period is 400 `invalid_period`.
- Retired branches (`active: false`) are listed, marked retired, only while they have staff or any cases.
- No whole-file prettier; don't revert unrelated edits; commit only when the owner asks.

## Review Focus

- A branch with no cases and no staff in the period: row present with zeros and `approvalRate: null`, no crash.
- A branch id in the URL that isn't in Settings (removed) or a malformed id: 404 `not_found`.
- Deleted staff on a branch: not listed on the branch page; disabled staff listed with their status.
- The Agents report's numbers unchanged by the refactor (existing tests stay green).
- Saving a branch's details from the branch page doesn't drop or reorder the other branches.

---

### Task 1: Branch report API

**Files:**
- Modify: `api/_handlers/reports.js`
- Test: `tests/branchReports.test.js` (new; copy the setup style of `tests/branches.test.js`)

**Interfaces:**
- Produces:
  - `GET /reports/branches?period=` → `{ period, label, dates, branches: [{ id, name, town, phone, active, staff, open, openValue, submitted, requested, approved, declined, disbursed, disbursedValue, closed, approvalRate, decisionDays }], totals }`. Order: active branches in Settings order, then retired ones that qualify, then `{ id: 'none', name: 'No branch' }` (only when it has any cases).
  - `GET /reports/branches/:id?period=` (id a Settings branch id or `none`) → `{ period, label, dates, branch: { id, name, town, phone, active }, figures: {…same figure keys…}, staff: [{ id, name, email, role, roleLabel, status }], stages: [{ status, label, count, value }] }`. `staff` excludes `status: 'deleted'`, sorted by role label then name; for `none`, staff is the active staff with no branch (excluding admins). `stages` covers `OPEN_STATUSES` with counts as of now, zero-count stages omitted.

- [ ] **Step 1: Write failing tests** in `tests/branchReports.test.js`:
  - `refuses anyone but an administrator` — a loan officer gets 403 on both endpoints.
  - `counts a branch's cases whoever brought them in` — submit one case with `branchId: 'kitwe'` from the website and one via a Lusaka DSA referral; Kitwe shows `submitted: 1`, Lusaka `submitted: 1`, an unbranched submission shows on `none`.
  - `counts approvals and payouts by their own dates` — decide/disburse a case (use the action helpers the existing branches tests use) and check `approved`, `disbursed`, `disbursedValue`, `approvalRate`.
  - `lists a branch's staff by role, without deleted staff`.
  - `shows open cases by stage`.
  - `404s an unknown or malformed branch id`, `400s a bad period`.
  - `keeps a branch with nothing in the period, with zeros and no rate`.
- [ ] **Step 2:** Run `npx vitest run tests/branchReports.test.js` — expect failures (404 route).
- [ ] **Step 3:** Refactor `figuresIn(db, ids, range, branch)` into `figuresBy(db, { key, where }, range)` where `key` is the grouping column (`applications.sourcedBy` or `applications.branchId`) and `where` the filter; keep `figuresIn` as a thin wrapper so `agentReport`/`agentDetail` behave identically. For branches, group by `coalesce(branch_id, 'none')`.
- [ ] **Step 4:** Implement `branchReport` and `branchDetail`, register both in `reportRoutes`. Use `listBranches()` for names, `listRoles()` for role labels, `statusLabel` from `src/config/applications.js` for stages.
- [ ] **Step 5:** Run the new tests and `npx vitest run tests/reports*.test.js tests/agents*.test.js tests/branches.test.js` (whichever exist) — all pass.
- [ ] **Step 6:** Full suite `npx vitest run` passes.

### Task 2: Branches pages in the admin app

**Files:**
- Create: `src/admin/pages/BranchesPage.jsx`, `src/admin/pages/BranchDetailPage.jsx`
- Modify: `src/admin/navigation.js` (People section, after Team: `{ to: '/admin/branches', label: 'Branches', icon: MapPin, allow: (user) => user.role === 'admin' }`), `src/admin/AdminApp.jsx` (routes `branches` and `branches/:id`, guarded so non-admins are redirected to `/admin`), `src/admin/pages/SettingsPage.jsx` (remove the Branches tab and its import), `src/admin/pages/BranchesTab.jsx` (reuse its editor as the "Manage branches" panel on BranchesPage, or fold it in and delete the file).

**Interfaces:**
- Consumes: Task 1 endpoints; `PUT /settings/branches` with `{ list }`; `GET /settings` for the stored list.

- [ ] **Step 1: BranchesPage** — period picker identical to AgentsPage (same URL `?period=` handling), a table with the Task 1 columns (kwacha formatted as AgentsPage does), retired branches marked "Retired", a totals row, rows linking to `/admin/branches/:id?period=…`; below it the "Manage branches" panel (the existing editor: add, edit, retire, save).
- [ ] **Step 2: BranchDetailPage** — back link; details card with editable name, town, phone and an Active toggle that saves via `PUT /settings/branches` by replacing only this branch in the stored list (preserving order and the others), showing server errors; figures for the period with the same picker; staff grouped by role with status badges and a link to `/admin/users`; open cases by stage, each linking to `/admin/applications?branch=<id>` (check ApplicationsPage's existing branch filter param name and use it). For `none`, no details card.
- [ ] **Step 3:** Nav + routes + Settings tab removal.
- [ ] **Step 4:** `npx eslint` on changed files (no new warnings) and `npx vite build` succeeds.
- [ ] **Step 5:** Browser check on a separate Vite (port 5179) with `/api/**` mocked from JSON dumped by Task 1's endpoints in a temporary test; screenshot list and detail at desktop and phone width. Never touch port 3000 or the owner's database.
