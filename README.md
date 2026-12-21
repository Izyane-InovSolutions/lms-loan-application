# Loan Origination

A loan origination system for personal and business loans in Zambia. Customers apply
online, or an agent fills in the application with them. The credit rules prescreen every
application. Loan officers appraise and decide, and the customer accepts the offer, all
in one workspace. Approved loans can be handed to the Frappe LMS, but everything also
works without an LMS.

The repository has two parts: a React app built with Vite (`frontend/`) and a Django REST
API (`backend/`). In production, nginx or Caddy serves the built site and sends `/api` to
Django. The site itself has three parts:

| Part | URL | Who uses it |
| --- | --- | --- |
| Public site and application wizard | `/`, `/apply/:type/:step` | Applicants |
| Customer page | `/my-applications` | Applicants: follow progress, answer requests, accept offers (email-code sign-in) |
| Staff workspace | `/admin` | Admins, loan officers, sales managers, relationship managers (RMs), direct sales agents (DSAs) |

## Contents

- [Quick start](#quick-start)
- [Local development](#local-development)
- [Testing](#testing)
- [What administrators configure](#what-administrators-configure)
- [How an application moves](#how-an-application-moves)
- [ZRA taxpayer lookup](#zra-taxpayer-lookup)
- [The workflow](#the-workflow)
- [Roles and what they see](#roles-and-what-they-see)
- [Project structure](#project-structure)
- [Deploying](#deploying)
- [Limits worth knowing](#limits-worth-knowing)
- [Troubleshooting](#troubleshooting)

## Quick start

You need **Python 3.12+**, **Postgres** and **Redis** for the backend, and **Node.js
20.19+ or 22.12+** (Vite 7's minimum) with npm for the frontend.

Start the backend in its own terminal. The database name is your choice; `migrate` gives an
empty database the full schema.

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
createdb los_django
cp .env.example .env                       # set DATABASE_URL to the database above
set -a && . ./.env && set +a
.venv/bin/python manage.py migrate
.venv/bin/python manage.py runserver 127.0.0.1:8000
```

Then the frontend, in another terminal:

```bash
cd frontend
npm install
npm run dev
```

Open **<http://localhost:3000>**. Vite sends every `/api` request to Django on
`127.0.0.1:8000`, as nginx and Caddy do in production (set `LOS_API_URL` to use another
address).

- **Applicant side:** click *Apply*, enter an email, and go through the wizard.
- **Staff side:** open **<http://localhost:3000/admin/login>** and pick a role under
  *Or try a role with sample data*. Then go to **Settings → Sample data** to fill the
  dashboards. The *Viewing as* switcher in the sidebar changes role without signing out.

## Local development

### What runs locally

Django needs a real Postgres and Redis. Everything else is optional:

| Service | Configured with | Locally, when unset |
| --- | --- | --- |
| Postgres (users, applications, rules, settings, audit log) | `DATABASE_URL` | Required |
| Redis (drafts, email codes, locks, rate limits, the Celery queue) | `REDIS_URL` | Required |
| Background jobs (emails, AI checks, the LMS hand-off) | A Celery worker | `CELERY_TASK_ALWAYS_EAGER=1` runs them inside the request, so no worker is needed |
| Daily maintenance | Celery beat | Not run; use *Admin → System health → Run now* |
| Documents | `LOS_LOCAL_BLOB_DIR`, or `LOS_BLOB_BACKEND=s3` with the `LOS_S3_*` variables | Files in `.local-blob/` at the repository root |
| Email (codes, invitations, notifications) | `EMAIL_*` | None. Sending fails unless you set `LOS_DEV_LOG_CODES=true`, which prints codes in Django's terminal. |
| AI document checks and reviews | *Settings → AI document checks* (Gemini, Mistral, Claude, OpenAI, Azure OpenAI, Vertex AI, Bedrock or self-hosted, plus an optional OCR step), or the variables in `backend/.env.example` | Off. The AI notes are hidden. |
| Frappe LMS | *Settings → LMS connection*, or `LMS_*` variables | Off. The workspace runs on its own. |
| SMS to customers | *Settings → Notifications and SMS* | Off |
| Credit bureau | `CRB_PROVIDER` (`product109` plus the `CRB_*` variables in `backend/.env.example`) | Off. `demo` gives sample scores marked as sample data. |
| Virus scanning | `CLAMAV_HOST` | Off |

Django doesn't start unless `DJANGO_ENV` (or `NODE_ENV`) names the environment: `production`,
`test` or `development` (`backend/.env.example` sets `development`). In production the
development switches are off: there is no demo sign-in (even with `LOS_DEMO_ENABLED=true`), the
API docs answer 404 unless `LOS_API_DOCS_ENABLED=true` (then administrators only), codes are never
logged, and a missing `APP_URL` or secret key (`LOS_SECRETS_KEY`, or `DJANGO_SECRET_KEY`) stops
the backend with a message naming the variable to set.

### Environment files

**Backend.** Django reads only environment variables, never a file.
`backend/.env.example` lists the ones it reads; copy it to `backend/.env` (gitignored) and
load it into the shell that runs Django with `set -a && . ./.env && set +a`.
`backend/docs/coverage/platform.md` §6 explains each one.

**Frontend.** Vite loads `.env`, then `.env.local`, then `.env.[mode]` and
`.env.[mode].local` from `frontend/`; later files override earlier ones. Keep your own
values in `frontend/.env.local`; `frontend/.env.example` lists them. Variables the browser
can read start with `VITE_` and are fixed at build time. Never give a secret that prefix.

Useful ones for development, in the backend's environment:

```bash
LOS_DEV_LOG_CODES=true          # print email codes in Django's terminal
LOS_ADMIN_EMAIL=you@example.com # the first admin, created on first sign-in while no staff exist
LOS_ADMIN_PASSWORD=a-long-passphrase
CRB_PROVIDER=demo               # try the credit bureau panel with sample scores
```

and in `frontend/.env.local`, `VITE_CRB_ENABLED=true` to show the credit bureau section on
the form before the server's setting loads.

### Staff accounts

Create the first admin from `backend/` with
`.venv/bin/python manage.py create_admin you@example.com "Your Name"` (it asks for a
password of 12+ characters), then sign in at `/admin/login` and invite everyone else from
**Team**. To hide the demo sign-ins while working with real accounts, set
`LOS_DEMO_ENABLED=false`.

### Everyday tasks

| Task | How |
| --- | --- |
| Change the database schema | Edit the models in `backend/db/models.py`, run `.venv/bin/python manage.py makemigrations db`, and commit the new migration. `manage.py migrate` applies it. |
| Reset local data | Stop Django, then `dropdb los_django && createdb los_django && .venv/bin/python manage.py migrate`; clear Redis with `redis-cli -n 0 flushdb` and documents with `rm -rf .local-blob` |
| Sign in as a customer | Open `/my-applications`, enter the email you applied with, and read the code from Django's terminal (needs `LOS_DEV_LOG_CODES=true`) |
| Try an agent-assisted application | Sign in as a **DSA**, then *Applications → New application*. The customer's consent code appears in Django's terminal. |
| Try a referral link | Open `/?ref=DEMODSA` (or an agent's own code). The landing page names the agent and the application is credited to them. |
| Run the daily maintenance | *Admin → System health → Run now*. On a deployment, Celery beat runs it every morning. |
| Production build | `npm run build`, then `npm run preview` (from `frontend/`; it also sends `/api` to Django) |

`runserver` reloads on Python changes. The API contract Django serves is checked against
`backend/contract/openapi.node.yaml` with `.venv/bin/python manage.py contract_diff`.

## Testing

For a walkthrough of the whole loan journey and a full list of test scenarios, see
[docs/SYSTEM-WALKTHROUGH.md](docs/SYSTEM-WALKTHROUGH.md).

| Command | Where | What it runs |
| --- | --- | --- |
| `npm test` | `frontend/` | Vitest: unit tests of the frontend's own modules (products, workflow, NRC checks, case ownership, rule diffs, the draft client) and the architecture test, which enforces the `src/` folder rules (imports, `domain/` purity, the 600-line limit). |
| `npm run typecheck` | `frontend/` | TypeScript over `src/` (`allowJs`). `npm run api:types` regenerates `src/shared/api/schema.d.ts` from `backend/contract/openapi.node.yaml`; CI fails if it is stale. |
| `npm run lint` | `frontend/` | ESLint over `src/` and `tests/` |
| `npm run test:e2e` | `frontend/` | Playwright: the real app in a browser against Django, covering a referred personal loan from application to payout, a business loan, an agent-assisted application, pricing and terms changes, and every page for every role. It needs `E2E_BACKEND_URL` (a running Django) and `E2E_REDIS_URL` (its Redis, where the tests read one-time codes); see `frontend/playwright.config.js`. Locally it drives your installed Google Chrome. |
| `.venv/bin/python -m pytest` | `backend/` | The backend suite: unit and integration tests, plus golden fixtures recorded from the retired Node backend that Django must still match. Needs `DATABASE_URL` and `REDIS_URL`. |
| `bash parity/stack.sh up 0`, then `test 0`, then `down 0` | `backend/` | The parity suite: the whole API driven over HTTP against a dedicated Django (in Docker), compared with recorded snapshots. See `backend/parity/README.md`. |

`swagger-ui-dist` is a runtime dependency in `frontend/package.json` on purpose: Django serves its files for the ZRA test page.

GitHub Actions (`.github/workflows/ci.yml`) runs the frontend's lint, typecheck, unit tests and build,
the backend's schema checks and suite, and the browser tests against Django on every push
and pull request. When the browser tests fail, the Playwright report is kept as a
downloadable artifact.

## What administrators configure

Everything below is set in **Settings** in the workspace. No code change or deploy is
needed, and every change is recorded in the audit log.

| Tab | What it controls |
| --- | --- |
| Credit workflow | The target days to a decision, how many days an offer stays open, whether accepting means signing, automatic decline |
| Loan products | For each product: whether it's offered, amount and tenure limits, interest rate (flat once, or per month), facility fee (fixed or a percentage). The website, wizard and server all price with these. |
| LMS connection | The Frappe address, API key and secret (or username and password), method names, the field carrying our reference, which LMS statuses mean paid out. *Test connection* checks it before you save. |
| ZRA Web Services | The approved HTTPS origin, API key, username and password. Credentials are encrypted; *Test ZRA login* checks the backend connection. |
| Notifications and SMS | Staff emails, customer texts, and the SMS provider (Africa's Talking) with a test message |
| Data retention | How long declined, withdrawn and lapsed applications, paid-out loans and audit entries are kept before automatic deletion |
| Security | Roles that must use two-step sign-in |
| Branding | The product's name and logo: the site header, sign-in pages, browser tab, emails, consent wording, the authenticator app and offer documents. The logo is a PNG, JPG or WebP image of up to 1 MB. |
| Offer documents | The offer letter and loan agreement every approved loan gets: written in the workspace with fields, or your own PDF uploaded (see [Offer letter, agreement and signature](#offer-letter-agreement-and-signature)) |
| Partners | MoU partners whose employees get pre-approved loans, and each one's staff list (CSV). A personal loan product is made pre-approved for one partner on the Loan products tab: the partner's staff confirm each applicant works there, then a loan officer or sales manager issues the offer straight away. See [docs/SYSTEM-WALKTHROUGH.md](docs/SYSTEM-WALKTHROUGH.md#pre-approved-partner-loans). |
| Terms and privacy | The terms and privacy notice applicants accept, edited and published as numbered versions. Each application records the versions its applicant accepted. |

Also in the workspace:

- **Roles** (`/admin/roles`): what each role can do and which applications it sees;
  add your own roles (see [Roles and what they see](#roles-and-what-they-see)).
- **Credit rules** (`/admin/rules`): edit the policy, try a draft on recent
  applications, publish a version.
- **Data requests** (`/admin/data-requests`): export or erase one person's data. Loan
  records that must be kept block erasure.
- **System health** (`/admin/health`): connections, the last maintenance run, and
  grouped server and browser errors.
- **Your profile**: turn on two-step sign-in, see your sessions, choose notification
  emails.

Credentials entered in Settings are encrypted with `LOS_SECRETS_KEY`, and the screen
never shows them again.

## How an application moves

### The journey at a glance

This is the workflow every workspace starts with; [the workflow](#the-workflow) can be
reshaped in the editor.

```mermaid
flowchart LR
    D["Draft<br/>saved as they go;<br/>pause and resume"] --> A
    A["Customer submits online<br/>or an agent / RM fills it in"] --> B["Credit rules prescreen<br/>pass · refer · decline"]
    B --> C["Loan officer reviews<br/>checklist, requests, visits, CRB"]
    C --> D["Officer recommends"]
    D --> E["A second person decides<br/>(four-eyes)"]
    E -->|Approved| F["Customer accepts<br/>the offer"]
    E -->|Declined| X(["Closed: declined"])
    F --> G["Handed to the LMS"]
    G --> H(["Paid out"])
```

### Who does what at each step

```mermaid
flowchart TB
    subgraph Front["Bringing the application in"]
        CU["Customer<br/>applies on /apply"]
        AG["DSA or RM<br/>refers a customer (/?ref=CODE)<br/>or fills in the application with them"]
    end
    subgraph Sys["System"]
        PS["Prescreen with the published credit rules<br/>+ AI notes (never change the result)"]
    end
    subgraph Credit["Credit team"]
        LO["Loan officer<br/>takes the case, works the checklist,<br/>asks the customer for more, recommends"]
        AP["Approver: a different officer, the sales manager<br/>or an admin: approves, declines or sends back,<br/>within their approval limit"]
    end
    subgraph Close["Closing the loan"]
        OK["Customer accepts on /my-applications<br/>or staff record acceptance with the customer's emailed code"]
        LMS["LMS pays out, or an officer<br/>marks the payout"]
    end
    CU --> PS
    AG --> PS
    PS --> LO
    LO --> AP
    AP -->|send back| LO
    AP -->|approve| OK
    OK --> LMS
    SM["Sales manager<br/>the overall boss: brings business in,<br/>works and decides cases"] -.-> Front
    SM -.-> Credit
```

### Statuses

Each application is always in one of these statuses. The customer sees a simpler label,
shown in brackets.

```mermaid
stateDiagram-v2
    state "In review" as InReview
    state "Information requested" as InfoRequested
    state "Awaiting approval" as PendingApproval
    state "Offer accepted" as Accepted
    state "Offer expired" as Expired

    [*] --> Draft: applicant or agent starts
    Draft --> Draft: saved, paused, resumed
    Draft --> Submitted: submitted
    Draft --> [*]: discarded, or 7 days untouched
    Submitted --> InReview: officer starts review
    Submitted --> Declined: credit rules decline (auto-decline on)
    InReview --> InfoRequested: officer asks for more
    InfoRequested --> InReview: customer answers
    InReview --> PendingApproval: officer recommends
    PendingApproval --> InReview: approver sends back
    PendingApproval --> Approved: approver approves
    PendingApproval --> Declined: approver declines
    Approved --> Accepted: customer accepts
    Approved --> Expired: not accepted in time
    Accepted --> Disbursed: LMS or officer records payout
    Declined --> [*]
    Expired --> [*]
    Disbursed --> [*]
```

This shows the default settings. Also:

- **Withdrawn:** the customer can withdraw from any status up to *Approved* (turning the
  offer down counts as withdrawing).
- **Four-eyes off:** the officer's recommendation is the decision, so *In review* goes
  straight to *Approved* or *Declined*.
- **Acceptance off:** *Approved* goes straight to *Disbursed*.
- **Information requested** can also be set on a *Submitted* case. When the customer
  answers, the case returns to *In review* if an officer has it, else to *Submitted*.

| Status | Customer sees | Meaning |
| --- | --- | --- |
| Draft | (their own form) | Started, not submitted. Saved as they go; deleted after 7 days without changes |
| Submitted | Received | Waiting for a loan officer |
| In review | Being reviewed | An officer is checking details and documents |
| Information requested | We need something from you | The customer must answer on `/my-applications` |
| Awaiting approval | Being reviewed | Recommended, waiting for a second person's decision |
| Approved | Approved | An offer is waiting for the customer (14 days by default) |
| Offer accepted | Offer accepted | Ready to pay out |
| Disbursed | Paid out | Done |
| Declined, Withdrawn, Offer expired | Not approved, Withdrawn, Offer expired | Closed |

### Step by step

0. **Draft.** The wizard saves as the applicant (or an agent with them) types, so they can
   stop and carry on later: with *Save & exit*, then *Resume an application* and an
   emailed code on any device. Every draft is in the pipeline's **Draft** column for
   roles with *See unfinished applications*, within their scope. A customer applying on
   their own first agrees that staff may see the draft and contact them to help finish
   it; drafts staff started are always listed. From the draft, staff can call or email
   the customer, **email a reminder** (once a day at most), or **continue it with the
   customer**. The draft keeps the credit of whoever started it or referred it. Drafts
   untouched for 7 days are deleted.
1. **Submitted.** Online (optionally through an agent's referral link, `/?ref=CODE`) or
   filled in by an agent or RM with the customer, who confirms with an emailed code.
   The server copies the documents out of the draft and records consent (and location,
   if shared). It replies with a reference such as `LOS-2026-000123`, and a retried
   submit never files twice. Officers are notified.
2. **Prescreened.** The server computes facts from the application and its own
   document checks: debt-to-income, business age, loan-to-order, name and NRC
   mismatches, and so on. The published **credit rules** give *pass*, *refer* or
   *decline*. The result guides the officer; a *decline* only closes the case by itself
   when **auto-decline** is switched on (off by default). The AI review explains the
   result and never changes it.
3. **Reviewed.** Someone who reviews cases takes it (or is assigned it), works through the
   verification checklist, can ask the applicant for more (they answer on
   `/my-applications`), log field visits, and pull a credit report when a bureau is
   connected (with the applicant's consent, if *Settings → Credit bureau* asks for it).
   Officers only get cases inside their approval
   range.
4. **Recommended and decided.** The officer recommends approve or decline, with a reason
   and, for an approval, the amount, tenure and any conditions. Required checklist items
   must be done first. With **four-eyes** on (the default), someone else whose role can
   decide (another officer, the sales manager or an admin) then approves, declines or
   sends the case back. Nobody can decide a case they
   recommended or brought in, and nobody can approve an amount outside their own
   approval limit. The applicant is emailed (and texted, if SMS is on) and never sees
   the internal rationale.
5. **Offer documents made.** On approval, the workspace makes an **offer letter** and a
   **loan agreement** from the published templates, filled in with the case, and keeps
   them with it. Each records its template version and a SHA-256 fingerprint.
6. **Accepted and signed.** With acceptance on (the default), the customer reads the offer
   (it may differ from what they asked for) and both documents on `/my-applications`.
   With signing on (the default), they type their name, draw or type a signature, and
   enter a code we email them. Staff can take the same signature in person on their own
   device. Each document gets a signed copy with the signature and a signature record
   page. Unaccepted offers lapse after the set number of days (14 by default).
   Customers can withdraw at any point before acceptance.
7. **Handed to the LMS and paid out.** If an LMS is connected, the loan goes to it (on
   acceptance, or on submit if chosen). Every hand-off carries our reference, so a
   resend is matched instead of duplicated. A hand-off with no reply waits for someone
   to check the LMS. Loans the LMS reports as paid out are marked paid out here. With no
   LMS, an officer marks the payout.

Every sign-in, every change and every staff read of an application goes into the audit
log. Two people working on the same case can't overwrite each other: an action taken on
an out-of-date screen is refused with a prompt to refresh.

The switches mentioned above (four-eyes, acceptance and its expiry, auto-decline, LMS
hand-off timing) are in **Settings**. Approval limits are set per person in **Team**.

## The workflow

**Policy → Workflow** (for whoever can change settings) sets the states an application
moves through, who works on each, and what happens next. Nothing is fixed: states can be
added, removed, renamed and reordered.

- **Flow.** A card per state with its type (*In progress*, *Offer* or *Final*), the roles
  that work on it, and its actions. Drag a card's grip to reorder it. Drag the + on its
  edge onto another card to connect them, or onto empty space to create a connected
  state. Everything can also be done from the state's panel (the pencil), keyboard
  included.
- **Tree preview.** The journey from the start state, with returns and rejections shown on
  the state they leave from.
- **Actions** each do one of: *move on*, *return* (to an earlier state, with a reason),
  *recommend* (approve or decline, with terms), *approve* (the decision, within the
  approver's limit), *reject*, or *mark as paid out*. Any action can require a second
  person: not whoever recommended the case or brought it in (four-eyes).
- **A state** can name the roles that work on it (its cases wait in their queue, under
  *In my queue*). Naming a role only narrows who may act; it never grants a permission:
  the editor offers only roles whose permissions cover the state's actions (Approve and
  Reject need *Approve or decline*, for example), and a role can't lose a permission
  while the published workflow relies on it. A state can also apply to personal or business loans only, let staff ask the applicant
  for more, hand the loan to the LMS when a case arrives, require checklist items, and
  show as a step on the case with *Mark as done*.
- **The Offer state** waits for the customer to accept, then sends the case on. An offer
  not accepted in time goes to *Offer expired*.
- Four ends always exist and can be renamed: *Paid out*, *Declined*, *Withdrawn* and
  *Offer expired*.

Changes are a draft until saved. Saving checks the whole flow first: every state
reachable, a way forward from each, no loops of forward actions, no returning past the
decision (the offer, signatures and LMS hand-off can't be undone), and so on. The editor
lists anything to fix. New applications then follow the new version, while open cases
finish on the one they started with. *Versions* can move open cases across, where the
state they are in still exists.

Statuses still exist for reports and the customer page: each state counts as one, by
where it sits (before the decision, approved, accepted). Until someone saves a workflow
in the editor, the workflow is made from the older settings (four-eyes, offer
acceptance, the LMS hand-off moment and stages); the editor starts from it.

## Offer letter, agreement and signature

**Settings → Offer documents** holds the two documents every approved loan gets. For
each, choose how it is made:

- **Write it here.** Plain text, printed as typed: a blank line starts a paragraph, `## `
  a heading, `- ` a bullet. Click a field to insert it, for example `{{customer_name}}`,
  `{{amount}}`, `{{monthly_instalment}}`, `{{conditions}}`, `{{offer_expiry_date}}` or
  `{{lender_name}}`. A line whose fields are all empty is left out.
- **Upload a PDF.** Your own document. If it has fillable form fields named after the
  fields (`customer_name` or `{{customer_name}}`), they are filled for each loan and the
  form is flattened. A field named `customer_signature` is where the signature is drawn.
  A PDF with no fields we recognise is used as it is, with a page of the loan's terms
  added at the end.

Drafts can be previewed with sample values before you publish them. Only a published
version is used, and every generated document records the version it came from. The
starting wording is a placeholder: replace it with your approved text. Set the lender's
name with `LENDER_NAME`.

**Signing**, when *Accepting means signing* is on (Settings → Credit workflow):

```mermaid
sequenceDiagram
    participant C as Customer
    participant W as Workspace
    C->>W: Opens the offer on /my-applications
    W-->>C: Offer letter and loan agreement (PDF)
    C->>W: Ticks "I have read…", types name, draws or types a signature
    W-->>C: Emails a one-time code
    C->>W: Enters the code, "Sign and accept"
    W->>W: Checks the documents are unchanged (SHA-256)
    W->>W: Makes signed copies: signature + signature record page
    W-->>C: Offer accepted, signed copies to download
```

The signature record page and the case's *Signature* panel show who signed, when (Lusaka
time), how (drawn or typed), the emailed-code confirmation, the IP address and device,
the staff member present for an in-person signing, and each document's fingerprint
before and after signing. If the acceptance itself fails, the signed copies are removed.
This is a built-in electronic signature, not a qualified digital certificate from a
certification authority. Check with your legal adviser that it meets your requirements
under the Electronic Communications and Transactions Act.

### Credit bureau checks

With `CRB_PROVIDER=product109`, **Run credit check** on the case page makes one
Product 109 enquiry over the bureau's SOAP service (`backend/applications/crb_provider.py`).
The request goes
only for the person the application is about (the applicant, or the applying director
on a business loan), only if the application allows it (by default the check is part of
every application and the applicant is told so; *Ask applicants for consent first* in
Settings → Credit bureau makes it opt-in), and only with an NRC in the 123456/78/9
format. The officer waits for the answer, up to `CRB_TIMEOUT_SECONDS`. One pull runs at
a time per case, and failed pulls are not retried, because each call is an enquiry the
bureau records and bills. Every pull is kept on the case. A report whose NRC differs
from the one requested is flagged. The score feeds the `crb_score` credit rule, and
loan officers and admins see the full report. Agents and RMs see only the score and
summary.

### ZRA taxpayer lookup

The application can verify an applicant's NRC, TPIN, passport, or business registration
number (BRN) against the Zambia Revenue Authority (ZRA). Applicant consent is required
before an identifier is sent. The browser calls the LOS API; ZRA credentials and access
tokens remain on the server.

#### Request flow

```mermaid
sequenceDiagram
   participant A as Applicant
   participant UI as Application UI
   participant API as LOS API
   participant C as ZRA client
   participant S as Token store and Redis
   participant Z as ZRA Web Services
   A->>UI: Select identifier, enter value, give consent
   UI->>API: POST /api/v1/zra/application-lookup
   API->>API: Validate consent, identifier, feature flag and applicant limit
   API->>C: Lookup using server-side configuration
   C->>S: Reuse token or acquire refresh lock
   C->>Z: Login or refresh when needed
   Z-->>C: Access and refresh tokens
   C->>S: Store token payload encrypted
   C->>Z: POST /zws/v1/taxpayer-lookup with API key and bearer token
   Z-->>C: Taxpayer record or not-found response
   C-->>API: Normalized result
   API-->>UI: Result or sanitized error
   UI-->>A: Show status and fill returned details on success
```

The backend authenticates automatically when no valid access token is available. The UI
must not call ZRA's login endpoint or handle tokens. The client refreshes shortly before
access-token expiry, logs in again when the refresh token expires, and retries a lookup
once after an HTTP 401.

#### Files and responsibilities

| File | Responsibility |
| --- | --- |
| `frontend/src/features/apply/api/applicationsApi.js` | Sends the lookup request to the same-origin LOS API. |
| `backend/applications/zra_routes.py` | Validates consent/input, applies lookup limits, and handles the application and UAT routes. |
| `backend/applications/zra.py` | Chooses Admin Settings credentials or server environment configuration; HTTPS checks, API-key and bearer headers, upstream pacing, token lifecycle, and response parsing. |
| `backend/core/security/secrets.py` | Encrypts stored tokens and credentials; requires `LOS_SECRETS_KEY`. |
| `backend/core/security/ratelimit.py`, `backend/core/kv.py` | Applicant IP limits, and the shared Redis store for request pacing and token locks. |
| `backend/configuration/connection_routes.py`, `frontend/src/features/settings/tabs/ZraTab.jsx` | Manage and test the ZRA connection. |
| `backend/tests/test_zra_client.py`, `test_zra_routes.py`, `test_integration_zra.py` | Client, routes, the upstream gate and the applicant limit, token lifecycle and storage, and documented lookup results, with test doubles. |

#### ZRA criteria and implementation

| ZRA requirement | How it is met |
| --- | --- |
| API key on each request | The server sends `X-Api-Key` on login, refresh, and lookup. The key is never sent to browser code. Key validity and account permissions must be confirmed with ZRA. |
| Access token on protected resources | Lookup uses `Authorization: Bearer <access token>`. Login and refresh occur server-side. |
| Short access-token and longer refresh-token lifetimes | Expiries are read from ZRA's response. Tokens are reused; refresh is attempted within 60 seconds of access expiry; expired refresh tokens cause a new login. |
| Avoid repeated logins | Tokens are encrypted and persisted for reuse; a shared lock coordinates renewal between server instances. A 401 triggers one fresh-login retry. |
| One upstream request every two seconds | A shared Redis request gate paces login, refresh, and lookup calls, matching ZRA's default of about 30 requests per minute. Every instance must use the same Redis. |
| Taxpayer-lookup request and response | The client posts `lookupType` and `lookupValue` to `/zws/v1/taxpayer-lookup`, accepts only the documented identifier types, validates successful TPIN/name data, and maps HTTP 404 or error code `5000` to not found. |
| HTTPS transition | HTTPS is required except for explicitly enabled local UAT. Use ZRA's approved HTTPS hostname and complete VPN/DNS mapping on the backend host; the code does not enforce one exact hostname. |
| Applicant consent | The application endpoint rejects the request unless `consent: true` is present. |
| Credential and identifier protection | Admin credentials are encrypted; stored tokens are encrypted; audit details omit identifier values; debug logging is disabled in production and does not log identifiers or secrets. |

The applicant endpoint has an additional LOS limit of **5 lookups per source IP per 15
minutes**. This is stricter than ZRA's published limit and is not a ZRA requirement.
Applicants behind a shared office or mobile-network IP can share this allowance. Behind
Cloudflare, set `CLIENT_IP_HEADER=cf-connecting-ip` so limits use the address supplied by
the trusted proxy. The backend tests cover both the two-second upstream gate and this
applicant limit.

#### UAT and development

Configure ZRA under **Admin → Settings → ZRA Web Services** and use *Test ZRA login*.
Alternatively, when database settings are not enabled, the backend can read:

```dotenv
ZRA_BASE_URL=https://zws.zra.org.zm
ZRA_API_KEY=
ZRA_USERNAME=
ZRA_PASSWORD=
ZRA_APPLICATION_LOOKUP_ENABLED=true
LOS_SECRETS_KEY=
ZRA_REQUEST_TIMEOUT_SECONDS=10
```

These are server-only settings. Never use a `VITE_` prefix or commit real credentials.
`LOS_SECRETS_KEY` is required to encrypt token storage and must remain stable while
encrypted settings/tokens need to be read. The local Swagger endpoints at
`/api/v1/zra/docs` require loopback access, `ZRA_UAT_MODE=true`,
`ZRA_UAT_SMOKE_ENABLED=true`, and a development/test runtime. The page's assets come from
`frontend/node_modules/swagger-ui-dist`, so run `npm install` in `frontend/` first (or point
`ZRA_SWAGGER_UI_DIR` at a copy). Use only ZRA-approved UAT identifiers.

The April 2025 transition guide directs systems to `https://zws.zra.org.zm/` over the
VPN and says the legacy IP-based HTTP endpoint will be decommissioned. Prefer HTTPS in
UAT as well; the local HTTP exception should be used only for an explicitly approved
test setup.

#### Production readiness

1. Obtain production-issued credentials/API key and confirm the ZRA account may use the
  taxpayer-lookup resource. Do not reuse UAT credentials.
2. Configure the approved HTTPS origin. Ensure the application host/container has the
  approved VPN route, DNS/hosts mapping, outbound HTTPS access, and a trusted certificate
  chain. Applicants' browsers do not need direct ZRA/VPN access.
3. Configure Postgres, shared Redis, and a strong, stable `LOS_SECRETS_KEY` on every
  instance. Back up the database and key securely; losing the key makes encrypted values
  unreadable.
4. Set `ZRA_APPLICATION_LOOKUP_ENABLED=true` only after connection testing succeeds.
  Keep `ZRA_ALLOW_HTTP_UAT`, `ZRA_UAT_MODE`, and `ZRA_UAT_SMOKE_ENABLED` unset/false in
  production.
5. Verify trusted proxy IP forwarding and `CLIENT_IP_HEADER`. Test login, successful and
  not-found lookups, token refresh, and throttling in staging before go-live.
6. Monitor sanitized errors and 429 responses; rotate credentials through the approved
  process. Do not log applicant identifiers, tokens, API keys, or passwords.

Automated ZRA tests use stubs and do not contact ZRA. They verify implementation behavior,
not VPN reachability, DNS mapping, live credentials, ZRA permissions, or production
throttling. A successful live staging lookup is still required for operational acceptance.

## Roles and what they see

A role is a name, a **scope** (which applications its members see) and a set of
**permissions** (what they can do). The six built-in roles below start with sensible
defaults. Administrators change them, and add their own, under **People → Roles**. A
change applies straight away to everyone with that role, without signing anyone out.

The permissions and defaults are in `frontend/src/domain/roles.js` and, for the server,
`backend/core/roles.py` (keep the two in step); the workspace's changes are in the `roles`
table (`backend/staff/roles.py`). Which applications a scope covers is defined in one
place, `scope_applications` in `backend/applications/visibility.py`. The server checks the
permission behind every action, whatever the role is called.

### How the roles fit together

```mermaid
flowchart TB
    ADM["Administrator<br/>users, roles, rules, settings, audit"]
    SM["Sales manager<br/>the overall boss: everything an RM<br/>and a loan officer can do"]
    subgraph CreditTeam["Credit (decides loans)"]
        LO["Loan officers<br/>review, recommend, approve within limit"]
    end
    subgraph SalesTeam["Sales (brings loans in)"]
        RM["Relationship managers<br/>own customers and a team of agents"]
        DSA["Direct sales agents<br/>refer and fill in applications"]
        RM -->|manages| DSA
    end
    CUS["Customers<br/>apply, answer requests, accept offers"]
    ADM --> SM
    SM -->|leads| SalesTeam
    SM -->|works alongside| CreditTeam
    DSA -->|bring in| CUS
    RM -->|bring in| CUS
    CUS -->|applications| LO
```

Four-eyes still keeps selling and deciding apart for everyone, the sales manager
included: nobody can decide a case they recommended or brought in.

### What each role can do (defaults)

| Role | Sees | Can |
| --- | --- | --- |
| Admin | Everything | Everything, always: users, roles, rules, settings, audit log, data requests, system health, and every case action (within their own approval limit, if one is set). This role can't be changed, so nobody can be locked out. |
| Sales manager | All applications, all staff | Everything an RM and a loan officer can do: bring customers in, lead a team, review, recommend, approve or decline within their limit, send to the LMS, mark payouts; plus the pipeline, team performance and the credit rules (read-only) |
| Loan officer | All applications | Take, review and recommend cases; assign them; approve or decline others' recommendations within their approval limit; send to the LMS; mark payouts; read the credit rules |
| Relationship manager | Their own, plus their agents' applications | Refer customers, fill in applications, lead a team of agents, record acceptance, see the pipeline and team performance |
| Partner staff | None: only their partner's requests | Confirm or refuse that applicants for their partner's pre-approved loans work there (Partner requests). Linked to one partner. |
| Direct sales agent | Applications they brought in | Refer customers, fill in applications, record acceptance, see their pipeline |
| Customer | Their own applications | Follow progress, answer requests, accept or turn down offers, withdraw (not configurable) |

### The permissions

| Group | Permission | What it allows |
| --- | --- | --- |
| Bringing business in | Fill in applications for customers | Start and submit applications with a customer; a referral link. Applications are credited to them. |
| | Lead a team of agents | Can be an agent's manager; with the *team* scope, sees the team's applications |
| Working cases | Add notes, documents and field visits | On the cases they can see |
| | Record acceptance or withdrawal | With the code emailed to the customer |
| | Review cases | Take cases, checklist, information requests, credit checks, re-run the prescreen |
| | Assign cases to someone else | Hand a case to another reviewer |
| | Recommend approval or decline | |
| | Approve or decline | Within their approval limit (Team → their profile) |
| | Send to the LMS and record payouts | |
| | See unfinished applications | Drafts in the pipeline, within their scope; continue one with the customer or email a reminder |
| Oversight | Pipeline board, team performance, credit rules (read), team directory | |
| Administration | Edit credit rules, manage staff, change roles, change settings, audit log, data requests, system health | |

**Scopes:** *every application*; *their own and their team's* (brought in by or assigned
to them, or brought in by someone who reports to them); *only their own*.

### The sales manager

The sales manager is the overall boss of the lending operation. By default they can do
everything a relationship manager and a loan officer can, across every application:

- **Sales:** fill in applications with customers and share a referral link, lead agents,
  follow the pipeline and team performance, see the whole team directory.
- **Credit:** take and review cases, request information, run credit checks, assign cases
  to officers, recommend, and approve or decline within their approval limit. Set that
  limit on their profile in *Team*.
- **Closing:** record a customer's acceptance or withdrawal, send loans to the LMS and
  mark payouts.

They can't change settings, roles or users, or read the audit log; those stay with the
administrator. Four-eyes applies to them like anyone else.

### Adding a role

1. Open **People → Roles** and click **New role**.
2. Name it and pick a role to start from (for example *Credit analyst*, from *Loan
   officer*).
3. Untick what it shouldn't do (say, *Recommend* and *Approve or decline*), choose which
   applications it sees, and save.
4. Invite people with it from **Team**. It appears in the role list straight away.

Built-in roles can be renamed and changed, and **Reset to defaults** undoes that. A
custom role can be deleted once nobody holds it. Every change is in the audit log under
*Roles and permissions*.

### Sign-in

Staff sign in with email and password, optionally with two-step sign-in (an
authenticator app, plus one-time recovery codes). Accounts are created only by admin
invitation. Customers sign in with an emailed code. Sessions end after a few idle hours,
and immediately when an account is disabled or its role changes.

## Project structure

```text
backend/                   # Django REST API (Python)
├── los/                   # Settings, URLs, WSGI, Celery app
├── core/                  # HTTP layer, routing, sessions and security, Redis store,
│                          #   roles and permissions, email, audit log, storage
├── accounts/              # Sign-in, two-step sign-in, email codes, KYC
├── applications/          # Drafts, submission, prescreen and credit rules, documents,
│                          #   offer documents and signing, LMS hand-off, CRB, ZRA
├── workflow/              # Appraisal and offer state machine: four-eyes, limits, versions
├── staff/                 # Team, roles, notifications, health, daily maintenance
├── configuration/         # Admin settings; management commands (create_admin, contract_diff, …)
├── ai/, privacy/, reports/
├── db/                    # Models and migrations (0001 reads the original schema from db/sql/)
├── contract/              # The API contract (openapi.node.yaml), frozen
├── tests/                 # pytest suite; tests/golden/ fixtures recorded from the Node backend
├── parity/                # HTTP parity suite (Docker) with recorded snapshots
├── deploy/docker/         # Compose stack, Dockerfile, Caddy, backups
├── deploy/linux/          # systemd + nginx installer and updater
└── docs/                  # Deployment guides, coverage notes, decisions
frontend/                  # React app (Vite)
├── src/
│   ├── app/               # Entry point, routes, layouts, global styles
│   ├── features/<name>/   # One folder per area (apply, cases, settings, …) with
│   │                      #   pages/, components/, hooks/, api.js (or api/) and index.js
│   ├── shared/            # api/ (the one backend client, query setup, generated types),
│   │                      #   ui/ primitives, form/, brand/, hooks/, lib/
│   ├── domain/            # Roles, products and pricing, statuses, credit rules, consent wording
│   └── assets/
└── tests/                 # Vitest suites; tests/e2e/ Playwright specs
docs/                      # System walkthrough, business case, sample files
```

Code outside a feature enters it only through its `index.js`, and `shared/` and `domain/` import
no feature. `domain/` is plain JavaScript with relative imports only (no JSX, no `@/` alias),
because the backend's tests run it under Node. Backend calls go only through `shared/api` or a
feature's api module (`api.js` or `api/`); the few raw `fetch` calls elsewhere are listed, with
their reason, in `tests/architecture.test.js`.
`npm test` enforces these rules and the 600-line limit.

Everything in `frontend/src/domain/` (roles, pricing, credit rules, wording) was shared with the
old Node API. Django keeps its own copies, and the backend's golden tests run the frontend's
versions to check that the two still agree: change both.

## Deploying

The site and API run on our own servers, in one of two ways. Both serve the built frontend
and send `/api` to Django (gunicorn), with a Celery worker for background jobs and Celery
beat for the daily maintenance.

- **Docker** (preferred): a `docker compose` stack with Postgres, Redis, Django, the
  worker and beat, Caddy or a Cloudflare Tunnel for HTTPS, nightly backups and optional
  virus scanning. See
  [backend/docs/DEPLOY-DOCKER-DJANGO.md](backend/docs/DEPLOY-DOCKER-DJANGO.md).

  ```bash
  cd backend/deploy/docker && cp .env.example .env    # fill it in
  docker compose up -d --build                         # first install
  ./update.sh --pull                                   # every update after that
  ```

- **Linux** without Docker: one server with nginx, Postgres, Redis and systemd, set up by
  `backend/deploy/linux/install.sh`. See
  [backend/docs/DEPLOY-LINUX-DJANGO.md](backend/docs/DEPLOY-LINUX-DJANGO.md).

After the first install, in the workspace: publish your real terms and privacy notice
(Settings → Terms and privacy), set the loan products, replace the placeholder credit rule
thresholds, and turn on two-step sign-in for admins and officers. Enter the LMS connection
when the LMS team provides it.

Set `LOS_SECRETS_KEY` (for example `openssl rand -base64 32`) and keep it: credentials
can't be saved in Settings without it, and signed offers are only sealed against later
tampering when it is set. `VITE_*` variables are read when the frontend is built, so
changing one needs a rebuild.

**Never set `LOS_DEMO_ENABLED=true` on a deployment with real customer data.** It lets
anyone sign in as any role.

## Limits worth knowing

- Uploads are limited to 4 MB per file. Every upload's contents are checked: only real
  PDFs and photos are accepted, whatever the file is named.
- The default credit rule thresholds, such as debt-to-income above 0.4, are placeholders.
  Replace them with your policy in `/admin/rules`.

## Troubleshooting

| Symptom | Likely cause and fix |
| --- | --- |
| The app isn't at `localhost:5173` | This project uses port **3000** (`frontend/vite.config.js`). |
| Every `/api` request fails in the dev server | Django isn't running on `127.0.0.1:8000`, or `LOS_API_URL` points elsewhere. |
| "Could not send the verification email" | No working SMTP settings. Set `EMAIL_*`, or `LOS_DEV_LOG_CODES=true` locally. |
| Every sign-in fails right after setup | Check Django's terminal: an `LOS_ADMIN_PASSWORD` shorter than 12 characters is ignored, with a warning. |
| "Set up two-step sign-in to continue" | Your role requires it (Settings → Security). Set it up from your profile; an admin can reset it from Team if you lose your phone. |
| AI notes say "unavailable right now" | The model provider is out of credit or overloaded. Checks pause until *Try again*; the application can still be submitted. |
| Emails, AI checks or the LMS hand-off never happen | No Celery worker is running. Start one, or set `CELERY_TASK_ALWAYS_EAGER=1` locally. |
| Django refuses to start: "Set APP_URL…" or "Set DJANGO_SECRET_KEY…" | Production mode needs them. Add them to the environment and restart. |
| "Set LOS_SECRETS_KEY…" when saving the LMS connection | Add `LOS_SECRETS_KEY` to the backend's environment and restart it. |
| ZRA taxpayer lookup returns 502 | Inspect the LOS API response `code`/`message` and server logs. Check ZRA credentials/API key, token response, HTTPS origin, VPN/DNS mapping, outbound access, and lookup permission. The LOS handler received the request but the upstream ZRA operation failed. |
| ZRA lookup returns 429 or applicants cannot retry | The upstream gate spaces ZRA requests by two seconds; the applicant route also allows 5 lookups per source IP per 15 minutes. Check Redis and trusted proxy IP configuration before changing either policy. |
| A case shows "LMS receipt unconfirmed" | The LMS didn't reply. Check the LMS, then use *I've checked the LMS* on the case to record its reference or allow a resend. |
| `makemigrations --check` fails after a model change | Run `.venv/bin/python manage.py makemigrations db` and commit the migration. |
