# API contract (Phase 0)

This folder records what the current Node backend (`api/`) does. The Django backend in `backend/`
must match it exactly, since the frontend can't tell the two apart. Nothing here is aspirational.
Every statement is taken from the Node code and cites `file:line`.

| File | What it is |
|---|---|
| `openapi.base.yaml` | Shared parts: servers, security schemes, the `Error` schema, common responses. |
| `fragments/<group>.openapi.yaml` | `paths` (and their `components.schemas`) for one group of handlers. |
| `openapi.node.yaml` | The merged spec (base + every fragment). Generated; don't edit by hand. |
| `openapi.django.yaml` | Operations Django serves and Node never had, each added at the owner's request. Written by hand. `manage.py contract_diff` checks Django against both files. |
| `openapi.integrations.yaml` | The 45 operations for configuration from other systems ([../docs/integrations/](../docs/integrations/README.md)), only Django has. Merged into the served schema like `openapi.django.yaml`, and checked by `contract_diff` and `tests/test_api_docs.py`. |
| `baseline-2026-12-17.json` | Every operation served before the integrations were added, with a fingerprint of what it takes and answers. `tests/test_api_preserved.py` fails if one is removed, renamed or changed ([API-PRESERVATION.md](../docs/integrations/API-PRESERVATION.md)). |
| `../docs/coverage/*.md` | The coverage table: one row per endpoint, table, setting, job and integration. |

## Conventions every fragment follows

- **Paths are absolute** from the site root: `/api/v1/auth/login`, `/api/otp/request`. Path params use
  OpenAPI form: `/api/v1/applications/{id}`.
- **Schema names are PascalCase** and prefixed with the module (`AuthLoginRequest`, `ApplicationSummary`)
  so fragments never collide. Use `$ref: '#/components/schemas/Error'` and the shared responses below.
  Don't redefine them.
- **JSON keys are camelCase**, exactly as Node sends them. Drizzle maps snake_case columns to camelCase.
  Timestamps are ISO strings with milliseconds and `Z` (JS `Date#toJSON`). Money and coordinate columns are
  declared `mode: 'number'` in Drizzle and come back as **JSON numbers** (DRF would render `Decimal` as a
  string, so Django must use float/number fields for them). `integer`/`serial` are numbers, `jsonb` as-is.
  The per-column list is in `../docs/coverage/platform.md` §1.
- **Success** with no explicit return gives `200 {"ok": true}` (`api/_lib/http.js:145`). Handlers that write
  their own response (files, redirects, HTML) say so.
- **Errors** are always `{ "code": string|null, "message": string, ...extra }`, with the HTTP status from
  `fail(status, message, code, extra)`. Every `fail(...)` an endpoint can reach (including through helpers)
  goes in its responses, with its `code`.
- **Auth:**
  - `sessionCookie`: the `los_session` cookie (staff and signed-in customers).
  - `x-permission`: the RBAC permission key(s) required, e.g. `[audit.view]`, or `staff`, `customer` or `public`.
  - `x-two-factor-exempt: true` where `allowTwoFactorSetup` is set.
- **Every mutating request** (not GET/HEAD) goes through the same-origin check: `403 cross_origin` if `Origin`
  is set and its host differs from `X-Forwarded-Host`/`Host`.
- **All responses** carry `Cache-Control: no-store` unless the handler sets its own value. Record any it sets.
- **Side effects** go in `x-side-effects`: audit actions written, emails/SMS sent, KV keys, background tasks
  (`after()`), outside calls (LMS, CRB, ZRA, KYC, AI).
- **Source** goes in `x-source: api/_handlers/foo.js:123`.
