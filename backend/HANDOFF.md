# Handoff: finish the Django REST backend for the Loan Origination System

> **15 December 2026: the Node backend is removed on branch `chore/remove-node`** (see
> [docs/NODE-RETIREMENT.md](docs/NODE-RETIREMENT.md)). The frontend is now in `frontend/`, the
> Docker and Linux deployments are in `backend/deploy/` alone, and the parity harness runs
> against Django only (`backend/parity/stack.env`). Everything below is history from before that
> branch: its paths to `api/`, `server.js`, `deploy/`, `node.env` or the root `src/` refer to
> commit `6bf11c9`.

**Updated 14 December 2026, Africa/Lusaka.**

- **Status:** phases 2–5 are complete and verified on disposable databases. The work is committed (signed) on `feat/django-backend`, and a Draft PR is open; neither is merged.
- **Not done:** production cut-over has NOT happened. It needs the owner's written go-ahead (docs/DEPLOY-CUTOVER.md).
- **Phase 6** (removing Node) needs separate approval (docs/NODE-RETIREMENT.md).
- **Production today:** Vercel's Git integration deploys `main` (docs/DEPLOY-CUTOVER.md §0). Never merge this branch without the go-ahead.

The sections after "Final state" are history. Where they disagree, "Final state" wins.

## Configuration from other systems, Phase 2: hardening (21 December 2026)

Backend only, on disposable databases and containers. **Not committed:** the proposed commit is [docs/integrations/MANIFEST.md §4](docs/integrations/MANIFEST.md#4-phase-2-the-proposed-commit), waiting for the owner's approval. Start with [docs/integrations/PHASE2.md](docs/integrations/PHASE2.md).

- **Adds:**
  - `LOS_SECRETS_PREVIOUS_KEYS` and `manage.py reencrypt_integration_secrets`, so a new `LOS_SECRETS_KEY` doesn't lose connections' credentials;
  - checks that refuse a switch without a running scheduler or with credentials the deployment can't read; the database role is reported;
  - one reading of the configuration for each Celery task.
- **Upgrades** (within major versions): `djangorestframework` 3.18.3, `cryptography` 50.0.2, and for the parity tests `pytest` 9.0.3 and `werkzeug` 3.1.9. `pip-audit` finds no known vulnerability. Recreate a venv from `requirements.txt`: an existing `.venv` still has the old versions.
- **Tests:** seven new `test_integrations_*.py` files run with the suite. `tests/provider_simulator.py` is a test-only REST and SOAP simulator, used by `test_integrations_simulator.py` and runnable on its own ([docs/integrations/SIMULATOR.md](docs/integrations/SIMULATOR.md)). It is not FLEXCUBE. Two files are run by hand, not by the suite:
  - `tests/perf_integrations_load.py`;
  - `tests/drill_integrations_infrastructure.py`, which really stops PostgreSQL, Redis and workers in containers it creates and removes.
- **Documents:** UAT pack ([docs/integrations/UAT.md](docs/integrations/UAT.md)), monitoring, recovery, cut-over (§5), decisions B-13 to B-16. The API is unchanged: the served schema is byte-identical to `0388b17`.
- **Still needs others:** a real provider's specification and test environment, an independent penetration test, UAT run and signed by the business, and the deployment's controls ([docs/integrations/READINESS.md](docs/integrations/READINESS.md)).

## Configuration from other systems (18 December 2026)

Backend only, tested on disposable databases. **Committed** (signed, on `feat/django-backend`, 18 December 2026) as an internally verified milestone; not pushed, merged or deployed, and not production-ready. It lets products, prices, limits and lending rules come from an LMS or core banking system, category by category, instead of from Settings. Nothing changes until two people switch a category. Start with [docs/integrations/README.md](docs/integrations/README.md).

- **Adds:**
  - the app `integrations/`, with migrations `0001_initial` (14 tables, five triggers) and `0002_source_overridable_fields` (one nullable column). Both reverse, but reversal is refused while it would change what is in use;
  - 45 operations in `contract/openapi.integrations.yaml`;
  - the scheduled task `los.integrations.tick`;
  - the settings `LOS_CURRENCY`, `LOS_INTEGRATION_PRIVATE_HOSTS`, `LOS_INTEGRATIONS_SECONDS` and `LOS_INTEGRATION_EXTRA_ADAPTERS`;
  - `lxml` declared in `requirements.txt` (it was already installed, with `zeep`).
- **Changes:** every reader of products and collateral now goes through `integrations/effective.py`, which gives exactly what Settings gives while everything is internal, and reads it once per request. Submission and approval also keep a snapshot. The existing API is unchanged ([docs/integrations/API-PRESERVATION.md](docs/integrations/API-PRESERVATION.md)), except one refusal on `PUT /settings/{key}`, which the owner approved on 18 December 2026.
- **Audited** against the specification on 18 December 2026: [docs/integrations/TRACEABILITY.md](docs/integrations/TRACEABILITY.md). Which files are this work's, and the commit proposed for them: [docs/integrations/MANIFEST.md](docs/integrations/MANIFEST.md). `ai/engine.py` and the two deleted Business Case documents belong to other work and are left out.
- **Not verified against any real system:** no LMS or FLEXCUBE specification or test environment was available. What is outstanding is in [docs/integrations/READINESS.md](docs/integrations/READINESS.md), [docs/integrations/ISSUES.md](docs/integrations/ISSUES.md) and [docs/integrations/DECISIONS.md](docs/integrations/DECISIONS.md). Switching on a category while Node still serves any route is unsafe: [docs/integrations/CUTOVER.md](docs/integrations/CUTOVER.md).

## Loan buyouts and non-performing accounts (17 December 2026)

Built with its applicant, staff and settings pages, tested on disposable databases, and committed to `feat/django-backend` on 17 December 2026 (not merged). It is switched off by default, and runs on Django only. Start with [docs/loan-buyouts.md](docs/loan-buyouts.md).

- **Adds:** migrations `db/0002_loan_buyouts` and `db/0003_buyout_controls` (eleven tables and one trigger on `applications`, reversible), 37 operations, the permission `obligations.verify`, the setting `loanPurposes`, the scheduled task `los.maintenance.obligations` and the report `GET /reports/obligations`.
- **Done and tested, requirement by requirement:** [docs/LOAN_BUYOUT_COMPLETION_MATRIX.md](docs/LOAN_BUYOUT_COMPLETION_MATRIX.md). Results are in the guide's Tests section.
- **Waiting for people:** [docs/LOAN_BUYOUT_OUTSTANDING_DECISIONS.md](docs/LOAN_BUYOUT_OUTSTANDING_DECISIONS.md). No credit rule has been approved by anybody.
- **Before switching on:** [docs/LOAN_BUYOUT_RELEASE_CHECKLIST.md](docs/LOAN_BUYOUT_RELEASE_CHECKLIST.md). The system refuses while Node answers any route or runs background work, and the database refuses to let Node approve, book or pay out such a case.
- **Not part of this work:** `ai/engine.py` has an unfinished local change (`checkDocs`, `checkOcr`) that uses names the file doesn't define. It was there before and is left as it was.

## Final state (14 December 2026)

| Check | Result on the final code |
|---|---|
| Parity, Django against Node snapshots | **963 normal tests passed twice** (slot groups 138 + 340 + 264 + 221), and **64 ZRA UAT tests passed twice** |
| Django unit, golden and integration suite | **842 passed**, 0 failed. 7 skipped: the live ClamAV tests, which need a disposable clamd and pass with one. |
| Golden tests without Node (`LOS_GOLDEN_OFFLINE=1`) | **373 passed**. 6 skipped: live interop with a running Node, which no fixture can replace. Fixtures recorded from Node v24.14.1 at b834bd1 (`tests/golden/README.md`). |
| External integrations (`tests/test_integration_*.py`) | 212 passed: ClamAV live with EICAR, SMS against a stub, AI and ZRA timeouts and errors against stubs |
| Schema | `spectacular --validate --fail-on-warn` clean. `contract_diff`: 169/169 operations match. `makemigrations --check` clean. |
| ZRA UAT page, in the production Docker image | 30/30 checks. The page, its 5 assets and the schema load. Swagger UI initialises in headless Chromium. Authenticate and lookup work through "Try it out", against the ZRA stub. Non-loopback callers get 404. With `NODE_ENV=production` every UAT route is 404, even from loopback. |
| Daily maintenance recovery | `tests/test_maintenance_recovery.py`: a killed run is taken over. The replay repeats no email, digest or LMS hand-off. A failed step is caught up the next day. |
| Production copy | `sanitize.sql` checked on a seeded copy: 22 foreign keys, 0 orphans, email links kept, no seeded personal value left. The documented on-host procedure was run end to end against a simulated production database, and `production_copy.sh` passed. |
| Linux | `install-django.sh` rehearsed on Ubuntu 24.04 (systemd container): install, prepare, a switch per group, a one-group rollback and a full rollback. Its fixes are in the script. |
| Docker, takeover, Celery | As on 8 December (below): `docker.sh`, `takeover.sh` and `celery.sh` passed |

Fixed on 14 December:

- **Connections:** Django now sends `Content-Length` on buffered responses, as Node does.
  - Without it, waitress closed every connection. Heavy parity runs on Windows then ran out of client ports, which caused the intermittent ZRA UAT setup error (`WinError 10048`).
  - A bounded reproduction passed 24/24 after the fix, half of it under 16 threads of load.
- **SMS:** a whole-call 15 s deadline, matching Node's `AbortSignal.timeout`, and the `[sms] could not text …` warning on failure.
- **One V8 date parser:** shared by privacy and case work (`core/security/_js.py`), and checked against Node's own results (`tests/js_date_golden.json`).
- **Overdue digest:** sent at most once per day by beat (`los:cron:digest:<date>`).
- **Single owner of the daily run:** Node's cron or scheduler until the last switch, then beat.

Still open for the owner:

- the production layout and data move off Vercel (DEPLOY-CUTOVER.md §0);
- decisions D1–D3 in docs/GET-WRITES-REGISTER.md;
- the cut-over date;
- three pre-existing Node items:
  - Node's `deploy/nginx.conf` has no `/healthz` location;
  - `deploy/update.sh` restarts Node after a cut-over;
  - `LOS_SECRETS_KEY` is 44 characters, under Django's 50 (check `--deploy` W009).

## Earlier final state (8 December 2026, afternoon)

| Check | Result on the final code |
|---|---|
| Parity, Django vs Node snapshots | **963 normal tests passed twice** (slot groups 138 + 340 + 264 + 221) and **64 ZRA UAT passed twice** |
| Django unit and golden suite | **716 passed**, 0 failed, 0 skipped |
| Schema | `spectacular --validate --fail-on-warn` clean; `manage.py contract_diff`: 169/169 operations match the contract (approved overlays #4, #14, #17), and the one only Django has (#20) |
| Coverage tables | every row in `docs/coverage/endpoints-*.md` is Django-green x2 |
| Takeover | `deploy/rehearsal/takeover.sh` passed: only Django bookkeeping added, 0 LOS rows changed, Drizzle 23 rows unchanged |
| Production-copy rehearsal tooling | `deploy/rehearsal/sanitize.sql` and `production_copy.sh`, both tested on a disposable copy (both refuse non-rehearsal databases) |
| Celery | `deploy/rehearsal/celery.sh`: 13 call sites, unsafe payloads refused before Redis, one maintenance run across two workers, fallback without Redis |
| Docker | `deploy/rehearsal/docker.sh` passed (disposable `los-rehearsal` project). Covers: Node stack, then the edge with all groups on Node, then all on Django (ETag/304, page no-cache, assets immutable). A Node session is accepted by Django. Node's daily claim stops a second run; after that claim, beat runs exactly once with a 36 h lock. Then a one-group rollback and a full rollback to Node. Drizzle stays at 23 rows. |

Done this session, beyond the earlier sections:

- **Fix #12:** complete.
- **Fix #17 (stale branding):** `version`, ETag, `no-cache` and 304. Includes:
  - the `BrandingProvider.jsx` change;
  - `no-cache` for the page and `immutable` for assets on nginx and the Docker edge;
  - the harness check (`parity/harness/branding_fix.py`, called by `Recorder.add` before normalising).
- **Swagger from the contract:** `@documented` on every route; `contract_diff`; CI `django` job.
- **Deployment:**
  - Docker: `deploy/docker/` (Dockerfile, edge Caddyfile, compose override).
  - Linux: `deploy/linux/` (systemd units, nginx with route groups, `install-django.sh` with prepare, switch and rollback).
  - Docs: `docs/DEPLOY-DOCKER-DJANGO.md`, `docs/DEPLOY-LINUX-DJANGO.md`, `docs/DEPLOY-CUTOVER.md`, `docs/NODE-RETIREMENT.md`.
- **New management commands:** `create_admin`, `import_local_kv` (Node's file store into Redis), `recover_offer_documents`, `contract_diff`.
- **Writes made by GET requests:** audited (`docs/coverage/platform.md` §8.1). The privacy request open→in_progress write is flagged for the owner.


## Current checkout and working constraints

- The branch is still `feat/django-backend`.
  - On 14 December the work was committed in signed groups and pushed. A Draft PR to `main` was opened.
  - Pushes and further Draft-PR updates are authorized; merging is not.
  - Run `git status` first and preserve any new work.
- `api/`, `server.js`, the root deployment files (`deploy/`, `Dockerfile`, `vercel.json`), `index.html`
  and `vite.config.js` have no changes from this work. Outside `backend/`, only these changed:
  - `src/components/brand/BrandingProvider.jsx` (fix #17);
  - `.github/workflows/ci.yml` (the `django` job);
  - `.gitignore`.

  Node remains the reference. Do not port by changing Node.
- Never open `.env`, `.env.local` or `.env.e2e`. Use the isolated parity stack only.
- The review is already done: at least 31 operations across all five groups were checked.
  Read [the review and evidence](docs/coverage/review-2026-12-04.md),
  [the decision ledger](docs/coverage/README.md) and [the harness README](parity/README.md).
- No sub-agents are running. The pasted earlier three-agent attempt is historical.
- **Runtime state:** no running Docker containers matched `los-parity-*` when this handoff
  was updated. Earlier stacks used slots 3–7; start the needed stacks again. Old PID files
  and `.run` logs are historical, not proof that a service is running. No command session
  is currently running.

## Decisions approved since the original handoff

These are settled. Do not ask the owner to approve them again. Keep Node snapshots intact;
use narrow Django assertions/`fixed` markers for approved differences.

| # | Approved Django behavior | Current state |
|---|---|---|
| 10 | Reject malformed stored password hashes instead of accepting arbitrary passwords. | Foundation implementation and golden/regression tests exist. |
| 11 | JSON sent to an upload endpoint returns 400 `bad_upload` immediately. | Shared upload reader and AI upload reader implement this; regression coverage exists. |
| 12 | Reject negative monetary input such as `"-5"`, instead of stripping its sign and saving 5. | `applications.eligibility.amount_of` and newly ported workflow figures reject it. Valuation routes and remaining parsers still need completion/audit and dedicated regressions. |
| 13 | Trim surrounding branding-colour whitespace and save the intended colour. | Implemented, with conditional parity assertion and unit coverage. |
| 14 | Every API JSON parser error uses `{code, message}` and `Cache-Control: no-store`, including malformed/oversized v1 JSON. | Implemented in middleware and covered by conditional parity assertions. |
| 15 | The first legacy-settings workflow publication identifies the saving admin. | Implemented. Owner approved retaining that attribution rather than Node's lazy-startup `publishedBy: null` race. |
| 16 | The first custom-template overview includes published version 1 in both published and history. | Implemented. Defaults are created on document-kind save/setup, avoiding Node's first-read history race. |

The original #1–#4 fixes remain approved. #5 (older privacy audit emails) remains open: keep
Node's behavior. #6–#9 and the other suspected bugs remain unchanged, including Boolean
retention periods, list-valued OTP email, duplicate security roles, unchanged-name audit
entries, the empty KYC API-key header and the unreachable draft reminder refusal.

## Verified progress

**Reference harness revalidation is complete:** all **1,027 Node tests compared cleanly
twice** after the harness repairs: 963 normal tests and 64 open-gate ZRA UAT tests per round.
The normal set ran in disjoint groups of 514 and 449; ignored manifests are
`parity/.run/normal-group-{0,1}.json`. Do not repeat that work just because the original
handoff describes the older harness.

**Latest completed Django HTTP groups:** each of the following full files passed at least
twice against the Node snapshots, including the final combined **71-pass** run:

| File | Tests | What is covered |
|---|---:|---|
| `test_settings_connections.py` | 39 | All six connection checks, refusals, remote failures, audits and saved-secret isolation. |
| `test_applications_submit.py` | 13 | Self-service/assisted submission, idempotency, consent codes, referrals, branches, files and screening side effects. |
| `test_applications.py` | 17 | Staff list/filter/detail, branch reassignment/concurrent stale update, private downloads and LMS send/reconcile. |
| `test_applications_customer.py` | 10 | Customer list/detail, verified-contact prefill, LMS prefill and draft downloads. |
| `test_ai.py` | 9 | Analysis, quota, failures, prescreen and filing the exact server-owned analysis with the submitted file. |

Earlier clean Django evidence also includes the auth/staff/branding/legal foundation groups,
the full 238-test templates/settings/workflow-configuration group twice, and the complete
five-test products/matching file twice. The policy editor's two independent tests passed
twice; its full simulate/publish/restore test still needs rerunning after workflow completion.
See the coverage review for historical run details; do not infer that every registered
workflow endpoint has passed parity.

- **Latest fully observed unit run:** **501 passed**. A subsequent prefill golden test passed
  separately. Another full run was launched after the new workflow ports, but its command
  session/output is no longer available: **its result is unverified; rerun the full suite**.
- Schema validation has passed with `--validate --fail-on-warn`. The current ignored schema
  artifact `parity/.run/schema-django.yaml` contains **123 documented operations**. This is
  registration/documentation coverage, not evidence that 123 operations are finished.
- `git diff --check` was clean apart from Git's LF/CRLF notices.
- **Only seven report snapshot files were re-recorded**, from Node only. Their 36 changes
  normalize human report date labels after asserting the exact live Lusaka calendar labels.
  Financial values are unchanged. No snapshots were recorded from Django.

## Implementation map

The foundation in `core/`, `db/` and `los/` exists: compatible passwords, sessions, encryption,
TOTP/seals, Redis encoding/rate limits, RBAC, audit, response serialization, errors and storage;
the models use the existing 24 tables. Setup migrations create defaults and upgrade legacy
workflow/policy settings without first-read writes. All migrations/development tests so far
ran on disposable test databases; production migration/cut-over is still pending.

- `accounts/`: auth, customer/staff sign-in, OTP, verification, KYC and compatible emails.
- `staff/`: users, roles, audits, notifications, preferences and health. Some maintenance/demo
  operations still delegate to unported services; do not treat all admin jobs as finished.
- `configuration/`: settings store/validators, branding/logo, legal documents, templates,
  PDF rendering and six connection checks. Redis cache invalidation is explicit on settings saves.
- `applications/`: public catalogue, drafts, matching, submission, staff/customer reads,
  prefill, files, branch/LMS operations, policy rules, facts/reasons, collateral/guarantors,
  identity checks, CRB SOAP normalization/provider, screening, ZRA client/verification,
  LMS payload/sync, offer/stage document services and signing.
- `ai/`: all eight model adapters and four OCR engines, cloud authentication/signing,
  prompts/schemas, document analysis, advisory review, quota and standalone routes. Golden
  tests compare Node wire requests/results and cloud signatures. Google tokens use Redis.
  HTTP deadlines cancel the underlying async request, checked by a unit regression.
- `workflow/`: versioned configuration/editor plus newly ported case permissions/view,
  graph/utility action engine and several HTTP handlers. **The action/verification/customer
  ports are still being integrated; the workflow group is not parity-complete.**
- `applications/tasks.py`: Celery submission/action follow-ups, emails, staff notifications,
  documents, screening and LMS hand-off. The parity stack runs these eagerly. Worker/beat
  deployment, daily maintenance, locking/retry review and production scheduling remain pending.
- `reports/periods.py`: golden UTC+2 report-date helper only. Report HTTP handlers are unported.

New golden/database tests include `test_submission_rules.py`, `test_policy_rules.py`,
`test_fact_context.py`, `test_case_visibility.py`, `test_crb_compat.py`, `test_crb_soap.py`,
`test_ai_*.py`, `test_zra_client.py`, `test_submission_services.py`, `test_lms_payload.py`,
`test_generated_documents.py`, `test_appraisal_rules.py` and `test_prefill_mapper.py`.
These cover meaningful effects: stale moves, one prescreen per case, consent/credit-pull
locks, concurrent checklist preservation, uncertain LMS sends, generated document reuse,
resend/receipt state, token refresh/lock contention and whole-call timeout cancellation.

## Session of 8 December 2026 (morning): what was fixed and verified

- **Signing PNG (done).** `configuration/pdf.py:png_image` tries Pillow first; only for a PNG
  Pillow refuses, `_salvage_png` reads it as `@pdf-lib/upng` does (CRCs ignored, stop at
  IEND/end of bytes, raw inflate without Adler check, zero-padded to the expected size;
  non-interlaced only) and hands Pillow a rebuilt well-formed PNG. No global Pillow flag.
  Used for signatures, the record-page image and letterhead logos. Golden tests in
  `tests/test_pdf_compat.py` compare RGBA pixels with Node UPNG for five samples and sign
  with the parity fixture against Node.
- **Background-task ordering (eager only).** With `CELERY_TASK_ALWAYS_EAGER`, tasks queued
  during a request (`core.after.dispatch`, used by `after_response` and
  `applications.submission.enqueue`) now run in `core.after.AfterResponseMiddleware` after
  the response is built, matching Node's afterResponse (the `decide` response showed
  generated `stageDocuments` before). Production Celery behaviour is unchanged.
- **Session user keys.** `core.auth.session_user` now adds Node camelCase aliases beside the
  users-row columns (`with_node_keys`). Before this, `viewer.get("branchId")`,
  `approvalMin`/`approvalMax` read as None: approval bands were never enforced and
  **branch-scoped staff were treated as unscoped in `applications/visibility.py`,
  `cases.py` and `draft_staff.py`**. Snake_case reads still work.
- **Multipart parsing.** `configuration/upload.py:formidable_accepts`/`formidable_reads`
  port formidable 3.5's end-of-stream rules (golden test over 29 bodies in
  `tests/test_batch_one.py`). Used by the shared upload reader, the draft upload and the AI
  upload (replacing its `--boundary--` heuristic). An unterminated body is `bad_upload`.
  Untested edge: a malformed body that is also oversized gets 400 where formidable might
  report 413 first.
- **Results:** unit suite **509 passed**; `test_workflow_happy_path.py` 3/3 passed (twice, once
  combined with the 88 earlier application/AI/connection tests); 24 previously green
  foundation/settings/templates/workflow-config files **586 passed**. The other workflow
  files: **56 passed, 16 failed — every failure is a 404 on an unported endpoint**
  (conditions, stage-documents send/sign/upload/received, offer/accept-signed,
  valuations, legal, partner requests). Each workflow file still needs two clean runs.
- **Noted, not fixed:** `enqueue(..., viewer)` passes the whole users row (including
  `password_hash`/`totp_secret`) as Celery task arguments; with a real broker that sends
  them through Redis. Pass ids or a minimal actor dict before production.
- **Runtime:** parity slots 4 (Node + Django) and 5 (unit services) were left running.

## Remaining work

1. **Owner decisions:**
   - approve the cut-over (date and layout);
   - confirm the GET writes flagged in platform.md §8.1;
   - privacy decision #5 stays as agreed.
2. **Production-copy rehearsal:** run on a fresh dump of the real database (DEPLOY-CUTOVER.md step 2), then follow steps 3–5.
3. **After two stable weeks:** Node retirement, in the order of NODE-RETIREMENT.md. First convert the 16 unit tests that use Node as an oracle to recorded results.
4. **Cleanup:** there are two ports of V8's Date parsing, the privacy module's `js_date` and core's `js_date_parse`. Merge them.
5. **Credit bureau, open since 15 December 2026:**
   - **The case page's totals differ** from those of `GET /applications/{id}/crb`, on Node and on Django. The page shows
     the figures stored with the report by Node's rule (`extractCommitments`): written-off and disputed debts are left
     out, a closed account's old instalment is counted, and all currencies are added together as kwacha. The owner's
     sample shows K138 a month and K0 owed there, against K1,845.00 and K7,388.00. The automatic credit rules use only
     the score. Whether the page changes is the owner's decision.
   - **Product109 returned no credit profile for the bureau's test person, and the reason is unconfirmed.** Product109 is
     the credit profile, the bureau product this system asks for. The one live answer so far had only `responseCode` 109.
     The field may simply repeat the product number, but one answer isn't enough to tell, and the bureau's schema doesn't
     say what it means. It doesn't show that the person has no credit record. Question for the bureau: "We requested
     Product109 (the credit profile) for your test person and received only `responseCode` 109, with no credit profile.
     Why was no profile returned, and does `responseCode` always carry the product number?"
     `GET /applications/{id}/crb` gives such an answer as `found: null` and `unconfirmed`. Don't change how answers are
     classified until the bureau has explained both. Don't add 109 to `NO_RECORD_CODES` in `applications/crb_outcome.py`:
     if the field repeats the product number, every answer without a profile would then be called "no record".
   - **The case page still says "No record at the bureau"** for every answer without a credit profile, on
     Node and on Django. Nothing from the bureau confirms that. The owner kept the page's wording out of the totals
     change of 15 December 2026: it is a separate decision, as new wording on Django would differ from Node.
   - **A pre-approved offer needs a usable latest credit report.** A stored answer is not enough: the newest one must
     hold a credit profile about the applicant (`applications/crb_usable.py`, and the same rule in Node's
     `api/_lib/crb/usable.js`: change both together). Otherwise the case goes to full review. It follows that no
     pre-approved offer can be issued where no bureau is connected, or to a passport holder.
   - **Is `scheduledPaymentAmount` always a month's payment?** Monthly commitments add it as sent. The bureau's schema
     doesn't say, and has the frequency in another field (`repaymentTerm`). Every account of the sample is "Monthly".
     To ask the bureau with the question above.
   - **Nine lists of the bureau's report aren't stored**, by Node or Django (`SECTIONS` in `crb_normalize.py`): other
     names, collateral, credit applications, direct debits, dispute statements, emails, employment, fraud and
     guarantors. Keeping them means holding more personal data, so it is the owner's decision.
6. **Known untested-over-HTTP gaps:** see the README's Django coverage table (ClamAV, SMS, AI 504, ZRA 504 and others). Each has unit coverage where it is reachable.

## Test commands and isolation

Run from the repository root in PowerShell. Use the explicit Git Bash executable:
bare `bash` may select WSL instead. Never run two parity suites on the same slot, and never
run two Django database unit suites on slot 5 at once: both use `test_los_parity`.

```powershell
$bash = 'C:/Program Files/Git/bin/bash.exe'
# Services must be up first (none matched the parity project names at handoff update).
& $bash backend/parity/stack.sh up 4
& $bash backend/parity/stack.sh up-django 4

# Restart Django after Python edits; the test server does not auto-reload.
& $bash backend/parity/stack.sh restart-django 4
$env:PARITY_TARGET = 'django'
$env:PARITY_MODE = 'compare'
& $bash backend/parity/stack.sh test 4 tests/test_workflow_happy_path.py -q --maxfail=1
```

Unit checks use another disposable slot. From the repository root start slot 5, then run
pytest **from `backend/`**, not the repository root (the two `tests` packages otherwise clash):

```powershell
& $bash backend/parity/stack.sh up 5
Set-Location backend
$env:DATABASE_URL = 'postgres://los:parity@127.0.0.1:55482/los_parity'
$env:REDIS_URL = 'redis://127.0.0.1:56429'
$env:LOS_COMPAT_REDIS_URL = $env:REDIS_URL
$env:DJANGO_ENV = 'test'   # manage.py needs a named environment; pytest sets its own
& .venv/Scripts/python.exe -m pytest -q --maxfail=1
& .venv/Scripts/python.exe manage.py spectacular --validate --fail-on-warn --file parity/.run/schema-django.yaml
Set-Location ..
```

The displayed database credentials are disposable fixture values. Do not substitute real
environment-file credentials. Ports are Node `53001 + 10×slot`, Django `53002 + 10×slot`,
Postgres `55432 + 10×slot`, Redis `56379 + 10×slot`, stubs `57001 + 10×slot`.
Previous allocation: Node reference 3/6, Django 4, unit services 5, open-gate Node UAT 7.
Set `PARITY_ZRA_UAT=1` for both starting the UAT stack and running its UAT tests; normal
reference comparisons use a normal stack. Clear `PARITY_TARGET`/UAT overrides when switching.

The runner uses an explicit `parity/node.env` fixture and a direct Drizzle migration entry
point, `parity/migrate-node.mjs`. The old `scripts/db-migrate.js` imported the real env loader;
that was discovered and disclosed during review and the test path was replaced. Do not restore
that import. Golden Node subprocesses use `tests/node_env.py:offline_env`, not inherited
credentials. Native Node PID start/stop guards are in `parity/start-node.mjs` and
`parity/stop-node.ps1`. Do not edit `stack.sh` while a Bash test command is executing it.

---

## Original objective and requirements (still binding)

You are taking over a migration already in progress. Your job: **review the work done so far,
then complete a Django REST backend that replaces the existing Node backend with zero behaviour
change for the frontend**, with complete Swagger docs. Work carefully: the owner's requirement is
"without missing anything and without breaking anything."

## Repo and environment

- Repo: `lms-loan-application` (Izyane-InovSolutions on GitHub), branch
  `feat/django-backend` (branched from `origin/main` @ 19a394c; the local `main` is stale, ignore it).
- Windows 11, Git Bash for shell scripts, Python 3.12 (`py -3.12`), Node 24, Docker.
- **The migration work is broadly uncommitted**: run `git status` first. Never commit or push without
  the owner's explicit OK. Never modify the Node backend (`api/`, `server.js`) while porting: it is
  the reference.
- Never read or copy values from `.env`, `.env.local` or `.env.e2e`, which hold real credentials.
  The test stacks deliberately never load them.

## The existing system

- React/Vite frontend in `src/`; Node backend in `api/` (about 21k lines):
  - 24 handler modules behind one router (`api/v1/[...path].js`, `api/_lib/http.js`);
  - 8 standalone endpoints (`/api/otp/*`, `/api/draft*`, `/api/ai/*`, `/api/cron/*`);
  - Postgres via Drizzle, with 23 migrations in `api/_lib/db/migrations`;
  - Redis for KV.
- The backend imports ~30 shared business-rule modules from `src/domain/*.js`
  (listed in `backend/docs/coverage/platform.md` §7). They need Python versions kept in sync with
  the JS, guarded by golden tests that run both on the same inputs.

## Decisions already made by the owner (do not re-open)

1. The Django project lives in `backend/` in this repo.
2. Background jobs: **Celery + Redis**, with Celery beat for scheduled work. This replaces
   `api/_lib/after.js` (13 call sites), `scheduler.js`, `maintenance.js` (7 daily steps, guarded by a
   `los:cron:daily:<date>` lock), `deploy/los-cron` and `LOS_SCHEDULER`.
3. **Every current path and response stays identical.** "RESTful" means rigour without renaming:
   - GET is never a write;
   - correct methods everywhere;
   - one error shape `{code, message, ...extra}`;
   - action endpoints (e.g. `POST /rules/publish`, `POST /applications/{id}/actions`) stay as
     documented sub-resources;
   - status codes stay identical.
4. Vercel is dropped: self-hosted only (Docker compose and Linux/systemd). Vercel KV moves to Redis;
   Vercel Blob moves to django-storages, keeping the same stored pathnames so existing files resolve.
5. **Stale theme/branding fix** (root cause confirmed): `deploy/nginx.conf` serves `index.html` with
   no Cache-Control, and `GET /branding` has no version or ETag, while the frontend caches branding in
   localStorage. Fix:
   - `/branding` returns a content `version` and an `ETag`, supports `If-None-Match` → 304, and sends
     `Cache-Control: no-cache`;
   - nginx and Caddy send `no-cache` for the page and `immutable` for `/assets/*`;
   - a small frontend change ties the stored theme to that version;
   - then remove the build-id workaround in `index.html` and `vite.config.js`.
6. **Keep-or-fix decisions** (`backend/docs/coverage/README.md`):
   - Fix in Django:
     - #1 non-UUID path ids → 404 (Node gives 500);
     - #2 refuse to start in production without `APP_URL`;
     - #3 GETs that write defaults → create the defaults once via a data migration or startup step,
       with identical responses;
     - #4 add `Cache-Control: no-store`, the same-origin check and an error `code` to the standalone
       `/api/otp|draft|ai` endpoints.
   - These tests are marked `@pytest.mark.fixed("#n")`, and they assert the new behaviour when run
     against Django.
   - #5 is **open** (an erased customer's email stays in older privacy audit entries): keep Node's
     behaviour until the owner decides.
   - #6–#9: keep as Node does them.
7. **Suspected Node bugs** found by the tests. The owner has now approved fixing the first
   three (**#11–#13 above**); do not ask again. Keep the others until explicitly approved:
   - JSON uploads hang in Node; Django returns 400 `bad_upload`;
   - negative monetary text is rejected in Django rather than saved as positive;
   - Django trims branding-colour whitespace before saving;
   - a retention period of `true` is saved as 1 day;
   - the OTP request accepts an email sent as a list;
   - the security setting keeps a repeated role twice;
   - an unchanged user name still writes an audit entry;
   - the KYC connection test sends an empty API-key header;
   - `no_consent` on `/drafts/{id}/remind` is unreachable;
   - Node caches workflow versions by number for the life of the process. Production is unaffected
     (version numbers only grow), but **don't copy the cache**: use Redis with invalidation.

## What exists (Phases 0 and 1 are complete)

### Phase 0: the contract (`backend/contract/`, `backend/docs/coverage/`)
- `contract/README.md`: conventions, e.g. camelCase keys; money and coordinates as JSON **numbers**;
  timestamps as `…sss Z`.
- `openapi.base.yaml` plus 5 `fragments/*.openapi.yaml`.
- `merge.mjs` builds `openapi.node.yaml` and fails if any route in the code is undocumented or
  anything documented isn't served. It also rewrites OpenAPI 3.0 `nullable` compositions so
  validators read them correctly. Current result: OK, 169/169.
- `docs/coverage/`:
  - `README.md`: totals, keep-or-fix list, Phase 1 result;
  - `endpoints-*.md`: one row per endpoint with gotchas; the `Django` column is yours to fill;
  - `platform.md`: all 24 tables, the formats that must match exactly, Redis keys, background jobs,
    integrations, env vars, shared modules, and a risk list.

### Phase 1: the parity tests (`backend/parity/`; read its `README.md` first)
- **What it is:** black-box HTTP tests. Node's answers are recorded as normalised snapshots, and
  Django must reproduce them; every response is also validated against the contract.
- **Final result against Node:**
  - **1,027 tests covering all 169 operations**: 963 normal plus 64 for the ZRA UAT gate;
  - record, then two full compare runs, all green;
  - 0 orphaned snapshots, 0 tests without one.
- **Stacks:** `stack.sh up|restart-node|test|down [slot]` runs isolated stacks (Postgres 18, Redis 8,
  Mailpit, Node, stubs) with ports offset by 10 × slot. The ZRA UAT set needs a stack started with
  `PARITY_ZRA_UAT=1` and the tests run with it too. See the current runtime/slot notes above;
  no parity containers were running at this handoff update.
- **Harness behaviour you must keep in mind:**
  - every test starts from a saved baseline: database, Redis and blob storage;
  - Node is restarted **before every test** (`config.RESTART_PER_TEST`), before restoring the
    baseline, because delayed after-response writes crossed resets. Per-file restarts alone
    were insufficient. Django needs no per-test restart; its caches are shared/invalidation-aware;
  - the normaliser hides ids, timestamps, years in references, epoch-ms values, secrets and request
    `code`s, but keeps error `code`s;
  - outside services (KYC, ZRA, AI, LMS) are stubbed in `stubs/`.
- **Django harness integration is implemented:** `up-django`/`restart-django` in `stack.sh`,
  `/healthz` probing, separate `PARITY_BLOB_DIR`, eager Celery and setup defaults. Node's
  warm-up asserts successful responses; Django tolerates not-yet-ported warm-up paths while
  requiring successful authentication. See the explicit PowerShell commands above.
- **Known gaps** (not testable without changing Node's environment or waiting out long timeouts):
  - ClamAV scan results;
  - the signed early-offer success path;
  - `role_in_workflow`;
  - SMS delivery;
  - collateral and guarantor validation;
  - AI/ZRA 504s and `zra_auth_busy`.
  Cover these with Django-side unit tests instead.

## Your tasks, in order

1. **Review (report before building).** Audit Phases 0–1:
   - **Contract accuracy:** spot-check at least 20 operations across all groups against the Node
     source.
   - **Test quality:** real assertions, not just snapshots; refusals and side effects covered;
     anything hidden with `mask=` should not hide a real difference.
   - **The harness's correctness.**
   - **Gaps.**
   Fix what is wrong (re-record from Node only, then compare twice), and list what you changed.
2. **Phase 2, Django foundation** in `backend/`:
   - **Stack:** Django 5.2 LTS, DRF, drf-spectacular, psycopg 3, Celery + Redis, django-environ,
     django-storages.
   - **Database:** models on the existing 24 tables. Django takes over migrations: the first migration
     is applied with `--fake-initial` (`platform.md` §1.2 explains drizzle's
     `drizzle.__drizzle_migrations`). **Never recreate or alter data.**
   - **Must match Node byte for byte** (`platform.md` §2), so existing users, sessions, links and stored
     data keep working:
     - scrypt passwords (N=16384, r=8, p=1, 64-byte key; the salt is the 32-char hex *string*; stored
       as `salt:hash`);
     - the `los_session` cookie (SHA-256 of the token stored; Path=/, HttpOnly, SameSite=Lax,
       Max-Age=43200; idle limit 4 h staff / 1 h customer);
     - AES-256-GCM secrets (`enc:v1:iv:tag:ct`, key = SHA-256 of trimmed `LOS_SECRETS_KEY`);
     - the HMAC-SHA256 signature seal over compact JSON of an 11-field array with **millisecond**
       timestamps;
     - TOTP (SHA1, 6 digits, 30 s, ±1, replay guard);
     - the Redis key names, TTLs and fixed-window rate limits.
     Write unit tests that check each one against values produced by the Node code.
   - **Response format:**
     - camelCase JSON;
     - money and coordinates as JSON numbers;
     - timestamps as `YYYY-MM-DDTHH:MM:SS.mmmZ`;
     - message text byte for byte, curly quotes included.
   - **Shared plumbing:**
     - the global error handler;
     - the same-origin check on writes;
     - `Cache-Control: no-store` by default;
     - security headers;
     - RBAC permission classes mirroring `api/_lib/rbac.js`;
     - the audit log.
   - **In-process caches** (two-factor roles, CRB, KYC, workflow versions) go into Redis with explicit
     invalidation when settings are saved.
3. **Phase 3, port the modules** in dependency order:
   auth/users/roles → applications/drafts/OTP/AI → workflow engine → settings/templates/branding →
   partners/privacy/ZRA → dashboard/reports → Celery tasks and beat.
   - A module is done only when its parity tests pass with `PARITY_TARGET=django`.
   - Update the `Django` and `Parity test` columns as you go.
4. **Phase 4, Swagger:**
   - drf-spectacular at `/api/docs`, `/api/redoc` and `/api/schema`;
   - every endpoint fully described: schemas, examples, error codes, auth;
   - CI fails on any schema warning;
   - diff the Django schema against `backend/contract/openapi.node.yaml`.
5. **Phase 5, cut-over:**
   - route path groups to Django one at a time in `deploy/nginx.conf` and `deploy/docker/Caddyfile`,
     with both backends on the same database;
   - add Redis to the systemd deployment (`deploy/setup.sh`);
   - update the Dockerfile, compose, `DEPLOY-*.md` and CI;
   - apply the branding/cache fix.
6. **Phase 6** (only with the owner's sign-off): remove the Node backend, the Vercel files and the
   build-id workaround.

## Working rules

- Node is the truth. If Django and a snapshot disagree, Django is wrong unless the difference is a
  recorded keep-or-fix decision marked `@pytest.mark.fixed("#n")`.
- Never re-record snapshots from Django. Snapshots come from Node only (`PARITY_MODE=record` is
  refused for Django).
- Keep each phase reviewable: one module group per change. Report progress per phase, list anything
  you couldn't make identical, and ask the owner before deviating from any decision above.
