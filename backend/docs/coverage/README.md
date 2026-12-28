# Phase 0 coverage: what Django must reproduce

> **Read as history.** These notes were written against the Node backend, which has since been
> removed (branch `chore/remove-node`). Every `api/…`, `server.js`, `src/…` path and line number in
> them refers to commit `6bf11c9`, the last commit with Node; the frontend's files are now under
> `frontend/src/`.

**Status (8 December 2026):** all 169 operations are ported. On the final code, every endpoint row
below is Django-green twice, and the full parity suite passed twice: 963 normal and 64 ZRA UAT tests.
The served schema matches the contract (`manage.py contract_diff`). Production cut-over has not
happened. It needs the owner's approval: [DEPLOY-CUTOVER.md](../DEPLOY-CUTOVER.md). Removing Node:
[NODE-RETIREMENT.md](../NODE-RETIREMENT.md). Current state and test commands: [backend/HANDOFF.md](../../HANDOFF.md).

The checklist for the port. A row is done when its Django version exists (`Django` column) and its
parity test passes against both backends (`Parity test` column).

## Totals

| | Count | Where |
|---|---|---|
| HTTP operations | **169** (158 routed under `/api/v1` + 11 methods on 8 standalone endpoints) | `endpoints-*.md`, `../../contract/openapi.node.yaml` |
| HTTP operations only Django has | 83: #20, 37 for loan buyouts ([loan-buyouts.md](../loan-buyouts.md)) and 45 for configuration from other systems ([integrations](../integrations/README.md)) | `../../contract/openapi.django.yaml`, `../../contract/openapi.integrations.yaml` |
| Schemas in the contract | 357 | `../../contract/openapi.node.yaml` |
| Database tables | 24 (304 columns, 49 indexes, 22 FKs; no drift between `schema.js` and migrations 0000–0022) | `platform.md` §1 |
| Database tables only Django adds | 11, for loan buyouts, and one trigger on `applications` | `../loan-buyouts.md` |
| Settings keys | 23 readable, 22 writable | `endpoints-settings-admin.md` |
| Case action types (`POST /applications/{id}/actions`) | 19 | `endpoints-workflow.md` |
| Background tasks (`afterResponse`) | 13 call sites → Celery tasks | `platform.md` §4 |
| Daily maintenance steps | 7 → one Celery beat entry with the existing daily lock | `platform.md` §4 |

`node backend/contract/merge.mjs` rebuilds the contract and fails if any route in the code is undocumented,
or anything documented isn't served. Last run: **OK, 169/169**.

| Group | Operations | Table |
|---|---|---|
| Auth, users, roles, audit, notifications, verification, KYC, health, OTP | 42 | [endpoints-auth-users.md](endpoints-auth-users.md) |
| Applications, drafts, dashboard, overview, reports, AI | 31 | [endpoints-applications.md](endpoints-applications.md) |
| Workflow engine, case actions, credit rules, stage documents | 32 | [endpoints-workflow.md](endpoints-workflow.md) |
| Settings, branding, templates, workflow config, data wipe, demo | 39 | [endpoints-settings-admin.md](endpoints-settings-admin.md) |
| Partners, privacy, ZRA, cron | 25 | [endpoints-partners-privacy-zra.md](endpoints-partners-privacy-zra.md) |
| Tables, must-match formats, Redis keys, jobs, integrations, env vars, shared rules, tests, risks | — | [platform.md](platform.md) |

## Phase 1: parity tests (repaired harness revalidation complete)

`backend/parity/` has **1,027 tests covering all 169 operations**, each recorded from Node as a snapshot:
963 on the normal stack plus 64 for ZRA's UAT gate (`PARITY_ZRA_UAT=1`). The initial handoff reported against Node:
record, then two full compare runs, all green (963/963 three times; 64/64 three times), with 0 orphaned
snapshots and 0 tests without one. `merge.mjs`: OK. See `backend/parity/README.md` to run them.

Takeover review reproduced late background writes across resets and false Node restarts on
Windows, so those historical green runs do not establish isolation. The harness now uses
native process IDs and restarts Node before each baseline restore. Full comparisons under that repair now pass twice: **963 normal + 64 UAT** tests
per round. Normal files were divided into disjoint groups of 514 and 449 on separate slots. See [the review](review-2026-12-04.md) for findings,
repairs and the narrower checks actually completed. Seven report snapshots were subsequently
re-recorded from Node to replace 36 validated calendar labels; all other snapshot values stay unchanged.

Known gaps, each untestable without changing Node's environment or waiting out long timeouts: ClamAV
scan results, the signed early-offer success path, `role_in_workflow`, SMS delivery, collateral and
guarantor validation (no built-in product uses them), and timeout-only codes (AI 504, ZRA 504,
`zra_auth_busy`).

Each of these gaps is covered by Django unit tests instead (8 December 2026):

| Gap | Django test |
|---|---|
| ClamAV scan results | `tests/test_integration_gaps.py::test_clamav_stream_framing_and_results`, `::test_upload_scan_rejects_infection_and_required_unavailable_scanner` |
| Signed early-offer success path | `tests/test_early_offer_accept.py` (acceptance and consent row, lost race, changed terms said once) |
| `role_in_workflow` | `tests/test_batch_one.py` (409 `role_in_workflow`) |
| SMS delivery | `tests/test_integration_gaps.py::test_sms_transport_and_delivery_refusal` |
| Collateral and guarantor validation | `tests/test_submission_rules.py::test_guarantor_required_optional_invalid_and_cleaned_match_node`, `::test_collateral_rules_terms_and_appraisal_match_node` |
| AI 504 | `tests/test_ai_providers.py` (`classify_failure(TimeoutError())`) |
| ZRA 504, `zra_auth_busy` | `tests/test_zra_routes.py` |

## Must match Node exactly (verified against the code)

| What | Format | Source |
|---|---|---|
| Passwords | scrypt N=16384 r=8 p=1, 64-byte key; salt = the 32-char hex **string** (not its bytes); stored `salt:hash` (hex) | `api/_lib/auth/password.js` |
| Sessions | cookie `los_session` = random base64url token; DB stores its SHA-256 hex; Path=/ HttpOnly SameSite=Lax Max-Age=43200; idle 4 h staff / 1 h customer | `api/_lib/auth/sessions.js` |
| Stored secrets | AES-256-GCM, key = SHA-256(trimmed `LOS_SECRETS_KEY`), `enc:v1:iv:tag:ct` base64 | `api/_lib/secrets.js` |
| Signature seal | HMAC-SHA256 (key derived from `LOS_SECRETS_KEY`, purpose `signature`) over compact `JSON.stringify` of an 11-field array; timestamps at **millisecond** precision | `api/_lib/signing.js`, `secrets.js` |
| TOTP | SHA1, 6 digits, 30 s, ±1 step, base32 unpadded, replay guard in Redis; 10 SHA-256-hashed recovery codes | `api/_lib/auth/totp.js` |
| Rate limits | fixed-window INCR+EXPIRE on `los:<scope>:<sha256>` | `api/_lib/rateLimit.js` |
| Migrations | tracked in `drizzle.__drizzle_migrations`; Django takes over with `migrate --fake-initial` | `platform.md` §1.2 |

## Keep or fix: decisions for the product owner

"Identical" would copy these into Django. Recommendations in **bold**.

**Decided 2026-12-03:** the recommendations are accepted (fix #1–#4, keep #6–#9). #5 stays **open**: Django keeps today's
behaviour until the compliance owner decides. Parity tests assert the *fixed* behaviour for #1–#4 against Django only.

| # | Behaviour today | Effect | Recommendation |
|---|---|---|---|
| 1 | A non-UUID id in a path (`/users/{id}`, document downloads) gives **500** | Error noise; nothing the frontend relies on | **Fix:** 404 `not_found` |
| 2 | Forgot-password and invite return 500 `app_url_missing` only when the account exists and `APP_URL` is unset, which reveals whether the account exists; invite also inserts the user before failing | Account enumeration; a half-created user | **Fix:** Django refuses to start in production without `APP_URL`, so this can't happen |
| 3 | `GET /settings`, legal, template and workflow GETs **write** defaults (and can publish workflow v1) on first call | Breaks "GET is read-only" | **Fix:** create the defaults once in a data migration or startup step; the responses stay identical |
| 4 | `/api/otp/*`, `/api/draft*` and `/api/ai/*` skip the same-origin check and `Cache-Control: no-store`, and their errors have no `code` | Weaker CSRF defence; cacheable personal data | **Fix:** add no-store, the same-origin check, and `code` (an extra field; existing fields unchanged) |
| 5 | After a customer is erased, earlier `privacy.*` audit entries keep their email in clear | Possible data-protection gap | **Your call** (the compliance owner should decide) |
| 6 | `POST /auth/sessions/revoke` with no `id` revokes every other session | Looks deliberate ("sign out everywhere else") | **Keep** and document |
| 7 | `POST /auth/customer` 429s carry code `invalid_code` | The frontend's restart logic depends on codes | **Keep** (changing it changes frontend behaviour) |
| 8 | Some settings booleans default to `true` but save `false` when omitted | The admin UI always sends every field | **Keep** |
| 9 | Login rate counters also count successful sign-ins; the per-IP counter is never cleared | Limits are slightly stricter than intended | **Keep** |
| 10 | A malformed stored password hash (e.g. `salt:zz`) accepts **any** password: Node decodes it to zero bytes | Account takeover if a bad hash ever reaches the database | **Fixed (decided 2026-12-04):** Django verifies only well-formed hashes (128 hex characters); every Node-made hash qualifies (`core/security/passwords.py`) |

## Infrastructure notes for later phases

### Additional owner decisions, 4 December 2026 (takeover session)

The owner explicitly approved fixing all three suspected bugs below. Node source and Node
snapshots stay unchanged; Django tests use the indicated `fixed` marker.

| # | Approved Django behavior | Implementation status |
|---|---|---|
| 11 | A JSON body on an upload endpoint returns 400 `bad_upload` immediately, rather than hanging. | Shared upload reader; unit regression added. |
| 12 | Reject negative monetary input such as `"-5"` rather than stripping its sign and saving 5. | Complete (8 December 2026). Audited every monetary input parser. Some already refused a negative: `amount_of` (case figures, commitments at submission, income), `facts.parse_amount`, the approval band (`staff/views/users.py`), and range checks on loan amount and tenure and collateral `value > 0`. Two refuse it now: valuations (`workflow/case_work_routes.kwacha_field`) and the product-match preview's `commitments` (`applications/matching.match_draft`), which Node let raise the budget. Regressions: `tests/test_case_work_inputs.py`, `tests/test_match_commitments.py` (`fixed("#12")`). |
| 13 | Trim branding colour whitespace before normalizing and saving the actual colour. | Branding settings validator; conditional parity assertion and unit regression added. |
| 14 | Malformed and oversized JSON use `{code, message}` and `Cache-Control: no-store` on every API route. | Parser middleware; foundation and conditional parity assertions updated. Approved after reviewing the inherited inconsistent parser behavior. |
| 15 | Legacy workflow versions published by a settings save name the saving admin in `publishedBy`, including the first save after startup. | Approved 7 December 2026: Django performs the lazy startup refresh during setup (#3), instead of losing the actor inside Node’s nested refresh. |
| 16 | The first overview of a custom document template includes its published version 1 in history. | Approved 7 December 2026: defaults are created on the document-kind save (#3); Node races history against lazy creation and returns an empty history on that first overview. |
| 17 | `GET /branding` carries a content `version` (16 hex, from the canonical JSON), `ETag: "<version>"` and `Cache-Control: no-cache`, and answers `If-None-Match` with 304 (stale branding fix required by the migration directive). | Complete (8 December 2026): `configuration/routes.py` `get_public`; contract overlay `branding_version_operation` (`contract_diff` treats it as approved); `BrandingProvider.jsx` sends `If-None-Match` and keeps `version` (works unchanged against Node); nginx and the Docker edge send `no-cache` for `index.html` and `immutable` for `/assets/`. Tests: `tests/test_branding_version.py` (10); parity `test_public_branding` marked `fixed("#17", snapshot=True)`, with `harness/branding_fix.py` checking the additions on every Django branding response before the snapshot compare. |
| 18 | Simultaneous writes to one draft never lose a document: uploads, autosaves (`PUT /api/draft`), `POST /api/draft` on an existing draft and the OTP-verify alias copy are serialized by a per-draft Redis lock (`draftLock:<email>`) and a WATCH/MULTI transaction; saves carry forward the documents already stored; uploads to one slot are serialized by `draftLock:<email>:<fieldKey>`, and a failed registration restores the slot's previous file or deletes the new one. A write that waits past its budget answers 503 `busy` and changes nothing (concurrent document-upload race found in browser verification; required by the remediation directive). | Complete (14 December 2026): `core/kv.py` `KV.lock` and `KV.transaction`; `applications/draft_store.py` `draft_lock`, `slot_lock` and `with_current_documents`; `applications/draft_public.py` `start`, `save` and `upload`; `accounts/otp.py` `verify`. The 503 `busy` is in `contract/openapi.node.yaml` for both backends, as Node answers it too since its fix. Tests: `tests/test_draft_concurrency.py` (12; 2, 5, 10 and 20 simultaneous uploads, uploads alongside autosaves, same-slot uploads, a draft cleared mid-upload, busy and failure clean-up, the lock and the transaction). Node: the same fix, owner-approved and applied on this branch on 14 December 2026, same lock key ([proposals/NODE-DRAFT-LOCK.md](../proposals/NODE-DRAFT-LOCK.md); vitest `tests/draftConcurrency.test.js`, 14). Not deployed: production Node keeps the race until a deployment is decided. |
| 19 | Demo sign-in and sample data (`POST /auth/demo`, `/demo/seed`, `/demo/clear`) always answer 403 `demo_disabled` in production, even with `LOS_DEMO_ENABLED=true`, and `/auth/me` says `demoEnabled: false`. A sample user's existing session (one Node made in the shared database) doesn't work there either: the visitor is signed out. Nor does a sample user's password or emailed code. Node allows all of this there with the flag, which lets anyone sign in as an administrator, and without the flag when `NODE_ENV` is missing ([proposals/NODE-FAIL-CLOSED.md](../proposals/NODE-FAIL-CLOSED.md)). Django doesn't start without a named environment ([platform.md](platform.md) §6, `NODE_ENV`). | Complete (15 December 2026, required by the Swagger and ReDoc remediation and the production hardening directives): `IS_PRODUCTION` in `los/settings.py`, `accounts/auth.py` `demo_enabled` and `_sign_in`, `core/security/sessions.py` `get_session_user`. Tests: `tests/test_environment.py`; parity `test_demo_production.py`, with `harness/demo_fix.py` checking `demoEnabled` before the snapshot compare. |
| 20 | `GET /api/v1/applications/{id}/crb` returns the latest stored credit bureau report in the printed report's sections and order. Node has no such address. Field names are those of the bureau's public schema (product109). Where the print has fixed text or misreads the bureau, this has the bureau's data: the adverse-action reasons, ownership, last payment, address durations, and the total value of performing and non-performing accounts by currency. `ACCOUNT ACTIVE` and `PAID UP` count as performing. The print's totals cover open accounts only, so it shows K0.00 for someone whose one debt is written off; these cover every account that still has a balance, whatever its status (owner's decision, 15 December 2026: K1,845.00 a month and K7,388.00 owed for the sample). `reportSummary` gives them in kwacha, and `totalsByCurrency` has a line for each currency, with nothing converted or added across currencies. `nonPerforming` is the part of a line on non-performing accounts, and `notReported` names the figures the bureau left out, which are not zeros it sent. `outcome` says what the answer was: one without a report is `unconfirmed`, not proof of no record, until the bureau confirms what its response codes mean (109 is the one seen). | Requested 15 December 2026: `applications/credit_report.py`, `applications/crb_outcome.py`, `contract/openapi.django.yaml`, `tests/test_credit_report.py`. The frontend doesn't call it, so a rollback to Node loses nothing it uses. |

- The Linux/systemd deployment has **no Redis** today. `deploy/setup.sh` must install it for Celery and the shared cache.
- In-process caches (two-factor roles, credit bureau setup, KYC token, CRB SOAP client, Google OAuth token) go stale across
  several Django/Celery processes. They move to Redis with explicit invalidation on save.
- **Stale branding root cause (confirmed):** `deploy/nginx.conf` serves `index.html` with no `Cache-Control`, and `GET /branding`
  has no version or ETag. **Fixed in Django (#17, 8 December 2026):** versioned branding with ETag/304, and the Django nginx site and Docker edge send `no-cache` for the page.
- About 30 `src/config/*.js` / `src/utils/*.js` modules hold business rules shared by the frontend and backend (`platform.md` §7).
  Django gets Python versions, plus golden tests that run the JS and Python versions on the same inputs, so they can't drift apart.
