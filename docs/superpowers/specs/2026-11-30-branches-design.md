# Branches — design (short)

Date: 2026-11-30 · Status: draft, for approval

## Why
The lender works through branches. Staff at one branch shouldn't see another branch's queue.

## What changes
- **Branches list.** Settings → Branches holds a list of branches: name, plus an optional town and phone number. Admins can add, edit, retire and restore them. It is stored as a `branches` setting `{ list: [{ id, name, town, phone, active }] }`, like `partners`. A retired branch keeps its cases and staff but is no longer offered on the form or in Team.
- **Staff belong to a branch.** In Team, each staff member gets an optional branch (`users.branch_id`). The rule is simple:
  - **Staff with a branch** see only their branch's cases, plus cases with no branch yet (see below).
  - **Staff with no branch** see every branch. That covers head office, legal officers and the like.
  - **Admins** always see every branch.
  - **Customers and partner staff** are unchanged.
- **Every case has a branch or none** (`applications.branch_id`).
  - **Website application:** the customer can pick a branch on the form (optional, active branches only).
  - **Brought in by a DSA or staff member** (assisted): the case takes that person's branch. If the person has no branch, so does the case.
  - **Existing cases** stay without a branch.
- **Unbranched cases (owner's pick, A).** Every branch sees them, within the usual scope and stage rules. The first time a staff member with a branch takes the case, or takes any workflow action on it, the case gets their branch and it's logged on the timeline. From then on only that branch, and staff with no branch, see it.
- **Moving a case.** An admin can change a case's branch from the case page. It's logged on the timeline and in the audit log.
- **Where the filter applies.** It's ANDed with the current scope and stage conditions in `scopeFor`, so it covers everything that already uses it: the applications list and its counts, the pipeline, the dashboard, reports, CSV export, the case page and its documents. A case outside your branch is a 404, the same as today.
- **Showing the branch.**
  - Applications list: a branch column, plus a branch filter for staff with no branch.
  - Case page: the branch in Details, with "Move to another branch" for admins.
  - Team list: a branch column.

## Approaches
- **A. Branch on the user and on the case, with the filter in `scopeFor` (chosen).** It's one place, so every list follows. It's also the same pattern as the stage visibility work.
- **B. Branch as a role scope ("branch" next to all / team / own).** This would mix two different ideas. A loan officer's scope is "all" within a branch, so you'd need a new role for every branch-and-scope combination.
- **C. Separate queues per branch, with their own pages.** This is a lot more UI, and it would still need A's filter underneath, otherwise direct links would leak cases.

## Not in scope
- Branch targets or branch reports beyond the filter.
- Sending cases between branches automatically.
- Branch-specific products or workflows.

## Left to the builder
- The migration (two nullable text columns, indexed).
- The exact wording on the form ("Your nearest branch (optional)").
- Which action counts as "acting on it": any workflow action or take/assign by a staff member with a branch. Notes don't count.
- Test layout, following `tests/stageVisibility.test.js`.
