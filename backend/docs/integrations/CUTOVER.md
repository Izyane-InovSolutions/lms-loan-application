# Node, Django, and switching on configuration from other systems

The LOS runs as two backends during the move: the Node backend (`api/`) and this Django one. A proxy sends each route group to one or the other ([../DEPLOY-CUTOVER.md](../DEPLOY-CUTOVER.md)). The integration framework exists only in Django. The acceptance audit's §15 asked whether that is safe, and for a cut-over plan. Nothing here changes Node.

## 1. Who serves what

- **The route groups** are `auth`, `cases`, `workflow`, `settings`, `partners`, `cron` and `default`. Each goes to one backend through the proxy (nginx on Linux, the Caddy edge on Docker). Which backend serves which group in production is a fact of the proxy's configuration, which this repository can't see. [../DEPLOY-CUTOVER.md](../DEPLOY-CUTOVER.md) moves them one at a time, with the owner's go-ahead.
- **The 45 integration operations** are served only by Django. Node has none of them. In both proxies (`deploy/linux/nginx-django.conf`, `deploy/docker/Caddyfile.edge`):
  - `/api/v1/integrations/…` and `/api/v1/products/{id}/configuration` fall in the `default` group;
  - `/api/v1/applications/{id}/configuration` and its amendments fall in `cases`.

  While either group is on Node, those operations answer 404. Nothing else breaks, and no switch can be made then (§3).
- **Before any category may be switched to another system, every group must be on Django.** That covers the existing routes that read or apply configuration: products, drafts, submission, cases, the workflow, offers and Settings.

## 2. What Node would do if it still served a route after a switch

| Question | Answer |
|---|---|
| Can Node pass over the ownership controls? | **Yes, if it serves the route.** It reads products and collateral from Settings only, and knows nothing of sources, versions or overrides. It would offer Settings' figures, accept a Settings save of an externally owned value (Django refuses it with 400 `externally_owned`), and file applications without a snapshot |
| Can Node use outdated internal configuration? | Yes, the same way: Settings' figures, not the approved external ones |
| Could Node and Django calculate different results? | Yes, for a product whose rate, limits or fee come from another system, if each served part of one application's life |
| Do they share tables? | Yes: `applications`, `settings`, `users`, sessions, documents and the rest of Node's schema. The 14 integration tables are Django's only. `application_configurations` points at `applications` and goes with it if it is erased |
| Is it safe to switch on before the cut-over? | **No.** That is why it is refused (§3) |

The parity suite passing doesn't show that Node enforces anything new. It shows only that Django answers the existing routes as Node does while everything is internal, which is the point of parity.

## 3. What stops an unsafe switch

These use the same mechanism as loan buyouts (`applications/activation.py`). Each is a blocking check of every switch to another system (`integrations/sources.py`), run at proposal and again at approval:

| Check | Refuses the switch while |
|---|---|
| `routes` | Any of the existing kinds of route is answered by another backend, or by a page in front of this one, or can't be confirmed. Django asks its own public address (`APP_URL`, or `LOS_PROBE_URL`) |
| `nodeJobs` | Node ran the daily maintenance in the last two days |
| `environment` | A production LOS would take its configuration from a connection that isn't `production` |

The scheduled synchronisations need a Celery worker and beat on Django. Without them nothing is retrieved, and categories become `stale` and stop being offered. That is a refusal, not a mixture, and health reports it (`scheduler`).

If a route group is moved back to Node after a switch (a rollback of the cut-over), these checks don't run again. So:

- **The health report says so.** `GET /integrations/health` gives `unrecordedApplications` as `failing` once any application created after the first switch has no configuration of its own. Only Django's submission writes one. Its count and first reference are given, and demo rows are left out (`integrations/health.py` `unrecorded`).
- **People are told.** The tick tells everyone with `integrations.manage` once each `notifications.repeatHours` (`sync.warn_unrecorded`). Test: `tests/test_integrations_hardening.py::test_an_application_filed_outside_this_backend_is_noticed`.
- **The rule for operations:** before moving any group back to Node, roll every external category back to the LOS (`POST /integrations/sources/{category}/rollback`, or a switch with no connection). Then Node and Django agree again. Cases already filed keep their snapshots.

## 4. The plan

| Step | What | Who | Check |
|---|---|---|---|
| 1 | Finish [../DEPLOY-CUTOVER.md](../DEPLOY-CUTOVER.md): every route group, the worker and beat on Django, and Node's cron stopped | Whoever runs the servers, with the owner's go-ahead | `../DEPLOY-CUTOVER.md` §3.4 |
| 2 | Deploy this work: `manage.py migrate` (integrations 0001 and 0002), then restart the API, worker and beat | The same | `GET /integrations/health` answers. `manage.py check` and `makemigrations --check` are clean |
| 3 | Set the database roles: the API, worker and beat run as a role that is neither superuser nor table owner, and migrations as the owner ([SNAPSHOTS.md §3](SNAPSHOTS.md#3-what-cant-change-a-snapshot-or-a-decided-version)) | Database administrator | `SELECT rolsuper FROM pg_roles WHERE rolname = current_user` is false for the application's role |
| 4 | Set `LOS_SECRETS_KEY` custody and `LOS_INTEGRATION_PRIVATE_HOSTS` ([SECURITY.md §4](SECURITY.md#4-what-the-deployment-must-provide)) | Security and infrastructure | |
| 5 | Wait two days with no Node daily run | | the `nodeJobs` check |
| 6 | Take decisions B-1 to B-4 and B-10 to B-12 ([DECISIONS.md](DECISIONS.md#2-decisions-for-the-institution)). Grant a second approver if there is one administrator | The institution | |
| 7 | Connect the provider's **test** system. Write the mappings from its approved specification, try them on a sample, publish, retrieve and compare with the provider's own screens ([PROVIDER-ONBOARDING.md](PROVIDER-ONBOARDING.md)) | Administrators, two of them | Preview and synchronisation results |
| 8 | UAT on a UAT LOS: scenarios A to G of [SCENARIOS.md](SCENARIOS.md) against the real test system | Administrators and the credit department | Signed UAT |
| 9 | In production: connect the production system, then switch **one group of categories at a time**, starting with ones no application depends on (collateral valuation rules, terms and conditions). Products and prices go last | Administrators, two of them | The assessment `ready`, health `ok`, `unrecordedApplications` `ok` |
| 10 | For a week after each switch, read the health report daily, and compare a sample of new cases' snapshots with the provider | Administrators | |

**Going back** at any point: roll the categories back to the LOS (four-eyes, with the same checks). Cases keep what they were filed under. Only then move route groups back to Node, if that is ever needed.
