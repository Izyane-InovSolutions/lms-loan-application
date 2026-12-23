# Endpoints: partners, privacy, ZRA, cron

Contract: `backend/contract/fragments/partners-privacy-zra.openapi.yaml`. Paths under `/api/v1` go through the router
(`api/_lib/http.js`): `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, the same-origin check on mutating
methods (403 `cross_origin`), 405 `method_not_allowed`, and 500 `server_error`. Signed-in endpoints can also give
401 `unauthenticated` and 403 `forbidden` / `two_factor_setup_required`. Those are left out of the Errors column below.

| # | Method | Path | Permission | Source (file:line) | Request (short) | Response (short) | Errors (status code-list) | Side effects | Django | Parity test |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | POST | /api/v1/admin/partners/{id}/staff | settings.manage | api/_handlers/partners.js:20 | JSON `{csv}` (CSV text; XLSX converted in browser) | `{staffList{version,uploadedAt,uploadedByName,count}, count, errors[≤50 line nos], skipped}` | 400 invalid_input, invalid_csv, too_large; 404 not_found; 413 (bare `{message}`) | partner_staff new version inserted + old versions deleted (tx); settings `partners` rewritten; audit partner.staff_list_uploaded | applications/partner_routes.upload_staff_list + preapproval.replace_staff_list | Django-green x2 (8 Dec 2026, slot 6): full test_partners_staff.py (53 tests) passed in both rounds; test_partners_staff.py: upload (sample CSV, sample XLSX as the browser converts it), version bump, parser rules, 50-error cap, refusals, too_large, 20000 exactly, 413, 404; auth |
| 2 | GET | /api/v1/admin/partners/{id}/staff | settings.manage | api/_handlers/partners.js:34 | `?nrc=123456/78/9` | `{found, employeeNumber, name}` | 400 invalid_input; 404 not_found | audit partner.staff_looked_up (no NRC) | applications/partner_routes.look_up_staff + preapproval.staff_match | Django-green x2 (8 Dec 2026, slot 6): full test_partners_staff.py (53 tests) passed in both rounds; test_partners_staff.py: test_lookup*, audit without NRC; auth |
| 3 | GET | /api/v1/admin/partners/{id}/staff/people | settings.manage | api/_handlers/partners.js:46 | `?q&page&pageSize(≤100, def 25)` | `{people[{id,nrc,employeeNumber,name}], total, page, pageSize}` | 404 not_found | audit partner.staff_list_viewed | applications/partner_routes.list_staff + preapproval.staff_list_page | Django-green x2 (8 Dec 2026, slot 6): full test_partners_staff.py (53 tests) passed in both rounds; test_partners_staff.py: test_people_* (no list → page 1, paging clamps, search incl. literal % _ \); auth |
| 4 | POST | /api/v1/admin/partners/{id}/staff/people | settings.manage | api/_handlers/partners.js:68 | `{nrc, employeeNumber?, name?}` | `{person, staffList}` | 400 invalid_nrc; 404 not_found; 409 already_listed | INSERT partner_staff; settings `partners` recount; audit partner.staff_added | applications/partner_routes.add_staff + preapproval.add_staff_member | Django-green x2 (8 Dec 2026, slot 6): full test_partners_staff.py (53 tests) passed in both rounds; test_partners_staff.py: test_add_* (starts version 1, invalid_nrc, already_listed, 404); auth |
| 5 | PATCH | /api/v1/admin/partners/{id}/staff/people/{personId} | settings.manage | api/_handlers/partners.js:75 | partial `{nrc?, employeeNumber?, name?}` | `{person, staffList}` | 400 invalid_nrc; 404 not_found; 409 already_listed | UPDATE partner_staff; settings recount; audit partner.staff_edited | applications/partner_routes.edit_staff + preapproval.update_staff_member | Django-green x2 (8 Dec 2026, slot 6): full test_partners_staff.py (53 tests) passed in both rounds; test_partners_staff.py: test_edit_*, older-version 404; auth |
| 6 | DELETE | /api/v1/admin/partners/{id}/staff/people/{personId} | settings.manage | api/_handlers/partners.js:82 | none | `{staffList}` | 404 not_found | DELETE partner_staff; settings recount; audit partner.staff_removed | applications/partner_routes.remove_staff + preapproval.remove_staff_member | Django-green x2 (8 Dec 2026, slot 6): full test_partners_staff.py (53 tests) passed in both rounds; test_partners_staff.py: test_remove_a_person, older-version 404; auth |
| 7 | GET | /api/v1/partners | any of users.manage, settings.manage | api/_handlers/partners.js:90 | none | `{partners[{id,name}]}` | (auth only) | none | applications/partner_routes.list_partner_names | Django-green x2 (8 Dec 2026, slot 6): full test_partners_staff.py (53 tests) passed in both rounds; test_partners_staff.py: test_partner_names*; auth (loan officer, sales manager, partner staff 403) |
| 8 | GET | /api/v1/partner/requests | partner.confirm | api/_handlers/partners.js:95 | `?view=recent` (else pending) | `{requests[PartnerRequest]}` (pending ≤200 oldest first; recent ≤50 newest first) | (auth only) | none | applications/partner_routes.list_requests + preapproval.partner_requests | Django-green x2 (8 Dec 2026, slot 6): full test_partners_requests.py (29 tests) passed in both rounds; test_partners_requests.py: test_queue_* (own partner, other partner and unlinked → empty, admin scope all, recent); auth |
| 9 | GET | /api/v1/partner/requests/{id} | partner.confirm | api/_handlers/partners.js:107 | none | `{request: PartnerRequest + applicant{…} + documents[{id,slot,label,filename,contentType}]}` | 404 not_found | audit partner.request_viewed | applications/partner_routes.get_request + preapproval.partner_request_detail | Django-green x2 (8 Dec 2026, slot 6): full test_partners_requests.py (29 tests) passed in both rounds; test_partners_requests.py: test_request_detail_* (audit, other partner/unlinked/unknown/non-UUID 404, 404 once answered); auth |
| 10 | GET | /api/v1/partner/requests/{id}/documents/{documentId} | partner.confirm | api/_handlers/partners.js:114 | none | file bytes; inline (pdf/jpeg/png/webp/gif) or attachment octet-stream; `Cache-Control: private, no-store`; Content-Length | 404 not_found; 410 gone | blob read; audit partner.document_viewed | applications/partner_routes.get_request_document + preapproval.partner_request_document | Django-green x2 (8 Dec 2026, slot 6): full test_partners_requests.py (29 tests) passed in both rounds; test_partners_requests.py: test_documents_* (inline PDF/PNG, bytes + headers, slots outside the partner's 404, audit). Not covered: 410 gone (needs a blob removed behind the API) |
| 11 | POST | /api/v1/partner/requests/{id} | partner.confirm | api/_handlers/partners.js:100 | `{version, decision: confirm\|refuse, note?, employeeNumber?}` | `{request: PartnerRequest}` | 400 invalid_input, note_required; 404 not_found; 409 invalid_state, stale | applications.pre_approval + version+1 (optimistic); application_events row; notify offers.issue staff (`pre_approval_ready`, bell + email) on plain confirm; audit partner.employment_confirmed / partner.employment_refused | applications/partner_routes.answer_request + preapproval.decide_request | Django-green x2 (8 Dec 2026, slot 6): full test_partners_requests.py (29 tests) passed in both rounds; test_partners_requests.py: confirm (check order stale→invalid_input, stage issue, event, bell + email), confirm without employee no., refuse + note_required, over limit / not on list, invalid_state, outside partner 404; auth |
| 12 | GET | /api/v1/admin/data-requests | privacy.manage | api/_handlers/privacy.js:103 | `?email&requestId?` | `{email, account{id,createdAt,lastLoginAt}\|null, applications[…], documents(n), hasDraft, canErase, blockedBy[], keptDetails[]}` | 400 invalid_input, request_mismatch, staff_account; 404 not_found | audit privacy.searched (email in clear); linked ledger open→in_progress | privacy/views.py summary | Django-green x2 (8 Dec 2026, slot 6): full test_privacy.py (63 tests) passed in both rounds; test_privacy.py: test_search_*, staff_account, invalid_input, requestId invalid/unknown/mismatch, open→in_progress; auth |
| 13 | GET | /api/v1/admin/data-requests/export | privacy.manage | api/_handlers/privacy.js:125 | `?email&requestId?` | JSON file (2-space indent), `Content-Disposition: attachment; filename="personal-data-<email>.json"`, `Cache-Control: private, no-store` | 400 invalid_input, request_mismatch, staff_account; 404 not_found | audit privacy.exported (email in clear); linked ledger open→in_progress | privacy/views.py export_data | Django-green x2 (8 Dec 2026, slot 6): full test_privacy.py (63 tests) passed in both rounds; test_privacy.py: test_export_* (headers, key order, 2-space indent, stripped fields, numbers, draft, filename sanitising), ledger link; auth |
| 14 | GET | /api/v1/admin/data-requests/preview | privacy.manage | api/_handlers/privacy.js:155 | `?email` | `{email, canErase, counts{applications,documents,consents,locations,crbReports,draft,account}, keptDetails[]}` | 400 invalid_input, staff_account | audit privacy.previewed (email in clear) | privacy/views.py preview | Django-green x2 (8 Dec 2026, slot 6): full test_privacy.py (63 tests) passed in both rounds; test_privacy.py: test_preview_* (counts, requestId ignored, kept records); auth |
| 15 | GET | /api/v1/admin/data-requests/ledger | privacy.manage | api/_handlers/privacy.js:214 | `?status(active\|open\|in_progress\|completed\|rejected)&type&sort(due\|received)&dir&page&pageSize(≤100, def 20)` | `{items[PrivacyDataRequest], total, page, pageSize, overdue}` | (auth only) | none | privacy/views.py list_requests | Django-green x2 (8 Dec 2026, slot 6): full test_privacy.py (63 tests) passed in both rounds; test_privacy.py: test_ledger_list_filters_sorting_and_paging (every filter, sort, paging clamp, overdue); auth |
| 16 | POST | /api/v1/admin/data-requests/ledger | privacy.manage | api/_handlers/privacy.js:236 | `{email, type: access\|erasure, receivedAt?}` | PrivacyDataRequest (200) | 400 invalid_input | INSERT data_requests (HMAC only); audit privacy.request_logged | privacy/views.py create_request (+ js_date) | Django-green x2 (8 Dec 2026, slot 6): full test_privacy.py (63 tests) passed in both rounds; test_privacy.py: test_ledger_create* (dueAt +30 days, same hash for any case/spacing, refusals); auth |
| 17 | PATCH | /api/v1/admin/data-requests/ledger/{id} | privacy.manage | api/_handlers/privacy.js:256 | `{status, outcome?}` (outcome required for rejected) | PrivacyDataRequest | 400 invalid_input; 404 not_found | UPDATE data_requests; audit privacy.request_updated | privacy/views.py update_request | Django-green x2 (8 Dec 2026, slot 6): full test_privacy.py (63 tests) passed in both rounds; test_privacy.py: test_ledger_status_changes (reopen clears completedAt, blank outcome kept, rejected needs outcome), test_ledger_update_refusals; auth |
| 18 | POST | /api/v1/admin/data-requests/erase | privacy.manage | api/_handlers/privacy.js:179 | `{email, confirm(=== email), requestId?}` | `{erased{applications, account, draft}}` | 400 invalid_input, request_mismatch, staff_account; 404 not_found; 409 retention_required | delete applications (+cascades) and blobs; KV draft keys + draft blobs + application_drafts row; audit_log actor_label anonymised; DELETE users; audit privacy.erased; erasure ledger entry → completed | privacy/views.py erase + privacy/retention.py delete_applications | Django-green x2 (8 Dec 2026, slot 6): full test_privacy.py (63 tests) passed in both rounds; test_privacy.py: test_erase_* (full cascade: applications, account, session, draft, audit label 'Erased customer', #5 email kept, erasure entry completed, access entry untouched), retention_required, confirm rules, staff_account, requestId errors; auth |
| 19 | GET | /api/v1/zra/docs | public, local UAT loopback gate | api/_handlers/zra.js:181 | none | HTML Swagger UI; CSP with per-response nonce; `Cache-Control: no-store` | 404 not_found | none | applications/zra_routes.py:swagger_docs (shared applications.zra client/token store) | test_zra.py (gate closed: 404); test_zra_uat.py::test_swagger_ui (gate open, nonce per response) **Django-green x2 (2026-12-08):** test_zra.py 13/13 twice (slot 7); test_zra_uat.py 64/64 twice (slot 8, PARITY_ZRA_UAT=1). Django-side: backend/tests/test_zra_routes.py (36: timeouts 504, zra_auth_busy, status mapping, no secrets in responses/audit, gate). |
| 20 | GET | /api/v1/zra/assets/{asset} | public, local UAT loopback gate | api/_handlers/zra.js:210 | asset ∈ 5 swagger-ui-dist files | the file (css/js/png) | 404 not_found | none | applications/zra_routes.py:swagger_asset (shared applications.zra client/token store) | test_zra.py (gate closed); test_zra_uat.py::test_swagger_assets, test_other_assets_are_404 **Django-green x2 (2026-12-08):** test_zra.py 13/13 twice (slot 7); test_zra_uat.py 64/64 twice (slot 8, PARITY_ZRA_UAT=1). Django-side: backend/tests/test_zra_routes.py (36: timeouts 504, zra_auth_busy, status mapping, no secrets in responses/audit, gate). |
| 21 | GET | /api/v1/zra/openapi.json | public, local UAT loopback gate | api/_handlers/zra.js:225 | none | constant OpenAPI doc (zra.js:40-179) | 404 not_found | none | applications/zra_routes.py:open_api_document (shared applications.zra client/token store) | test_zra.py (gate closed); test_zra_uat.py::test_openapi_document **Django-green x2 (2026-12-08):** test_zra.py 13/13 twice (slot 7); test_zra_uat.py 64/64 twice (slot 8, PARITY_ZRA_UAT=1). Django-side: backend/tests/test_zra_routes.py (36: timeouts 504, zra_auth_busy, status mapping, no secrets in responses/audit, gate). |
| 22 | POST | /api/v1/zra/authenticate | public, local UAT loopback gate | api/_handlers/zra.js:230 | `{baseUrl, apiKey, username, password}` | `{authenticated:true, message:"Authenticated with ZRA."}` | 400 invalid_input; 404 not_found; 429 zra_rate_limited; 502 zra_auth_failed, zra_unauthorized, zra_upstream_error, zra_unreachable, zra_malformed_response, zra_invalid_endpoint; 503 zra_not_configured, zra_token_store_failed, zra_rate_gate_failed, zra_auth_busy; 504 zra_timeout | ZRA login/refresh; KV request gate + token lock; encrypted tokens in `settings`; in-memory UAT client; audit zra.uat_authenticated | applications/zra_routes.py:authenticate (shared applications.zra client/token store) | test_zra.py (gate closed); test_zra_uat.py: login + encrypted token row, stored-token reuse, refresh, invalid_input, every upstream mapping (401/403/429/500/redirect/not JSON/bad tokens), not_configured, unreachable **Django-green x2 (2026-12-08):** test_zra.py 13/13 twice (slot 7); test_zra_uat.py 64/64 twice (slot 8, PARITY_ZRA_UAT=1). Django-side: backend/tests/test_zra_routes.py (36: timeouts 504, zra_auth_busy, status mapping, no secrets in responses/audit, gate). |
| 23 | POST | /api/v1/zra/lookup | public, local UAT loopback gate | api/_handlers/zra.js:269 | `{lookupType, lookupValue}` | `{found:false}` or `{found:true, taxpayer{tpin,name,idType,idNumber,brn}}` | 400 invalid_input, zra_invalid_lookup; 404 not_found; 429 zra_rate_limited; 502 (as #22 + zra_lookup_failed); 503 (as #22); 504 zra_timeout | KV `los:zra:uat-lookup-rate` NX EX 2; ZRA taxpayer-lookup; audit zra.uat_lookup | applications/zra_routes.py:lookup (shared applications.zra client/token store) | test_zra.py (gate closed); test_zra_uat.py: token reuse, refresh, re-login when refresh expiring, forced re-login on 401, second 401, env config, 2-second limit, not found (404 and 5000), upstream mappings **Django-green x2 (2026-12-08):** test_zra.py 13/13 twice (slot 7); test_zra_uat.py 64/64 twice (slot 8, PARITY_ZRA_UAT=1). Django-side: backend/tests/test_zra_routes.py (36: timeouts 504, zra_auth_busy, status mapping, no secrets in responses/audit, gate). |
| 24 | POST | /api/v1/zra/application-lookup | public (env ZRA_APPLICATION_LOOKUP_ENABLED or local UAT) | api/_handlers/zra.js:306 | `{lookupType, lookupValue, consent:true}` | as #23 | 400 zra_consent_required, invalid_input, zra_invalid_lookup; 404 not_found; 429 zra_rate_limited; 502/503/504 as #23 | KV per-IP limit 5/15 min; ZRA taxpayer-lookup; audit zra.applicant_lookup | applications/zra_routes.py:application_lookup (shared applications.zra client/token store) | test_zra.py (gate closed, env flag off); test_zra_uat.py: success via UAT client, consent before input, per-IP limit counted before ZRA **Django-green x2 (2026-12-08):** test_zra.py 13/13 twice (slot 7); test_zra_uat.py 64/64 twice (slot 8, PARITY_ZRA_UAT=1). Django-side: backend/tests/test_zra_routes.py (36: timeouts 504, zra_auth_busy, status mapping, no secrets in responses/audit, gate). |
| 25 | GET (any method) | /api/cron/purge-expired-drafts | `Authorization: Bearer $CRON_SECRET` (none locally without secret) | api/cron/purge-expired-drafts.js:15 | none | `{scanned, deleted, sessionsPurged, draftsExpired, lms, offersExpired, retention, overdue}` | 401 `{message:"Unauthorized"}`; 503 `{message}` (deployed, no CRON_SECRET); 500 `{message}`; no `code` keys | runDailyMaintenance: sessions purge, draft summaries, offer expiry + emails, overdue digest, retention deletes + audit retention.purged, LMS retries/payouts, draft blob sweep, KV `los:cron:last-run` | staff.cron (daily lock `los:cron:daily:<date>`, run mutex; beat: `staff.scheduler`) | Django-green x2 (8 Dec 2026, final code): test_cron.py: GET/POST with the secret (summary = KV last-run), 401 variants, staff session 401, retention purge + audit |

Operations: 25 = 11 (partners.js) + 7 (privacy.js) + 6 (zra.js) + 1 (cron).

Parity tests for ZRA come in two halves. `test_zra.py` runs on the normal parity stack, where the UAT gate is
closed (NODE_ENV=production), and checks the 404s. `test_zra_uat.py` needs a backend started with the gate open
(NODE_ENV=test, ZRA_UAT_MODE=true, ZRA_UAT_SMOKE_ENABLED=true, ZRA_BASE_URL=<stub origin, no path>, ZRA_API_KEY /
ZRA_USERNAME / ZRA_PASSWORD from `backend/parity/stubs/zra.py`), run with `PARITY_ZRA_UAT=1`; without that variable it is skipped, and with it
`test_zra.py` is skipped. The shared `stack.sh`/`node.env` keep the gate closed.

## Gotchas for the Django port

### Partner scoping and requests
- **Scope comes from the role, not the permission.** `partnerFilter` (api/_lib/preApproval.js:276-280): scope `all`
  (admin, sales manager, loan officer, or any custom role with scope all) sees every application with a non-null
  `pre_approval`. Scope `partner` with `users.partner_id` sees only `pre_approval->>'partnerId' = partner_id`. Any other
  scope, or a partner user without `partner_id`, sees nothing: an empty list or a 404, never a 403.
- **Details are visible only while pending.** GET detail and the document download need `stage = 'partner'` and
  `status = 'submitted'`. Once answered they return 404 ("Request not found, or already answered."). The
  `recent` list still shows the answered rows (`toRequest` only, no applicant block).
- **Partners see only these documents:** slots `nrcCopy`, `passportCopy`, `passportPhoto`, `payslips`, excluding
  `source = 'system'`, with only the newest per slot (`currentDocuments`). `nrc` is shown only to Zambians (nationality
  blank or "Zambia") and `passportNumber` only to everyone else.
- **Answer check order:** 404 → 409 `invalid_state` → 409 `stale` (`Number(version)`) → 400 `invalid_input` →
  400 `note_required` (refusal note under 3 chars) → optimistic UPDATE (`WHERE version = old`) → 409 `stale`.
  A plain confirm goes to stage `issue` and notifies `offers.issue` staff at the case's branch (or with no branch, or
  admins). A confirm with `overLimit`, or a refuse, goes to stage `review` with a `reason`.
- **Staff list versions:** each upload writes version N+1 and deletes every other version in one transaction. Edits
  by hand keep the version and recount. Adding to a partner with no list starts version 1. The list metadata lives
  in the `settings` row `partners` (`list[].staffList`), which is rewritten through `setSetting` (so `updated_by` is
  set). After an upload, `staffList` loses `editedAt`/`editedByName`. After an edit it keeps `uploadedAt` (or sets it).
- **The upload is JSON, not multipart.** XLSX is converted in the browser (src/admin/staffListFile.js). See the
  `csv` description in the fragment for the exact parser: `,` or `;` both work as separators, a newline inside quotes
  is not supported, header aliases are matched exactly after lower-casing, the error list holds file line numbers
  (header = 1), duplicates are dropped silently, and the 20000-row limit is checked after de-duplication. The
  message is "20,000" (`toLocaleString`). Keep the 6 MB JSON body limit (413 `{message}` without `code`).
- **Staff page with no list** returns `page: 1` whatever was asked. Paging uses `Number(x) || default`, then clamping.
  Search is ILIKE with `\ % _` escaped. Order is `name asc nulls last, nrc`.
- The audit for staff-list views and look-ups never stores the NRC or the search text (only `searched: true/false`).

### Privacy: erase cascade and what is kept
- **Things that block erasure:** any application with status `approved`, `accepted` or `disbursed` → 409
  `retention_required`. The message joins the references and appends the first `keptDetails.reason`.
- **`confirm` must be `===` the normalised email** (trimmed and lower-cased). A user who types the address in mixed
  case fails.
- **Order of the cascade:** (1) delete the blobs of every application_documents row, except pathnames under `demo/`
  (failures only logged); (2) `DELETE applications`, whose FK cascade removes documents, events, prescreens, appraisals,
  consents, locations, crb_reports, notifications(application) and signatures; (3) the draft, if `kv draft:<email>`
  exists: delete its blobs (errors swallowed), `DEL draft:<email>` and every `draft:<alias>`, and delete the
  application_drafts row by draft id; (4) the account, if any: `UPDATE audit_log SET actor_label='Erased customer'
  WHERE actor_id = id` (keeping `actor_id`), then `DELETE users`, which cascades sessions, password_tokens and
  notifications(user) and sets null on other rows' FKs; (5) audit `privacy.erased`; (6) an `erasure` ledger entry
  that is open or in_progress becomes `completed` with outcome `Erased N application(s)[ and the account].`
- **Kept:** the whole audit_log, including the earlier `privacy.searched`, `privacy.exported` and `privacy.previewed`
  entries, whose `detail.email` holds the address in clear. Also kept: the data_requests ledger (HMAC only) and
  applications under a different `applicant_email` that were linked by `customer_id` (that FK becomes NULL).
  `collect` matches applications only by `applicant_email`.
- `collect` refuses staff accounts (role ≠ customer) with 400 `staff_account`, on search, export, preview and erase.
- Preview ignores `requestId` and never moves the ledger. Search and export move a linked `open` entry to `in_progress`.

### Privacy export format
- `JSON.stringify(payload, null, 2)`: 2-space indent, no trailing newline. Top-level keys in this order: `exportedAt,
  subject, account, applications, documents, timeline, consents, locations, creditReports, unfinishedDraft`.
- Rows are full Drizzle rows (camelCase, schema column order) with `submissionKey`, `url`, `pathname`, `lmsFileUrl`,
  `passwordHash`, `totpSecret` and `recoveryCodes` removed. `timeline` holds only events with `visibleToCustomer = true`.
- **Numbers, not strings:** `money()` columns (`amount`, `totalRepayable`, `monthlyInstalment`, `approvedAmount`) and
  `locations.latitude/longitude` use Drizzle `mode: 'number'`, so the JSON has numbers. This differs from the README's
  general "numeric → string" rule. It applies to the partner request `amount`/`monthlyInstalment` and the privacy
  summary `amount` too. Timestamps use JS `toJSON` (ms + `Z`). `unfinishedDraft.savedAt` is epoch milliseconds.
- Headers: `Content-Type: application/json; charset=utf-8`,
  `Content-Disposition: attachment; filename="personal-data-<email with [^a-z0-9@._-] → _>.json"`,
  `Cache-Control: private, no-store`.

### Privacy ledger statuses
- Statuses are `open`, `in_progress`, `completed` and `rejected`. `active` is a filter alias for open plus
  in_progress. Types are `access` and `erasure`.
- Created `open` with `due_at = receivedAt + 30 days` and `handled_by = actor`. Any status change is allowed through
  PATCH, including re-opening: completed/rejected set `completed_at = now()` and every other status clears it.
  `rejected` needs an outcome, and a blank outcome keeps the old one.
- Automatic moves: open → in_progress on a linked search or export. An erasure entry that is open or in_progress
  becomes completed on a linked erase. An access entry is never completed automatically.
- `overdue` ignores the list filters. The default sort is `due_at` ascending, then `created_at` desc. An invalid id
  in the PATCH path gives 404 before any validation of the body.
- `emailHash = HMAC-SHA256(key, lower(trim(email)))`, where key = `HMAC-SHA256(LOS_SECRETS_KEY or
  'los-development-only-key-do-not-use-in-production', 'los-seal:data-request-subject')` (raw 32 bytes). Django must
  derive it the same way or existing ledger entries stop matching (400 `request_mismatch`). On a deployment
  without LOS_SECRETS_KEY, `sealKey` returns null and Node throws a 500 on any call that hashes.

### ZRA token store and refresh
- **Where tokens live:** `settings` table rows with key `los:zra:tokens:<first 24 hex of sha256(JSON.stringify([origin,
  apiKey, username]))>` and value `{ "encrypted": "enc:v1:<iv>:<tag>:<data>" }` (AES-256-GCM, key = sha256(LOS_SECRETS_KEY)).
  The plaintext is `{accessToken, refreshToken, accessExpiresAt, refreshExpiresAt}` (epoch ms). These rows share the
  settings table with real settings, so a Django settings model or list must tolerate (or ignore) them.
- **Refresh:** a cached access token is used while it has more than 60 s left. Otherwise take the KV lock
  `<tokenKey>:lock` (NX EX 60, retried every 100 ms for up to 30 s, then `zra_auth_busy`) and re-read the stored
  tokens. If the stored access token still has more than 60 s, reuse it. If the refresh token has more than 60 s,
  POST `/zws/auth/refresh-token {refreshToken}`. Otherwise POST `/zws/auth/login {username,password}`. Then store the
  result and release the lock only if this request still owns it. A ZRA 401 on a request leads to one forced
  re-login and one retry.
- `LOS_SECRETS_KEY` must be set even locally, or every look-up gives 503 `zra_not_configured`.
- **Pacing:** every outbound call first takes KV `los:zra:request-gate` (NX EX 2, polled every 100 ms until the
  request timeout). A KV error gives 503 `zra_rate_gate_failed` and a timeout gives 429 `zra_rate_limited`. The
  timeout is `timeoutSeconds` × 1000 (setting/env, default 10 s), or 15 s when there is none (the UAT authenticate
  body has none).
- **Upstream mapping:** 404 on taxpayer-lookup, or `header.errorCode == "5000"`, means `{found:false}`. 401 →
  `zra_unauthorized`, 403 → `zra_auth_failed`, 429 → `zra_rate_limited`, other non-2xx → `zra_upstream_error`.
  Redirects are refused (`redirect: 'error'` → `zra_unreachable`). Handler mapping: 503 for
  not_configured, token_store_failed, rate_gate_failed and auth_busy; 504 for timeout; 429 for rate_limited; 400 for
  invalid_lookup; 502 for everything else.
- **Base URL:** https only, no credentials, path exactly `/`, no query or hash. http is allowed only with
  ZRA_ALLOW_HTTP_UAT plus both UAT flags plus NODE_ENV dev/test plus not Vercel. Config comes from the settings key
  `zra` when `enabled` (secrets decrypted), otherwise ZRA_BASE_URL, ZRA_API_KEY, ZRA_USERNAME, ZRA_PASSWORD and
  ZRA_REQUEST_TIMEOUT_SECONDS.
- **UAT gate:** the TCP peer must be loopback (`req.socket.remoteAddress`, never X-Forwarded-For). Behind the nginx
  deployment every request comes from 127.0.0.1, so the gate relies on the NODE_ENV and flag checks. In Django use
  `REMOTE_ADDR` and never a forwarded header. A closed gate gives exactly the router's 404 body.
- The UAT client (`uatClient`) is per-process memory. `/zra/authenticate` clears it before trying, and
  `/zra/lookup` lazily caches one built from config. `authenticate` may succeed WITHOUT calling ZRA when valid stored
  tokens exist for the same origin, apiKey and username.
- The public `/zra/application-lookup` counts the per-IP limit (5 per 15 min, key `los:zra-applicant:<sha256(ip)>`)
  before calling ZRA, even when the call later fails. The consent check comes before input validation.
- The Swagger HTML CSP nonce must be fresh per response and appear in both `<script>` tags. `openapi.json` is a
  hard-coded document: copy it, don't generate it.

### Cron
- The endpoint is outside the router: the method is not checked, there's no `Cache-Control: no-store`, and error
  bodies have no `code`. Auth is an exact, constant-time match of `Authorization` against `Bearer ${CRON_SECRET}`.
  With no secret, deployed → 503; locally it runs without auth.
- nginx (`location = … { return 404; }`) and Caddy (`@cron path /api/cron/*` → 404) block it from outside. Only
  the host cron (`curl` to 127.0.0.1:3001), Vercel cron, or the in-process scheduler (LOS_SCHEDULER=true, KV lock
  `los:cron:daily:<date>`) run it. Each maintenance step is isolated: a failure becomes null/false in the summary
  and never an error status.
