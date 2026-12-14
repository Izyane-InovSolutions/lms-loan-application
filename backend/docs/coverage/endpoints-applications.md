# Endpoint coverage: applications group

Source of truth: `backend/contract/fragments/applications.openapi.yaml`. Handlers: `api/_handlers/applications.js`,
`drafts.js`, `dashboard.js`, `overview.js`, `reports.js` (all under `/api/v1`, router `api/_lib/http.js`), and the
standalone functions `api/draft/index.js`, `api/draft/documents.js`, `api/ai/analyze-document.js`, `api/ai/prescreen.js`.

31 operations = 24 router tuples (applications 13, drafts 4, dashboard 2, overview 1, reports 4) + 7 standalone methods
(draft/index 4, draft/documents 1, ai/analyze-document 1, ai/prescreen 1).

"DT" = draft token (`Authorization: Bearer <48 hex>`, KV `draftToken:<token>` -> email). Every router error is
`{code, message}`. Every v1 endpoint can also return `401 unauthenticated`, `403 two_factor_setup_required` (when it
calls requireUser), `403 cross_origin` (non-GET), `404/405` router misses and `500 server_error`; these are not
repeated below.

| # | Method | Path | Permission | Source (file:line) | Request (short) | Response (short) | Errors (status code-list) | Side effects | Django | Parity test |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | GET | /api/v1/products | public | api/_handlers/applications.js:1013 | none | `{products, loanTypes, collateralCatalog, creditCheck, applicantVerification, kyc, branches, assistedConsentCode}` | none | refreshCrb() | applications.public; full public payload implemented | Django-green x2: `test_public.py`, complete `test_products.py` |
| 2 | POST | /api/v1/match | public, DT optional | api/_handlers/applications.js:992 | `{loanType, data, income?, commitments?}` | `{income, products[], documentProblems[]}` | 401 invalid_token; 404 not_found | reads KV `aiAnalysis:<email>:<slot>` | applications.matching; server-owned analyses and shared qualification rules | Django-green x2: complete `test_products.py` |
| 3 | POST | /api/v1/applications | public + DT; `assisted` needs session with applications.assist | api/_handlers/applications.js:127 | `{submissionKey, loanType, data, loanData{amount,tenure,productId,matchType,income,commitments,acceptDocumentIssues}, consents{dataProcessing,crb,agentConfirmed}, location{latitude,longitude,accuracy}, referralCode?, branchId?, assisted?, consentCode?}` | `{id, reference}` or `{id, reference, duplicate:true}` | 400 invalid_input, product_unavailable, invalid_amount, invalid_tenure, not_eligible, missing_documents, invalid_collateral, invalid_guarantors, consent_required, agent_confirmation_required, consent_code_required, invalid_consent_code, location_required, invalid_branch; 401 invalid_token; 403 forbidden, staff_account; 409 email_changed, verification_required; 429 invalid_consent_code | inserts application, documents (blob copy), consents, location, events; KV draft/token/otp/kyc-draft deleted; application_drafts row deleted; draft blobs deleted; audit application.submitted; after(): ZRA check, prescreen, CRB pull, pre-approval, staff notifications, LMS sync, stage documents | applications.submission; Celery submission follow-ups | Django-green x2: full test_applications_submit.py (13 tests); collateral/guarantor validation also has golden tests |
| 4 | GET | /api/v1/applications | staff | api/_handlers/applications.js:496 | query page, pageSize, status, loanType, product, channel, assigned, state, lms, sourcedBy, branch, q, sort | `{applications[], products[], total, page, pageSize, statusCounts, stateCounts, slaDays}` | 403 forbidden | none | applications.cases | Django-green x2: full test_applications.py (17 tests) |
| 5 | GET | /api/v1/applications/{id} | staff | api/_handlers/applications.js:639 | path id | ApplicationCase (loadCase) | 404 not_found | KV `los:viewed:<viewer>:<app>` EX 1800 + audit application.viewed (once per 30 min); may generate offer docs | applications.cases; lazy offer generation removed from this read, legacy cases repaired by `manage.py recover_offer_documents` | Django-green x2: full test_applications.py; audit throttling checked |
| 6 | PUT | /api/v1/applications/{id}/branch | staff, role admin | api/_handlers/applications.js:652 | `{branchId: string or null}` | ApplicationCase + `unassigned[]` | 400 invalid_branch; 403 forbidden; 404 not_found; 409 stale | update branch, clear blind assignees, version+1; event `branch`; audit application.branch | applications.operations | Django-green x2: full test_applications.py, including concurrent stale 409 |
| 7 | GET | /api/v1/applications/{id}/documents/{documentId} | any signed-in (staff or customer) | api/_handlers/applications.js:710 | path ids | file bytes; inline/attachment Content-Disposition; `Cache-Control: private, no-store` | 404 not_found; 410 gone; 500 for a non-UUID documentId | staff: audit application.document_viewed (every time); customer: stage doc meta.viewedAt; may generate offer docs | applications.files; #1 path UUID fix | Django-green x2: full test_applications.py; signed/system-document branches still require workflow parity |
| 8 | POST | /api/v1/applications/{id}/lms/send | cases.disburse | api/_handlers/applications.js:746 | none | ApplicationCase | 400 lms_not_configured; 404 not_found; 409 conditions_open, lms_state | lmsSyncStatus pending then synchronous LMS sync (Frappe upload/create); audit application.lms_send; events; notify on failure | applications.operations and applications.lms_sync | Django-green x2: full test_applications.py; offer-condition branches covered by test_workflow_actions.py (test_conditions_hold_the_payout) |
| 9 | POST | /api/v1/applications/{id}/lms/reconcile | cases.disburse | api/_handlers/applications.js:767 | `{found, reference?}` | ApplicationCase | 400 invalid_input; 404 not_found; 409 lms_state | lmsSyncStatus synced/failed; event `lms`; audit application.lms_reconciled | applications.operations | Django-green x2: full test_applications.py |
| 10 | GET | /api/v1/me/applications | customer | api/_handlers/applications.js:852 | none | `{applications[CustomerSummary], earlier[LegacyLms]}` | 403 forbidden | LMS listByEmail | applications.customer | Django-green x2: full test_applications_customer.py (10 tests); auth/customer regressions also passed |
| 11 | GET | /api/v1/me/applications/{id} | customer | api/_handlers/applications.js:873 | path id | `{application, events, documents, offerDocuments, stageDocuments}` | 403 forbidden; 404 not_found | may generate offer docs | applications.customer; generated documents read from storage | Django-green x2: full test_applications_customer.py; signed/approved cases await workflow completion |
| 12 | GET | /api/v1/prefill | public + DT | api/_handlers/applications.js:928 | query type=personal or business | `{formState, from?}` | 400 invalid_input; 401 invalid_token | LMS listByEmail | applications.prefill; shared mapper golden tested | Django-green x2: full test_applications_customer.py |
| 13 | GET | /api/v1/drafts/file | public + DT | api/_handlers/applications.js:975 | query path | file bytes (as #7) | 401 invalid_token; 404 not_found; 410 gone | none | applications.files; matched before /drafts/:id | Django-green x2: full test_applications_customer.py |
| 14 | GET | /api/v1/drafts | drafts.view | api/_handlers/drafts.js:50 | none | `{drafts[], privateCount}` | 403 forbidden | none | applications.draft_staff; role/branch scope, audits, resume/remind implemented | Django-green x2 (8 Dec 2026, final code): `test_drafts.py` |
| 15 | GET | /api/v1/drafts/{id} | drafts.view | api/_handlers/drafts.js:74 | path id | `{draft, data, loanData, documents[{path,filename}]}` | 404 not_found | audit draft.viewed (every time); stale summary row deleted | applications.draft_staff; role/branch scope, audits, resume/remind implemented | Django-green x2 (8 Dec 2026, final code): `test_drafts.py` |
| 16 | POST | /api/v1/drafts/{id}/resume | drafts.view + applications.assist | api/_handlers/drafts.js:91 | none | `{draftToken, draft}` | 403 forbidden; 404 not_found | KV `draftToken:<t>` EX 604800; audit draft.resumed | applications.draft_staff; role/branch scope, audits, resume/remind implemented | Django-green x2 (8 Dec 2026, final code): `test_drafts.py` |
| 17 | POST | /api/v1/drafts/{id}/remind | drafts.view | api/_handlers/drafts.js:102 | none | `{ok:true, remindedAt}` | 403 no_consent, forbidden; 404 not_found; 429 recently_reminded; 502 email_failed | reminder email; remindedAt set; audit draft.reminded | applications.draft_staff; role/branch scope, audits, resume/remind implemented | Django-green x2 (8 Dec 2026, final code): `test_drafts.py` |
| 18 | GET | /api/v1/dashboard | staff (sections by reports.team, system.health, cases.work, drafts.view, applications.assist) | api/_handlers/dashboard.js:29 | query days 7-365 (default 30) | DashboardResponse | 403 forbidden | none | reports.dashboard.dashboard | Django-green x2 (2026-12-08, slot 9): full test_dashboard.py 13/13 both runs; unit tests/test_reports_views.py (scope leakage, empty data, `days` parsing, DB-zone day buckets) |
| 19 | GET | /api/v1/referrals/{code} | public | api/_handlers/dashboard.js:228 | path code | `{referrer: {firstName, role, roleLabel, code} or null}` | none | none | reports.dashboard.referral | Django-green x2: test_dashboard.py::test_referral_banner (in the 13/13 runs) |
| 20 | GET | /api/v1/overview | staff (sections audit.view, team.lead) | api/_handlers/overview.js:15 | none | `{role, permissions, userCounts?, recentActivity?, activityByDay?, team?}` | 403 forbidden | none | reports.overview.overview | Django-green x2: test_dashboard.py overview tests (in the 13/13 runs); unit test for Node's activityByDay ISO-slice day label (kept as Node) |
| 21 | GET | /api/v1/reports/branches | signed-in, role admin | api/_handlers/reports.js:306 | query period | `{period, label, dates, branches[], totals}` | 400 invalid_period; 403 forbidden | none | reports.performance.branch_report | Django-green x2: full test_reports.py 9/9 both runs; unit tests for Lusaka-midnight months, exact numeric sums, empty data |
| 22 | GET | /api/v1/reports/branches/{id} | signed-in, role admin | api/_handlers/reports.js:339 | path id (branch id or `none`), query period | `{period, label, dates, branch, figures, staff[], stages[]}` | 400 invalid_period; 403 forbidden; 404 not_found | none | reports.performance.branch_detail | Django-green x2: test_reports.py branch tests (in the 9/9 runs) |
| 23 | GET | /api/v1/reports/agents | reports.team | api/_handlers/reports.js:189 | query period | `{period, label, dates, scope, agents[], totals}` | 400 invalid_period; 403 forbidden | none | reports.performance.agent_report | Django-green x2: test_reports.py agent tests (in the 9/9 runs); unit tests for reach and branch-scoped figures. Totals keep Node's left-to-right double addition |
| 24 | GET | /api/v1/reports/agents/{id} | reports.team | api/_handlers/reports.js:216 | path id, query period (invalid ignored) | `{scope, agent, periods[], recent[]}` | 403 forbidden; 404 not_found | none | reports.performance.agent_detail | Django-green x2: test_reports.py agent tests (in the 9/9 runs). Fix #1: a 36-char non-UUID id is 404 (Node 500) |
| 25 | POST | /api/draft | public; DT optional; session optional (assisted) | api/draft/index.js:115 | `{email, loanType?, currentStep?, personalData?, businessData?, loanData?, assisted?, referralCode?, verificationTicket?, kycReference?}` | `{draftToken, draft, filingBranch}` | 400 (no code) "A valid email address is required."; 401 verification_required; 409 draft_exists; 503 busy (#18) | KV `draft:<email>` (NX when new) + `draftToken:<t>` EX 604800; ticket consumed; kyc-draft; application_drafts upsert | applications.draft_public; aliases/tickets/attribution/storage/index implemented | Django-green x2 (8 Dec 2026, final code): `test_drafts.py` (23 tests, including staff); #4 codes asserted conditionally |
| 26 | PUT | /api/draft | DT | api/draft/index.js:165 | same fields minus email | `{draft, filingBranch}` | 400 invalid_ticket; 401 invalid_token; 409 email_in_use; 503 busy (#18) | KV draft under every alias (max 5) + token re-pointed, EX 604800; application_drafts upsert | applications.draft_public; aliases/tickets/attribution/storage/index implemented | Django-green x2 (8 Dec 2026, final code): `test_drafts.py` (23 tests, including staff); #4 codes asserted conditionally |
| 27 | GET | /api/draft | DT | api/draft/index.js:211 | none | `{draft, filingBranch}` | 401 invalid_token; 404 (no code) "Draft not found." | none | applications.draft_public; aliases/tickets/attribution/storage/index implemented | Django-green x2 (8 Dec 2026, final code): `test_drafts.py` (23 tests, including staff); #4 codes asserted conditionally |
| 28 | DELETE | /api/draft | DT | api/draft/index.js:219 | none | `{message:"Draft cleared."}` | 401 invalid_token | blobs deleted; KV draft aliases, token, kyc-draft deleted; application_drafts row deleted | applications.draft_public; aliases/tickets/attribution/storage/index implemented | Django-green x2 (8 Dec 2026, final code): `test_drafts.py` (23 tests, including staff); #4 codes asserted conditionally |
| 29 | POST | /api/draft/documents | DT | api/draft/documents.js:23 | multipart `fieldKey`, `file` (4.5 MB) | `{fieldKey, url, pathname, filename, contentType, size, uploadedAt}` | 400 (no code) bad multipart or missing fields, unsupported_type, infected; 401 invalid_token; 404 (no code); 405; 413 (no code); 503 scan_unavailable or busy (#18) | blob put; KV draft updated EX 604800; application_drafts upsert; optional ClamAV | applications.draft_public; aliases/tickets/attribution/storage/index implemented | Django-green x2 (8 Dec 2026, final code): `test_drafts.py` (23 tests, including staff); #4 codes asserted conditionally |
| 30 | POST | /api/ai/analyze-document | DT | api/ai/analyze-document.js:46 | multipart `docType`, `file`, `fieldKey?`, `productId?` | `{status:"analyzed", analysis}` or `{status:"skipped", reason}` | 400 bad_request, (no code) unknown docType; 401 invalid_token; 405; 413 file_too_large; 429 quota_exceeded; 502 check_failed; 503 ai_unavailable, provider_unavailable; 504 timeout | AI quota counters; KV `aiAnalysis:<email>:<fieldKey>` EX 604800; AI provider call | ai.routes; eight model adapters/four OCR engines | Django-green x2: full test_ai.py (9 tests), including analysis-to-submission; deadline cancellation unit tested |
| 31 | POST | /api/ai/prescreen | DT | api/ai/prescreen.js:25 | `{loanType, applicant, loan, documents[]}` | `{prescreen}` | 400 (no code); 401 invalid_token; 405; 429 quota_exceeded; 502 check_failed; 503 ai_insights_off, ai_unavailable, provider_unavailable; 504 timeout | AI quota counters; AI provider call | ai.routes; #4 uniform standalone errors/security | Django-green x2: full test_ai.py; adapter/OCR/cloud/quota golden tests |

## Gotchas for the Django port

### Visibility, roles and branches
- **One scope function for everything staff see.** `scopeFor(viewer)` (`api/_lib/applications.js:49`) is the AND of three rules.
  The role scope (`all` = no limit; `team` = sourced by or assigned to them, assignedRm = them, or sourced by someone whose
  managerId is them; `own` = sourced by or assignedOfficer = them; unknown scope = nothing). The stage rule
  (`visibility.js:184`): cases at a workflow state their role works on in that case's own workflow version (null version
  means the published one), OR cases they worked on (sourced, assigned officer/RM/stateAssignee, any timeline event by them,
  or, for team leads, sourced by their reports). The branch rule (`visibility.js:203`): staff with a branchId see their
  branch plus cases with no branch. Admin, customer and partner-scope staff skip the stage and branch rules. The list,
  the tab counts, the dashboard, `findVisibleApplication` and the agent detail `recent` all use it.
- **404, never 403, for cases you can't see.** That includes ids that aren't UUID-shaped (`^[0-9a-f-]{36}$`, case-insensitive),
  for applications, drafts and agents. Only `documentId` on #7 isn't checked, so a bad value there returns 500 from Postgres.
- **Customers** see rows where `customerId = me OR applicantEmail = my email`. On #7 they get 404 for `system` documents
  unless it's their current offer letter or agreement (signed copy first), or a stage document sent to them or its signed copy.
- **The `branch` list filter** is ignored unless the viewer is an admin or has no branch. Staff with a branch always stay on their own.
- **Drafts scope** (`api/_lib/drafts.js:306`): a draft is listable only when `startedByStaff` or `contactConsentAt` is set. Role scope
  then applies as for applications. The branch rule covers drafts sourced by no one, or by someone at the viewer's branch or with
  no branch. `privateCount` counts non-listable drafts, and only for scope `all`.
- **`lmsHealth` on the dashboard is not scoped.** It counts every application.
- **Branch reports** use `requireUser(req)` with no staff flag, so the check is `role === 'admin'` and the message is
  "Only an administrator can see branch performance.". Agent reports need `reports.team`. Who they cover depends on scope:
  `all` means everyone, `team` means people whose managerId is the viewer, anything else means just the viewer.

### Pagination and sorting
- `page` = `max(1, Number(x) || 1)`. `pageSize` = `min(200, max(1, Number(x) || 25))`, so `0` becomes 25. Sorts: newest
  (default, submittedAt desc), oldest, amount (desc), updated (updatedAt desc). There is no tie-breaker, so an
  `ORDER BY` without one is parity.
- `statusCounts` and `stateCounts` reuse every list filter except `status` and `state`. Rows with a null state are
  left out of `stateCounts`.
- Drafts list: SQL `LIMIT 200` ordered by lastSavedAt desc, then expired rows are dropped in code, so it can return fewer than 200.
- Agent report order: submitted desc, then disbursedValue desc, then name (`localeCompare`). Disabled and deleted agents are
  listed only when `submitted` or `drafts` is above 0. A deleted agent's `email` is null.
- Report periods use the Lusaka calendar (UTC+2 all year, `src/config/reportPeriods.js`). `to` is exclusive. Each figure is counted
  by its own event date. Payouts use the first `disbursed` event on the timeline, falling back to `updatedAt`. Closings use the first
  `withdrawn`/`expired` event, then `withdrawnAt`, then `updatedAt`. `approved` in reports means "decided and not declined". On
  the dashboard it means status in approved/accepted/disbursed.
- An invalid `period` on `/reports/agents/{id}` is silently ignored. On the other three report endpoints it's a 400 `invalid_period`.

### Optimistic concurrency and idempotency
- `PUT /applications/{id}/branch` runs `UPDATE ... WHERE id AND version = <read version>`, sets `version + 1`, and returns 409 `stale`
  with "Someone else has updated this case. Refresh and try again." when nothing matched. The frontend checks `code === 'stale'`
  (`src/admin/case/CasePage.jsx:173`).
- Submitting is idempotent on `submissionKey`, which has a unique index. A repeat returns 200 `{id, reference, duplicate: true}`. The lookup
  runs after the token, assisted, key-length and loanType checks and before all other validation.
- `POST /api/draft` claims a new address with `SET NX`. A lost race returns 409 `draft_exists`.

### Draft token and the KV store (Redis)
- Keys and TTLs. `draftToken:<48-hex>` holds the email for 604800 s and is refreshed on every PUT. `draft:<email>` holds the JSON
  record for 604800 s and is written under each of up to 5 aliases. `aiAnalysis:<email>:<slot>` lasts 604800 s.
  `verify-ticket:<48-hex>` is read once and then deleted. `kyc-draft:<draftId>` lasts 604800 s and `kyc-lookup:<ref>` 1800 s.
  `los:viewed:<viewerId>:<appId>` lasts 1800 s. OTP keys look like `otp:consent:<email>`, with attempt counters.
  AI quota counters are `aiQuota:<email>`, `los:ai-ip:<sha256(ip)>` and `aiQuota:global`, each INCR'd with EXPIRE 86400 on
  the first hit. Their limits come from env `AI_DAILY_LIMIT_PER_APPLICANT` (60), `_PER_IP` (300) and `_GLOBAL` (5000).
  Every call counts against all three, even when it is refused.
- **Upload writes one key only.** `/api/draft/documents` writes `draft:<token email>` and skips the aliases. `PUT /api/draft` rewrites every alias.
- **Draft writes are serialized (Django fix #18).** Node (until 14 December 2026, and in production until that fix is deployed) read, changed and wrote the whole draft without a lock, so simultaneous uploads (or an autosave during one) overwrote each other's `documents`; Node now takes the same `draftLock:<email>` (`api/_lib/draftLock.js`). Django takes `draftLock:<email>` and a WATCH/MULTI transaction for every draft write, keeps stored documents on saves, and answers 503 `busy` when the wait budget runs out.
- `PUT /api/draft` never fails because the draft is missing from KV. It starts again from `{documents:{}}`.
- `GET /api/v1/drafts/{id}` on a draft whose KV record is gone or has a different id deletes the summary row, then returns 404
  "This draft has expired or been submitted.".
- `application_drafts` indexing is best-effort and never fails a save. Keep it that way.

### Standalone endpoint quirks (keep them)
- No same-origin check and no `Cache-Control: no-store`. Errors are sometimes `{message}` with no `code`: POST /api/draft 400,
  GET /api/draft 404, every 405 (`{"message":"Method not allowed"}` with `Allow`), the multipart 400s and 413 on draft/documents,
  the unknown docType 400 on analyze-document, and the 400 on prescreen.
- `/api/draft` with any method other than POST and no valid token returns 401 `invalid_token` before the 405 check.
- `POST /api/draft` returns **401** `verification_required`, while submit returns **409** `verification_required`. The frontend keys on
  `code` (`src/services/draftApi.js:30`), and any other 401 on a token endpoint drops the token (`DashboardPage.tailwind.jsx:1509`).
- server.js parses JSON for every non-multipart POST/PUT/PATCH/DELETE: 400 `{"message":"Invalid JSON body."}` and 413
  `{"message":"The request is too large."}` above 6 MB. An unhandled error in a standalone file gives 500
  `{"message":"Something went wrong on our side."}`. In the v1 router it gives `{code:"server_error", message:"Something went wrong on our side. Please try again."}`.

### Multipart limits and file checks
- Max file is 4.5 MB (4718592 bytes) through formidable. The client checks at 4 MB.
  `/api/draft/documents` 413 has no code: "That file is too large. Upload a file of 4 MB or less.".
  analyze-document 413 is `file_too_large`: "That file is too large to check.".
- The type comes from magic bytes only (`fileChecks.js:19`): `%PDF-`, JPEG, PNG, WEBP, HEIC brands. Draft uploads take PDF only, unless
  the fieldKey ends in `passportPhoto` or `acceptsPhotos(slot)`. The stored contentType is the sniffed one. The returned `size` is
  formidable's size. The original filename is kept.
- Optional ClamAV via `CLAMAV_HOST`/`CLAMAV_PORT`. It fails open unless `CLAMAV_REQUIRED=true`, which makes it 503 `scan_unavailable`.
  Infected files are 400 `infected`.
- File responses (#7, #13) are served inline only for pdf, jpeg, png, webp and gif. Everything else is `application/octet-stream` with
  `attachment`. The filename has `"`, `\`, CR and LF removed. `Cache-Control: private, no-store`.

### AI
- analyze-document checks that a provider is configured *before* reading the body. A non-PDF/photo, a type the model can't read,
  or a custom document that isn't in the product returns **200** `{status:"skipped", reason}`, not an error. The quota is spent only after
  those checks pass. The KV analysis is saved only when `fieldKey` is non-empty. At submit it's matched to the draft file by `filename` and `size`.
- prescreen checks `ai.enabled !== false && ai.insights !== false` (503 `ai_insights_off`), then the provider (503 `ai_unavailable`).
- Error mapping (`ai/errors.js:40`): Timeout/Abort gives 504 `timeout`. A provider 402/403/429/5xx, or quota/billing words in the message,
  gives 503 `provider_unavailable`. Anything else gives 502 `check_failed`. The frontend branches on these codes and on statuses 401/413/429/504
  (`src/services/aiApi.js:34-75`). A 503 with no code, or with `ai_unavailable`/`ai_insights_off`, hides the AI features.
- Call budget: `AI_TIMEOUT_SECONDS` (85 s). Fallback providers, retries at 1.5 s and 4 s, optional OCR.

### LMS hand-off
- States: `not_configured`, `waiting`, `pending`, `sending`, `synced`, `failed`, `uncertain`. Send is allowed from waiting, pending or failed.
  `uncertain` must be reconciled first. Send runs the sync **synchronously inside the request**. It claims the case with
  `UPDATE ... WHERE lmsSyncStatus IN (pending, failed, not_configured)` and sets `sending`. On a resend (`lmsAttempts > 0`) it first
  asks the LMS for our reference to avoid filing the loan twice. No reply from the LMS gives `uncertain`, which is never retried automatically.
  The cron retries `failed` up to 3 times, and `sending` left over 15 min becomes `uncertain`. Those jobs belong to another group.
- Open offer conditions block the send: 409 `conditions_open`, "Tick off the offer’s conditions first: a; b.".
- Reconcile with `found:false` sets `failed` with lmsError "Confirmed not in the LMS; ready to send again.".

### Background work (after the response)
- Submit runs these after responding: `verifyApplicationWithZra`. Then, in order: `runPrescreen`, `autoPullCreditReport`, `enterPreApproval`,
  a `new_application` notification to credit staff of the branch, `team_application` to the assigned RM when that isn't the sourcer,
  and the LMS queue and sync when the start state has `handToLms`. Separately, `issueStageDocuments` runs when the start state has documents.
  Failures are logged and sent to the error log, never to the client. Use Celery or on_commit tasks, and keep the order inside the prescreen chain.
- GET case, customer detail and customer document view can create offer letter and agreement PDFs synchronously (`ensureOfferDocuments`).
  It is de-duplicated within one process.

### Submit specifics
- Bearer token email must equal the form email, else 409 `email_changed`. Documents must be in `draft.documents` **and** still be referenced
  by a `{"__draftFile__": "<path>"}` marker in `data`. Only slots the product asks for, plus collateral proofs `collateral.<i>.<n>`, are filed.
- `data` is changed before it's stored: collateral is stamped or removed, guarantors are cleaned or removed, and `eligibility` is added.
- Reference is `LOS-<current year>-<6-digit nextval('application_reference_seq')>`, created inside the transaction.
- Assisted consent: Settings `customerOptions.assistedConsentCode !== false` requires an OTP with purpose `consent`. Errors reuse the OTP text
  with "The code entered" replaced by "The customer’s code", and keep the OTP status (400, or 429).
- Location is mandatory: lat within ±90, lng within ±180. It's stored to 6 decimals and accuracy is rounded. The event text is "GPS location recorded at submission[ by the agent’s device]: lat, lng[, accurate to about N m]".

### Number and date shapes
- Money columns and location lat/lng are `numeric(..., mode:'number')`, so Node sends **JSON numbers**, not strings. That breaks the general README rule.
  Aggregates are converted with `Number()` and come out as numbers. `count(*)::int` gives integers.
- Draft KV timestamps (`savedAt`, `uploadedAt`, `contactConsent.at`, `verified.at`) are epoch **milliseconds**. DB timestamps are ISO strings.
- `trend[].day`, `decisions[].day` and `activityByDay[].day` are `YYYY-MM-DD`. The dashboard uses Postgres `date_trunc` in the DB session time zone. Node never sets one, so that is the server default (Africa/Lusaka in deploy/docker/compose.yaml); Django runs its session in UTC and buckets in `pg_settings.reset_val` instead (reports/common.py `DB_TIME_ZONE`), reproducing Node, including `activityByDay` labelling each day with the UTC date of that midnight.
  Overview uses `toISOString().slice(0,10)`.

### Messages and codes the frontend matches
- `draft_exists`, `email_in_use` (`src/services/draftApi.js:95`, `useApplicationDraft.js:356,654`), `verification_required`, `invalid_token`,
  `stale`, `not_eligible` (`src/config/creditRules.js:106`), and the AI codes above. The message text is shown to users as is, so keep the
  exact wording, including typographic apostrophes (’).
