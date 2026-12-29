# Writes made by GET requests: decision register

Every persistent write a GET request can cause, in Node (the reference) and in Django, with a
proposed treatment for each. Compiled on 8 December 2026 from platform.md §8.1, Node's source
and a scan of every Django GET handler (`@documented("GET", …)`) for write calls, plus the
writes made below the handlers (sessions, caches).

This is not a request for blanket approval. The items fall into three groups:
- **No new decision:** items 1–6 and 9 keep Node's behaviour, or were approved earlier.
- **Owner decision:** items 7 and 8 (D1: keep, as recommended, or move to a POST later), and
  item 11 (D3: how missing offer letters are recovered).
- **Optional, later decision:** item 10 (D2).

Privacy decision #5 is unchanged throughout.

Categories: **A** incidental access auditing · **C** cache maintenance · **R** document recovery ·
**W** business workflow mutation · **F** financial mutation · **O** other persistent state.

| # | GET | Write | Cat. | Node | Django | Treatment |
|---|---|---|---|---|---|---|
| 1 | Every authenticated request, GETs included | `sessions.last_seen_at` updated at most every 5 minutes; an expired session row is deleted when read | O | Same (`api/_lib/auth/sessions.js:103-110`) | Same (`core/security/sessions.py:228-236`) | Keep. The idle timeout depends on it. |
| 2 | `GET /roles` and every permission check | Role list cached under one Redis key, with a TTL | C | In-process memory (`api/_lib/roles.js:21`): no shared write | Redis key (`core/roles.py:215`), cleared on role saves | Keep. An approved infrastructure change: in-process caches go stale across workers. |
| 3 | `GET /applications/{id}` | `audit_log` `application.viewed`, at most once per viewer, case and 30 minutes (Redis key `los:viewed:<viewer>:<case>`) | A | Same (`applications.js:551-558`) | Same (`applications/cases.py:75-78`) | Keep. A compliance record of staff reading personal data. |
| 4 | Staff document download, staff draft read, partner staff list, partner request read and download | `audit_log` `application.document_viewed`, `draft.viewed`, `partner.staff_list_viewed`, `partner.request_viewed`, `partner.document_viewed`: one row per request | A | Same (`applications.js:732`, `drafts.js:77`, `partners.js:55,110,119`) | Same (`applications/files.py:66`, `draft_staff.py`, `partner_routes.py`) | Keep, as for 3. |
| 5 | Privacy search, export and preview (`GET /admin/data-requests?email=`, `/export`, `/preview`) | `audit_log` `privacy.searched`, `privacy.exported`, `privacy.previewed`, with the email in the detail | A | Same (`privacy.js:144,161`) | Same (`privacy/views.py:137-216`) | Keep. The email in these rows is privacy decision #5, which stays exactly as agreed. |
| 6 | `GET /drafts/{id}` (staff), public draft reads | Removes a dangling Redis index entry for a draft whose data has expired | C | Same (`api/_handlers/drafts.js:44`, `api/draft/index.js:162`) | Same (`applications/draft_store.py:65`) | Keep. It deletes only an index entry that points at nothing. |
| 7 | Customer's own download of a stage document (`GET /applications/{id}/documents/{documentId}`, not staff) | Sets `meta.viewedAt` on a system stage document the first time; staff then see "viewed" | W | Same (`applications.js:733-736`) | Same (`applications/files.py:67-70`) | Keep for parity. **D1 (optional)** below. |
| 8 | Privacy search and export, with a linked request | `data_requests.status` open → `in_progress`, `handled_by` = the actor | W | Same (`privacy.js:61`) | Same (`privacy/views.py:82-86`) | Keep for parity. **D1** below. |
| 9 | Node only: first `GET /settings`, legal documents, templates and workflow | Created default rows and published workflow v1 | O | Writes on first read | Done once by the setup migrations; no GET writes | Already approved: fix #3. |
| 10 | `GET /api/cron/purge-expired-drafts` (Bearer `CRON_SECRET`) | The daily maintenance: draft expiry, session purge, offer expiry, retention purge, LMS disbursement reconciliation | F, O | Same (Vercel Cron only sends GET) | Same; beat calls the same code internally | Keep. Guarded by the secret, the day lock and the run mutex. **D2 (later).** |
| 11 | Node only: staff case read, customer case read and customer download of an approved case | Generates a missing offer letter: renders a PDF, writes the blob, inserts `application_documents` | R | Generated on read (`applications.js:644`, `:867`, and `:723` through `customerOfferDocuments`) | **Not generated on read.** Made by the `offer_documents` background task on approval; existing cases repaired with `manage.py recover_offer_documents` | **Owner decision D3.** |

## Detail per item

For every item:
- **Business justification:** as in the Treatment column.
- **Frontend dependency:** none of these writes is triggered on purpose by the frontend; they are side effects of ordinary page loads.
- **Prefetching:** the frontend does not prefetch API URLs.
- **Retries:** browser and proxy retries of a GET can only repeat what a reload would do.

Item by item:

1. **Session refresh.**
   - *Security:* required for the idle timeout. Deleting an expired session on read is fail-safe.
   - *Retries:* harmless. The 5-minute touch interval bounds writes.
2. **Role cache.**
   - *Security:* contains role names and permissions only. Invalidated on every role save.
   - *Retries:* harmless.
3. **`application.viewed` audit.**
   - *Security:* records who read a person's case.
   - *Retries:* throttled to once per 30 minutes per viewer and case, so reloads and retries don't flood the log.
4. **Other access audits.**
   - *Retries:* each GET writes one row. A reload writes another row, as in Node.
   - *Security:* no personal data beyond the document label and the ids.
5. **Privacy audits.**
   - *Security:* the email is in the detail, unchanged under decision #5.
   - *Retries:* one row per request.
6. **Draft index repair.**
   - *Data:* removes only an entry whose draft is already gone, so no data is lost.
   - *Retries:* idempotent.
7. **Stage document read receipt.**
   - *Data:* written once only, and idempotent: the value is set only when none is recorded.
   - *Security:* only the case's own customer, signed in, can trigger it. A staff download never sets it.
   - *Frontend:* the staff case page shows the document as "viewed".
   - *Prefetching:* a link preview or download manager running with the customer's session could mark it viewed. The risk is low: it needs the customer's cookie.
8. **Privacy request start.**
   - *What it changes:* the request's status and handler. The legal due date (`due_at`) does not change.
   - *Retries:* idempotent. It only moves `open` to `in_progress`.
   - *Frontend:* the privacy queue shows the request as in progress after a search.
   - *Security:* needs `privacy.manage`.
9. **Defaults.** No GET writes them in Django.
10. **Daily maintenance.**
    - *What it does:* the same seven steps in Node and Django. Under beat it isn't reached over HTTP at all.
    - *HTTP calls:* when the endpoint is called, it returns the day's stored summary if the day has already run, so a retry or a second cron cannot run it twice. See the recovery evidence in DEPLOY-CUTOVER.md and `tests/test_maintenance_recovery.py`.
    - *Security:* the bearer secret is required, and the edge proxy hides `/api/cron/*` from outside.
11. **Offer letter recovery.**
    - *Node:* a failed generation is retried on every view. Each failure adds another "could not be generated" event.
    - *Django:* the generator catches a render failure itself. It logs the failure and adds one event, and the letter stays missing until someone runs the recovery command. The task redelivers only when a worker dies mid-run.
    - *Frontend:* the customer sees no offer letter, and staff see the event. Parity tests don't reach this path, because generation succeeds there.

## Decisions for the owner

- **D1. The two workflow writes (items 7 and 8).** Keep them as in Node (recommended for the cut-over), or move each to an explicit POST later. Moving them would deviate from Node and needs a frontend change, so it would become an approved correction after cut-over.
- **D3. Missing offer letters (item 11).** Choose one:
  - **(a) Keep reads read-only, with recovery by command.** Staff see the "could not be generated" event, and an operator runs `manage.py recover_offer_documents --apply`. This is today's Django behaviour.
  - **(b) Recommended: as (a), plus a daily automatic retry.** A new maintenance step retries generation for approved cases that have no offer letter. It is idempotent, and protected by the existing per-case advisory lock and the day lock. It needs a small code change, made only after approval.
  - **(c) Restore Node's generation on read.** Exact parity, but GETs would write business records again.
- **D2. The cron endpoint after Node and Vercel retire (item 10, optional, later).** Restrict it to POST, or remove it, once nothing calls it over HTTP. This changes the contract, so it belongs to the Node-retirement phase.
