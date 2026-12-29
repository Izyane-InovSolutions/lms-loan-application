# Decisions and dependencies

The technical decisions taken while building this, each with its reason (§1). Then the decisions only the institution can take (§2), and what this depends on outside the codebase (§3). Of the decisions in §1, the owner approved D-13 and D-20 on 18 December 2026; nobody outside the development work has approved the others.

## 1. Decisions taken

### D-1. Permissions of their own

The four permissions (`integrations.view`, `.manage`, `.sync`, `.approve`) aren't added to `core/roles.py`. That list is part of what `GET /roles` and `GET /auth/me` answer, it is shared with Node, and pages that this work doesn't change print it. Administrators hold all four. Another role holds what the governance `access` map grants it, and any grant includes `view`.

### D-2. A second person, always

Every change that alters what applicants are offered or how it is decided needs a second person: putting a connection into service, publishing a mapping, switching or rolling back a source, a permissive policy, an override, matching a record that is in use, resuming what was suspended, and approving versions. `approvals` in the governance can switch this off for an area, but changing the governance itself always needs another administrator. So a deployment with one administrator can't approve anything until it grants a second person. That is deliberate, and it must be planned for.

### D-3. Laid over Settings at read time, never written to it

The configuration in force is computed from Settings and the approved versions each time it is read (`effective.py`). Settings stays what administrators saved, so a rollback is exact and nothing has to be migrated back. Applicants' and officers' requests read only the database, never the other system.

### D-4. Restrictive at once, permissive with approval

Suspending a record or a category, taking a connection out of service, and a policy that restricts more (a shorter age, no fallback) apply at once, by one person: stopping something must never wait. Anything that lets more through needs a second person.

### D-5. No silent fallback

A product whose external configuration can't be used is listed with `enabled: false`, as a product switched off in Settings always was. Settings' values stand in only for what is `stale` or `expired`, and only where the category's approved policy is `whenUnavailable: use_internal`. A missing, unapproved, discontinued or suspended record is never replaced by Settings' values.

### D-6. What a case keeps

- A case filed while anything is external is pinned to the snapshot of what it was checked against.
- A case worked only from Settings follows Settings, as Node's do, unless the governance says `applications.internalConfiguration: keep`. That keeps Node and Django identical while nothing is external.
- A switch pins every case not yet pinned, in its own transaction.
- With `applications.submitted: follow_until_approval`, a case follows today's configuration until it is approved, and keeps what it was approved under. A copy made at approval or by an amendment is always kept.

### D-7. Connections

- Any change except its name, limits or capabilities bumps `config_version`, which invalidates its test and takes it out of service.
- A change of scheme, host or port clears every credential, and a change of the token address clears the client secret and the certificate.
- `key` and `adapter` never change, and a connection is never deleted.
- Whoever edited it since it was last in service can't approve putting it back.
- `apiVersion` is for information only: it changes nothing that is sent.

### D-8. A product only the other system has

Only loan products can exist in the other system alone (matched with `newProduct`). Such a product never takes the form's default pricing: it is offered only when a source gives every essential value. A collateral record can only be matched to a type that exists in Settings, because a collateral type also has documents and rules of the LOS's own.

### D-9. What each category does

- **Applied** (15): products, rates, interest methods, amounts, tenures, frequencies, fees, eligibility, affordability, debt service ratios, currencies, product requirements, collateral types, haircuts and LTVs. Laid over what the LOS calculates with. A currency other than `LOS_CURRENCY` stops the product from being offered.
- **Proposed** (2): buyout and consolidation rules become a draft of the loan policy (`applications/loan_policy.py`), which has its own approval.
- **Recorded** (7): penalties, grace periods, repayment methods, insurance, terms and conditions, collateral valuation and restructuring rules. Kept, but not calculated with, because the LOS has no calculation for them to feed. Using them needs product rules that nobody has specified (§2). Who can read them depends on what they belong to:
  - the five that belong to a product are shown to applicants (`GET /products/{id}/configuration`), and each application's snapshot keeps their values;
  - collateral valuation rules are shown to administrators (`GET /integrations/records/{id}`). A snapshot keeps which version was in force for each collateral type, not the values, which that version keeps unchanged. A problem with them retires the collateral type, as for any collateral category;
  - restructuring rules are shown to administrators only, and no snapshot keeps them, because no application uses them.

  *Corrected in Phase 2 ([COVERAGE.md](COVERAGE.md)): this said all seven were shown and pinned in snapshots, which is true only of the five that belong to a product.*
- Buyout and consolidation rules: whatever is in force from the source, with our overrides, is what each draft carries. A draft is filed when a version is approved, when the category is switched, and when an override starts, ends or expires. *Phase 2: an override used to reach no draft at all, and a new version dropped it.*

### D-10. Only reading

- REST sends `GET`, or `POST` to a path whose last part reads.
- SOAP calls only operations whose names read.
- The words are in `providers/base.py` `READS` and `WRITES`.
- An adapter has no method that writes, and synchronisation can't reach the transaction module.

### D-11. Mappings are configuration, not code

- Paths only read: a name, a position, or a choice by a field's value.
- There are 15 named transforms, and amounts and rates are `Decimal`.
- A value with more decimal places than ours is refused unless the line says `round: half_up`.
- Their words become ours only through a `values` list that has every word.
- A draft is never edited: each save withdraws the old draft and makes a new one.

### D-12. When something counts as confirmed

A record's `confirmed_at` moves only while the version in force is what the source says, or somebody has rejected the difference. A pending change doesn't confirm the old value. That is why a source that keeps sending an unapproved change makes the category stale in the end.

### D-13. Settings refuses what another system owns, with 400

`PUT /settings/products` and `/settings/collateral` refuse a change to an externally owned value with 400 `externally_owned`. 409 would describe it better, but isn't among that operation's documented answers, and adding it would change an existing operation. A save that changes nothing another system owns, and every other key, is accepted as before. **Approved by the owner on 18 December 2026**, and documented in the operation's description and its 400 answer ([API-PRESERVATION.md §4.1](API-PRESERVATION.md#41-approved-settings-refuses-what-another-system-owns)).

### D-14. No financial transactions

`providers/transactions.py` defines what a transactional adapter would have to implement (`submit`, `outcome`, `recorded`) and the instruction it would take. `execute` refuses every operation. Enabling one needs all of these first, and none exists:

1. the system's approved specification of the operation, and a test environment;
2. the institution's written authorisation, saying who may start and who may approve;
3. an idempotency key on every request;
4. a way to ask what became of a request whose answer was lost;
5. a daily reconciliation.

The existing Frappe hand-off of approved applications (`applications/lms_sync.py`) is unchanged and isn't part of this.

### D-15. Two rules on the product

- Allowed frequencies and calculations are put on the product as `frequencies` and `calculations`, only where an integration supplies them. `applications/terms.py` refuses others.
- An affordability rule's `minimumDisposableIncome` goes at `eligibility.minimumDisposableIncome`. `monthly_budget` then never leaves the applicant less than that.
- Products from Settings have neither, so their behaviour is unchanged.

### D-16. Addresses that carry other addresses

An IPv6 address that carries an IPv4 address (IPv4-mapped, NAT64 `64:ff9b::/96`, 6to4, Teredo) is judged by both. The local NAT64 prefix `64:ff9b:1::/48` is refused unless the host is listed. A host is refused if any one of its addresses is.

### D-17. Checks at proposal and again at approval

Every blocking check of a switch runs at proposal and again inside the approval's transaction. The check that Django answers every route makes requests, so at approval it runs just before the transaction, which holds no lock while it waits. A proposal whose subject changed since is refused with 409 `stale`. It stays pending until somebody rejects or withdraws it, so that the record of what was proposed stays as it was. A switch whose categories have a version waiting for approval is refused with 409 `not_ready`, so a synchronisation that lands during a switch can't put in force what nobody approved ([INTEGRITY.md §2](INTEGRITY.md#2-configuration-and-applications)).

### D-18. A live LOS uses live systems

A production LOS switches only to connections whose environment is `production`, and speaks only `https`.

### D-19. Losses need somebody who may approve

An empty list, or more than `maxLossShare` percent leaving at once, changes nothing until somebody with `integrations.approve` starts a run with `acceptLosses`. A record absent from one complete list is `missing`, not discontinued.

### D-20. `lxml` declared

The SOAP adapter parses with `lxml`, which was installed only as a dependency of `zeep`. It is now declared in `requirements.txt` as `lxml>=6.2,<7`, in the file's own style: the version already installed (6.2.1) up to the next major version. Removing `zeep` can't remove it. **Approved by the owner on 18 December 2026.** No other dependency was added or upgraded ([DEPENDENCIES.md](DEPENDENCIES.md)).

### D-21. One reading of the configuration per request

Everything one request prices, checks, offers or stores comes from one reading of the configuration (`middleware.OneReading`, `effective.today()`), however many modules ask. A version approved while the request runs is seen by the next request, never halfway through one. The endpoints that change the configuration and read it again to answer (`/integrations/`, `/settings`) are left out.

### D-22. Overrides limited to named fields, checked again when decided

`local_override` can be limited to the fields an override may replace (`overridableFields`; null means any). The list is checked when an override is proposed and again inside its approval, so narrowing the list in between refuses an override that is no longer allowed. A policy change that narrows the list is refused while an override in force replaces a field it would no longer allow.

### D-23. Migrations that would lose a decision can't be reversed

Reversing `integrations` 0002 is refused while any category limits its overrides to named fields, because dropping the column would let them replace any field. Reversing 0001 is refused while any application keeps the configuration it was made under. Both raise before anything is dropped ([OPERATIONS.md](OPERATIONS.md#rolling-back)).

### D-24. Valuing a draft's collateral

Node values a draft's pledges with the built-in haircuts, whatever Settings says; submission then stamps each pledge with the terms in force. While every collateral category is the LOS's own, Django does the same, so no answer changes. Once any collateral category is external, a draft is valued with the catalogue in force, so a haircut or LTV from another system is never passed over (`Configuration.valuing_drafts`, [CONSUMERS.md](CONSUMERS.md)). Changing the internal case is B-12.

### D-25. Without Redis, nothing is asked of another system

*Phase 2.* Redis keeps each connection's count of requests, its circuit and its cached access token, for every worker at once. When Redis can't be reached, the LOS asks nothing of the other system. A run stops with `store_unavailable`, having written nothing, and is tried again with the usual back-off. A connection test answers the same, and so does a preview that asks the system. What applicants are offered is read from PostgreSQL alone, so it doesn't change until `maxAgeMinutes` passes.

Asking anyway, without limits or a circuit, would let every worker press a failing system at once. That was rejected. Shown by `test_integrations_monitoring.py::test_without_redis_nothing_is_asked_and_the_run_waits_to_be_tried_again` and by the drill's `redis_down` ([RECOVERY.md](RECOVERY.md)).

### D-26. A new `LOS_SECRETS_KEY` without entering every connection's credentials again

*Phase 2.*

- **Reading.** `LOS_SECRETS_PREVIOUS_KEYS` lists the keys used before. Connections' credentials are read with the current key, then with each previous one (`integrations/credentials.reveal`).
- **Rewriting.** `manage.py reencrypt_integration_secrets` lists what each key opens. With `--apply` it writes each connection's credentials again under the current key, in one locked update per connection. The audit trail gets the counts only (`integrations.connection_credentials_rewritten`).
- **Nothing else changes.** What is sent is the same, so the connection stays in service, and its version and test stand.
- **Settings' own secrets aren't included.** Node reads them too, with the one key it knows, so they still have to be entered again after a change of key.

This closes I-14 for connections' credentials. A vault (B-7) is still the institution's choice. Shown by `test_integrations_credentials.py` ([SECURITY.md §8](SECURITY.md#8-credentials-from-creation-to-revocation)).

### D-27. What the deployment needs, enforced when a category is switched

*Phase 2.* A switch to another system is refused, by blocking checks at proposal and again at approval, in two cases:

- **`scheduler`:** nothing has been scheduled for five minutes, so no worker and beat are running. Without them nothing is retried, recovered, refreshed or expired.
- **`credentials`:** this deployment's key can't read one of the connection's credentials.

A third check, **`databaseRole`**, shows whether the LOS connects as the tables' owner or a superuser. It doesn't block, because many development and test databases do, and whether to require it is B-13. Shown by `sources.deployment_checks` and `test_integrations_cutover.py`.

### D-28. The health report stays within its contract while Redis is down

*Phase 2.* The contract allows a connection's `circuit` to be only `open` or `closed`, and `recentFailures` to be only an integer. While Redis can't be read, neither is known.

The report gives `open`, which is what the LOS does then (it asks nothing), and `0`. It names the problem in `problems`, and the connection's state is `attention`. A value `unknown`, with `recentFailures` nullable, would say it more exactly but changes the contract. That is B-15.

### D-29. A simulator for tests only

*Phase 2.* `tests/provider_simulator.py` is a stand-in system with REST and SOAP, faults and synthetic data ([SIMULATOR.md](SIMULATOR.md)). It lives under `tests/`. No application module imports it, and it follows no vendor's specification. Its endpoints are the LOS's own invention, under `/sim/`, and no FLEXCUBE or other product's interface is implied.

### D-30. No credential is kept without a key

*Phase 2.* On a deployment without `LOS_SECRETS_KEY`, `PUT /integrations/connections/{id}/credentials` answers 500 with the code `secrets_key_missing`, and saves nothing. Before, the same request failed with an unexplained 500. The status is unchanged; the code and message are new ([API-PRESERVATION.md](API-PRESERVATION.md)).

## 2. Decisions for the institution

These are the institution's to take, not the developers'. Nothing here was decided by default in the code except where "Built behaviour" says so, and then the safest choice was built. "Blocks" says what can't go ahead without the decision: further **development**, user acceptance testing (**UAT**), or **production**.

| # | Decision | Recommended | Blocks | Who decides |
|---|---|---|---|---|
| B-1 | Which system is the source of which category; hybrid or not | Start internal; move one group of categories at a time once its system is verified | Production use of any external source | Head of Credit, with the system owners |
| B-2 | Each category's policy | `approval_required`, `suspend`, `manual` conflicts, the defaults below | The first switch (UAT and production) | Credit Risk |
| B-3 | Who holds which permission; who the second approver is | Makers in IT, approvers in Credit | Connecting anything, if there is one administrator | Information Security, Head of Credit |
| B-4 | What submitted cases keep | `keep`, and `internalConfiguration: follow` until Node is retired | The first switch (production) | Head of Credit, Compliance |
| B-5 | The Settings refusal | — | — | **Decided:** approved by the owner on 18 December 2026 |
| B-6 | Whether recorded categories change any calculation | Display only, until each rule is specified | Using them in calculations | Product, Finance, Compliance |
| B-7 | Credentials in an external secret manager | As the institution's key policy requires | Production, if the policy requires a vault | Information Security |
| B-8 | Pages for administrators | Build them before administrators' UAT | UAT by administrators | Product owner |
| B-9 | Transactions with another system | Not until a specific capability is specified and authorised | Any work on transactions | COO, Finance, the core banking owner |
| B-10 | More than one external source for one category | One source per category | Nothing until two systems supply one category | Product owner, IT |
| B-11 | Caps on figures from another system | Any cap as a ruleset rule, not in code | Production, if risk policy requires caps | Credit Risk |
| B-12 | Valuing a draft with Settings' haircuts in internal mode | Keep Node's behaviour until Node is retired, then change it | Nothing | Head of Credit; the owner (it changes an answer) |
| B-13 | Whether a switch is refused while the LOS connects as the tables' owner | Make it blocking in production once the roles are set up | Nothing in code; production, as a control (I-12) | Information Security, whoever runs the database |
| B-14 | A limit on how often staff may call the integration endpoints | Approve a per-user limit on test, preview and synchronisation, answering 429 | Nothing, unless the review asks for it | The owner, with Information Security |
| B-15 | A `circuit` value `unknown` in the health report | Approve it with the next contract change | Nothing | The owner |
| B-16 | Keeping the audit trail beyond the reach of the LOS's own database role | Ship `audit_log` to the institution's log store as it is written | Production, if the audit policy requires tamper-evidence | Information Security, Audit, whoever runs the servers |

### Phase 2: what kind of decision each is

Phase 2 §13 asked for each decision to be classified, the technical ones to be resolved, and the others to be set out with their options, recommendations, risks and consequences. None was decided by default here, and B-5 stands as approved.

| # | Kind | What Phase 2 did |
|---|---|---|
| B-1 | Business, then external provider (each system must be verified first) | Nothing to resolve in code. Options below |
| B-2 | Business | Nothing to resolve in code. Defaults are the safest |
| B-3 | Business (separation of duties), with Information Security | Nothing to resolve in code. Any grant is itself approved by a second administrator |
| B-4 | Business, with Compliance | Nothing to resolve in code |
| B-5 | Decided | Preserved. `400 externally_owned` unchanged ([API-PRESERVATION.md](API-PRESERVATION.md)) |
| B-6 | Business (Product, Finance, Compliance) | Nothing to resolve: each rule needs a specification first |
| B-7 | Infrastructure, with Information Security policy | **Technical part resolved:** the key can now change without entering connections' credentials again (D-26). Whether to use a vault is still the institution's choice |
| B-8 | Business (product owner); frontend work, outside this backend-only scope | Nothing in the backend. The UAT pack runs through Swagger ([UAT.md](UAT.md)) |
| B-9 | Business, then external provider (a specification and a test environment) | Nothing: the contract refuses every call (D-14) |
| B-10 | Business | Nothing until two systems must supply one category |
| B-11 | Business (Credit Risk) | Nothing: caps can be written as ruleset rules today |
| B-12 | Business, and the owner (it changes an existing answer) | Nothing until Node is retired |
| B-13 | Infrastructure, with Information Security | New in Phase 2 |
| B-14 | Business and the owner (it changes the API) | New in Phase 2 |
| B-15 | The owner (it changes the API) | New in Phase 2 |
| B-16 | Infrastructure, with Audit | New in Phase 2 |

### B-1. Where each category comes from

- **Options.** (a) Everything internal, as now. (b) The six categories that make up a product's price from one system (loan products, interest rates, amounts, tenures, fees, debt service ratios), the rest internal. (c) Any mix, category by category. (d) Everything from other systems.
- **Recommended.** (a) in production until a system is connected and verified in its test environment; then (b), one group at a time, as [CUTOVER.md](CUTOVER.md) sets out. Credit policy (rulesets), workflow and documents stay the LOS's in every option ([POLICY-RULES.md](POLICY-RULES.md)).
- **Why.** A product's price, limits, tenures and fee then all come from one place, which is what staff compare with the other system's screens. A product that exists only in the other system can't be offered without them all (`ESSENTIAL` in `categories.py`). Moving one group at a time keeps each switch small enough to check and to roll back.
- **Risks.** (a) The same products are kept in two places by hand, and can drift. (b) and (c) Lending depends on the other system being reachable within `maxAgeMinutes`, and on the mapping being right. (d) The same, for all 24 categories, 8 of which have only been switched with the same code, not end to end (I-17).
- **Operations.** Each switch needs a connection, a published mapping, a full retrieval, matching and approval, by two people. No category may be switched while Node still serves any route.
- **Built behaviour.** All 24 internal.
- **Blocks.** Production use of any external source. Not development; UAT of switching can use the system's test environment.
- **Who.** Head of Credit or the product owner, with the owner of each system.

### B-2. Each category's policy

- **Options.** For each switched category: `activation` (`approval_required`, `automatic`), `whenUnavailable` (`suspend`, `use_internal`), `conflicts` (`manual`, `external_wins`, `local_wins`), `ownership` (`external_read_only`, `local_override` with `overridableFields`), `internalRecords` (`withdraw`, `keep`), and the numbers `maxAgeMinutes` (required), `syncEveryMinutes`, `fullEveryHours` (24), `missingAfter` and `maxLossShare` (20).
- **Recommended.** The built defaults: `approval_required`, `suspend`, `manual`, `external_read_only`, `withdraw`, `maxLossShare` 20. `maxAgeMinutes` long enough for two or three missed synchronisations, and `syncEveryMinutes` well below it. `missingAfter` 2 or 3. Credit Risk sets the figures.
- **Why.** Each default stops something rather than letting it through: nothing new is offered without review, and nothing old is offered without its source.
- **Risks.** `automatic`: a mistake at the source is offered before anybody looks. `use_internal`: Settings' figures, perhaps out of date, are offered while the source is down. `suspend`: products stop being offered during an outage longer than `maxAgeMinutes`. `local_override`: the LOS's figure stays in force while the source changes, until somebody resolves the conflict. A long `maxAgeMinutes` keeps old figures in force longer.
- **Operations.** `suspend` needs somebody watching the health report, because products stop when the source is down for long. `approval_required` needs approvers available after each change at the source.
- **Built behaviour.** The defaults above. `maxAgeMinutes` has no default: a switch is refused until it is given.
- **Blocks.** The first switch, in UAT and in production.
- **Who.** Credit Risk, with Operations for the schedule.

### B-3. Permissions and the second approver

- **Options.** (a) Administrators only, as now. (b) Grant `integrations.manage` and `.sync` to an integration role, and `integrations.approve` to Credit. (c) Approvers outside Credit.
- **Recommended.** (b): whoever connects systems and writes mappings isn't whoever approves what is offered.
- **Why.** Separation of duties between the technical change and the business decision.
- **Risks.** (a) A deployment with one administrator can approve nothing (D-2), and administrators approve their own team's work. (b) Two more roles to manage. (c) Approvers who can't judge a rate.
- **Operations.** Granting is itself a change another administrator approves.
- **Built behaviour.** Administrators hold all four; other roles hold none until granted.
- **Blocks.** Connecting anything, if there is one administrator.
- **Who.** Information Security, with the Head of Credit.

### B-4. What a submitted case keeps

- **Options.** `applications.submitted`: `keep` (a case keeps what it was submitted under) or `follow_until_approval` (it follows today's until approved). `applications.internalConfiguration`: `follow` (cases worked only from Settings follow Settings, as in Node) or `keep`.
- **Recommended.** `keep`, and `internalConfiguration: follow` while Node still serves, `keep` once it is retired.
- **Why.** What the applicant was shown is what is decided. `follow` keeps Node and Django identical during the transition.
- **Risks.** `keep`: a case is decided on figures that have since changed, either way. `follow_until_approval`: the terms can change between submission and approval without the applicant being told. `internalConfiguration: keep` before Node is retired: Node and Django would treat the same case differently.
- **Operations.** A case that should get today's figures needs an amendment approved by a second person who may decide cases.
- **Built behaviour.** `keep` and `follow`. Approved cases always keep theirs.
- **Blocks.** The first switch in production.
- **Who.** Head of Credit, with Compliance for what applicants are told.

### B-5. The Settings refusal

**Decided.** The owner approved, on 18 December 2026, `PUT /settings/{key}` answering 400 `externally_owned` when a save would change a figure another system is the source of (D-13, [API-PRESERVATION.md §4.1](API-PRESERVATION.md#41-approved-settings-refuses-what-another-system-owns)).

### B-6. Recorded categories in calculations

- **Options.** (a) Penalties, grace periods, repayment methods, insurance, terms and conditions, collateral valuation and restructuring rules are recorded, shown and kept in snapshots, as now. (b) Some change calculations: a grace period in the schedule, insurance in the cost of credit, penalties in the offer.
- **Recommended.** (a), until the institution specifies each rule. Each would be its own change, with its own approval.
- **Why.** The LOS has no calculation for these to feed, and inventing one would be a financial policy nobody approved.
- **Risks.** (a) An offer may not show a cost that the other system will charge. (b) Without a specification, the amounts would be wrong.
- **Operations.** None until (b) is chosen.
- **Built behaviour.** (a).
- **Blocks.** Using them in calculations. Not UAT of the rest.
- **Who.** Product, Finance and Compliance.

### B-7. Where credentials are kept

- **Options.** (a) Encrypted in the database with `LOS_SECRETS_KEY`, like every other secret of the LOS. (b) An external secret manager (a KMS or vault) behind `core/security/secrets.py`.
- **Recommended.** Whatever the institution's key policy requires. If it requires rotation without re-entering credentials, or keys held in hardware, (b).
- **Risks.** (a) Whoever has the key and the database has every credential. Since Phase 2 the key can change without entering connections' credentials again (D-26); Settings' own secrets still have to be. (b) Another system the LOS depends on, and work to integrate it.
- **Operations.** (a) The custody rules of [SECURITY.md §4](SECURITY.md#4-what-the-deployment-must-provide).
- **Built behaviour.** (a).
- **Blocks.** Production, if the policy requires a vault.
- **Who.** Information Security.

### B-8. Pages for administrators

- **Options.** (a) The API only, through Swagger or scripts, as built. (b) Pages for connections, mappings, synchronisations, approvals and health.
- **Recommended.** (b) before administrators' UAT.
- **Why.** Two-person work through raw API calls is slow and easy to get wrong.
- **Risks.** (a) Mistakes in hand-written requests. (b) A frontend project, outside this backend-only work.
- **Built behaviour.** (a).
- **Blocks.** UAT by administrators.
- **Who.** The product owner.

### B-9. Transactions with another system

- **Options.** (a) None, as built: the contract refuses every call (D-14). (b) Specific capabilities, one at a time, each with D-14's five items.
- **Recommended.** (a) until a capability is specified, authorised and has a test environment.
- **Risks.** (a) Staff do in the other system what the LOS could. (b) Money moves; an error is a financial loss.
- **Built behaviour.** (a).
- **Blocks.** Any work on transactions.
- **Who.** The COO or Finance, with the core banking system's owner.

### B-10. More than one external source for one category

- **Options.** (a) One source per category, as built; the LOS's own records can stay beside it (`internalRecords: keep`). (b) Several, with a rule for which wins.
- **Recommended.** (a), unless two systems must supply the same category.
- **Risks.** (a) Products from two systems can't both be offered from one category. (b) Two figures for one thing, and a precedence rule to get right.
- **Built behaviour.** (a): the `configuration_sources` key is the category.
- **Blocks.** Nothing until two systems supply one category.
- **Who.** The product owner, with IT.

### B-11. Caps on figures from another system

- **Options.** (a) No cap: the source's approved figure is the product's, and the rulesets still apply, as built. (b) Caps written as ruleset rules, scoped to products, with the rulesets' own approval (possible today). (c) Caps in code.
- **Recommended.** (a) or (b). Not (c): it would put a financial policy in code.
- **Risks.** (a) A wrong figure at the source is offered once it is approved. Each field still has bounds (`categories.py`), and a second person approves every version. (b) Rules to keep in step with the products.
- **Built behaviour.** (a).
- **Blocks.** Production for the categories concerned, if the risk policy requires caps.
- **Who.** Credit Risk.

### B-12. Valuing a draft in internal mode

- **Options.** (a) As Node: a draft's collateral is valued with the built-in haircuts while every collateral category is internal. (b) With Settings' haircuts, as submission does.
- **Recommended.** (a) while Node serves any route; (b) once it is retired.
- **Why.** (b) changes an existing answer, and Node and Django would differ during the transition.
- **Risks.** (a) A draft's estimate can differ from what submission finds, if Settings' haircuts were edited. (b) A parity difference while both backends run.
- **Built behaviour.** (a). Once any collateral category is external, drafts are valued with the catalogue in force (D-24).
- **Blocks.** Nothing.
- **Who.** The Head of Credit; the owner, because it changes an answer.

### B-13. Refusing a switch while the LOS connects as the tables' owner

- **Options.** (a) Shown, not blocking, as built (D-27). (b) Blocking in production only. (c) Blocking everywhere.
- **Recommended.** (b), once the database roles of [INTEGRITY.md §8](INTEGRITY.md#8-database-roles) are in place.
- **Why.** The owner can switch off the triggers that keep decided versions unchanged. A superuser can skip them. Development and test databases usually connect as the owner, so (c) would stop them.
- **Risks.** (a) A production LOS could run as the owner, and the guarantee rests on the database alone. (b) and (c) A deployment that hasn't set up its roles can't switch anything.
- **Consequences.** (b) is a small code change, a blocking flag for production. It adds no endpoint and changes no answer's shape.
- **Built behaviour.** (a).
- **Who.** Information Security, with whoever runs the database.

### B-14. A limit on how often staff call the integration endpoints

- **Options.** (a) None beyond permissions, `requestsPerMinute` per connection and one open run per category, as built (I-16). (b) A per-user limit on `test`, `preview` and `syncs`, with `core/security/ratelimit.py`, answering 429.
- **Recommended.** (b), if the security review asks for it.
- **Why.** The endpoints are staff-only and need a permission, and what they reach outside is already limited per connection. A member of staff could still call a test or a preview repeatedly, which costs this server work.
- **Risks.** (a) A misused account can keep a worker or the API busy. (b) A 429 that the contract doesn't declare for these 45 operations: their documented answers change.
- **Consequences.** (b) changes the contract of three operations. Phase 2 was told to preserve the contract, so it wasn't built.
- **Who.** The owner, with Information Security.

### B-15. `unknown` for the circuit

- **Options.** (a) `open` and `0` while Redis can't be read, with the problem named, as built (D-28). (b) Add `unknown` to `circuit`, and let `recentFailures` be null.
- **Recommended.** (b), with the next approved change to the contract.
- **Risks.** (a) A tool that reads only `circuit` sees `open` and not why. (b) A client that only expects `open` or `closed` meets a new value.
- **Who.** The owner.

### B-16. An audit trail the LOS's own role can't change

- **Options.** (a) `audit_log` in the LOS's database, as now. The application role can update and delete it, because retention deletes old entries and erasure renames people. (b) Each entry is also shipped, as it is written, to a store the LOS can't change (the institution's SIEM or log store).
- **Recommended.** (b).
- **Why.** What the integrations decided is kept unchangeable by the database itself (`los_configuration_fixed`), whoever connects. The audit log is the platform's, and it is not.
- **Risks.** (a) Whoever has the application's database credentials can rewrite the trail. (b) Another system to run.
- **Who.** Information Security and Audit, with whoever runs the servers.

## 3. Depends on, outside the codebase

What each system's owner must provide, item by item, is in [PROVIDER-ONBOARDING.md](PROVIDER-ONBOARDING.md).

| Dependency | From | Status |
|---|---|---|
| The approved API specification of each system to connect (OpenAPI or WSDL), field dictionary and code lists | The system's owner | Not available |
| A test environment of each system, with test credentials and representative data | The system's owner | Not available |
| Network access from the LOS's servers to each system, and their allow-listing of the LOS | Infrastructure, the system's owner | Not arranged |
| An independent security review, and a penetration test of the connection and administration endpoints | The institution | Not done |
| User acceptance testing of [ADMIN-GUIDE.md](ADMIN-GUIDE.md) and of the cases in [INTEGRITY.md](INTEGRITY.md) by administrators and the credit department | The institution | Not done |
| The business decisions of §2 | The institution | B-5 decided; the others open |
