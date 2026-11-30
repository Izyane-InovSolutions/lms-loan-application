# Branch management and performance — design

## Intent

Administrators need one place to run branches: add and edit them, see which staff belong
to each, and see how each branch performs. Today branches are a list in Settings, staff
branches are only visible person by person in Team, and performance exists only per agent.

## Goals

- A **Branches** page in the admin menu (People section), administrators only.
- **List:** one row per branch for a chosen period (same periods as Agents): staff count,
  open cases (count, value), submitted, approved, declined, approval rate, disbursed
  (count, kwacha). A **No branch** row for unbranched cases. Rows open the branch.
  Adding a branch is done here.
- **Branch page:** its details (name, town, phone, active), editable; its staff grouped by
  role (name, role, status, link to Team); its figures for the period; its open cases by
  stage (status) with counts, linking to Applications filtered to that branch.
- Settings → Branches is removed; its editor moves to the new page.

## Non-goals

- No per-branch targets, rankings over time, charts or exports.
- No new permissions: administrators only, as branch editing already is.
- Staff are still moved between branches in Team (the branch page links there).

## Decisions

- **Counting (owner's choice, A):** a branch's figures count applications whose
  `applications.branch_id` is that branch, whoever brought them in. Each figure is counted
  by its own date, exactly as the Agents report does (submitted by submittedAt, decided by
  decidedAt, paid out by first `disbursed` event, closed by first withdrawn/expired event).
- **Approaches considered:** (A) cases at the branch, chosen: it shows the branch's whole
  workload including website and claimed cases; (B) business its staff sourced: rejected,
  it misses walk-in and website cases and duplicates the Agents report.
- **Server:** the Agents report's `figuresIn` is generalised to group by a column, so
  branches and agents share one set of figure definitions. New endpoints
  `GET /reports/branches?period=` and `GET /reports/branches/:id?period=` (id or `none`),
  admin only (403 otherwise). Branch edits keep using `PUT /settings/branches`.
- Retired branches are listed (marked retired) while they have staff or cases.

## Left to the builder

Layout and visual details, following the Agents page's table and period picker.
