# Coverage: settings-admin

Handlers: `api/_handlers/settings.js`, `branding.js`, `templates.js`, `workflowConfig.js`, `dataWipe.js`, `demo.js`
(all under `/api/v1`). Contract: `backend/contract/fragments/settings-admin.openapi.yaml`.

**39 operations** (settings.js 15, branding.js 5, templates.js 6, workflowConfig.js 9, dataWipe.js 2, demo.js 2).
They match the route tuples in the six files one-for-one.

Common to every row (router, `api/_lib/http.js`):
- All responses carry `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`. Only `GET /branding/logo` overrides Cache-Control.
- Mutating requests get `403 cross_origin` before the handler runs.
- `requireUser` fails in this order: `401 unauthenticated`, then `403 two_factor_setup_required`, then `403 forbidden`.
- Uncaught errors return `500 server_error`. The table lists only these errors per row: `401` when auth is required, `403 tfa` (= `two_factor_setup_required`), `forbidden`, `cross_origin` on writes, plus the handler's own errors.

| # | Method | Path | Permission | Source (file:line) | Request (short) | Response (short) | Errors (status code-list) | Side effects | Django | Parity test |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | GET | /api/v1/settings | settings.manage | api/_handlers/settings.js:695 | — | `{settings:{23 keys, secrets "" + <f>Set}, integrations:{lms,zra,crb,ai,geocoder,sms,email,secretsKey,virusScan}, legalPlaceholders:{terms,privacy}}` | 401; 403 tfa, forbidden; 500 (bad CRB_PROVIDER env) | refreshCrb(force); may INSERT legal placeholder v1 | configuration.settings_views; read-only defaults from setup | Django-green x2: `test_settings.py`; remaining connection-test routes pending |
| 2 | GET | /api/v1/stages | staff | api/_handlers/settings.js:955 | — | `{stages, requireAcceptance}` | 401; 403 tfa, forbidden | — | configuration.settings_views | Django-green x2: `test_settings.py`, `test_settings_keys.py::test_security` |
| 3 | PUT | /api/v1/settings/{key} | settings.manage (+ role admin for `branches`) | api/_handlers/settings.js:718 | per-key value (22 keys, see table below) | `{<key>: <masked value>}` | 400 invalid_input, cannot_save; 401; 403 cross_origin, tfa, forbidden; 404 not_found (unknown key, removedRoles, retention flag off) | UPSERT settings; audit settings.updated {before,after}; cache invalidation per key; legacy workflow regeneration | configuration.settings_views; all 22 validators and legacy regeneration implemented | Django-green x2: all settings-key tests, including document settings; fixes #13/#15/#16 asserted explicitly |
| 4 | DELETE | /api/v1/settings/products/{id} | settings.manage | api/_handlers/settings.js:329 | — | `{products, kept, applications}` | 400 invalid_input; 401; 403 cross_origin, tfa, forbidden; 404 not_found | products[id] = null or {deleted,enabled:false}; audit settings.product_deleted | configuration.settings_views.delete_product | Django-green x2: `test_settings_products.py` |
| 5 | POST | /api/v1/settings/lms/test | settings.manage | api/_handlers/settings.js:753 | empty, or lmsConnection form | `{ok, message}` (200 even on failure) | 400 invalid_input, secret_required, lms_not_configured; 401; 403 cross_origin, tfa, forbidden | LMS HTTP call; audit settings.lms_tested | configuration.connection_routes | Django-green x2: all 39 test_settings_connections.py tests; remote timeout/token concurrency unit coverage |
| 6 | POST | /api/v1/settings/zra/test | settings.manage | api/_handlers/settings.js:783 | empty, or zra form | `{ok, message}` | 400 invalid_input, zra_not_configured; 401; 403 cross_origin, tfa, forbidden | ZRA auth call; audit settings.zra_tested | configuration.connection_routes | Django-green x2: all 39 test_settings_connections.py tests; remote timeout/token concurrency unit coverage |
| 7 | POST | /api/v1/settings/crb/test | settings.manage | api/_handlers/settings.js:826 | empty, or crb form | `{ok, message}` | 400 invalid_input, crb_not_configured; 401; 403 cross_origin, tfa, forbidden | Bureau WSDL call; audit settings.crb_tested (not for demo); refreshCrb when the body is empty | configuration.connection_routes | Django-green x2: all 39 test_settings_connections.py tests; remote timeout/token concurrency unit coverage |
| 8 | POST | /api/v1/settings/sms/test | settings.manage | api/_handlers/settings.js:872 | `{phone}` | `{ok, message}` | 400 sms_not_configured, invalid_input; 401; 403 cross_origin, tfa, forbidden | Sends a real SMS (Africa's Talking); **no audit** | configuration.connection_routes | Django-green x2: all 39 test_settings_connections.py tests; remote timeout/token concurrency unit coverage |
| 9 | POST | /api/v1/settings/kyc/test | settings.manage | api/_handlers/settings.js:966 | `{form?, idType?, id}` | `{status, httpStatus, ms, error, raw(redacted), values, contacts}` | 400 invalid_input; 401; 403 cross_origin, tfa, forbidden | KYC platform call (+ OAuth token cache); audit settings.kyc_tested | configuration.connection_routes | Django-green x2: all 39 test_settings_connections.py tests; remote timeout/token concurrency unit coverage |
| 10 | POST | /api/v1/settings/ai/test | settings.manage | api/_handlers/settings.js:890 | `{service, values}` | `{ok, message}` | 400 invalid_input; 401; 403 cross_origin, tfa, forbidden | AI/OCR provider call; audit settings.ai_tested | configuration.connection_routes | Django-green x2: all 39 test_settings_connections.py tests; remote timeout/token concurrency unit coverage |
| 11 | GET | /api/v1/legal/{kind} | public | api/_handlers/settings.js:913 | kind ∈ terms, privacy | `{kind, version, title, body, publishedAt}` | 404 not_found | May INSERT placeholder v1 | configuration.routes | Django-green x2: test_legal.py; test_public.py also green x2 |
| 12 | GET | /api/v1/admin/legal/{kind} | settings.manage | api/_handlers/settings.js:919 | — | `{published, draft\|null, history[], placeholder}` | 401; 403 tfa, forbidden; 404 not_found (checked after auth) | May INSERT placeholder v1 | configuration.routes | Django-green x2: test_legal.py |
| 13 | PUT | /api/v1/admin/legal/{kind}/draft | settings.manage | api/_handlers/settings.js:926 | `{title ≥3 ≤200, body ≥20 ≤50000}` | `{draft}` | 400 invalid_input; 401; 403 cross_origin, tfa, forbidden; 404 not_found | Upsert draft row; audit legal.draft_saved | configuration.routes | Django-green x2: test_legal.py |
| 14 | DELETE | /api/v1/admin/legal/{kind}/draft | settings.manage | api/_handlers/settings.js:937 | — | `{ok:true}` | 401; 403 cross_origin, tfa, forbidden; 404 not_found | DELETE draft; audit legal.draft_discarded (always) | configuration.routes | Django-green x2: test_legal.py |
| 15 | POST | /api/v1/admin/legal/{kind}/publish | settings.manage | api/_handlers/settings.js:945 | — | `{published}` | 400 no_draft; 401; 403 cross_origin, tfa, forbidden; 404 not_found | Archive published + promote draft (tx); audit legal.published | configuration.routes | Django-green x2: test_legal.py |
| 16 | GET | /api/v1/branding | public | api/_handlers/branding.js:19 | — | `{name, logoUrl\|null, contact{address,phone,email,website}, theme{colour,sidebar,radius,font}}`; `Cache-Control: no-store`, no ETag | 500 | — | configuration.routes | Django-green x2: test_branding.py; settings-key suite also green x2 |
| 17 | GET | /api/v1/customer-options | public | api/_handlers/branding.js:65 | — | `{helpWithFinishing, verifyAtStart, prefillFromLastLoan, assistedConsentCode}` | 500 | — | configuration.routes | Django-green x2: test_branding.py; settings-key suite also green x2 |
| 18 | GET | /api/v1/branding/logo | public | api/_handlers/branding.js:22 | `?v=<version>` | Image bytes. `Cache-Control: public, max-age=31536000, immutable` if v matches, else `public, max-age=300`. `Content-Security-Policy: default-src 'none'`. Content-Type, Content-Length | 404 not_found (none set / missing in storage) | Blob read | configuration.routes | Django-green x2: test_branding.py |
| 19 | POST | /api/v1/admin/branding/logo | settings.manage | api/_handlers/branding.js:36 | multipart `file` (PNG/JPEG/WebP by signature, ≤1 MiB) | `{branding: BrandingPublic}` | 400 bad_upload, invalid_input, unsupported_type, infected; 401; 403 cross_origin, tfa, forbidden; 413 file_too_large; 503 scan_unavailable | putBlob branding/logo-<v>.<ext>; setSetting branding.logo; delete old blob; audit settings.logo_updated | configuration.routes | Django-green x2: test_branding.py (infected/scan_unavailable: no ClamAV in the stack) |
| 20 | DELETE | /api/v1/admin/branding/logo | settings.manage | api/_handlers/branding.js:53 | — | `{branding}` | 401; 403 cross_origin, tfa, forbidden | branding.logo = null; delete blob; audit settings.logo_removed (only if one was set) | configuration.routes | Django-green x2: test_branding.py |
| 21 | GET | /api/v1/admin/templates | settings.manage | api/_handlers/templates.js:53 | — | `{kinds:{key:{published,draft,history}}, kindList, custom, fields, signatureField}` | 401; 403 tfa, forbidden | May INSERT v1 or upgrade the starting wording per kind | configuration.template_routes; defaults created during setup/document-kind saves | Django-green x2: `test_templates.py`, `test_settings_keys.py`; 13 PDF golden unit checks |
| 22 | PUT | /api/v1/admin/templates/{kind}/draft | settings.manage | api/_handlers/templates.js:66 | `{title ≥2 ≤200, body ≥20 ≤50000}` | `{draft: TemplateDescribed}` | 400 invalid_input; 401; 403 cross_origin, tfa, forbidden; 404 not_found | Upsert draft (v0, text); audit template.draft_saved | configuration.template_routes; defaults created during setup/document-kind saves | Django-green x2: `test_templates.py`, `test_settings_keys.py`; 13 PDF golden unit checks |
| 23 | POST | /api/v1/admin/templates/{kind}/upload | settings.manage | api/_handlers/templates.js:79 | multipart `file` (PDF), `title?` | `{draft}` | 400 bad_upload, invalid_input, unsupported_type, infected, invalid_file; 401; 403 cross_origin, tfa, forbidden; 404 not_found; 413 file_too_large; 503 scan_unavailable | putBlob templates/<kind>/<ts>-<name>; upsert draft (pdf); audit template.draft_saved | configuration.template_routes; defaults created during setup/document-kind saves | Django-green x2: `test_templates.py`, `test_settings_keys.py`; 13 PDF golden unit checks |
| 24 | DELETE | /api/v1/admin/templates/{kind}/draft | settings.manage | api/_handlers/templates.js:100 | — | `{ok:true}` | 401; 403 cross_origin, tfa, forbidden; 404 not_found | DELETE draft (blob kept); audit template.draft_discarded (only if removed) | configuration.template_routes; defaults created during setup/document-kind saves | Django-green x2: `test_templates.py`, `test_settings_keys.py`; 13 PDF golden unit checks |
| 25 | POST | /api/v1/admin/templates/{kind}/publish | settings.manage | api/_handlers/templates.js:108 | — | `{published}` | 400 no_draft, invalid_template; 401; 403 cross_origin, tfa, forbidden; 404 not_found | Test render; retire + promote (tx); audit template.published | configuration.template_routes; defaults created during setup/document-kind saves | Django-green x2: `test_templates.py`, `test_settings_keys.py`; 13 PDF golden unit checks |
| 26 | GET | /api/v1/admin/templates/{kind}/preview | settings.manage | api/_handlers/templates.js:126 | `?version=draft` | PDF bytes. `Content-Disposition: inline; filename="<kind>-preview.pdf"`, Content-Length, no-store | 400 invalid_template; 401; 403 tfa, forbidden; 404 not_found | May INSERT published v1 | configuration.template_routes; defaults created during setup/document-kind saves | Django-green x2: `test_templates.py`, `test_settings_keys.py`; 13 PDF golden unit checks |
| 27 | GET | /api/v1/workflow | staff | api/_handlers/workflowConfig.js:51 | — | `{current: Summary, versions: [Summary]}` | 401; 403 tfa, forbidden | getPublishedWorkflow may build, regenerate or rename (writes) | workflow.routes; Redis versions with explicit invalidation; setup migration for first-read writes | Django-green x2: `test_workflow_config.py`; legacy conversion and case mapping also unit-tested |
| 28 | GET | /api/v1/admin/workflow | settings.manage | api/_handlers/workflowConfig.js:174 | — | `{published, draft\|null, history (≤30), documentKinds}` | 401; 403 tfa, forbidden | Same possible writes | workflow.routes; Redis versions with explicit invalidation; setup migration for first-read writes | Django-green x2: `test_workflow_config.py`; legacy conversion and case mapping also unit-tested |
| 29 | PUT | /api/v1/admin/workflow/draft | settings.manage | api/_handlers/workflowConfig.js:185 | `{definition, note?}` | `{draft, validation}` (saved even if invalid) | 401; 403 cross_origin, tfa, forbidden | Upsert draft; audit workflow.draft_saved | workflow.routes; Redis versions with explicit invalidation; setup migration for first-read writes | Django-green x2: `test_workflow_config.py`; legacy conversion and case mapping also unit-tested |
| 30 | DELETE | /api/v1/admin/workflow/draft | settings.manage | api/_handlers/workflowConfig.js:193 | — | `{ok:true}` | 401; 403 cross_origin, tfa, forbidden | DELETE draft; audit workflow.draft_discarded | workflow.routes; Redis versions with explicit invalidation; setup migration for first-read writes | Django-green x2: `test_workflow_config.py`; legacy conversion and case mapping also unit-tested |
| 31 | POST | /api/v1/admin/workflow/publish | settings.manage | api/_handlers/workflowConfig.js:201 | `{note?}` | `{published}` | 400 no_draft, invalid_workflow (+`errors[]`); 401; 403 cross_origin, tfa, forbidden | Retire + promote (tx; ends legacy); audit workflow.published | workflow.routes; Redis versions with explicit invalidation; setup migration for first-read writes | Django-green x2: `test_workflow_config.py`; legacy conversion and case mapping also unit-tested |
| 32 | POST | /api/v1/admin/workflow/move-cases | settings.manage | api/_handlers/workflowConfig.js:241 | — | `{moved, kept}` | 401; 403 cross_origin, tfa, forbidden | UPDATE applications (optimistic version); audit workflow.cases_moved | workflow.routes; Redis versions with explicit invalidation; setup migration for first-read writes | Django-green x2: `test_workflow_config.py`; legacy conversion and case mapping also unit-tested |
| 33 | POST | /api/v1/admin/workflow/restore | settings.manage | api/_handlers/workflowConfig.js:220 | `{version: int ≥1}` | `{draft, validation}` | 400 invalid_version; 401; 403 cross_origin, tfa, forbidden; 404 not_found | Upsert draft; audit workflow.version_restored | workflow.routes; Redis versions with explicit invalidation; setup migration for first-read writes | Django-green x2: `test_workflow_config.py`; legacy conversion and case mapping also unit-tested |
| 34 | GET | /api/v1/admin/workflow/documents | settings.manage | api/_handlers/workflowConfig.js:289 | — | `{states:[{id,label,type}], sending:{kind:[{stateId,required}]}}` | 401; 403 tfa, forbidden | Possible getPublishedWorkflow writes | workflow.routes; Redis versions with explicit invalidation; setup migration for first-read writes | Django-green x2: `test_workflow_config.py`; legacy conversion and case mapping also unit-tested |
| 35 | PUT | /api/v1/admin/workflow/documents/{kind} | settings.manage | api/_handlers/workflowConfig.js:294 | `{stages:[{stateId,required}]}` | `{states, sending, version, openOnOlder}` | 400 invalid_input, invalid_workflow; 401; 403 cross_origin, tfa, forbidden; 404 not_found; 409 draft_open | Save draft + publish immediately; audit workflow.published | workflow.routes; Redis versions with explicit invalidation; setup migration for first-read writes | Django-green x2: `test_workflow_config.py`; legacy conversion and case mapping also unit-tested |
| 36 | GET | /api/v1/admin/wipe | role admin (+ LOS_DATA_WIPE_ENABLED) | api/_handlers/dataWipe.js:84 | — | `{counts:{7 keys}, needsPassword}` | 404 not_found (flag off, before auth); 401; 403 tfa, forbidden | — | todo | test_data_wipe.py (404 only: LOS_DATA_WIPE_ENABLED is off on a deployment) |
| 37 | POST | /api/v1/admin/wipe | role admin (+ flag) | api/_handlers/dataWipe.js:92 | `{categories[], confirm:"WIPE", password?}` | `{removed:{key:n}}` | 400 invalid_input, confirmation_required, invalid_password; 401; 403 cross_origin, tfa, forbidden; 404 not_found | Deletes rows, blobs and KV drafts; anonymises the audit actorLabel; audit data.wiped (after the wipe) | todo | test_data_wipe.py (404 only: as above) |
| 38 | POST | /api/v1/demo/seed | settings.manage (+ demoEnabled) | api/_handlers/demo.js:69 | `{count? 10..120, default 60}` | `{created}` | 403 demo_disabled (before auth), cross_origin, tfa, forbidden; 401 | Demo users, sample blobs, apps + docs/consents/locations/prescreens/events/appraisals; audit demo.seeded | todo | test_demo.py |
| 39 | POST | /api/v1/demo/clear | settings.manage (+ demoEnabled) | api/_handlers/demo.js:295 | — | `{removed}` | 403 demo_disabled, cross_origin, tfa, forbidden; 401 | DELETE demo apps (cascade, blobs kept) + demo.dsa-2 user; audit demo.cleared | todo | test_demo.py |

## (a) Setting keys

Source: defaults in `api/_lib/settings.js:20-226`, secrets in `:228`, validators in `api/_handlers/settings.js:526-693`.
`GET /settings` returns all **23** keys. `PUT /settings/{key}` accepts **22**: `removedRoles` has no validator, so it returns 404.

How secrets work on every key that has them (`settings.js:260-287`):
- **Read:** the secret field comes back as `""`, plus a `<field>Set` boolean. It is true only when the stored value starts with `enc:v1:`.
- **Write:** `null` clears the secret. `""` or omitting the field keeps the stored ciphertext. Any other value is encrypted with AES-256-GCM: key = sha256(`LOS_SECRETS_KEY`, or a fixed dev key when not deployed), 12-byte IV, stored as `enc:v1:<b64 iv>:<b64 tag>:<b64 data>`.
- `<field>Set` keys sent in the body are stripped.

| Key | Schema (fragment) / summary | Secret fields | Default | Write semantics | Cache / derived effects on PUT |
|---|---|---|---|---|---|
| kyc | SettingsKyc: connection (baseUrl, authType none/apiKey/bearer/basic/oauth, headers ≤10), 3 lookups (path must contain `{id}`), found/record paths, mappings per form, limits 1..1000/h, otherContact policy | apiKey, bearerToken, password, clientSecret | DEFAULT_KYC (disabled, timeout 10, X-API-Key, limits 5/20) | Full rewrite; enabled ⇒ baseUrl + ≥1 lookup | `clearKycTokenCache()` |
| branding | SettingsBranding: name 2..60, address/phone/email/website, colour hex, sidebar, radius, font. `logo` is read-only here | — | name "Loan Origination", logo null, contacts "", #1b4f72/brand/rounded/inter | **Partial**: only the fields present are written. Invalid colour gives 400; invalid sidebar/radius/font silently become the default | none server-side (the SPA caches it in localStorage) |
| lms | SettingsLms: syncOn (submit\|approval, **required**), sendPrescreen | — | {syncOn: approval, sendPrescreen: false} | Full | `regenerateLegacyWorkflow` |
| lmsConnection | SettingsLmsConnection: enabled, provider=frappe, baseUrl (https; http only localhost), authMethod, apiKey, username, methods×4 (**required** paths), referenceField, statusField, disbursedStatuses, timeoutSeconds 5..300 (**required**), sendSecurity | apiSecret, password | disabled; Frappe default method paths; timeout 60; ['Disbursed'] | Full | — (read per call) |
| zra | SettingsZra: enabled, baseUrl (https origin only), timeoutSeconds 5..120 (**required**) | apiKey, **username**, password | disabled, timeout 10 | Full | — |
| crb | SettingsCrb: provider environment/none/demo/product109, wsdlUrl, usernames, code, infinityCode, reportReason/reportSector 1..99 (**required**), timeoutSeconds 5..120 (**required**), testIdentity "a\|b\|c", autoPull, askConsent | transportPassword, messagePassword | provider environment, 2/2, timeout 30, autoPull true | Full | `refreshCrb({force:true})` (local 30 s cache) |
| workflow | SettingsWorkflow: requireSecondApproval, requireLegalReview, requireValuation, slaDays 1..60 (**required**) | — | true/true/true/3 | Full; **omitting requireSecondApproval saves false** | `regenerateLegacyWorkflow` |
| offers | SettingsOffers: requireAcceptance, requireSignature, expiryDays 1..90 (**required**) | — | true/true/14 | Full; **omitting requireAcceptance saves false** | `regenerateLegacyWorkflow` |
| documents | SettingsDocuments: kinds ≤30 {key,label,description,requiresSignature,acceptsOffer,retired} | — | {kinds: []} | Full list; a stored kind can't be removed; ≤1 acceptsOffer; can't retire a kind the workflow sends | — |
| stages | SettingsStages: labels (10 statuses), checklist ≤20, review/approval/closing ≤10 each | — | DEFAULT_STAGES_CONFIG (5 checklist items) | Full | `regenerateLegacyWorkflow` |
| prescreen | SettingsPrescreen: autoDecline | — | false | Full | — |
| partners | SettingsPartners: list ≤100 {id,name,mouReference,mouEndsOn,active}; staffList is kept from the stored row | — | {list: []} | Full list; can't remove a partner a product's pre-approval uses | — |
| branches | SettingsBranches: list ≤200 {id,name,town,phone,active}; id ≠ "none" | — | {list: []} | Full list; **role admin only**; can't remove a branch that users or applications use | — |
| products | SettingsProducts: map id → SettingsProduct (pricing, form, loanType, subcategory, purpose, interestType, preApproval, guarantors, eligibility, documents, collateral) | — | DEFAULT_PRICING {personal, business} | **Per-id upsert** (other ids kept); each product fully replaced; ≥1 enabled overall | — |
| loanTypes | SettingsLoanTypes: types 1..30, each with subcategories 1..20 | — | DEFAULT_LOAN_TYPES (personal, business) | Full list; can't remove one in use | — |
| collateral | SettingsCollateral: types ≤40 (haircut 0..0.99, ltv 0.01..1), items ≤200 | — | 7 types, 10 items | Full; pledged types/items left out are re-added as retired; omitted `items` ⇒ stored items | — |
| retention | SettingsRetention: 5 × (null \| 1..3650 days) | — | 180/90/90/null/null | Full; **PUT is 404 unless LOS_RETENTION_SETTINGS_ENABLED** | — |
| notifications | SettingsNotifications: staffEmail, customerSms | — | true/false | Full; **omitting staffEmail saves false** | — |
| sms | SettingsSms: provider none\|africastalking, username, senderId ≤11 | apiKey | none | Full | — |
| customerOptions | SettingsCustomerOptions: 4 booleans (anything but `false` is true) | — | all true | Full | — (also public GET /customer-options) |
| removedRoles | SettingsRemovedRoles: {keys[]} | — | {keys: []} | **Not writable here (404)** | n/a |
| security | SettingsSecurity: requireTwoFactorRoles (filtered to existing roles) | — | [] | Full | `clearTwoFactorCache()` (local 30 s cache) |
| ai | SettingsAi: enabled, insights, provider, fallback, fallbacks, ocr, ocrMode + 28 connection fields | geminiApiKey, mistralApiKey, anthropicApiKey, openaiApiKey, azureOpenaiApiKey, googleServiceAccount, awsSecretAccessKey, azureDocumentIntelligenceApiKey, openaiCompatibleApiKey | enabled, insights, provider environment, fallback true, [gemini, mistral], ocr off | Full; **omitting fallback saves false**; blank fields fall back to env, then the default, at runtime | — (read per call) |

Every successful PUT also writes the audit entry `settings.updated` with `{before, after}`. Both values are masked.

## (b) Gotchas for the Django port

1. **Secret ciphertext must stay byte-compatible.** Existing rows hold `enc:v1:` AES-256-GCM values keyed by sha256(`LOS_SECRETS_KEY`), with the dev key `los-development-only-key-do-not-use-in-production` when not deployed. Django must decrypt and encrypt the same format.
   - A plaintext secret (no prefix) reads as unset (`<f>Set:false`) and decrypts to `''`.
   - Decryption failures (wrong key) are silent `''`.
   - Saving a secret on a deployment without the key returns `400 cannot_save`.
2. **Three secret states on write.** `null` clears, `""` or a missing field keeps, any other value replaces. Every secret reads back as `""` plus `<field>Set`. `zra.username` is a secret. `lmsConnection.apiKey`/`username`, `kyc.username` and `ai.awsAccessKeyId` are not.
3. **Per-key update semantics differ.**
   - Most validators rebuild every field. An omitted non-secret field is reset, not kept.
   - `branding` is partial.
   - `products` is a per-id upsert.
   - Booleans come in two styles. `Boolean(x)` makes an omitted field false (workflow.requireSecondApproval, offers.requireAcceptance, ai.fallback, notifications.*, prescreen, sms). `x !== false` makes it true (requireLegalReview, requireValuation, requireSignature, crb.autoPull, ai.enabled/insights, customerOptions.*). Some defaults are `true` yet saved as `false` when omitted.
4. **Merge is recursive over objects; arrays and `null` replace.** `mergeDeep` runs over default ← stored ← new. Unknown keys already stored in a row survive forever and are echoed by GET.
   - `products` entries can be `null` (a product deleted with no applications) or carry `deleted:true`.
5. **Validation errors are 400 `invalid_input` with the thrown message, including DB errors raised inside validators.** Order of checks:
   1. same-origin
   2. auth
   3. 404 for an unknown key, `removedRoles`, or `retention` with its flag off
   4. 403 for `branches` when the actor is not role admin
   5. validation (400)
   6. save (400 `cannot_save`)
6. **Side effects after a save.**
   - `security` calls `clearTwoFactorCache()`. `crb` calls `refreshCrb(force)`. `kyc` calls `clearKycTokenCache()`.
   - `workflow`, `offers`, `stages` and `lms` call `regenerateLegacyWorkflow(actor)`. While the workflow is still legacy-managed, this publishes a new workflow version and moves open cases onto it.
   - The caches are per process, with TTLs: 2FA roles 30 s, CRB 30 s, roles list, workflow-by-version. A multi-worker Django needs shared invalidation, or the same short TTLs, to behave the same.
7. **Several GETs write to the database.**
   - `GET /settings`, `/legal/{kind}` and `/admin/legal/{kind}` insert placeholder legal v1 when it is missing.
   - `GET /admin/templates` and the preview insert template v1, or upgrade an earlier starting wording.
   - `GET /workflow`, `/admin/workflow` and `/admin/workflow/documents` may build, regenerate or rename-publish the workflow on the first call in each process.
8. **Branding caching today.**
   - `GET /branding` is `no-store` with no ETag, no Last-Modified and no version for the name or theme.
   - The only versioning is the logo URL `?v=<base36 upload ms>`. `GET /branding/logo` sends `public, max-age=31536000, immutable` only when `v` exactly equals the current version, `public, max-age=300` otherwise, plus `Content-Security-Policy: default-src 'none'`.
   - The SPA keeps the last `/branding` answer in localStorage (`los:branding`, `los:theme-css`, `los:theme-font`). It clears them only on a new build id, which is why the theme goes stale across tabs and browsers.
   - `GET /settings` also exposes `branding.logo.pathname`/`url` (the blob URL) to admins.
9. **HEAD is not GET.** The Node router answers `405` with `Allow: GET` for HEAD on these routes, so `/branding/logo` returns 405 to HEAD. Django serves HEAD automatically, which is a (harmless) deviation; decide deliberately.
10. **The connection tests return 200 `{ok:false, message}` when the remote fails.** Only config and validation problems return 4xx. A stored secret is reused only when the test targets the same host: same baseUrl (LMS, ZRA), same WSDL (CRB), same host and tokenUrl (KYC), unchanged URL fields (AI). Otherwise the form must bring its own secret (`secret_required` for LMS). Keep this security property. `sms/test` and the CRB demo short-circuit write no audit entry.
11. **Workflow publish writes its own 400.** The body is `{code:'invalid_workflow', message:'Fix these first: …', errors:[{message,stateId,actionId}]}`, which carries an extra `errors`. `PUT /admin/workflow/documents/{kind}` uses `fail()` for `invalid_workflow`, so it has no `errors` array. Saving a draft never rejects an invalid definition: it sanitises and returns `validation`.
12. **Feature gates run before auth but after the same-origin check.**
   - Data wipe returns `404 not_found` when `LOS_DATA_WIPE_ENABLED` is off. Off by default on deployments; on locally unless set to `"false"`.
   - Demo returns `403 demo_disabled` when demo access is off.
   - Data wipe needs **role `admin`** exactly, not `settings.manage`. Its password check is skipped for accounts without a password hash.
13. **Wipe order and audit.** Wipe order is fixed (WIPE_KEYS), whatever order the request lists. The `data.wiped` audit is written after an audit-log wipe. Customer wipe first sets `actor_label = 'Erased customer'` on their audit rows. Drafts live in KV (`draft:<email>` + aliases) and their blobs; each must be removed. The wipe is not transactional.
14. **Demo seed.**
   - It uses a deterministic LCG (seed 20260927) and is not idempotent.
   - Each run consumes the application reference sequence.
   - Sample PDFs live at `demo/sample-<docType>.pdf` and are shared, so deleting applications skips `demo/` blobs.
   - `clear` removes only `data.__demo` applications and the `demo.dsa-2` user.
15. **Uploads.**
   - The type is sniffed from magic bytes; the browser's Content-Type is ignored.
   - There is a 4.5 MB parser limit (`413 file_too_large`). The logo limit is 1 MiB (also `413`).
   - ClamAV is optional (`400 infected`, `503 scan_unavailable` when `CLAMAV_REQUIRED=true`).
   - A HEIC or PDF logo gets `400 unsupported_type`. A photo sent as a template gets `400 invalid_file`.
   - The template kind's 404 comes before the multipart parse.
16. **Request body parsing (server.js).** An empty body becomes `{}`. Invalid JSON returns `400 {message:'Invalid JSON body.'}` with no `code`. Bodies over MAX_JSON_BYTES return 413 `{message}`. Handlers use `req.body || {}`.
17. **Legal and template versioning.** A legal draft has `version: null` and archives the published row on publish. A template draft is `version: 0` and retires the published row. Both publish at max(version)+1 inside a transaction. Discarding a legal draft always audits; discarding a template draft audits only if one existed.

### What couldn't be fully documented

These parts weren't traced to the byte, and why:
- **Internals of `renderTemplate` (offerDocuments.js) and `inspectPdf` (pdf.js).** Only their thrown messages, which surface as `invalid_template`/`invalid_file`, are documented. The PDF output isn't byte-specified.
- **The `validateWorkflow` rule set** (`src/config/workflow.js:303-487`). It's described as `{errors, warnings, phases, categories, order}`. The individual messages weren't enumerated, but they are client-visible text and should be ported verbatim.
- **Provider-specific `testConnection`/`generateJson` failure messages** (Frappe, Product 109 SOAP, ZRA, AI providers). Each passes the provider's own error text through `message`.
