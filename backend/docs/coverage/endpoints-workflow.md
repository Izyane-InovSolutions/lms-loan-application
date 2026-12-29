# Endpoints: workflow group

Source handlers: `api/_handlers/workflow.js` (28 route tuples, lines 1096-1123) and `api/_handlers/stageDocuments.js`
(4 route tuples, lines 139-142). That makes **32 operations**, all in `backend/contract/fragments/workflow.openapi.yaml`.
"Case" in the Response column means the full `CaseDetail` (`loadCase`, `api/_handlers/applications.js:580`), the same
body as `GET /api/v1/applications/{id}`.

Every mutating route can also answer `403 cross_origin`. Every route can answer `401 unauthenticated`, `500 server_error`,
and `405 method_not_allowed` (with `Allow`) when the path matches under another method. Staff routes can also answer
`403 two_factor_setup_required`. Those are left out of the Errors column below.

| # | Method | Path | Permission | Source (file:line) | Request (short) | Response (short) | Errors (status code-list) | Side effects | Django | Parity test |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | POST | /api/v1/applications/{id}/offer/accept-signed | offers.record (any signed-in user, then the permission) + holds case | api/_handlers/workflow.js:125 | none | Case | 403 forbidden, read_only, not_taken; 404 not_found; 409 invalid_state | systemTransition to offer.onAccept + consents(early_offer_signed) in one tx; audit application.offer_accepted; bg staff notify offer_accepted; bg stage documents; LMS hand-off | workflow.case_work_routes | Django-green x2 (8 Dec 2026, final code): test_case_work.py (refusals) + unit `tests/test_early_offer_accept.py` (success path; no signed early offer is reachable over HTTP, see gaps) |
| 2 | POST | /api/v1/applications/{id}/actions | staff; per action (see table A) | api/_handlers/workflow.js:191 | JSON `{action, version, ...}` (19 action types, oneOf) | Case | 400 invalid_input, invalid_amount, invalid_tenure, invalid_terms(+errors), checks_incomplete, invalid_officer, signature_required, invalid_signature, invalid_code; 403 forbidden, read_only, not_taken, four_eyes, outside_approval_range, under_limit, over_limit; 404 not_found; 409 stale, held_for_partner, invalid_state, offer_expired, taken, stages_incomplete, stage_order, valuation_incomplete, terms_incomplete, underwriting_incomplete, documents_outstanding, approval_held, conditions_open, document_changed; 410 gone; 429 invalid_code; 503 documents_not_ready | One tx: UPDATE applications (version+1) + events (+ branch pick-up event); appraisals/consents inserts per action; audit application.<action>; OTP consume; bg offer documents; bg stage documents on state change; bg staff notifications; bg customer email+SMS; LMS hand-off | workflow.action_routes | Django-green x2 (8 Dec 2026, final code): test_workflow_happy_path.py, test_workflow_actions.py, test_workflow_refusals.py, test_workflow_custom_flow.py, test_case_pre_approval.py |
| 3 | POST | /api/v1/applications/{id}/documents | applications.note; change+hold unless viewer is sourcedBy | api/_handlers/workflow.js:628 | multipart `file`, `slot?`, `label?` | Case | 400 bad_upload, invalid_input, unsupported_type, infected; 403 forbidden, read_only, not_taken; 404 not_found; 413 file_too_large; 503 scan_unavailable | blob put; INSERT application_documents(source staff); AI analysis (known slot); event document; audit application.document_added; runPrescreen (known slot) | workflow.document_routes | Django-green x2 (8 Dec 2026, final code): test_case_work.py |
| 4 | POST | /api/v1/applications/{id}/verifications | any of legal.verify, cases.work (cases.work alone: required documents only) | api/_handlers/workflow.js:283 | `{target, id, status, note?}` | Case | 400 invalid_input, note_required; 403 forbidden, read_only, not_taken; 404 not_found; 409 held_for_partner | single jsonb UPDATE of verifications (no version bump); event verification; audit application.verification_<status> | workflow.case_routes | Django-green x2 (8 Dec 2026, final code): test_case_work.py, test_case_collateral.py, test_workflow_happy_path.py |
| 5 | POST | /api/v1/applications/{id}/verifications/comments | any of legal.verify, cases.work; change, hold:false | api/_handlers/workflow.js:324 | `{target, id, text}` | Case | 400 invalid_input; 403 forbidden, read_only; 404 not_found | single jsonb append to verifications.comments; event note; no audit | workflow.case_routes | Django-green x2 (8 Dec 2026, final code): test_case_work.py, test_case_collateral.py |
| 6 | PUT | /api/v1/applications/{id}/valuations/{index} | cases.work + holds case | api/_handlers/workflow.js:373 | `{valuer, valuedOn, marketValue, forcedSaleValue?, inspectedOn?, notes?, asset?, valuationAmount?, method?, valuerCompany?, valuerLicence?, valuerContact?, remark?}` | Case | 400 report_required, invalid_input; 403 forbidden, read_only, not_taken; 404 not_found; 409 held_for_partner | jsonb_set valuations[index]; event valuation; audit application.collateral_valued; runPrescreen | workflow.case_work_routes | Django-green x2 (8 Dec 2026, final code): test_case_collateral.py |
| 7 | POST | /api/v1/applications/{id}/conditions/{conditionId} | any of cases.work, cases.disburse + holds case | api/_handlers/workflow.js:73 | `{met?=true, note?}` | Case | 403 forbidden, read_only, not_taken; 404 not_found; 409 held_for_partner, invalid_state, stale | UPDATE checks.conditions (version+1, guarded by read version); event condition; audit application.condition_met/_reopened; last met + waiting: event lms + LMS hand-off | workflow.case_work_routes | Django-green x2 (8 Dec 2026, final code): test_workflow_actions.py (test_conditions_hold_the_payout) |
| 8 | POST | /api/v1/applications/{id}/valuations/{index}/report | cases.work + holds case | api/_handlers/workflow.js:439 | multipart `file` | Case | 400 bad_upload, invalid_input, unsupported_type, infected; 403 forbidden, read_only, not_taken; 404 not_found; 409 held_for_partner; 413 file_too_large; 503 scan_unavailable | blob put; INSERT application_documents(slot valuation.<i>); jsonb_set valuations[i].reportId; event document; no audit | workflow.case_work_routes | Django-green x2 (8 Dec 2026, final code): test_case_collateral.py |
| 9 | PUT | /api/v1/applications/{id}/legal/{index} | legal.verify + holds case | api/_handlers/workflow.js:503 | `{title, verifiedBy, checks, documents?, remark}` | Case | 400 invalid_input; 403 forbidden, read_only, not_taken; 404 not_found; 409 held_for_partner, invalid_state | jsonb_set verifications.legal[i] (re-read first); event verification; audit application.legal_saved | workflow.case_work_routes | Django-green x2 (8 Dec 2026, final code): test_case_collateral.py |
| 10 | POST | /api/v1/applications/{id}/legal/{index}/documents/{slot} | legal.verify + holds case | api/_handlers/workflow.js:555 | multipart `file`, `label?` | Case | 400 bad_upload, invalid_input, unsupported_type, infected; 403 forbidden, read_only, not_taken; 404 not_found; 409 held_for_partner, invalid_state; 413 file_too_large; 503 scan_unavailable | blob put; INSERT application_documents(slot legal.<i>.<slot>); jsonb_set legal record link; event document; audit application.legal_document_added | workflow.case_work_routes | Django-green x2 (8 Dec 2026, final code): test_case_collateral.py |
| 11 | POST | /api/v1/applications/{id}/prescreen | cases.work + holds case | api/_handlers/workflow.js:700 | none | Case | 403 forbidden, read_only, not_taken; 404 not_found; 409 held_for_partner | runPrescreen (geocoder, AI, prescreens upsert, event, possible auto-decline); audit application.prescreen_rerun | workflow.case_routes | Django-green x2 (8 Dec 2026, final code): test_case_work.py, test_rules.py |
| 12 | POST | /api/v1/applications/{id}/figures | cases.work + holds case | api/_handlers/workflow.js:669 | `{netPay?, averageMonthlyCredits?, annualTurnover?, orderValue?, note?}` | Case | 400 invalid_figure, nothing_to_save; 403 forbidden, read_only, not_taken; 404 not_found; 409 held_for_partner | UPDATE checks (whole object, no version guard); event note; audit application.figures_entered; runPrescreen | workflow.case_routes | Django-green x2 (8 Dec 2026, final code): test_case_work.py |
| 13 | GET | /api/v1/applications/{id}/facts | cases.work | api/_handlers/workflow.js:1088 | none | `{facts}` | 403 forbidden; 404 not_found | none | workflow.case_routes | Django-green x2 (8 Dec 2026, final code): test_case_work.py |
| 14 | POST | /api/v1/applications/{id}/visits | applications.note (no change/hold check) | api/_handlers/workflow.js:713 | `{latitude, longitude, accuracy?, note?}` | Case | 400 invalid_location; 403 forbidden; 404 not_found | INSERT locations(field_visit); event visit; audit application.visit_logged | workflow.case_routes | Django-green x2 (8 Dec 2026, final code): test_case_work.py |
| 15 | POST | /api/v1/applications/{id}/crb | cases.work + holds case | api/_handlers/workflow.js:744 | none | Case | 400 crb_not_configured; 403 forbidden, read_only, not_taken, no_consent; 404 not_found; 409 held_for_partner, crb_in_progress; 422 crb_not_applicable, crb_identity_incomplete, crb_identity_invalid; 502 crb_auth_failed, crb_tls_failed, crb_timeout, crb_unreachable, crb_fault, crb_server_error, crb_malformed_response, crb_wsdl_failed; 503 crb_not_configured, crb_contract_mismatch, crb_insecure_url | KV lock los:crb-pull:<id> 180 s; bureau SOAP call; INSERT crb_reports + event (tx); audit application.crb_checked / crb_failed; error_reports; runPrescreen | workflow.case_routes | Django-green x2 (8 Dec 2026, final code): test_case_work.py |
| 16 | GET | /api/v1/officers | staff | api/_handlers/workflow.js:603 | none | `{officers:[{id,name,role,approvalMin,approvalMax}]}` | 403 forbidden | none | workflow.case_routes | Django-green x2 (8 Dec 2026, final code): test_case_work.py |
| 17 | GET | /api/v1/applications/{id}/assignees | cases.assign | api/_handlers/workflow.js:595 | none | `{stage, people:[{id,name,role,roleLabel,openCases}]}` | 403 forbidden; 404 not_found | none | workflow.case_routes | Django-green x2 (8 Dec 2026, final code): test_case_work.py |
| 18 | POST | /api/v1/me/applications/{id}/documents | customer | api/_handlers/workflow.js:770 | multipart `file`, `slot?`, `label?` | `{document:{id,slot,label,filename,check}}` | 400 bad_upload, invalid_input, unsupported_type, infected; 403 forbidden; 404 not_found; 409 invalid_state; 413 file_too_large; 503 scan_unavailable | blob put; INSERT application_documents(info_response); AI analysis; NO event, NO audit | workflow.document_routes | Django-green x2 (8 Dec 2026, final code): test_case_customer.py |
| 19 | POST | /api/v1/me/applications/{id}/respond | customer | api/_handlers/workflow.js:803 | `{message?}` | `{ok:true}` | 400 invalid_input; 403 forbidden; 404 not_found; 409 invalid_state, stale | tx: UPDATE status (+version, status+version guard) + event info_response; audit application.info_response; bg staff notify customer_replied; bg runPrescreen | workflow.customer_routes | Django-green x2 (8 Dec 2026, final code): test_case_customer.py |
| 20 | POST | /api/v1/me/applications/{id}/accept | customer | api/_handlers/workflow.js:855 | `{agreed, signature{name,method,image}}` (signing on) | `{ok:true}` | 400 agreement_required, signature_required, invalid_signature; 403 forbidden; 404 not_found; 409 invalid_state, offer_expired, stale, document_changed; 410 gone; 503 documents_not_ready | sign PDFs + signatures row (before tx); tx: systemTransition + consents(offer); audit application.offer_accepted; bg staff notify; bg stage documents; LMS hand-off | workflow.customer_routes | Django-green x2 (8 Dec 2026, final code): test_workflow_happy_path.py, test_case_customer.py, test_workflow_custom_flow.py |
| 21 | POST | /api/v1/me/applications/{id}/withdraw | customer | api/_handlers/workflow.js:910 | `{reason?}` | `{ok:true}` | 403 forbidden; 404 not_found; 409 invalid_state, stale | systemTransition to withdrawn (version guard) + event; audit application.withdrawn; no notifications | workflow.customer_routes | Django-green x2 (8 Dec 2026, final code): test_case_customer.py |
| 22 | GET | /api/v1/rules | any of rules.view, rules.manage | api/_handlers/workflow.js:959 | none | `{published, draft, history, facts, eligibilityFacts, products, loanTypes}` | 403 forbidden | may lazily INSERT ruleset v1 / publish a minimum-income migration version / update settings.products | applications.rule_routes; legacy minimum upgrade moved to setup (#3) | Django-green x2 (8 Dec 2026, final code): full test_rules.py, including simulate/publish/restore |
| 23 | GET | /api/v1/rules/versions | any of rules.view, rules.manage | api/_handlers/workflow.js:1010 | none | `{versions:[...]}` (≤30) | 403 forbidden | none | applications.rule_routes; legacy minimum upgrade moved to setup (#3) | Django-green x2 (8 Dec 2026, final code): full test_rules.py, including simulate/publish/restore |
| 24 | POST | /api/v1/rules/restore | rules.manage | api/_handlers/workflow.js:1020 | `{version}` | `{draft:{policies,eligibility,note}}` | 400 invalid_version, invalid_rules; 403 forbidden; 404 not_found | upsert draft rulesets row; audit rules.version_restored | applications.rule_routes; legacy minimum upgrade moved to setup (#3) | Django-green x2 (8 Dec 2026, final code): full test_rules.py, including simulate/publish/restore |
| 25 | PUT | /api/v1/rules/draft | rules.manage | api/_handlers/workflow.js:981 | `{policies, eligibility?, note?}` | `{draft:{policies,eligibility,note}}` | 400 invalid_rules; 403 forbidden | upsert draft rulesets row; audit rules.draft_saved | applications.rule_routes; legacy minimum upgrade moved to setup (#3) | Django-green x2 (8 Dec 2026, final code): full test_rules.py, including simulate/publish/restore |
| 26 | DELETE | /api/v1/rules/draft | rules.manage | api/_handlers/workflow.js:998 | none | `{ok:true}` | 403 forbidden | DELETE draft; audit rules.draft_discarded (only if one existed) | applications.rule_routes; legacy minimum upgrade moved to setup (#3) | Django-green x2 (8 Dec 2026, final code): full test_rules.py, including simulate/publish/restore |
| 27 | POST | /api/v1/rules/simulate | rules.manage | api/_handlers/workflow.js:1046 | `{policies}` | `{sample,current,proposed,changed(≤50),changedCount,firing}` | 400 invalid_rules; 403 forbidden | none (read-only) | applications.rule_routes; legacy minimum upgrade moved to setup (#3) | Django-green x2 (8 Dec 2026, final code): full test_rules.py, including simulate/publish/restore |
| 28 | POST | /api/v1/rules/publish | rules.manage | api/_handlers/workflow.js:1079 | `{note?}` | `{published: <rulesets row>}` | 400 no_draft; 403 forbidden | tx: archive published, promote draft to max+1; audit rules.published | applications.rule_routes; legacy minimum upgrade moved to setup (#3) | Django-green x2 (8 Dec 2026, final code): full test_rules.py, including simulate/publish/restore |
| 29 | POST | /api/v1/applications/{id}/stage-documents/send | cases.work + holds case | api/_handlers/stageDocuments.js:102 | none | Case | 403 forbidden, read_only, not_taken; 404 not_found; 409 held_for_partner, invalid_state, no_documents, nothing_to_send; 502 email_failed | issueStageDocuments(resend) synchronously: generate PDFs, email with attachments, meta.sentAt/sentCount, events, audit application.documents_generated / documents_sent | workflow.stage_document_routes | Django-green x2 (8 Dec 2026, final code): test_stage_documents.py |
| 30 | POST | /api/v1/applications/{id}/stage-documents/{documentId}/received | cases.work + holds case | api/_handlers/stageDocuments.js:115 | `{note?}` | Case | 403 forbidden, read_only, not_taken; 404 not_found; 409 held_for_partner, already_done | UPDATE application_documents.meta (received*); event document (visibleToCustomer, customerMessage); audit application.document_received | workflow.stage_document_routes | Django-green x2 (8 Dec 2026, final code): test_stage_documents.py |
| 31 | POST | /api/v1/me/applications/{id}/stage-documents/{documentId}/sign | customer | api/_handlers/stageDocuments.js:50 | `{agreed:true, signature}` | `{ok:true}` | 400 agreement_required, signature_required, invalid_signature; 403 forbidden; 404 not_found; 409 invalid_state, already_done, document_changed; 410 gone | signPdf + blob put + application_documents(signed) + sealed signatures row; event; audit application.document_signed; bg staff notify customer_replied | workflow.stage_document_routes | Django-green x2 (8 Dec 2026, final code): test_stage_documents.py, test_workflow_custom_flow.py |
| 32 | POST | /api/v1/me/applications/{id}/stage-documents/{documentId}/upload | customer | api/_handlers/stageDocuments.js:67 | multipart `file` (PDF/JPEG/PNG only) | `{ok:true}` | 400 bad_upload, invalid_input, unsupported_type, infected; 403 forbidden; 404 not_found; 409 invalid_state, already_done; 413 file_too_large; 503 scan_unavailable | blob put; INSERT application_documents(source signed_copy); event; audit application.document_uploaded; bg staff notify customer_replied | workflow.stage_document_routes | Django-green x2 (8 Dec 2026, final code): test_stage_documents.py |
| Django only | GET | /api/v1/applications/{id}/crb | cases.work | none in Node, which answers 405 (`backend/applications/credit_report.py`) | none | `CreditReport` (`backend/contract/openapi.django.yaml`): the latest stored bureau report in the printed report's sections and order | 403 forbidden; 404 not_found, no_credit_report | audit application.viewed, once per viewer and case in 30 minutes, shared with `GET /api/v1/applications/{id}`; asks the bureau nothing | workflow.case_routes | Django unit tests (15 Dec 2026): `tests/test_credit_report.py` |

"+ holds case" means `findVisibleApplication(..., { change: true })`, whose `hold` defaults to `change`. A non-admin
staff member must work the stage (`403 read_only`) and hold the case (`403 not_taken`). The hold check is skipped when the
case is held for its partner, and `assertNotHeld` then answers `409 held_for_partner` instead.

## A. Action table: `POST /applications/{id}/actions`

Every action needs `version` equal to the row's `version` (`409 stale`). From-states and to-states are given for the
**default workflow** that `legacyToWorkflow` builds (`src/config/workflow.js:515`). Its states are `submitted` (start) →
`appraisal` (work=terms) → [review stages] → `in_review` (work=underwriting) → `decision` → [approval stages] →
`pending_approval` → `approved` (offer) → [closing stages] → `accepted` (handToLms) → `paid_out`, with the finals
`declined`, `withdrawn` and `expired`. A published workflow from the editor can change all of this. The engine always
reads the case's own `workflowVersion`.

"Hold" means the viewer must hold the case at its stage (`403 not_taken`): they are `stateAssignee`, or `assignedOfficer`
at a stage that names no roles, or the legal holder if they are legal-only, or an admin.

| Action | Allowed from (state / status) | To-state | Permission | Hold? | Side effects |
|---|---|---|---|---|---|
| `transition` (+`actionId`) | Any non-final state that has `actionId` in `state.actions`; status ≠ info_requested | The action's `to`, resolved (disabled or other-product states are passed through, returns step back) | the action's `permission`, else its kind's (move/return cases.work, recommend cases.recommend, approve/reject cases.decide, pay_out cases.disburse); state.roles narrows | yes, unless options.claim or options.fourEyes | per kind, as in the rows below; stageProgress[state] marked done for trackProgress forward moves |
| `start_review` (legacy) | state with a `move` that has options.claim (default: `submitted`) | `appraisal` | cases.work | no (claim) | assignedOfficer ||= viewer (band checked); stateAssignee if the target names the viewer's role; preApproval → review; event "Review started" (customer-visible) |
| `recommend` (legacy) | state with `recommend` (default `decision`), or singleStep approve/reject when four-eyes is off | `pending_approval` (or the singleStep target) | cases.recommend | yes | INSERT appraisals(recommendation); assignedOfficer ||= viewer; staff notify awaiting_decision (cases.decide, branch, except viewer) when it lands in pending_approval |
| `decide` verdict=approve (legacy) | state with a non-singleStep `approve` (default `pending_approval`) | `approved` (offer; offerExpiresAt = now + offers.expiryDays) | cases.decide (+ approval band) | no if fourEyes (default on), else yes | approval hold, band (under_limit/over_limit), INSERT appraisals(decision), decidedAt, approvedAmount/Tenure, checks.conditions, totalRepayable/monthlyInstalment; customer email+SMS "Your loan has been approved"; bg ensureOfferDocuments; stage documents (offer letter email); staff notify decided |
| `decide` verdict=decline (legacy) | state with `reject` (default `pending_approval`) | `declined` | cases.decide | no if fourEyes | INSERT appraisals(decline); decidedAt; customer email+SMS "An update on your application"; staff notify decided |
| `decide` verdict=return (legacy) | state with `return` (default `pending_approval`) | `in_review` (resolveReturn) | cases.decide (action.permission) | no if fourEyes | clears stageProgress from the target onward (same phase); event "Sent back for more work: …" |
| `mark_disbursed` (legacy) | state with `pay_out` (default `accepted`) | `paid_out` | cases.disburse | yes | open conditions → 409 conditions_open; terms.paidOutOn = Lusaka date; event "Paid out" (customer-visible) |
| `complete_stage` (legacy, +`stage`) | `stage` must be the current trackProgress state | the state's first `move` | move permission (cases.work / phase permission) | yes | stageProgress[stage] done; event "<step>: done" |
| `reopen_stage` (+`stage`, `reason`) | a done stage in the same phase that leads to the current state | `stage` | cases.work | yes | stageProgress cleared from `stage` on; status stays info_requested if it was; event "<step>: reopened (…)" |
| `assign` (+`officerId?`) | any non-final state | unchanged | cases.work (self) / cases.assign (other) | no | assignedOfficer = stateAssignee = person; branch pick-up; staff notify assigned (when other) |
| `take` | any non-final state | unchanged | worksOn(state) (legal-only: legal.verify) | no | stateAssignee = viewer, assignedOfficer ||= viewer; or checks.legalHolder for legal-only viewers |
| `note` (+`message`) | any (also final, also held for partner) | unchanged | applications.note | no | event note; never picks up a branch |
| `check` (+`check`, `done`, `note`) | status submitted/in_review/info_requested, or a key the current state lists | unchanged | cases.work | yes | checks[key] = {done, note, by: name, at}; event check |
| `request_info` (+`message`, `documents[]`) | state.askApplicant and status ≠ info_requested | unchanged (status → info_requested) | cases.work | yes | infoRequest set; customer email+SMS "We need something from you" |
| `cancel_request` (+`reason?`) | status info_requested | unchanged (status → the state's category) | cases.work | yes | infoRequest null; event (customerMessage "We no longer need anything from you for now.") |
| `save_terms` (+`terms`) | state.work = terms (default `appraisal`) | unchanged | cases.work | yes | applications.terms = terms + summary + savedBy/Name/At; audit detail {amount, tenure} |
| `record_acceptance` (+`code`, `signature?`) | offer state, not expired | `state.offer.onAccept` (default `accepted`) | offers.record | yes | OTP checked before the tx and consumed after; signing on: signed PDFs + sealed signatures row first (discarded on failure); acceptedAt; NO consents row; staff notify offer_accepted; stage documents; LMS hand-off |
| `approve_offer` | offer state that does not send the offer letter, not expired, required documents done | `state.offer.onAccept` | offers.record | yes | INSERT consents(staff_approved); acceptedAt; staff notify offer_accepted; stage documents; LMS hand-off |
| `withdraw` (+`reason`) | status submitted/in_review/info_requested/pending_approval/approved | `withdrawn` | offers.record | yes, unless the viewer is sourcedBy | withdrawnAt, closedReason; event (customerMessage); no email |
| `issue_offer` (+`amount?`, `tenure?`, `conditions?`) | preApproval.stage = issue, status submitted, state = start; prescreen not decline; CRB report present where it applies | the offer state that approval leads to | offers.issue | yes | INSERT appraisals(decision); preApproval.stage = issued; approvedAmount/Tenure; customer email+SMS "Your loan has been approved"; bg offer documents; stage documents; staff notify decided |
| `leave_pre_approval` (+`rationale`/`reason`) | preApproval.stage in prescreen/partner/issue (non-admins are refused 409 held_for_partner while prescreen/partner) | unchanged | offers.issue | yes | preApproval.stage = review; event |

Default state categories (`status`): `submitted` → submitted; `appraisal`, `in_review`, `decision` → in_review;
`pending_approval` → pending_approval; `approved` → approved; `accepted` → accepted; finals → disbursed, declined,
withdrawn, expired (`analyzeWorkflow`, `src/config/workflow.js:193`).

## B. Gotchas for the Django port

1. **Optimistic concurrency.**
   - The `/actions` body must carry `version`. `Number(body.version) !== row.version` gives `409 stale` "Someone else has
     updated this case. Refresh to see their changes before you continue."
   - The UPDATE is then guarded again with `WHERE id = ? AND version = <read>`. If no row matches, the answer is
     `409 stale` "Someone else has updated this case. Refresh and try again."
   - Every action bumps `version` by 1 and sets `updatedAt`, including note, check and assign.
   - `systemTransition` (customer accept and withdraw, early-offer accept, offer expiry, auto-decline) and `setCondition`
     guard on the version the server read, not on a client value. Their messages are "This offer changed. Refresh the
     page.", "This application changed a moment ago. Refresh the page to see where it stands." and "Someone else changed
     this case just now. Refresh and try again."
   - `respond` guards on both `status` and `version` ("This application changed while you were replying. Refresh the page.").
   - Some writes never bump `version`: verifications, comments, valuations, the valuation report link, legal records,
     figures, `lmsWaitsForConditions` and stage-document meta. Of these, figures and `lmsWaitsForConditions` write the whole
     `checks` object from the copy that was read (lost-update risk), while the others use one `jsonb_set` statement each.
     Keep each of them exactly as it is.
2. **Take-the-case and ownership.**
   - `findVisibleApplication` with `change` gives `403 read_only` "This case is at a stage your role doesn’t work on." when
     the role doesn't work the stage (`worksOnStage`). With `hold` it also gives `403 not_taken` "Take the case first: only
     the person who has taken it at this stage can change it."
   - The holder is `stateAssignee`, or `assignedOfficer` when the state names no roles. A legal-only user (legal.verify
     without cases.work) also holds through `checks.legalHolder` = `{id, state}` for the current state. Admins always hold;
     nobody holds a final state.
   - In `/actions` the hold is checked inside the transaction, per action. Hold-free actions: assign, take, note, a claim
     move, a four-eyes move, and withdraw by the case's `sourcedBy`.
   - Legacy action names are resolved twice (once for the hold check, once to run), so their 409s can appear before
     `not_taken`.
   - A held-for-partner case (status submitted, preApproval.stage prescreen or partner) refuses everyone but admins with
     `409 held_for_partner` and the `heldReason` text. Notes are allowed.
3. **Stage visibility.**
   - A staff member sees a case when their scope allows it, AND it is at a stage they work on in its own workflow version
     or they have worked on it, AND it is in their branch or has no branch.
   - Otherwise the answer is always `404 not_found` "Application not found.", never 403.
   - The `{id}` path regex is `/^[0-9a-f-]{36}$/i`. A string of 36 dashes passes the regex and reaches Postgres, which
     gives a 500. Mirror that check; don't use Django's `uuid` converter, which returns an HTML 404.
   - The first staff member with a branch who acts on a case with no branch (any action except a note) claims it for their
     branch. That writes `branchId` and an extra `branch` event in the same transaction.
4. **Signature seal and hash.**
   - `sha256` is the lowercase hex SHA-256 of the PDF bytes.
   - Before signing, the stored issued file must hash to `meta.sha256`, else `409 document_changed`.
   - The seal is HMAC-SHA256, output as hex. Its key is `HMAC-SHA256(key = LOS_SECRETS_KEY (or a dev key), message =
     "los-seal:signature")`, and there is no key (no seal) when deployed without `LOS_SECRETS_KEY`.
   - The sealed message is `JSON.stringify([id, applicationId, signerName, signerEmail, method, Boolean(codeVerified),
     capturedBy ?? null, ip ?? null, signedAt.toISOString(), sha256hex(image data URL string), documents.map(d =>
     [kind, documentId, sha256, signedDocumentId, signedSha256])])`.
   - The JSON must be byte-identical to JS: no spaces, and `signedAt` with milliseconds and a `Z`. If it isn't,
     `sealValid` will be false for every row that already exists.
   - The signature id is generated before the insert, because it is part of the seal.
5. **PDF generation inputs.**
   - Stage and offer documents come from the published template of each kind (`templates.js`), filled from
     `mergeValuesFor`: customer_name, customer_nrc, email, phone, address, company_name, reference, product, collateral,
     guarantors, amount, tenure, interest fields, totals, schedule values, conditions (the latest appraisal's), offer expiry,
     decision date, approved_by, lender_name, today.
   - The file name is `<label slug>-<reference>.pdf`. `meta` stores templateVersion, templateSource, sha256,
     signatureSpots and terms `{amount, tenure, total}`.
   - Signing draws the PNG into each signature spot, with a date line in Lusaka time, "d MMMM yyyy" in en-GB. Only when
     there are no spots does it add a "Signature record" page.
6. **Transaction boundaries.**
   - Inside one transaction: `applyAction` (row lock by version, the appraisals and consents inserts, the UPDATE and the
     events), customer accept (transition and consent), respond, early-offer accept, and the CRB report insert with its
     event.
   - Outside any transaction: signing happens before it, and is compensated by `discardSignature` if the action fails.
     The audit log, OTP consumption, blob writes and every notification happen after it.
   - `applyAction` loads settings, document kinds and the workflow version before it opens the transaction.
7. **Background work (`afterResponse`, fire-and-forget after the response).**
   - Offer documents (`ensureOfferDocuments`) and stage documents (`issueStageDocuments`, serialised per application
     in-process).
   - Staff notifications, the customer email and SMS, the LMS sync, and the prescreen after a customer reply.
   - Not in the background: `handToLms` (its DB writes are awaited, then the sync itself goes to the background),
     `runPrescreen` after valuation, figures, documents, CRB and rerun, and the resend endpoint.
8. **Notifications and emails per transition.**
   - Customer email has the subject "<headline> — application <ref>", plus an SMS "<headline> (<ref>). Details:
     <origin>/my-applications" when SMS is on. Headlines:
     - reject: "An update on your application".
     - approve and issue_offer: "Your loan has been approved". The body names the amount and tenure, and either "accept the
       offer within <expiryDays> days" or "We will contact you about the next steps".
     - request_info: "We need something from you".
   - Withdraw, accept, cancel_request and pay_out send no customer email.
   - Staff notification types: assigned, awaiting_decision, decided, offer_accepted, customer_replied. Recipients are
     filtered by branch visibility, and an email goes out unless it is off in settings or the person's own prefs.
   - A state change emails that state's documents ("Documents to sign for <ref>").
   - Offer expiry (the cron, `expireOffers`) emails "Your loan offer has expired".
9. **Messages the frontend may match on.** Keep every `message` byte-identical, including the typographic ’ “ ” and the
   number formatting: `toLocaleString()` in en-US gives `K5,000`, and en-ZM is used in rule messages. In particular:
   - the `stale` texts above;
   - "Take the case first: …";
   - "Someone else has taken this case here.";
   - "This case is waiting on the applicant. Cancel the request, or wait for their reply.";
   - "Complete these checks first: …";
   - "These documents must be signed or received before the case moves on: …";
   - "Approval waits for …";
   - "Moving on waits for the loan terms.";
   - "Tick off the offer’s conditions first: …";
   - "The customer’s code is incorrect." (the OTP message with "The code entered" replaced);
   - "Your offer documents aren’t ready yet. Please try again in a minute.";
   - `invalid_terms` with its `errors` map.

   The timeline event messages are shown to staff and customers word for word.
10. **Odd but load-bearing behaviour.**
    - The audit action is `application.<body.action>`, so a graph move is audited as `application.transition`, and
      `actionLabel` is looked up by `body.action`, not by `actionId`.
    - `record_acceptance` writes no `consents` row. The customer's own accept and `approve_offer` do.
    - `/me/.../documents` writes no event and no audit.
    - The `check` action stores `by` as the staff member's name, not their id.
    - `respond` accepts any `info_response` document ever uploaded as the attachment.
    - `GET /rules` can write to the database.
    - `simulate` is not scoped to the viewer.
    - `publish` does not re-validate the draft.
    - A money column is a JSON number, not a string.
    - `/actions` with `record_acceptance` checks the OTP with the caller's IP for its rate limit. The engine's own fallback
      check has no IP.
