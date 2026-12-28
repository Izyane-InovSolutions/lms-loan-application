# API preservation report

The specification made this non-negotiable: inventory the API before any change, add without breaking, and prove it. The acceptance audit (§14) then asked for an independent comparison with `693c580`, the approved change documented, and each of the 45 new operations verified on its own. This report says how each was done and what it found.

## 1. Before any change

On 17 December 2026, at commit `693c580` and before the first line of this work:

- `manage.py spectacular --validate --fail-on-warn` passed, and the schema was saved.
- `manage.py contract_diff` matched all 169 of Node's operations (`contract/openapi.node.yaml`) and the 38 of Django's own (`openapi.django.yaml`).
- `contract/baseline-2026-12-17.json` was written from that schema. It holds all 207 operations, each with its `operationId` and a SHA-256 fingerprint of everything its schema says: parameters, request bodies, every response, and every component they reference, followed recursively. [ASSESSMENT.md §5](ASSESSMENT.md#5-the-endpoint-inventory-before-any-change) has the inventory by path.
- The whole test suite ran on that commit (an untouched copy, on its own database): **1,403 passed, 1 failed, 7 skipped**. The one failure, `test_db_schema.py::test_the_database_under_test_matches_too`, needs a database that Node's migrator has set up. The isolated test database here is empty, so it fails on the untouched code too.

## 2. After

| Check | Result |
|---|---|
| Every operation of the baseline still served (`tests/test_api_preserved.py`) | 207 of 207 |
| Every one unchanged: same `operationId`, same fingerprint | 206 of 207. The one other is the approved change of §4.1, recorded as approved in the baseline file |
| Operations added | 45, none at a path or method that existed (`tests/test_api_docs.py`) |
| `contract/openapi.node.yaml`, `openapi.django.yaml` | Unchanged, byte for byte |
| `manage.py contract_diff` | "The served schema matches the contract." |
| `manage.py spectacular --validate --fail-on-warn` | Passes |
| Every answer the integration tests get from a new operation, checked against its documented status and schema (`tests/integration_case.py` `check_answer`) | All 45 operations, §6 |
| The whole suite | See [READINESS.md §2](READINESS.md#2-what-was-verified) |

No endpoint was removed, renamed or moved, no field was removed from an answer, and no request that was accepted before is refused, except in the one approved case of §4.1.

## 3. An independent comparison with `693c580`

The checks of §2 compare against files this work wrote (the baseline) or edited (`core/contract.py`). So the comparison was also made without them:

1. `693c580` was extracted with `git archive` into an empty folder outside the project.
2. `manage.py spectacular` generated the schema there, and again on the working tree, in the same environment.
3. Every `$ref` in both was resolved, so a change inside a shared component shows on each operation that uses it.
4. The operations were compared one by one, by method and path.

| Result | Count |
|---|---|
| Operations at `693c580` | 207 |
| Operations now | 252 |
| Removed | **0** |
| Identical | 206 |
| Changed | **1**: `PUT /api/v1/settings/{key}`, in its `description` and its 400 answer's `description` only. Its parameters, request body, statuses and response schemas are identical |
| Added | 45: 42 under `/api/v1/integrations`, 2 under `/api/v1/applications`, 1 under `/api/v1/products` |

## 4. What behaves differently, and when

Until a category is switched to another system (two people, [ADMIN-GUIDE.md](ADMIN-GUIDE.md)), nothing below happens, and every existing answer is what it was. The full suite passing with its assertions intact is the evidence for that (§5), with the parity suite: Django's answers against the snapshots recorded from Node ([READINESS.md §2](READINESS.md#2-what-was-verified)).

### 4.1 Approved: Settings refuses what another system owns

`PUT /api/v1/settings/products` and `PUT /api/v1/settings/collateral` answer **400** with code `externally_owned` when the save would change a figure that comes from another system: a field of an external category, for a product or collateral type whose approved version is in force, set to something other than what is in force. The answer also has `category`, `field` and `connection` (the key of that system's connection). Nothing is saved.

- **Approved** by the owner on 18 December 2026 (audit §1, item 1), as 400 rather than 409: 409 isn't among the operation's documented answers, and adding it would change the operation's statuses.
- **Documented.** The operation's description says when it happens and what the error carries, and its 400 answer's description names the code (`core/contract.py`, served in Swagger at `/api/docs`). Its statuses and schemas are unchanged: the error is the shared `Error` schema that 400 already used.
- **Recorded.** The baseline file's `approved` entry holds the operation's fingerprint before, the date and the reason. `tests/test_api_preserved.py::test_only_what_the_owner_approved_has_a_new_fingerprint` fails if any other operation's fingerprint changes, or if this one changes again.
- **Limited to what another system owns.** `test_integrations_flow.py::test_settings_can_no_longer_change_what_the_lms_owns` shows the refusal. `test_integrations_hardening.py::test_settings_refuses_only_what_another_system_is_the_source_of` shows what still saves: the figure in force, a name that is the LOS's own, a field of a category that is still internal (a product's rate while only haircuts are external), and every other key (`offers`).
- **What it affects:** the Settings page shows the message as it shows any refused save. No page was changed to explain it in advance (backend only).

### 4.2 Only after a switch, by design

- **Products and collateral rules** are what the other system says, wherever they are read: `GET /products`, eligibility, matching, pre-approval, offers, the case pages and the AI assistant ([CONSUMERS.md](CONSUMERS.md)). A product whose configuration can't be used (stale, discontinued, suspended, unapproved, incomplete) isn't offered, as a product switched off in Settings always was.
- **Cases are pinned.** Once anything is external, each case is worked from the snapshot it was filed (or, at the switch, pinned) under. An officer sees the limits the case was checked against, not today's, until an amendment is approved.
- **Two rules apply only when an integration supplies them.** A product that lists its repayment frequencies or interest calculations refuses terms with others (`applications/terms.py`). An affordability rule's minimum disposable income lowers the monthly budget (`applications/eligibility.py`). Products from Settings have neither, so nothing changes for them.

### 4.3 Always, with no difference in any answer

- `POST /applications` adds a row to `application_configurations` (and `configuration_snapshots`) in the same transaction as the application: what it was checked against. The case keeps it (`pinned`) only when anything is external or the governance says `internalConfiguration: keep`; otherwise it follows Settings, as before.
- An approval adds one for a case that followed today's configuration until then.
- While everything is internal, cases follow Settings exactly as before (`applications.internalConfiguration: follow`).
- Each request reads the configuration once ([DECISIONS.md D-21](DECISIONS.md#d-21-one-reading-of-the-configuration-per-request)). While everything is internal, that reading is Settings, as before.

## 5. The six existing test files that changed

Six existing test files were edited. Each was reviewed against `693c580` line by line. Each edit either counts what was added or follows a function that moved. No assertion was removed, loosened or skipped.

| File | Change | Why | Assertions |
|---|---|---|---|
| `tests/test_schema_contract.py` | Django-only `/api/v1/` operations: 38 → 83 | 45 added | Same check, the new count; still exact equality |
| `tests/test_api_docs.py` | The served operations are Node's, Django's and the integrations' (45), and no two contract files share an operation | The new contract file | One more file in the same check, and a new check that none overlaps |
| `tests/test_models_roundtrip.py` | The database's tables are the `db` app's 35 and the `integrations` app's 14 | The new tables are modelled in their own app | Same round trip, over both apps |
| `tests/test_db_schema.py` | 14 more Django tables, 5 more triggers, foreign keys 20 → 36 | The new migrations. Their reversal is tested by the same test | Same exact comparison, the new counts |
| `tests/test_application_helpers.py` | One more `monkeypatch`, of `integrations.effective.get_setting` | Product names are now read through the configuration layer. The original patch is kept | Unchanged |
| `tests/test_match_commitments.py` | The patched seam is `matching.today` instead of `matching.build_products` | Matching now asks the configuration layer (`today()`) for products. The test still fails if any product is looked up before commitments are checked | Unchanged |

## 6. The 45 new operations, one by one

Each operation was checked for four things:

- **Who may call it** comes from its route (`integrations/routes.py`).
- **Authentication and authorisation:** `test_integrations_security.py::test_every_endpoint_turns_away_whoever_may_not_use_it` calls every one of the 45. Each answers 401 to nobody signed in and 403 to a customer, except #43, which any applicant may read. Each answers 403 to a loan officer too, except #44 and #45, which are about cases, and #36 to #38, which those who decide cases use for amendments. Granting a role more is itself a change somebody else approves (`test_access_is_granted_by_one_person_and_approved_by_another`).
- **Input validation:** `test_integrations_hardening.py::test_every_operation_that_takes_input_refuses_what_it_doesnt_accept_and_changes_nothing` sends each of the 23 operations that take a body a name it doesn't know, then something that isn't a JSON object. Every id in the path is real, so the input is what gets refused. Each answers 400 `invalid_input`. The audit trail, changes, connections, mappings, runs, sources, records, versions, overrides, conflicts, governance and case configurations are identical afterwards. The lists that take filters refuse an unknown value the same way.
- **The response contract:** every answer a test gets through `Colleague` is checked against the operation's documented statuses and its schema, exactly (`integration_case.check_answer`). A pytest plugin recorded each status on 18 December 2026: over the seven integration test files (226 tests, all passed), then over the two tests added because of what that run showed (both passed). Six operations had been called only by the 401/403 test until then; `test_what_only_the_permission_test_reached_answers_as_documented` now uses each one as an administrator would.

| # | Operation | Who may call it | Statuses the tests got, each checked against its schema | Input refused with 400 |
|---|---|---|---|---|
| 1 | `GET /integrations/catalogue` | `integrations.view` | 200 | — |
| 2 | `GET /integrations/connections` | `integrations.view` | 200 | — |
| 3 | `POST /integrations/connections` | `integrations.manage` | 200, 400, 409 | An unknown name; not an object |
| 4 | `GET /integrations/connections/:id` | `integrations.view` | 200, 404 | — |
| 5 | `PATCH /integrations/connections/:id` | `integrations.manage` | 200, 400 | An unknown name; not an object |
| 6 | `PUT /integrations/connections/:id/credentials` | `integrations.manage` | 200, 400 | An unknown name; not an object |
| 7 | `POST /integrations/connections/:id/test` | `integrations.manage` | 200, 409 | No body to refuse |
| 8 | `POST /integrations/connections/:id/activation` | `integrations.manage` | 200, 400, 409 | An unknown name; not an object |
| 9 | `GET /integrations/connections/:id/mappings/:category` | `integrations.view` | 200 | — |
| 10 | `PUT /integrations/connections/:id/mappings/:category` | `integrations.manage` | 200, 400, 409 | An unknown name; not an object |
| 11 | `POST /integrations/connections/:id/mappings/:category/preview` | `integrations.manage` | 200, 400 | An unknown name; not an object |
| 12 | `POST /integrations/connections/:id/mappings/:category/publication` | `integrations.manage` | 200, 400, 409 | An unknown name; not an object |
| 13 | `GET /integrations/sources` | `integrations.view` | 200 | — |
| 14 | `POST /integrations/sources/assessment` | `integrations.manage` | 200, 400 | An unknown name; not an object |
| 15 | `POST /integrations/sources/changes` | `integrations.manage` | 200, 400, 409 | An unknown name; not an object |
| 16 | `GET /integrations/sources/:category` | `integrations.view` | 200 | — |
| 17 | `PUT /integrations/sources/:category/policy` | `integrations.manage` | 200, 400, 409 | An unknown name; not an object |
| 18 | `POST /integrations/sources/:category/rollback` | `integrations.manage` | 200, 400 | An unknown name; not an object |
| 19 | `POST /integrations/sources/:category/suspension` | `integrations.manage` | 200, 400 | An unknown name; not an object |
| 20 | `GET /integrations/syncs` | `integrations.view` | 200, 400 | An unknown filter value |
| 21 | `POST /integrations/syncs` | `integrations.sync` | 200, 400, 403, 409 | An unknown name; not an object |
| 22 | `GET /integrations/syncs/:id` | `integrations.view` | 200, 400 | An unknown filter value |
| 23 | `POST /integrations/syncs/:id/cancellation` | `integrations.sync` | 200, 409 | No body to refuse |
| 24 | `GET /integrations/records` | `integrations.view` | 200, 400 | An unknown filter value |
| 25 | `GET /integrations/records/:id` | `integrations.view` | 200, 404 | — |
| 26 | `PUT /integrations/internal-records/:category/:key` | `integrations.manage` | 200, 400, 404, 409 | An unknown name; not an object |
| 27 | `POST /integrations/records/:id/match` | `integrations.manage` | 200, 400, 409 | An unknown name; not an object |
| 28 | `POST /integrations/records/:id/suspension` | `integrations.manage` | 200, 400, 409 | An unknown name; not an object |
| 29 | `POST /integrations/records/:id/overrides` | `integrations.manage` | 200, 400, 409 | An unknown name; not an object |
| 30 | `GET /integrations/versions` | `integrations.view` | 200, 400 | An unknown filter value |
| 31 | `POST /integrations/versions/decisions` | `integrations.approve` | 200, 400, 403, 409 | An unknown name; not an object |
| 32 | `GET /integrations/overrides` | `integrations.view` | 200, 400 | An unknown filter value |
| 33 | `POST /integrations/overrides/:id/withdrawal` | `integrations.manage` | 200, 400, 409 | An unknown name; not an object |
| 34 | `GET /integrations/conflicts` | `integrations.view` | 200, 400 | An unknown filter value |
| 35 | `POST /integrations/conflicts/:id/resolution` | `integrations.approve` | 200, 400, 403 | An unknown name; not an object |
| 36 | `GET /integrations/changes` | any integration permission; deciding cases, for amendments | 200, 400 | An unknown filter value |
| 37 | `GET /integrations/changes/:id` | any integration permission; deciding cases, for amendments | 200, 404 | — |
| 38 | `POST /integrations/changes/:id/decision` | any integration permission; deciding cases, for amendments | 200, 400, 403, 409, 500 | An unknown name; not an object |
| 39 | `GET /integrations/governance` | `integrations.view` | 200 | — |
| 40 | `PUT /integrations/governance` | `integrations.manage` | 200, 400 | An unknown name; not an object |
| 41 | `GET /integrations/health` | `integrations.view` | 200 | — |
| 42 | `GET /integrations/products/:id` | `integrations.view` | 200 | — |
| 43 | `GET /products/:id/configuration` | nobody signed in needed | 200 | — |
| 44 | `GET /applications/:id/configuration` | staff who may see the case | 200 | — |
| 45 | `POST /applications/:id/configuration/amendments` | `cases.work`, on a case they may see | 200, 400, 403 | An unknown name; not an object |

"—" means the operation takes no filter it could refuse. `page` and `pageSize` are lenient, as in the rest of the LOS: a value out of range is brought into it.

The 500 on #38 is deliberate. `test_integrations_scenarios.py::test_a_switch_is_all_or_nothing` makes the database fail partway through an approved switch, and checks that nothing was switched or pinned and that the change is still pending. Every other status is a documented outcome of a request.

## 7. How it stays checked

- `tests/test_api_preserved.py` fails if any operation of the baseline disappears, or its fingerprint changes without an approved entry. To accept a deliberate change, the owner approves it, and the entry is added to the baseline file's `approved` list in the same commit.
- `contract_diff` and `tests/test_api_docs.py` fail if the served schema and the three contract files differ.
- Every answer of a new operation in the integration tests is checked against its documented schema, so the documentation can't drift from what is served.
- The independent comparison of §3 can be repeated against any earlier commit, without trusting any file this work wrote.

## 8. Phase 2: compared with `0388b17`

Phase 2 §15 asked for the API to be compared with the approved milestone, `0388b17`, and for nothing to be hidden by changing a contract file. On 21 December 2026:

| Check | Result |
|---|---|
| The served schema: `manage.py spectacular --validate` on the working tree, and on an untouched copy of `0388b17` (`git archive`), with the same packages | **Byte-identical**, 1,230,953 bytes each. All 252 operations, the 45 integration operations among them, have the same paths, parameters, bodies, statuses and schemas. Checked again on the final code, with `--fail-on-warn` and the upgraded packages: the same SHA-256 (`c26935dc5b1e06c1…`) |
| `contract/` (all three files), `core/contract.py`, `integrations/routes.py`, `serializers.py`, `selectors.py` | Unchanged since `0388b17` (`git diff --stat` empty) |
| `400 externally_owned` (B-5) | Unchanged: the same rule, the same tests |
| `contract_diff`, `test_api_preserved.py`, `test_api_docs.py` | In the full suite ([PHASE2.md](PHASE2.md)) |

**What behaves differently, within the documented answers:**

| Operation | Before (`0388b17`) | Now | Why |
|---|---|---|---|
| `POST /integrations/sources/changes`, `POST /integrations/changes/{id}/decision` for a switch, `POST /integrations/sources/assessment` | A switch went ahead without a running scheduler, or with credentials this deployment couldn't read | Refused with the documented 409 `not_ready`. The assessment lists three more checks: `scheduler`, `credentials` (both blocking) and `databaseRole` (shown only) | Phase 2 §12: enforce prerequisites rather than only document them (D-27). `checks` was already a list of `{key, label, ok, blocking, detail}` |
| `GET /integrations/health` while Redis can't be reached | 500: reading the circuit raised | 200. The connection is `circuit: open`, `recentFailures: 0`, `state: attention`, and the problem is named | Within the contract's enum and types (D-28). Adding `unknown` would change the contract: B-15 |
| `POST /integrations/connections/{id}/test` while Redis can't be reached | 500 | 200, `ok: false`, `code: store_unavailable`, and nothing is sent | D-25. `code` is a free string |
| A synchronisation while Redis can't be reached | Asked the other system with no limits or circuit, or failed with an unexpected error | `retrying` with `errorCode: store_unavailable`; nothing asked or written | D-25 |
| `PUT /integrations/connections/{id}/credentials` without `LOS_SECRETS_KEY` | 500 with the generic message | 500 with code `secrets_key_missing` and a message that says nothing was saved | D-30. The status is the same |
| `GET /integrations/health`, `categories[].problems` | Stale records, suspension, failures, out of service, no schedule | Also: a run with no sign of life, a run waiting for a worker, the last run giving up, all records invalid, some invalid | Phase 2 §11. More strings in an existing list |
| A loan-policy draft for buyout or consolidation rules from another system | Dropped the LOS's overrides | Carries them, and is filed again when an override starts, ends or expires | A defect fixed ([DECISIONS.md D-9](DECISIONS.md#d-9-what-each-category-does)) |

No operation was added, removed or renamed. No field was added to or removed from any answer, and no status was added. Nothing in `contract/` changed. Two proposals that would change the contract were left for the owner instead of built: a 429 on three operations (B-14) and `unknown` for `circuit` (B-15).
