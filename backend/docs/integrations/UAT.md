# User acceptance test pack: configuration from other systems

For the institution's administrators, credit department and operations, who run these cases and accept or reject the integration framework. Each case gives an objective, what must be true first, who runs it, the endpoints, the data, the steps, what should happen and how to judge it. The "Actual result", "Tester and date" and "Business approval" lines are left blank for the people who run them.

**Nothing here has been run by the institution, and nothing is accepted.** The development team ran the same flows in automated tests (the "Shown in development by" line), against a stand-in system of its own. That is not user acceptance, and it is not a test against the institution's real LMS or core banking system ([ISSUES.md](ISSUES.md) I-1, I-3).

## 1. Before starting

**Environment.** A UAT LOS, not production:

- every route group served by Django;
- the worker and beat running;
- `LOS_SECRETS_KEY` set;
- the provider's host in `LOS_INTEGRATION_PRIVATE_HOSTS` if it is on a private network ([OPERATIONS.md](OPERATIONS.md)).

**The other system.** The provider's **test** environment, with test credentials and representative, non-production data, and its approved API specification ([PROVIDER-ONBOARDING.md](PROVIDER-ONBOARDING.md)). Until it is available, the cases can be rehearsed against the test-only simulator ([SIMULATOR.md](SIMULATOR.md)). A rehearsal can't accept anything about the provider.

**The tool.** Swagger at `/api/docs`. Sign in to the LOS in the same browser, then call each operation with **Try it out**. Paths below start with `/api/v1`. Bodies are in `contract/openapi.integrations.yaml` and [ADMIN-GUIDE.md](ADMIN-GUIDE.md).

**People.** Each case names a role. A case marked *two people* needs both, signed in separately.

| Role | Holds |
|---|---|
| Maker | `integrations.manage` and `integrations.sync`, for example an integration administrator |
| Checker | `integrations.approve`, and isn't the maker |
| Viewer | `integrations.view` only |
| Loan officer | Works cases. No integration permission |
| Credit approver | `cases.decide` |
| Applicant | A customer account |
| Operations | Runs the servers. Needed only for the failure and recovery cases |

**Decisions first.** B-1 to B-4 ([DECISIONS.md](DECISIONS.md#2-decisions-for-the-institution)) say which categories to switch, with what policy, who approves, and what submitted cases keep. Run the cases with the values the institution chose, and record them under "Test data".

**Recording.** For each case, write what actually happened, the identifiers seen (connection, run, change and version ids, application references), and attach the Swagger answers. A case passes only if every acceptance criterion holds.

## 2. The cases

| Area | Cases |
|---|---|
| Connection management | CON-01 to CON-04 |
| Provider onboarding | ONB-01, ONB-02 |
| Source configuration | SRC-01, SRC-02 |
| Mapping | MAP-01, MAP-02 |
| Synchronisation | SYN-01 to SYN-05 |
| Versioning | VER-01, VER-02 |
| Maker-checker | MC-01, MC-02 |
| Conflicts | CNF-01 |
| Overrides | OVR-01, OVR-02 |
| Switching | SW-01 to SW-03 |
| Hybrid | HYB-01 |
| Product selection | PRD-01, PRD-02 |
| Origination | ORG-01, ORG-02 |
| Credit policy | CP-01 |
| Provider failure | FAIL-01 to FAIL-03 |
| Recovery | REC-01, REC-02 |
| Audit history | AUD-01 |
| Historical loan protection | HIS-01, HIS-02 |

---

### CON-01. Add a connection and its credentials

| | |
|---|---|
| Objective | The LOS can be told how to reach the provider's test system, and keeps its credentials secret |
| Preconditions | None in the LOS. The provider's address and test credentials are to hand |
| Role | Maker |
| Endpoints | `POST /integrations/connections`, `PUT /integrations/connections/{id}/credentials`, `GET /integrations/connections/{id}` |
| Test data | `key`, `name`, `adapter` (`rest_json` or `soap_xml`), `systemType`, `environment: uat`, `baseUrl`, `testPath`, `authType` and `capabilities`, from the provider's specification |
| Steps | 1. Create the connection. 2. Enter its credentials. 3. Read the connection back. 4. Search the answer, and the audit entry (AUD-01), for the credential |
| Expected result | 1. 200, status `draft`. 2. 200: the answer lists only which credentials are set. 3. The same: no credential |
| Acceptance criteria | The credential appears in no answer, audit entry or log line. The connection is not in service |
| Shown in development by | `test_integrations_flow.py::test_a_connection_is_tested_and_approved_before_it_is_used`, `test_integrations_security.py` |
| Actual result | |
| Tester and date | |
| Business approval | |

### CON-02. Test a connection and put it into service (two people)

| | |
|---|---|
| Objective | A connection is used only after it has answered, and a second person has agreed |
| Preconditions | CON-01 |
| Role | Maker, then Checker |
| Endpoints | `POST /integrations/connections/{id}/test`, `POST /integrations/connections/{id}/activation`, `POST /integrations/changes/{id}/decision` |
| Test data | `{"active": true, "reason": "Tested against UAT"}` |
| Steps | 1. The maker tests it. 2. The maker proposes it for service. 3. The maker tries to approve their own proposal. 4. The checker approves |
| Expected result | 1. `ok: true` with the status it answered. 3. Refused (403). 4. 200, connection `active` |
| Acceptance criteria | Only the checker's decision puts it in service. Both steps are in the audit trail with both names |
| Shown in development by | `test_integrations_flow.py::test_a_connection_is_tested_and_approved_before_it_is_used` |
| Actual result | |
| Tester and date | |
| Business approval | |

### CON-03. Change credentials

| | |
|---|---|
| Objective | Credentials can be replaced or removed without ever being shown, and a move to another address can't carry them along |
| Preconditions | CON-02 |
| Role | Maker, then Checker |
| Endpoints | `PUT …/credentials`, `POST …/test`, `PATCH /integrations/connections/{id}` |
| Test data | A second valid test credential, then `null` for it |
| Steps | 1. Enter the new credential and test. 2. Enter `null` for it and test. 3. Enter it again. 4. Change `baseUrl` to another host and read the connection |
| Expected result | 1. Test succeeds with the new credential. 2. 409 `credentials_missing`, and nothing is sent to the provider. 4. Every credential is cleared, and the connection is out of service until tested and approved again |
| Acceptance criteria | No answer shows an old or new value. A changed address needs credentials and approval again |
| Shown in development by | `test_integrations_credentials.py::test_a_credential_taken_away_is_gone_and_not_sent`, `test_integrations_security.py` |
| Actual result | |
| Tester and date | |
| Business approval | |

### CON-04. Addresses that may not be reached

| | |
|---|---|
| Objective | Administrators can't point the LOS at the institution's own internal services |
| Preconditions | None |
| Role | Maker |
| Endpoints | `POST /integrations/connections`, `POST /integrations/connections/{id}/test` |
| Test data | `baseUrl` set in turn to: `http://lms.example.com` (plain http); `https://user:pw@lms.example.com/` (credentials in the address); `https://169.254.169.254/` (cloud metadata); `https://localhost:8443/`; an internal host that isn't in `LOS_INTEGRATION_PRIVATE_HOSTS` |
| Steps | Create a connection with each. Where it is created, enter a credential and test it |
| Expected result | The first two are refused when saved (400). The others are saved, because where an address leads is checked each time it is used. Their test answers `address_not_allowed` before anything is sent |
| Acceptance criteria | No request reaches any of these addresses. Only whoever runs the servers can allow a private host |
| Shown in development by | `test_integrations_security.py` (addresses, redirects, DNS answers) |
| Actual result | |
| Tester and date | |
| Business approval | |

### ONB-01. The provider's specification fits the LOS

| | |
|---|---|
| Objective | Every field the institution needs from the provider has a place in the LOS, and the transforms needed exist |
| Preconditions | The provider's approved specification and field dictionary |
| Role | Maker, with the provider's analyst |
| Endpoints | `GET /integrations/catalogue` |
| Test data | The provider's field dictionary |
| Steps | 1. Read the catalogue. 2. For each category to be switched (B-1), write which provider field becomes each LOS field, and which transform it needs. 3. List any field with no place |
| Expected result | A completed table, as in [PROVIDER-ONBOARDING.md](PROVIDER-ONBOARDING.md) |
| Acceptance criteria | Every required field of each category to be switched has a source. Any gap is raised as an issue before going on |
| Shown in development by | Not applicable: this needs the provider's specification |
| Actual result | |
| Tester and date | |
| Business approval | |

### ONB-02. A sample from the provider, compared with its own screens

| | |
|---|---|
| Objective | What the LOS makes of the provider's records matches what the provider shows its own users |
| Preconditions | CON-02, a mapping draft (MAP-01) |
| Role | Maker, with someone who can read the provider's screens |
| Endpoints | `POST /integrations/connections/{id}/mappings/{category}/preview` with `{}` |
| Test data | Three products chosen by the credit department, including one with unusual figures |
| Steps | 1. Preview with `{}`, which asks the provider for one page. 2. Compare each figure of the three products with the provider's screens |
| Expected result | Each record mapped, or invalid with a reason |
| Acceptance criteria | Every figure agrees, to the decimal place. Any difference is explained and corrected in the mapping |
| Shown in development by | `test_integrations_flow.py` previews against the stand-in |
| Actual result | |
| Tester and date | |
| Business approval | |

### SRC-01. Ask what a switch would do, and change nothing

| | |
|---|---|
| Objective | Before anything is switched, the people deciding can see every check and what applicants would be offered |
| Preconditions | MAP-01, SYN-01 and VER-02 for the categories in B-1 |
| Role | Maker |
| Endpoints | `POST /integrations/sources/assessment`, `GET /integrations/sources`, `GET /api/v1/products` |
| Test data | The categories and policy chosen in B-1 and B-2 |
| Steps | 1. Read the sources and the products offered. 2. Ask for the assessment. 3. Read the sources and the products again |
| Expected result | 2. Every check, blocking or not, with the products that would be offered or stop being offered and how many cases would be pinned |
| Acceptance criteria | Nothing changed between 1 and 3. Every blocking check that fails says why |
| Shown in development by | `test_integrations_flow.py`, `test_integrations_cutover.py` |
| Actual result | |
| Tester and date | |
| Business approval | |

### SRC-02. Change a category's policy

| | |
|---|---|
| Objective | A policy that allows more needs a second person; one that restricts more applies at once |
| Preconditions | SW-01 |
| Role | Maker, then Checker |
| Endpoints | `PUT /integrations/sources/{category}/policy`, `POST /integrations/changes/{id}/decision` |
| Test data | First a shorter `maxAgeMinutes`, then `whenUnavailable: use_internal` |
| Steps | 1. Propose the shorter age. 2. Propose `use_internal`. 3. The checker approves it |
| Expected result | 1. Applied at once. 2. A pending change; nothing applied. 3. Applied |
| Acceptance criteria | No permissive change applies before approval |
| Shown in development by | `test_integrations_flow.py` |
| Actual result | |
| Tester and date | |
| Business approval | |

### MAP-01. Write, try and publish a mapping (two people)

| | |
|---|---|
| Objective | A mapping is configuration, tried on real records, and in use only after a second person agrees |
| Preconditions | CON-02, ONB-01 |
| Role | Maker, then Checker |
| Endpoints | `PUT …/mappings/{category}`, `POST …/preview`, `POST …/publication`, `POST /integrations/changes/{id}/decision` |
| Test data | The table from ONB-01; one sample record with a deliberately wrong value |
| Steps | 1. Save the mapping. 2. Preview the sample. 3. Correct as needed, preview again. 4. Propose publication. 5. The checker approves |
| Expected result | 2. The wrong record is invalid, with the field and the reason. 5. The mapping is active |
| Acceptance criteria | No run uses a draft. The published version is the one that was previewed |
| Shown in development by | `test_integrations_flow.py::test_a_mapping_is_tried_then_published_by_somebody_else` |
| Actual result | |
| Tester and date | |
| Business approval | |

### MAP-02. What a mapping refuses

| | |
|---|---|
| Objective | A mapping can't leave out what the LOS needs, guess at values, or contain code |
| Preconditions | CON-02 |
| Role | Maker |
| Endpoints | `PUT …/mappings/{category}`, `POST …/preview` |
| Test data | A mapping without a required field; a `values` list missing one of the provider's words; a rate with more decimal places than the LOS keeps, without `round`; a `source` written as code, such as `__import__('os').system('id')` |
| Steps | Save and preview each |
| Expected result | The first is refused when saved (400), naming the field. With the second and third, the record is invalid and the preview says why. The fourth is read as the names of two fields, which the record doesn't have, so the preview finds nothing there |
| Acceptance criteria | Nothing is rounded, guessed or run. A mapping holds only paths, constants and named transforms |
| Shown in development by | `test_integrations_units.py`, `test_integrations_security.py` |
| Actual result | |
| Tester and date | |
| Business approval | |

### SYN-01. A full synchronisation

| | |
|---|---|
| Objective | The LOS receives every record of a category, and reports what it did with each |
| Preconditions | MAP-01 |
| Role | Maker (with `integrations.sync`) |
| Endpoints | `POST /integrations/syncs`, `GET /integrations/syncs/{id}?pageSize=200` |
| Test data | `kind: full`, a `requestKey` |
| Steps | 1. Start it. 2. Read it until it is no longer `queued` or `running` |
| Expected result | `succeeded`, with counts received, new, changed, unchanged and invalid |
| Acceptance criteria | `received` equals the number of records in the provider's own list. Nothing offered changes until approval (VER-01) |
| Shown in development by | `test_integrations_flow.py`; `test_integrations_simulator.py` |
| Actual result | |
| Tester and date | |
| Business approval | |

### SYN-02. An incremental synchronisation

| | |
|---|---|
| Objective | A change at the provider reaches the LOS without retrieving everything |
| Preconditions | SYN-01; the provider supports changes since a time |
| Role | Maker, with the provider's tester |
| Endpoints | `POST /integrations/syncs` (`kind: incremental`) |
| Test data | One product's rate changed at the provider |
| Steps | 1. Change the rate at the provider. 2. Run incremental |
| Expected result | One changed record; one pending version |
| Acceptance criteria | Only the changed record has a new version |
| Shown in development by | `test_integrations_simulator.py::test_a_catalogue_through_its_life_over_rest` |
| Actual result | |
| Tester and date | |
| Business approval | |

### SYN-03. One record refreshed

| | |
|---|---|
| Objective | One record can be refreshed on its own |
| Preconditions | SYN-01; the mapping has `request.single` |
| Role | Maker |
| Endpoints | `POST /integrations/syncs` (`kind: single`, `externalId`) |
| Test data | One product's identifier at the provider |
| Steps | Run it |
| Expected result | `succeeded`, one record |
| Acceptance criteria | No other record changes |
| Shown in development by | `test_integrations_simulator.py` |
| Actual result | |
| Tester and date | |
| Business approval | |

### SYN-04. Asked twice

| | |
|---|---|
| Objective | Repeated or simultaneous requests make one run |
| Preconditions | MAP-01 |
| Role | Maker, and a second person with `integrations.sync` |
| Endpoints | `POST /integrations/syncs` |
| Test data | The same `requestKey` twice; then two different keys at once |
| Steps | 1. Send the same request twice. 2. Both people start a full run at the same moment |
| Expected result | 1. The same run both times. 2. One run; the other is told 409 `sync_in_progress` with the run's id |
| Acceptance criteria | One run in each case |
| Shown in development by | `test_integrations_integrity.py`; drill `delivered_twice_competing_workers` ([RECOVERY.md](RECOVERY.md)) |
| Actual result | |
| Tester and date | |
| Business approval | |

### SYN-05. Many products leaving at once

| | |
|---|---|
| Objective | A provider that suddenly lists far fewer products can't withdraw them without a decision |
| Preconditions | SW-01 |
| Role | Maker, then a Checker who also holds `integrations.sync` |
| Endpoints | `POST /integrations/syncs`, with `acceptLosses` |
| Test data | The provider's test list reduced by more than `maxLossShare` (20 %) |
| Steps | 1. Run full. 2. The checker runs it again with `acceptLosses: true` |
| Expected result | 1. `failed`, `too_many_losses`; nothing withdrawn. 2. The losses are applied |
| Acceptance criteria | Products are offered as before until step 2 |
| Shown in development by | `test_integrations_integrity.py::test_too_many_products_leaving_at_once_need_somebody_to_say_so` |
| Actual result | |
| Tester and date | |
| Business approval | |

### VER-01. A change waits for approval

| | |
|---|---|
| Objective | A figure changed at the provider is not offered until a person agrees |
| Preconditions | SW-01; `activation: approval_required` |
| Role | Maker, Checker, Applicant |
| Endpoints | `GET /integrations/versions`, `GET /api/v1/products` |
| Test data | One rate changed at the provider |
| Steps | 1. Run (SYN-02). 2. Read the pending versions. 3. As an applicant, read the products |
| Expected result | 2. One pending version, with the old and new rate. 3. The old rate |
| Acceptance criteria | Nothing unapproved is offered |
| Shown in development by | `test_integrations_flow.py` |
| Actual result | |
| Tester and date | |
| Business approval | |

### VER-02. Approve, reject, and decide once

| | |
|---|---|
| Objective | Each version is decided once, by somebody who didn't bring it in |
| Preconditions | VER-01 |
| Role | Checker; the maker who started the run |
| Endpoints | `POST /integrations/versions/decisions` |
| Test data | The pending version |
| Steps | 1. The maker who started the run tries to approve it. 2. The checker approves it. 3. The checker tries to reject it |
| Expected result | 1. Refused. 2. Approved; the applicant sees the new rate. 3. 409 `stale` |
| Acceptance criteria | One decision, by a second person |
| Shown in development by | `test_integrations_integrity.py::test_a_version_decided_once_cant_be_decided_again` |
| Actual result | |
| Tester and date | |
| Business approval | |

### MC-01. Nobody approves their own work

| | |
|---|---|
| Objective | Every change that affects what is offered needs two different people |
| Preconditions | Two makers, one checker |
| Role | Maker, Checker |
| Endpoints | `POST /integrations/changes/{id}/decision` for each kind of change |
| Test data | A connection activation, a mapping publication, a switch, a policy change and an override |
| Steps | For each, the proposer tries to approve it |
| Expected result | Refused each time |
| Acceptance criteria | Every change in `GET /integrations/changes` was decided by someone other than its proposer |
| Shown in development by | `test_integrations_security.py::test_every_endpoint_turns_away_whoever_may_not_use_it`, `test_integrations_flow.py` |
| Actual result | |
| Tester and date | |
| Business approval | |

### MC-02. Permissions for other roles

| | |
|---|---|
| Objective | The institution can give integration permissions to the roles B-3 chose, and only with a second administrator's approval |
| Preconditions | B-3 decided |
| Role | Two administrators |
| Endpoints | `GET` and `PUT /integrations/governance`, `POST /integrations/changes/{id}/decision` |
| Test data | The grants chosen in B-3 |
| Steps | 1. One administrator proposes the grants. 2. The other approves. 3. Sign in as each role and try one thing it may and one it may not do |
| Expected result | 3. Allowed and refused (403) as granted |
| Acceptance criteria | Each role can do exactly what B-3 says |
| Shown in development by | `test_integrations_security.py` |
| Actual result | |
| Tester and date | |
| Business approval | |

### CNF-01. A change at the provider under a value of ours

| | |
|---|---|
| Objective | When the provider changes a figure the LOS overrides, a person decides which applies |
| Preconditions | OVR-01; `conflicts: manual` |
| Role | Maker, Checker |
| Endpoints | `GET /integrations/conflicts`, `POST /integrations/conflicts/{id}/resolution` |
| Test data | The overridden field changed at the provider |
| Steps | 1. Run. 2. Read the conflicts. 3. Resolve with `keep_ours`, by the checker. 4. Repeat with `use_theirs` |
| Expected result | 2. One open conflict. 3. Our value stays. 4. Theirs applies |
| Acceptance criteria | Neither value changes until the conflict is resolved by a second person |
| Shown in development by | `test_integrations_flow.py` (overrides and conflicts) |
| Actual result | |
| Tester and date | |
| Business approval | |

### OVR-01. A value of ours, for a while

| | |
|---|---|
| Objective | The institution can use its own value for a named field of one product, with a reason and an end date |
| Preconditions | SW-01; `ownership: local_override` with `overridableFields` chosen in B-2 |
| Role | Maker, Checker, Applicant |
| Endpoints | `POST /integrations/records/{id}/overrides`, `POST /integrations/changes/{id}/decision` |
| Test data | A field in `overridableFields`, then one not in it; an `expiresAt` a few minutes ahead |
| Steps | 1. Propose the allowed override; the checker approves. 2. Propose one for the other field. 3. Wait past the expiry |
| Expected result | 1. Our value is offered. 2. 409 `not_overridable`. 3. Their value applies again at the next tick |
| Acceptance criteria | Only named fields can be overridden; the override ends by itself |
| Shown in development by | `test_integrations_hardening.py::test_an_override_replaces_only_the_fields_the_policy_names`, `test_integrations_integrity.py` (expiry) |
| Actual result | |
| Tester and date | |
| Business approval | |

### OVR-02. Ending an override early

| | |
|---|---|
| Objective | An override can be withdrawn |
| Preconditions | OVR-01 step 1 |
| Role | Maker |
| Endpoints | `POST /integrations/overrides/{id}/withdrawal` |
| Test data | The override |
| Steps | Withdraw it |
| Expected result | Their value is offered again |
| Acceptance criteria | The withdrawal is in the audit trail |
| Shown in development by | `test_integrations_flow.py` |
| Actual result | |
| Tester and date | |
| Business approval | |

### SW-01. Switch a group of categories (two people)

| | |
|---|---|
| Objective | What applicants are offered comes from the provider for the chosen categories, from the moment a second person approves |
| Preconditions | SRC-01 says `ready`; B-1 and B-2 decided; an application filed before the switch (HIS-01) |
| Role | Maker, Checker, Applicant |
| Endpoints | `POST /integrations/sources/changes`, `POST /integrations/changes/{id}/decision`, `GET /integrations/sources`, `GET /api/v1/products` |
| Test data | The group from B-1, the policy from B-2 |
| Steps | 1. Propose. 2. The checker approves. 3. Read the sources and products |
| Expected result | The categories show the connection; products show the provider's approved figures |
| Acceptance criteria | Figures match ONB-02. The case filed before is pinned to what it was filed under |
| Shown in development by | `test_integrations_flow.py::test_products_come_from_the_lms_once_the_switch_is_approved`, `test_integrations_scenarios.py` |
| Actual result | |
| Tester and date | |
| Business approval | |

### SW-02. Switch back to the LOS

| | |
|---|---|
| Objective | Any category can go back to the LOS's own configuration, and cases keep theirs |
| Preconditions | SW-01 |
| Role | Maker, Checker |
| Endpoints | `POST /integrations/sources/{category}/rollback`, `POST /integrations/changes/{id}/decision` |
| Test data | One category from SW-01 |
| Steps | 1. Propose the rollback. 2. The checker approves. 3. Read the products, and a case filed under the provider |
| Expected result | Settings' figures are offered for that category; the case keeps the provider's |
| Acceptance criteria | No case changes |
| Shown in development by | `test_integrations_scenarios.py::test_from_core_banking_back_to_the_los_one_category_at_a_time` |
| Actual result | |
| Tester and date | |
| Business approval | |

### SW-03. A switch that isn't ready is refused

| | |
|---|---|
| Objective | A switch can't go ahead while something it needs is missing |
| Preconditions | MAP-01 |
| Role | Maker, Checker, Operations |
| Endpoints | `POST /integrations/sources/changes`, `POST /integrations/changes/{id}/decision` |
| Test data | In turn: a pending version left undecided; the worker and beat stopped for six minutes (Operations) |
| Steps | Propose; if accepted, have the checker approve |
| Expected result | 409 `not_ready`, naming the check |
| Acceptance criteria | Nothing switched |
| Shown in development by | `test_integrations_cutover.py`, `test_integrations_flow.py` |
| Actual result | |
| Tester and date | |
| Business approval | |

### HYB-01. Some categories from the provider, the rest the LOS's

| | |
|---|---|
| Objective | A product combines the provider's figures for switched categories and Settings' for the others, and Settings can't change what the provider owns |
| Preconditions | SW-01 for part of the product's categories only |
| Role | Maker, an administrator who edits Settings, Applicant |
| Endpoints | `GET /integrations/products/{id}`, `GET /integrations/health` (`mode`), `PUT /settings/products` |
| Test data | A change in Settings to a figure the provider owns, then to one it doesn't |
| Steps | 1. Read the product's sources. 2. Save each Settings change |
| Expected result | 1. Each category names its source; `mode` is `hybrid`. 2. The first is refused with 400 `externally_owned`, naming the field; the second saves |
| Acceptance criteria | The applicant sees the provider's figure for the first and the new Settings figure for the second |
| Shown in development by | `test_integrations_scenarios.py`; B-5 ([API-PRESERVATION.md](API-PRESERVATION.md)) |
| Actual result | |
| Tester and date | |
| Business approval | |

### PRD-01. Which products are offered

| | |
|---|---|
| Objective | Applicants see a product only when its whole configuration is approved and current |
| Preconditions | SW-01 with loan products; a product that exists only at the provider |
| Role | Maker, Checker, Applicant |
| Endpoints | `POST /integrations/records/{id}/match` (`newProduct`), `GET /api/v1/products`, `GET /integrations/health` (`productsNotOffered`) |
| Test data | The provider-only product |
| Steps | 1. Match it as a new product. 2. Read the products before and after approving each of its categories |
| Expected result | It is offered only once every essential category has an approved version; until then it is listed in `productsNotOffered` with the reason |
| Acceptance criteria | No product is offered with a missing figure |
| Shown in development by | `test_integrations_flow.py`, [PRODUCTS.md](PRODUCTS.md) |
| Actual result | |
| Tester and date | |
| Business approval | |

### PRD-02. A product the provider discontinues, or stops confirming

| | |
|---|---|
| Objective | What the provider stops offering stops at once; what it merely fails to confirm stops after `maxAgeMinutes` |
| Preconditions | SW-01 |
| Role | Maker, Applicant |
| Endpoints | `POST /integrations/syncs`, `GET /api/v1/products` |
| Test data | One product closed at the provider; a short `maxAgeMinutes` |
| Steps | 1. Close the product at the provider and run. 2. Stop runs until `maxAgeMinutes` passes |
| Expected result | 1. Not offered after the run. 2. The category's products not offered, with `stale` (or Settings' with `use_internal`) |
| Acceptance criteria | Neither is offered on old information |
| Shown in development by | `test_integrations_flow.py::test_what_the_lms_stops_offering_stops_at_once_and_what_is_merely_missing_does_not`; `test_integrations_resilience.py` |
| Actual result | |
| Tester and date | |
| Business approval | |

### ORG-01. An application with a product from the provider

| | |
|---|---|
| Objective | Applications use the provider's approved figures, and keep them |
| Preconditions | SW-01 |
| Role | Applicant, Loan officer |
| Endpoints | The existing application endpoints; `GET /applications/{id}/configuration` |
| Test data | An amount and tenure inside the provider's limits, and one outside |
| Steps | 1. Apply outside the limits. 2. Apply inside. 3. Read the case's configuration |
| Expected result | 1. Refused with the provider's limit. 2. Submitted, priced at the provider's rate. 3. The kept configuration, with each category's source |
| Acceptance criteria | The instalment matches the provider's figures |
| Shown in development by | `test_integrations_scenarios.py` (`priced_as_filed`) |
| Actual result | |
| Tester and date | |
| Business approval | |

### ORG-02. An application filed while the rate changes

| | |
|---|---|
| Objective | A case keeps the rate it was checked against, whatever changes meanwhile |
| Preconditions | ORG-01 |
| Role | Applicant, Checker |
| Endpoints | As ORG-01; `POST /integrations/versions/decisions` |
| Test data | A new rate approved while an applicant has a draft open |
| Steps | 1. Open a draft. 2. Approve a new rate. 3. Submit. 4. Submit another |
| Expected result | 3. The new rate, shown before submission. 4. The new rate |
| Acceptance criteria | Each case's kept rate is the one it was checked against |
| Shown in development by | `test_integrations_integrity.py::test_a_case_filed_while_a_synchronisation_activates_a_new_rate_keeps_the_rate_it_was_checked_against` |
| Actual result | |
| Tester and date | |
| Business approval | |

### CP-01. The LOS's credit policy still applies

| | |
|---|---|
| Objective | Products from the provider go through the LOS's own rulesets and approval workflow |
| Preconditions | ORG-01; a published ruleset that would decline a test applicant |
| Role | Applicant, Credit approver |
| Endpoints | The existing application, ruleset and workflow endpoints |
| Test data | An applicant the ruleset declines |
| Steps | Apply for the provider's product |
| Expected result | Declined or referred as the ruleset says; the workflow's approvals unchanged |
| Acceptance criteria | No credit policy comes from the provider |
| Shown in development by | `test_integrations_scenarios.py::test_d_…`, [POLICY-RULES.md](POLICY-RULES.md) |
| Actual result | |
| Tester and date | |
| Business approval | |

### FAIL-01. The provider is down

| | |
|---|---|
| Objective | An outage changes nothing offered until `maxAgeMinutes`, and administrators are told |
| Preconditions | SW-01 |
| Role | Operations (or the provider) takes it down; Viewer watches |
| Endpoints | `GET /integrations/health`, `GET /integrations/syncs` |
| Test data | The provider's test system unreachable for longer than the circuit's 300 s |
| Steps | 1. Take it down. 2. Run. 3. Read health over time |
| Expected result | Runs `retrying` with `unreachable` or `provider_error`; the circuit `open` after 5 failures; health `attention`, then `failing` once stale |
| Acceptance criteria | Products are offered unchanged until stale; none with a figure nobody approved |
| Shown in development by | `test_integrations_resilience.py`; drill `provider_fails_midway`, `prolonged_outage` ([RECOVERY.md](RECOVERY.md)) |
| Actual result | |
| Tester and date | |
| Business approval | |

### FAIL-02. The provider answers wrongly

| | |
|---|---|
| Objective | A malformed, partial or unexpected answer changes nothing |
| Preconditions | MAP-01 |
| Role | Maker, with the provider's tester (or the simulator, for a rehearsal) |
| Endpoints | `POST /integrations/syncs` |
| Test data | An answer that isn't JSON or XML; a list shorter than its stated total |
| Steps | Run against each |
| Expected result | `failed` with `unexpected_answer`, or `retrying` with `incomplete_answer` |
| Acceptance criteria | No version filed, nothing withdrawn |
| Shown in development by | `test_integrations_simulator.py::test_what_goes_wrong_changes_nothing_in_force_and_is_handled_as_designed` |
| Actual result | |
| Tester and date | |
| Business approval | |

### FAIL-03. The provider refuses the credentials

| | |
|---|---|
| Objective | Refused credentials stop retrieval at once and say so |
| Preconditions | SW-01 |
| Role | Maker |
| Endpoints | `POST /integrations/syncs`, `GET /integrations/health` |
| Test data | A revoked test credential at the provider |
| Steps | Run |
| Expected result | `failed`, `not_authorised`, not retried |
| Acceptance criteria | Health says the last run gave up; nothing offered changes |
| Shown in development by | `test_integrations_simulator.py` (unauthorised) |
| Actual result | |
| Tester and date | |
| Business approval | |

### REC-01. The provider comes back

| | |
|---|---|
| Objective | When the provider answers again, the next run succeeds and stale products are offered again |
| Preconditions | FAIL-01 |
| Role | Operations, Viewer |
| Endpoints | `GET /integrations/health`, `GET /api/v1/products` |
| Test data | None |
| Steps | 1. Bring the provider back. 2. Wait for the next scheduled run, or start one |
| Expected result | `succeeded`; health `ok`; products offered again |
| Acceptance criteria | No duplicate version; no approval lost |
| Shown in development by | Drill `prolonged_outage` ([RECOVERY.md](RECOVERY.md)) |
| Actual result | |
| Tester and date | |
| Business approval | |

### REC-02. A worker stops in the middle of a run

| | |
|---|---|
| Objective | A run whose worker stopped is taken back and finished once |
| Preconditions | SW-01; a catalogue large enough for a run to take some seconds |
| Role | Operations |
| Endpoints | `GET /integrations/syncs/{id}`, `GET /integrations/health` |
| Test data | None |
| Steps | 1. Start a full run. 2. Stop the worker process outright. 3. Start a worker. 4. Watch |
| Expected result | Health reports the silent run; 15 minutes after its last sign it is `retrying` with `interrupted`, then `succeeded` |
| Acceptance criteria | One pending version per change; nothing written twice |
| Shown in development by | Drill `worker_killed` ([RECOVERY.md](RECOVERY.md)) |
| Actual result | |
| Tester and date | |
| Business approval | |

### AUD-01. Every step is recorded

| | |
|---|---|
| Objective | An auditor can follow who proposed and who approved each change, without seeing any credential |
| Preconditions | The cases above |
| Role | Viewer; an auditor with the existing audit permission |
| Endpoints | `GET /integrations/changes`, `GET /integrations/products/{id}` (history), the existing audit log endpoints |
| Test data | The ids recorded in the cases above |
| Steps | Find each proposal, decision, test, credential change, run, match and override |
| Expected result | Each has its time, the person's name and the reason; credential changes list names only |
| Acceptance criteria | Nothing is missing, and no credential or provider answer appears |
| Shown in development by | `test_integrations_security.py`, `test_integrations_credentials.py` |
| Actual result | |
| Tester and date | |
| Business approval | |

### HIS-01. A case filed before keeps its terms

| | |
|---|---|
| Objective | No change at the provider, and no switch, changes an existing case's terms |
| Preconditions | A case filed before SW-01, and one filed after it, both before approval |
| Role | Loan officer, Credit approver |
| Endpoints | `GET /applications/{id}/configuration`, `POST /applications/{id}/configuration/amendments`, `POST /integrations/changes/{id}/decision` |
| Test data | A rate changed and approved at the provider after both cases |
| Steps | 1. Read both cases' configuration. 2. The loan officer proposes an amendment for one. 3. The credit approver approves. 4. Try to amend a case whose amount is approved |
| Expected result | 1. Each keeps what it was filed under, with the differences from today shown. 3. That case moves to today's. 4. 409 `invalid_state` |
| Acceptance criteria | Only an approved amendment changes a case, and never after its amount is agreed |
| Shown in development by | `test_integrations_flow.py`, [SNAPSHOTS.md](SNAPSHOTS.md) |
| Actual result | |
| Tester and date | |
| Business approval | |

### HIS-02. Approved loans after a switch back

| | |
|---|---|
| Objective | Approved and disbursed loans are untouched by any switch in either direction |
| Preconditions | An approved case under the provider's figures |
| Role | Maker, Checker, Loan officer |
| Endpoints | As SW-02; the existing case endpoints |
| Test data | The approved case |
| Steps | 1. Switch back (SW-02). 2. Read the case, its offer and schedule |
| Expected result | Unchanged |
| Acceptance criteria | Every figure as approved |
| Shown in development by | `test_integrations_scenarios.py` |
| Actual result | |
| Tester and date | |
| Business approval | |

## 3. Sign-off

UAT is accepted only when every case has passed and been signed below by the institution's business owners. Development can't sign this.

| Area | Accepted by (name, role) | Date | Signature |
|---|---|---|---|
| Connections, onboarding, mapping, synchronisation | | | |
| Versioning, maker-checker, conflicts, overrides | | | |
| Switching, hybrid, product selection | | | |
| Origination, credit policy, historical loans | | | |
| Failure, recovery, monitoring, audit | | | |
