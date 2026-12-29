# Security assessment

What could go wrong when the LOS connects to other systems, what stops each threat, and which test shows it. This is the developers' own assessment, updated for the acceptance audit of 18 December 2026 and for Phase 2 (21 December 2026: §8 and §9). **Code-level tests don't replace an independent security review or a penetration test, and neither has been done** ([READINESS.md](READINESS.md), [ISSUES.md](ISSUES.md) I-2).

## 1. What is protected

- **Credentials** of the other systems: passwords, tokens, API keys, OAuth client secrets, client certificates and their keys.
- **The lending configuration**: what applicants are offered and what cases are decided against. A wrong rate or limit costs money, whether it got there by mistake or on purpose.
- **The LOS's own network**: a connection is a request this server makes, to an address somebody typed.
- **The record of who did what.**

## 2. Threats and controls

Tests are in `tests/test_integrations_security.py` unless named. `hard` is `test_integrations_hardening.py`, `res` is `test_integrations_resilience.py`.

| Threat | Control | Where | Test |
|---|---|---|---|
| Somebody without the right uses the endpoints | Every operation needs staff sign-in and one of four permissions. Admins have all four; other roles have only what governance grants. Customers have none | `governance.require` | `test_every_endpoint_turns_away_whoever_may_not_use_it` (all 45 operations: anonymous 401, customer 403, staff without a grant 403) |
| One person changes the lending configuration alone | A second person for activation, publication, source changes, policies, overrides, matching, governance and version approval. The proposer, the person who started the sync that brought a version, the mapping's author and anybody who edited a connection since its test can't approve it | `changes.decide`, `versions.decide`, the connection's `editors` | §5 |
| Somebody reads or amends a case they may not open (BOLA) | The configuration a case keeps is found through the case's own visibility: scope, stage and branch, as every case endpoint. A case they may not open is 404, as if it didn't exist | `routes.read_application_configuration`, `amend_application`, `applications/visibility.py` | `test_what_a_case_keeps_is_shown_and_amended_only_to_staff_who_may_see_the_case` (Phase 2) |
| Somebody grants themselves access | Changing `access` is itself a change another admin approves. A role can't be given admin, customer or an unknown role | `governance.py` | `test_access_is_granted_by_one_person_and_approved_by_another` |
| Credentials leak through answers, logs, audit or errors | Stored only as `enc:v1:` (AES-256-GCM, `LOS_SECRETS_KEY`). Answers say only which are set. Audit records only which changed. Provider errors are our own words and never repeat an answer. The access token is cached encrypted in Redis. A client key is written to disk, readable by the server's user only, for as long as Python takes to read it | `connections.py`, `providers/http.py` | `test_credentials_go_in_and_never_come_out` (answers, health, audit, logs, changes, and an error answer that repeats the secret), `test_the_connection_service_never_puts_a_secret_in_what_it_describes`, `hard::test_a_server_is_trusted_only_as_far_as_its_connection_says_and_ours_is_presented` (no private key in answers or left on disk) |
| A credential is sent somewhere else by changing the address | A change of scheme, host or port clears every secret. A change of the token address clears the client secret and the certificate | `connections.update`, `dropped_credentials` | `test_a_new_host_loses_the_credentials_so_they_cant_be_sent_elsewhere` |
| A credential is put where it isn't encrypted | Plain headers, and test-path query parameters, whose names look like credentials (`auth`, `key`, `token`, `secret`, `passw`…) are refused | `connections.check_plain_headers`, `check_test_path`, `http.check_address` | `test_a_credential_cant_be_put_where_it_would_be_shown` (6 forms) |
| A credential goes where it shouldn't | Each way of signing in puts its credential in one place: `Authorization` for basic, bearer and OAuth 2.0, the configured header for an API key | `providers/http.Http.headers` | `hard::test_each_way_of_signing_in_sends_what_it_should_and_nothing_more` |
| SSRF: the LOS is made to call its own network or a cloud metadata service | §6 | `providers/http.py` `check_address`, `allowed_address`, `resolve`, `Pinned` | §6 |
| A server pretends to be the system | Certificates are checked against the platform's trust store, or the CA certificate given for the connection; the name is checked; TLS 1.2 or later. A client certificate is presented where one is given | `providers/http.Http.context` | `hard::test_a_server_is_trusted_only_as_far_as_its_connection_says_and_ours_is_presented`, `hard::test_certificates_are_checked_as_strictly_as_the_platform_does` |
| A hostile or broken answer changes configuration | §6 | `providers/`, `mapping.py`, `categories.clean` | §6 |
| A slow answer holds a worker | Connect and read timeouts, and a hard limit of connect + 2 × read for the whole answer | `providers/http.py` | `res::test_an_answer_that_takes_too_long_is_given_up_on_and_tried_later` |
| Configuration sync writes to the other system | Adapters have no write method. REST sends only GET, or POST to a path whose last segment reads (`search`, `query`, `list`…). SOAP calls only operations whose names read (`Get…`, `Query…`, `List…`) | `providers/base.only_reads` | `test_configuration_is_only_ever_read`, `hard::test_a_mapping_cant_send_anything_but_a_reading`, `res::test_a_soap_fault_changes_nothing_and_isnt_repeated` |
| A financial transaction is started | `transactions.execute` refuses every operation, and no configuration code imports it | `providers/transactions.py` | `hard::test_nothing_financial_can_be_reached_or_switched_on` |
| A mapping runs code | No expressions: a path that only reads (`a.b[0]`, `a[code=X]`), and transforms from a fixed list of 15 | `mapping.py` | `tests/test_integrations_flow.py::test_a_mapping_is_configuration_and_nothing_that_runs`, `tests/test_integrations_units.py` |
| Unknown or oversized input | Strict serializers refuse unknown keys, and every text, list and object has a limit | `serializers.py` | `test_what_is_sent_is_checked_and_nothing_unknown_is_ignored`, `test_their_text_is_kept_as_text`, `hard::test_every_operation_that_takes_input_refuses_what_it_doesnt_accept_and_changes_nothing` (all 23 operations that take a body; nothing changes when they refuse) |
| History is rewritten | At the database, for whoever connects (`los_configuration_fixed`): a version or change once decided never changes, and none is ever deleted. A mapping is never deleted, and only its status moves. A snapshot never changes, and can't be deleted while an application keeps it (foreign key). An application's configuration rows are only ever added to (`los_added_only`). Taking the tables out is refused while that would change what is in use | `migrations/0001_initial.py`, `0002_source_overridable_fields.py` | `tests/test_integrations_integrity.py::test_the_database_never_changes_what_was_decided`, `hard::test_what_was_decided_cant_be_changed_through_the_orm_either`, `hard::test_taking_the_tables_out_is_refused_while_it_would_change_what_is_in_use` |
| Nobody can tell who did what | Every proposal, decision, credential change (names only), test, sync, cancellation, match, override and expiry is in `audit_log` | the services | `test_significant_steps_are_in_the_audit_trail` |
| The health report reveals too much | Statuses, times and counts only: no address, answer, header or credential | `health.py` | `test_credentials_go_in_and_never_come_out` (the health report is among what it reads) |
| The limits on another system are lost with Redis | Without Redis nothing is asked of another system: the run waits with `store_unavailable`, and nothing is written (D-25) | `providers/http.shared` | `test_integrations_monitoring.py::test_without_redis_nothing_is_asked_and_the_run_waits_to_be_tried_again`; the drill's `redis_down` ([RECOVERY.md](RECOVERY.md)) |
| Production uses a test system | A production LOS switches a category only to a connection whose environment is `production` (a blocking check) | `sources.assess` | `test_a_live_los_takes_its_configuration_only_from_a_live_system` |

## 3. Problems found and fixed during this work

| Found | What it was | Fixed |
|---|---|---|
| SSRF through NAT64 | An address like `64:ff9b::a9fe:a9fe` is the metadata address 169.254.169.254 behind a NAT64 gateway, and it passed as a public IPv6 address. 6to4 and Teredo had the same gap | Each address is judged with the one it carries, and the local NAT64 prefix `64:ff9b:1::/48` is refused unless the host is listed |
| A slow answer held a worker | The overall time limit shut down `link.sock`, which `http.client` sets to `None` once an answer that closes the connection begins. An answer sent a byte at a time ran for its whole length | The socket is kept from the moment it connects, and reading stops as soon as the time is up |
| The snapshot trigger protected nothing | `los_configuration_fixed()` with no arguments compared `to_jsonb(NEW) - TG_ARGV`, and `TG_ARGV` is NULL then, so every comparison was NULL | `coalesce(TG_ARGV, '{}')` |
| An override could replace any field (audit) | `local_override` let an override replace every field of a category, where the specification says "specifically permitted" fields | `overridableFields` names them. Proposing a narrower list, and approving it, are refused while an override outside it is in force |
| Reversing the migration could widen overrides (audit) | Reversing `0002` dropped the list of permitted fields before anything checked, so every override would have become allowed again | Reversal is refused while any category names its fields |

## 4. What the deployment must provide

Controls that code can't enforce. Each must be in place before production, and checked by whoever runs the servers.

| Control | What | Why |
|---|---|---|
| **Egress firewall** | The LOS's servers reach the integrated systems only at their approved addresses and ports. Cloud metadata services (169.254.169.254, `fd00:ec2::254`, 100.100.100.200) are blocked at the network, whatever the code does | The code's checks are the second line, not the only one |
| **Private hosts, by name, by the operators** | `LOS_INTEGRATION_PRIVATE_HOSTS` is the only way to reach a system on a private network. It is set in the server's environment, never through the API, so an administrator of the LOS can't add one. List exact host names (`lms.bank.internal`), never networks or wildcards, and add one only when the institution has approved that system. Metadata and link-local addresses stay refused even for a listed host | An allowlist of approved private endpoints, without a way for administrators to reach arbitrary internal services (audit §11) |
| **DNS for listed hosts** | The names listed resolve through a resolver the institution controls, with no wildcard records. The LOS looks a name up once per request and connects to the address it checked (`hard::test_a_name_is_looked_up_once_…`), so rebinding during a request is closed; what the name resolves to between requests is the resolver's | A listed name is trusted to lead where the institution says |
| **`LOS_SECRETS_KEY` custody** | At least 32 random bytes (`deploy/setup.sh` makes one), held in the deployment's secret store and injected at start, never in the repository, an image or a database backup. Readable only by the people who run the servers. Backed up apart from the database | It decrypts every stored credential of the LOS, not only these |
| **Rotating `LOS_SECRETS_KEY`** | Put the old key in `LOS_SECRETS_PREVIOUS_KEYS` and the new one in `LOS_SECRETS_KEY`, restart, run `manage.py reencrypt_integration_secrets --apply`, then empty `LOS_SECRETS_PREVIOUS_KEYS` and restart (§8). Settings' own secrets aren't included: Node reads them with one key, so they are entered again after the change | So that the key can change without a window in which connections stop |
| **Rotating a system's credentials** | `PUT …/connections/{id}/credentials` replaces them. That takes the connection out of service until it is tested and a second person puts it back, so arrange the change with the other system's owner | A credential change is a change of who we connect as |
| **Database roles** | Migrations run as the tables' owner. The web, worker and beat processes connect with a role that is neither the owner nor a superuser and has only `SELECT`, `INSERT`, `UPDATE` and `DELETE`. A reporting or support role reads, and is not granted `integration_connections.secrets` ([INTEGRITY.md §8](INTEGRITY.md#8-database-roles), tried on the database) | An owner can disable the triggers that keep decided rows unchanged, and a superuser can skip them (I-12). Switching shows which role the LOS uses (`databaseRole`, B-13) |
| **Redis** | Reachable from the API and every worker, with persistence as production's compose file sets it (append-only). Not shared with anything that could write `los:integrations:*` keys | It keeps each connection's limits and circuit. Without it nothing is asked of another system (D-25) |
| **The audit trail beyond the LOS** | `audit_log` shipped, as it is written, to a store the LOS's role can't change (B-16) | The application role may update and delete `audit_log`, because retention and erasure do |
| **TLS trust store** | The servers' CA bundle is kept up to date. A system with a private CA has that CA given on its connection (`caCertificate`), not added to the servers' store | Trust stays as narrow as each connection needs |
| **Logs** | `los.integrations` writes one JSON line per request to another system (connection, method, outcome, duration, request id), with no address, header or answer. Ship them to the institution's log store, with the audit log | For investigation, without spreading secrets |
| **An independent penetration test** | Of the 45 operations and of the outbound connections, before production | §7 |

## 5. Maker-checker

The audit's ten points (§10), each with the test that shows it. Tests are in `tests/`.

| # | Point | Control | Test |
|---|---|---|---|
| 1 | A maker can't approve their own change | Whoever proposed, started the sync that brought a version, wrote its mapping or edited the connection since its test can't approve it | `test_integrations_security.py::test_one_person_cant_approve_what_they_set_in_motion`, and the second person in every flow test |
| 2 | Users without the right can't approve | Approving needs `integrations.approve`, or the right to decide cases for an amendment | `test_integrations_security.py::test_every_endpoint_turns_away_whoever_may_not_use_it`, `::test_access_is_granted_by_one_person_and_approved_by_another` (a role with `manage` and `sync` is refused) |
| 3 | Nothing pending is in force early | Only approved versions are laid over Settings; a proposal changes nothing until it is approved | `test_integrations_flow.py::test_products_come_from_the_lms_once_the_switch_is_approved` (approved but not yet switched, then a new rate pending: what is offered doesn't move) |
| 4 | Nothing rejected can be put in force | A version or change once decided can't be decided again | `test_integrations_hardening.py::test_what_was_rejected_cant_be_approved_afterwards`, `test_integrations_integrity.py::test_a_version_decided_once_cant_be_decided_again` |
| 5 | An approval applies to exactly what was reviewed | A version replaced by a newer one can't be approved; a proposal whose subject changed since is `stale` (D-17) | `test_integrations_hardening.py::test_only_the_version_that_was_reviewed_can_be_approved`, `::test_an_override_replaces_only_the_fields_the_policy_names` (rechecked at approval) |
| 6 | A change after approval needs a new approval | A connection edited after it was put into service leaves service; a mapping is changed only as a new draft; a new value from the source is a new pending version | `test_integrations_flow.py::test_a_connection_is_tested_and_approved_before_it_is_used`, `::test_a_mapping_is_tried_then_published_by_somebody_else`, `::test_products_come_from_the_lms_once_the_switch_is_approved` |
| 7 | Concurrent approvals can't put conflicting configurations in force | One pending change per subject; decisions take the same locks as synchronisations | `test_integrations_hardening.py::test_two_changes_to_one_category_cant_wait_at_once`, `test_integrations_integrity.py::test_a_decision_and_a_synchronisation_at_the_same_moment` |
| 8 | Synchronisation can't pass over governance | Routine synchronisation only files versions: they wait for approval unless the category's approved policy is `automatic`. Choosing `automatic` is itself a change a second person approves. Losing many records at once needs somebody who may approve | `test_integrations_hardening.py::test_automatic_activation_is_itself_a_change_somebody_else_approves`, `test_integrations_integrity.py::test_too_many_products_leaving_at_once_need_somebody_to_say_so`, `test_integrations_security.py::test_accepting_many_losses_at_once_is_for_whoever_may_approve` |
| 9 | Role escalation can't pass over separation of duties | Granting access is a change another admin approves; nobody can approve their own grant; admin and customer can't be granted | `test_integrations_security.py::test_access_is_granted_by_one_person_and_approved_by_another` |
| 10 | Audit records show actions and outcomes | Every proposal, decision and outcome, with the person and reason | `test_integrations_security.py::test_significant_steps_are_in_the_audit_trail` (each action is recorded; not each field of it, see [TRACEABILITY.md](TRACEABILITY.md) R-16.11) |

**Routine and sensitive.** A scheduled or manual synchronisation is routine: it retrieves and files, and changes what applicants are offered only through an approved version, or through `automatic` activation that a second person approved for that category. Everything that changes where configuration comes from or how it is decided (connections, mappings, sources, policies, overrides, matching, governance) is sensitive and needs a second person. Which of these need approval is configured in `Governance.approvals`, not written into the code, but changing the governance itself always needs another administrator (D-2).

## 6. The audit's list of attacks

The audit's §11 list, each with what stops it and the test that tries it.

| Attack | What stops it | Test |
|---|---|---|
| IPv4 and IPv6 private, loopback and link-local addresses | Every address a name resolves to must be public, unless the host is listed | `test_integrations_security.py::test_the_local_network_is_out_of_reach_unless_the_deployment_allows_it`, `::test_metadata_and_disguised_private_addresses_are_never_reached` (15 addresses, among them `127.0.0.1`, `::1`, `10.0.0.1`, `0.0.0.0`), `::test_a_name_with_one_private_address_among_public_ones_is_refused` |
| Cloud metadata endpoints | Refused even for a listed host | `::test_not_even_a_listed_host_reaches_the_cloud_metadata_service`; `169.254.169.254`, `fd00:ec2::254` and `100.100.100.200` are among the 15 |
| Redirects | Never followed | `::test_a_redirect_is_not_followed` |
| DNS rebinding and changing answers | One lookup per request; the connection goes to the address that was checked | `test_integrations_hardening.py::test_a_name_is_looked_up_once_and_the_connection_goes_where_it_was_checked` |
| IPv4-mapped IPv6, NAT64, 6to4, Teredo | Judged with the address they carry | `::test_metadata_and_disguised_private_addresses_are_never_reached` (`::ffff:169.254.169.254`, `64:ff9b::a9fe:a9fe`, `2002:a9fe:a9fe::1`, a Teredo address and others) |
| Other ways of writing an address | Decimal, hexadecimal, octal, short and mapped forms are all resolved to the address they mean | `test_integrations_hardening.py::test_an_address_written_another_way_still_leads_nowhere_private` (`2130706433`, `0x7f000001`, `017700000001`, `127.1`, `0177.0.0.1`, `::ffff:7f00:1`, `localhost` and others) |
| Malicious URL encoding | A percent-encoded host is refused; a URL is saved only in plain form | `::test_an_address_written_another_way_…` (`%31%32%37.0.0.1`), `::test_an_address_that_isnt_plain_https_isnt_saved` (user information, `..`, `\@`, fragments, credential-like query strings) |
| Unexpected schemes | `https` only; `http` only to a listed host outside production | `::test_an_address_that_isnt_plain_https_isnt_saved` (`file`, `gopher`, `ftp`, `data`, `javascript`, `http`), `test_integrations_security.py::test_a_live_los_speaks_only_https` |
| Proxies | Proxy settings in the environment are ignored: the client connects itself, to the address it checked | `test_integrations_hardening.py::test_a_proxy_in_the_environment_isnt_used` |
| TLS certificate validation | §2 | `::test_a_server_is_trusted_only_as_far_as_its_connection_says_and_ours_is_presented` (an unknown authority and a certificate for another address are refused) |
| Malformed REST answers | Strict JSON (no `NaN`), the shape the mapping expects, a list that matches its stated total, pages that don't repeat | `test_integrations_security.py::test_an_answer_that_cant_be_trusted_changes_nothing` (9 kinds) |
| Oversized answers | `maxResponseKb`, counted while reading; no compressed answers | the same test (`answer_too_large`, gzip); `test_integrations_hardening.py::test_xml_nested_too_deeply_or_too_large_is_refused` |
| Slow answers | A limit on the whole answer, not just each read | `test_integrations_resilience.py::test_an_answer_that_takes_too_long_is_given_up_on_and_tried_later` |
| Unexpected content types | An HTML page or other content where JSON or XML was expected is refused | `test_integrations_security.py::test_an_answer_that_cant_be_trusted_changes_nothing` (`text/html`) |
| Excessive XML nesting | A depth limit | `test_integrations_hardening.py::test_xml_nested_too_deeply_or_too_large_is_refused` |
| XML external entities, external DTDs, entity expansion | Any document type is refused; the parser has no network, no DTD loading and no entity resolution | `test_integrations_security.py::test_xml_with_a_document_type_is_refused` (an entity bomb, a `SYSTEM` entity and an external DTD) |
| SOAP WSDL and schema imports | No WSDL or schema is fetched or followed: the adapter builds its own envelope from the mapping | `test_integrations_hardening.py::test_a_soap_description_is_never_followed` (a WSDL importing a schema from the metadata address) |
| Credentials in logs and exceptions | §2 | `test_integrations_security.py::test_credentials_go_in_and_never_come_out` |

**Static analysis.** On `integrations/` (4,329 lines), bandit 1.9.4 reports three findings, none a vulnerability:

- `selectors.py:144` (B611, B608): a `RawSQL` subquery built from `applications/visibility.scope_for`, which returns the project's own fixed SQL text with every value as a parameter. It limits amendments to cases the person may see.
- `sync.py:169` (B311): `random.random()` spreads retry times so that failing runs don't all retry together. It isn't used for anything secret.

Run again for Phase 2 on 21 December 2026, on `integrations/` and `core/security/secrets.py` (6,202 lines): the same three findings and no others.

ruff (rules F, E4, E7, E9 and B) reports nothing on `integrations/` or on this work's tests. Every other raw SQL statement in `integrations/` (locks, advisory locks, the pin insert and counts) has its values as parameters.

## 7. What remains, for the review

- **An independent review and a penetration test** (I-2). The tests here prove the controls against a stand-in system of our own. They can't show how a real system's answers, errors or authentication behave, nor find what nobody thought to test.
- **One key for every secret** (B-7). There is no external secret manager. A deployment that needs a KMS or vault adds it behind `core/security/secrets.py`. Since Phase 2 the key can change without entering connections' credentials again (§8); Settings' secrets still have to be.
- **No certificate pinning** (I-15).
- **No limit on how often staff call these endpoints** (I-16). A limit would answer 429, which the contract doesn't declare: B-14.
- **The audit log can be changed by the LOS's own database role** (B-16). The integrations' own decisions can't (§2, *History is rewritten*).
- **A single administrator can't approve anything.** That is deliberate ([DECISIONS.md D-2](DECISIONS.md#d-2-a-second-person-always)), but a deployment with one admin has to grant a second person before it can connect anything.

## 8. Credentials, from creation to revocation

Phase 2 §8. Tests are in `tests/test_integrations_credentials.py` unless named.

| Stage | What happens | Where | Test |
|---|---|---|---|
| Creation | `PUT …/connections/{id}/credentials`. Each value is checked, encrypted and stored; the answer and the audit entry name which are set, never their values. Saving them takes the connection out of service until it is tested and a second person puts it back | `connections.save_credentials` | `test_integrations_security.py::test_credentials_go_in_and_never_come_out` |
| Encryption at rest | AES-256-GCM with a random nonce, stored as `enc:v1:…`. The key is the SHA-256 of `LOS_SECRETS_KEY` | `core/security/secrets.py` | `test_integrations_security.py::test_the_connection_service_never_puts_a_secret_in_what_it_describes`; the reader role in `test_integrations_privileges.py` |
| Key storage | `LOS_SECRETS_KEY` comes from the server's environment, never from the database or the API. Custody is §4 | `los/settings.py` | |
| No key | Nothing is kept: 500 `secrets_key_missing`, nothing saved, nothing audited (D-30) | `connections.save_credentials` | `test_no_credential_is_kept_on_a_deployment_without_a_key` |
| Rotating a credential | Send the new value. It replaces the old one, which no answer ever showed and nothing keeps. The connection leaves service until it is tested and approved again, so no new credential is used without a second person | `connections.save_credentials`, `touch` | `test_integrations_security.py::test_credentials_go_in_and_never_come_out` |
| Rotating the key | The old key goes in `LOS_SECRETS_PREVIOUS_KEYS`. Credentials are read under the current key, then each previous one. `manage.py reencrypt_integration_secrets` lists, and with `--apply` rewrites them under the current key. The connection stays in service, because what is sent is the same. The audit trail gets counts only (D-26) | `integrations/credentials.py`, `management/commands/reencrypt_integration_secrets.py` | `test_a_new_key_reads_the_old_credentials_until_they_are_written_again_under_it` |
| A key that is lost | Credentials no key opens are left as they are, counted, and named by the command, the assessment and a test of the connection (`credentials_unreadable`). A switch to that connection is refused (`credentials`, D-27). They must be entered again | `credentials.unreadable`, `sources.deployment_checks` | `test_credentials_no_key_opens_are_left_to_be_entered_again`; `test_integrations_cutover.py::test_nothing_is_switched_to_a_connection_whose_credentials_this_deployment_cant_read` |
| Revocation | `null` clears a credential. It is gone from the row at once. A test or run then says which is missing (409 `credentials_missing`) and sends nothing | `connections.save_credentials` | `test_a_credential_taken_away_is_gone_and_not_sent` |
| Credentials the other system refuses | 401 or 403 is `not_authorised`. The run fails at once and isn't retried, the cached access token is dropped, and health says the last run gave up | `providers/http.py` | `test_integrations_simulator.py` (`unauthorised`) |
| Masking | Answers give the names of the credentials that are set. Logs give the connection's key, method, outcome, duration and request id. Errors are the LOS's own words | `selectors`, `http.send` | `test_integrations_security.py::test_credentials_go_in_and_never_come_out` (answers, health, audit, logs, changes, an error answer that repeats the secret) |
| Restricted access | Only `integrations.manage` may set credentials; nobody can read them through the API. In the database, a reporting role need not be granted the column | `governance.require`; [INTEGRITY.md §8](INTEGRITY.md#8-database-roles) | `test_integrations_privileges.py::test_a_reader_reads_and_changes_nothing_and_never_sees_a_credential` |
| Cached access tokens | Encrypted with the current key, in Redis, for less than their lifetime. After a change of key a cached token no longer opens and a new one is asked for | `Http.access_token` | `test_integrations_security.py::test_credentials_go_in_and_never_come_out` (the cached token is `enc:v1:` in Redis) |

**Backup and recovery.**

- **The database backup holds only ciphertext.** Restoring it needs the `LOS_SECRETS_KEY` that was current when it was taken, or that key in `LOS_SECRETS_PREVIOUS_KEYS`.
- **Keep each retired key for as long as backups made under it are kept.** Keep it apart from the backups, under the same custody as the current key.
- **A backup restored without its key** leaves every credential unreadable. The LOS still runs: what was approved is still offered until `maxAgeMinutes`. Each connection's credentials are entered again, and each connection is tested and approved again.
- **After a rotation, run the command again on a restored backup** if the backup predates the rotation. Until then, the previous key must stay listed.

## 9. Phase 2's list, against the 45 operations

Phase 2 §7 asked for these to be reviewed. Each row says what stops the attack and where it is shown. This is the developers' review, not a penetration test (§7).

| Concern | Finding | Shown by |
|---|---|---|
| Broken object-level authorisation | Integration objects (connections, mappings, records, versions, runs, changes) belong to the institution, not to a person. Every one needs a permission, and anyone holding it sees them all, which is intended. The two operations on a case use the case's own visibility | §2; `test_what_a_case_keeps_is_shown_and_amended_only_to_staff_who_may_see_the_case` |
| Broken function-level authorisation | Each of the 45 operations names its permission. Anonymous: 401; a customer, or staff without a grant: 403 | `test_every_endpoint_turns_away_whoever_may_not_use_it` |
| Privilege escalation | Grants are a change another administrator approves; admin and customer can't be granted | `test_access_is_granted_by_one_person_and_approved_by_another` |
| Mass assignment | Strict serializers: an unknown key is 400 and nothing changes. `id`, `key`, `adapter`, `status`, `config_version` and the secrets can't be set through a body that doesn't own them | `hard::test_every_operation_that_takes_input_refuses_what_it_doesnt_accept_and_changes_nothing` |
| Maker-checker bypass | §5 | §5 |
| Replay | A run's `requestKey` gives back the same run; a decision applies only to what is pending, so a replayed approval is 409 `stale`; a proposal applies only if its subject hasn't moved | `test_integrations_integrity.py::test_a_request_key_gives_back_the_run_it_made_and_nothing_else`, `::test_a_version_decided_once_cant_be_decided_again` |
| Concurrent approvals | One pending change per subject; decisions lock what they decide | §5 point 7 |
| Credential exposure | §2 and §8 | §8 |
| SSRF, DNS rebinding, redirects | §6 | §6 |
| XML, SOAP and WSDL | §6 | §6 |
| Oversized answers | `maxResponseKb`, pages, records and nesting are limited | §6 |
| Rate limiting | None per user on these operations (I-16). A limit changes the contract: B-14 | |
| Resource exhaustion | Per connection: `requestsPerMinute`, timeouts on the whole answer, a circuit. Per category: one open run. List endpoints are paged, with a largest page. A preview takes at most 20 sample records | `test_integrations_resilience.py`; `test_integrations_integrity.py` |
| Logs | Status and duration only | `test_credentials_go_in_and_never_come_out` (the log is read) |
| Audit tampering | Integration decisions can't be changed by any role but the owner (triggers). `audit_log` can be changed by the application role (B-16) | `test_integrations_privileges.py` |
| Malicious mappings | No code: paths, constants and 15 named transforms. A path written as code is read as field names | §2 |
| Unauthorised source switching | `integrations.manage` to propose, a second person with `integrations.approve` to decide, every blocking check again at approval | `test_integrations_flow.py`, `test_integrations_cutover.py` |
| Cross-institution exposure | One deployment serves one institution: there is no tenant in the schema, and none in these 45 operations. Separate institutions need separate deployments, databases, Redis and keys | Infrastructure (§4) |
