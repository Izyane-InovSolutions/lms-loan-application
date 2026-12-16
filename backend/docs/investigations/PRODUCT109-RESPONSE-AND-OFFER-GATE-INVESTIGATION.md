# Product109 responses and the pre-approved offer check: investigation

**16 December 2026.** For the system's owner, credit and risk staff, and the engineers making the changes.

**Update, the same day:** the recommended first step (option A) is now written in Node and Django, and awaits
the owner's review. This report describes the code **before** that change. Query 2 in section 10 was updated to
the new rule, for finding offers issued without a usable report. Nothing has been run on production.

Paths are relative to `backend/`, except those starting with `src/`, `api/` or `tests/*.js`, which are
relative to the repository. Line numbers are those of commit `65a248c`.

## 1. Executive summary

> **Can an applicant currently receive or progress towards a pre-approved loan offer when the bureau has
> not returned a usable credit profile? If yes, exactly how does that happen?**

**Yes.** The offer check asks whether the case has *any* saved bureau answer, not whether that answer
contains a credit profile.

1. The bureau answers with only `<responseCode>109</responseCode>`.
2. The system treats that as a valid answer and saves it as the case's credit report.
3. `issue_blocker` (`workflow/case_view.py:72`) looks for a saved report, finds this one and lets the offer go.
4. An officer presses "Issue offer". The case becomes `approved`, and the customer is told their loan has
   been approved. No later step looks at the bureau again.

I reproduced this by running the real code against a stand-in bureau on this machine (section 7).

| Question | Answer |
|---|---|
| Does only 109 open the check? | No. Any answer with a code and no profile opens it, as does a report about another person, a report that names nobody, sample data and a report of any age. |
| Are good reports destroyed? | No. Each answer is a new row and older rows are never changed. But every reader uses the newest row, so an answer with no profile **hides** an earlier good report. |
| Can that undo a credit decision? | Yes, if the lender's rules decline on a low bureau score. A score of 385 blocked the offer; a later 109-only answer removed the score, and the offer opened. |
| Do failed requests open the check? | No. Faults, refused sign-ins, time-outs, unreadable answers and empty answers are never saved. |
| Is production affected? | **Possibly, today.** Production runs the Node system from `main`, whose offer check has the same rule. Whether the live site uses the real bureau and pre-approved products is not known here. |
| What does 109 mean? | Not confirmed. Nothing in this report depends on its meaning. |

**Recommended first step:** make the offer check require a usable latest report (option A, section 11), in
Node as well as Django. It covers reports already saved and needs no database change.

## 2. Repository state and protected changes

| Item | Before the investigation | After |
|---|---|---|
| Branch | `feat/django-backend` | same |
| Commit, local and origin | `65a248cb1373bb961cf19c4652b363c354e1166a` | same |
| Uncommitted change | `backend/ai/engine.py`, 25 added lines, someone else's unfinished work | untouched: SHA-256 begins `ffcc1016` before and after |
| Staged files | none | none |
| Untracked files | none | this file |
| Stashes | two old ones (`feat/crb`, `enhanced-ui`) | untouched |

- No live bureau request was made.
- The only database read was the isolated local test database. PostgreSQL itself held the session read-only.
- Only this repository is covered. The ABSA system's handling of these answers is outside this report.

## 3. Product109 request flow

| Step | What happens | Where |
|---|---|---|
| 1. Trigger, automatic | On submission, a background task runs pre-screening, then the bureau check, then pre-approval | `applications/tasks.py:40-42` |
| 1. Trigger, by staff | `POST /applications/{id}/crb`, permission `cases.work`, by the person holding the case or an administrator | `workflow/case_routes.py:163-172` |
| 1. Trigger, by the page | Opening a case asks the bureau by itself if the newest saved answer is over 24 hours old or there is none | `src/admin/case/CasePage.jsx:232-239` |
| 2. Provider | From Settings, or the `CRB_*` environment variables: `product109`, `demo` (sample data) or `none` | `staff/integrations.py:260-263`, `applications/crb_provider.py:293-305` |
| 3. May we ask? | The applicant must hold an NRC and have a granted `crb` or `crb_notice` consent | `applications/credit_pull.py:43-47` |
| 4. Identity | NRC, first and other names, surname. Refused if one is missing or the NRC is badly formed | `applications/crb_provider.py:68-84` |
| 5. One at a time | A Redis lock for each case, 180 seconds | `applications/credit_pull.py:52-54` |
| 6. Sign-in | HTTP Basic for the connection. A separate username, password, subscriber code and infinity code go inside the message | `applications/crb_provider.py:178-179`, `:208` |
| 7. Operation | `getProduct109`, looked up in the bureau's WSDL; arguments in the WSDL's order | `applications/crb_provider.py:30`, `:198-214` |
| 8. Retries | Loading the WSDL is tried up to 3 times. **The enquiry itself is never retried** | `applications/crb_provider.py:184-195`, `:263` |
| 9. Failure | Timeline event, audit entry `application.crb_failed`, error report. No row is saved | `applications/credit_pull.py:57-62` |
| 10. Answer | New row in `crb_reports`, timeline event, audit entry `application.crb_checked`, pre-screening runs again | `applications/credit_pull.py:68-73` |

## 4. SOAP response parsing and classification

1. The answer is turned into a dictionary that keeps only the fields actually sent
   (`applications/crb_provider.py:217-244`).
2. **The only check on its content** is that it isn't empty (`applications/crb_provider.py:271`). A
   dictionary holding just `responseCode` isn't empty, so it passes.
3. `normalize_report` keeps 12 sections and fills the missing ones with empty values
   (`applications/crb_normalize.py:61-67`). Nine other lists in the bureau's schema are dropped, including
   fraud, collateral and guarantor lists.
4. `build_stored_report` builds what is saved (`applications/crb_normalize.py:124-144`). `found` is true if
   there is a profile, a score or an account, whatever the code says (`:133`).
5. `outcome_of` names the answer when it is *read* (`applications/crb_outcome.py:16-25`). It isn't saved.

### What `responseCode` does

| Question | Answer |
|---|---|
| Is it read from the answer? | Yes, `applications/crb_normalize.py:126` |
| Is it saved? | Yes, in the report's JSON (`:139`). It has no column of its own |
| Does it affect success or failure, or `found`? | No |
| Does it affect `outcome`? | Only when there is no profile: it separates `unconfirmed` from `empty` |
| Does it affect pre-screening, the offer or an approval? | No. Nothing there reads it |
| Is it in the audit entry? | No (`applications/credit_pull.py:71-72`). It does appear in the timeline text |

### What each kind of answer does

Each row was run through the real client, saving code, pre-screening and offer check.

| The bureau's answer | Saved | `outcome` | `found` shown by the endpoint | Offer check |
|---|---|---|---|---|
| Only `responseCode` 109 | Yes | `unconfirmed` | `null` | **Opens** |
| Only `responseCode` 200, or an unknown code | Yes | `unconfirmed` | `null` | **Opens** |
| No profile and no code, for example only a header | Yes | `empty` | `null` | **Opens** |
| Full profile with 109, with an unknown code, or with no code | Yes | `report` | `true` | Opens, correctly |
| A score, but nobody named | Yes | `incomplete` | `true` | **Opens** |
| A profile whose fields are all empty | Yes | `incomplete` | `true` | **Opens** |
| A profile with a different NRC | Yes | `identity_mismatch` | `true` | **Opens** |
| Sample data (`demo`) | Yes | `report` | `true` | **Opens** |
| Empty answer (`<return/>`, or nothing) | No | error `crb_malformed_response` | | Stays closed |
| Not XML, or a field that isn't in the WSDL | No | error `crb_malformed_response` | | Stays closed |
| SOAP fault | No | error `crb_fault` | | Stays closed |
| HTTP 401 or 403 | No | error `crb_auth_failed` | | Stays closed |

"Stays closed" is for a case with no earlier saved answer. If one exists, the check opens on that.

## 5. Exact behaviour for the 109-only response

```xml
<return><responseCode>109</responseCode></return>
```

| Question | Answer |
|---|---|
| Is the request successful? | Yes. Staff get HTTP 200 |
| Is the response valid? | Yes, as the code sees it: it isn't empty |
| Is a record created or updated? | Created, always as a new row |
| Can it overwrite a saved report? | Not in the database. It does become the newest report, which is the one every reader uses |
| Stored `found` | `false` |
| `found` from the endpoint | `null`, with `outcome: unconfirmed` |
| Is it treated as a completed check? | **Yes**, by the offer check and by the audit trail (`application.crb_checked`) |
| Can it be read later? | Yes, with `GET /applications/{id}/crb` and on the case page |
| Is the raw answer kept? | No. The code and 12 empty sections are kept; the XML isn't |

**What is saved says more than the bureau did.** The stored text is "No record at the bureau" and "The
bureau returned no credit report for this NRC" (`applications/crb_normalize.py:137-138`). The case page
shows both (`src/admin/case/CasePanels.jsx:613-614`). An officer could read that as a clean history. The
newer endpoint says `unconfirmed`, but the case page doesn't use that endpoint.

**Saved debts are zero, not unknown.** Commitments, outstanding balance and arrears are all 0. The endpoint
also shows zeros, next to `outcome: unconfirmed`. The case page hides the figures when there is no profile.

## 6. Report persistence and overwrite behaviour

- **Rows are only added.** The one statement that writes to `crb_reports` is an `INSERT`
  (`applications/credit_pull.py:69`). A report goes only when its whole application is deleted (privacy
  erasure, retention, demo clearing, data wipe).
- **The newest row decides.** Pre-screening (`applications/prescreen.py:27`) and the endpoint
  (`applications/credit_report.py:203`) read only that. The case view sends full details for the newest
  report only (`applications/cases.py:44-47`), so an earlier good report loses its details on the page.
- **A failed request changes nothing.** The earlier good report stays the newest.
- **The pre-screening result is overwritten.** There is one row for each case
  (`applications/prescreen.py:62-66`).
- **Hiding can happen without a decision.** Opening a case whose report is over 24 hours old makes a new
  enquiry (section 3). If that answer has no profile, it hides the good one.
- **Reports aren't shared between applications.** Within one case, the same report serves every decision.

### Locking and concurrency

| Point | Effect |
|---|---|
| Saving the row and its event is one transaction; pre-screening runs after it | If pre-screening fails, the new answer stays with the old pre-screening result |
| On the automatic path, only bureau errors are caught (`applications/credit_pull.py:85`) | Any other error stops the task before `enter_pre_approval`, and the case stays held at the `prescreen` stage |
| A new report doesn't change the case's `version` | The "someone else has updated this case" check doesn't notice it. An officer can issue an offer from a page showing an older report |
| The lock is released before the row is saved, and without checking who holds it (`applications/credit_pull.py:64`) | Two enquiries close together are unlikely to clash, but it isn't ruled out |

These four come from reading the code. I didn't reproduce them.

## 7. Pre-approved offer eligibility execution trace

### What the check looks at

`issue_blocker` (`workflow/case_view.py:52-74`) is the only place that decides. It refuses the offer if:

| Condition | Line |
|---|---|
| The case isn't at stage `issue`, status `submitted`, in the start state | 55-60 |
| The workflow has no offer to send | 61 |
| The same person brought the case in | 63 |
| Pre-screening hasn't run, or it recommends a decline. "Refer to an officer" doesn't block | 65-69 |
| A bureau is connected, the applicant holds an NRC and consented, **and no `crb_reports` row exists** | 70-73 |

The last query is `SELECT id FROM crb_reports WHERE application_id=%s LIMIT 1`. It doesn't read `found`,
`responseCode`, `outcome`, the score, the NRC, `sample` or the date, and it doesn't ask for the newest row.

### The 109-only answer, from submission to payout

| # | What happens | Where |
|---|---|---|
| 1 | The application is saved at stage `prescreen`. By default the applicant is shown a notice, which counts as consent | `applications/submission.py:197`, `:203`, `:210-211` |
| 2 | Pre-screening runs with no score | `applications/tasks.py:40` |
| 3 | The bureau answers with only 109. The answer passes the "not empty" check | `applications/crb_provider.py:271` |
| 4 | A row is saved with `found: false`, no score and zero debts | `applications/credit_pull.py:69` |
| 5 | The check is audited as `application.crb_checked` | `applications/credit_pull.py:71` |
| 6 | Pre-screening runs again. The score rule is "not evaluated", so it doesn't count | `applications/policy.py:61` |
| 7 | The case goes to the partner. The bureau's answer isn't looked at | `applications/preapproval.py:69-102` |
| 8 | The partner confirms employment; the stage becomes `issue`. Staff are told "Issue the offer" | `applications/preapproval.py:338`, `:348` |
| 9 | `issue_blocker` finds the row and returns nothing, so the page enables "Issue offer" | `workflow/case_view.py:72`, `:141`, `src/admin/case/PreApprovalPanel.jsx:76` |
| 10 | An officer holding the case, with `offers.issue`, issues it. The check runs again and passes | `workflow/utility_actions.py:29-34` |
| 11 | The decision "approve" is recorded; the case becomes `approved` with an expiry date | `workflow/utility_actions.py:45-49` |
| 12 | Offer documents are made. The customer is told "Your loan has been approved" | `workflow/action_routes.py:84-90` |
| 13 | The customer accepts, the loan goes to the LMS, and it can be paid out. None of these steps reads the bureau report | `workflow/customer_routes.py:64-97`, `workflow/action_routes.py:26-33` |

Run against the stand-in bureau, the same case gave:

```text
before any answer   The credit report isn't in yet: run the credit check first.
after 109 only      no blocker
issue_offer         state approved, stage issued, customer told "Your loan has been approved"
```

**A second way in.** If the automatic check fails, the offer is correctly closed. An administrator, or the
officer holding the case, then only has to *open* the case. The page asks the bureau again, and a 109-only
answer opens the offer.

### Ways past the check with no bureau answer at all

- No bureau is connected, or it is switched off later.
- The applicant holds a passport.
- There is no consent on file. This includes every application submitted while no bureau was connected,
  because consent is only recorded when one is (`applications/submission.py:210`).

### Permissions and other routes

- `offers.issue` belongs to administrators, sales managers and loan officers by default
  (`core/roles.py:33`, `:64`).
- The ordinary `approve` action never consults the bureau (`workflow/graph_actions.py:41-75`). "Credit
  bureau reviewed" is a tick that is optional by default (`src/config/stages.js:26`). The committed
  proposal, [OFFER-CREDIT-CHECK.md](../proposals/OFFER-CREDIT-CHECK.md), covers that route.

## 8. Potential impact on pre-screening and loan decisions

**Most serious: an offer to someone whose debts nobody has seen.** If the bureau account is what stops
profiles coming back, this could affect every pre-approved applicant until it is fixed, not just one.

**Next: a credit rule can be undone by a later answer.** I ran a score of 385 and then a 109-only answer:

| Lender's rule for a score below 500 | After the real report | After the 109-only answer |
|---|---|---|
| Decline | Pre-screening "decline"; offer **blocked** | Pre-screening "pass"; offer **open** |
| Refer | Pre-screening "refer"; offer open | Pre-screening "pass"; offer open |

The default score rule is switched off and only refers. The first row therefore needs a lender that has
switched it on and set it to decline.

| Area | Effect of an answer with no profile |
|---|---|
| Credit score | Becomes "unknown". A rule on it stops counting, and its note says "No credit bureau report has been pulled yet" (`applications/fact_reasons.py:96`), which is wrong |
| Affordability | None. It uses the applicant's pay and stated debts, never the bureau's (`applications/facts.py:105`, `src/admin/case/PrescreenStats.jsx:115-122`). So undeclared debts aren't caught there either |
| Looking debt-free | The stored and returned totals are 0. The page hides them but says "No record at the bureau" |
| Automatic decline | Off by default. If on, losing the score could stop a decline. It never reverses one already made |
| Cases with an offer | Nothing changes. Opening one can still replace its newest report |
| Cost | While no profile comes back, the page asks again at each opening after 24 hours. Whether that is billed isn't known |

## 9. Existing test coverage and gaps

"Django" is `tests/`, "parity" is `parity/tests/`, "Node" is `tests/*.js` at the repository root.

| Scenario | Covered? | Where, or what is missing |
|---|---|---|
| Valid profile with `responseCode: 109` | Partly | Reading a saved one: `test_credit_report.py:393-396`. Not through the bureau client |
| Only `responseCode: 109` | Partly | Parsing `test_crb_soap.py:132`; reading and saving `test_credit_report.py:387-389`, `:445-451`. **Not the offer** |
| No profile returned | Partly | `test_crb_soap.py:133-134`, `test_credit_report.py:376-382`, Node `crb.test.js:425`. Not the offer |
| `found: null`, `unconfirmed` | Partly | At the endpoint only |
| Unknown codes | Partly | `test_crb_soap.py:134`, `test_credit_report.py:376`, `:393`. Not the offer |
| Malformed or incomplete answers | Partly | `test_crb_soap.py:117`, `:131`, `:143-146`, `test_credit_report.py:399`. Not the offer |
| Failed requests | Yes | `test_credit_report.py:434-442`, `test_crb_soap.py:117-122`, `:149-152`, Node `crb.test.js:507-562` |
| A valid report survives a failed refresh | **No** | The failure tests start with no saved report |
| A valid report followed by an answer with no profile | **No** | Nor its effect on the score, pre-screening or the offer |
| No offer on an unconfirmed answer | **No** | |
| No offer on an empty report | **No** | |
| Stale reports | **No** | There is no rule to test |
| Sample data refused in production | **No** | Nothing refuses it |
| A successful enquiry told apart from a returned profile | Partly | At the endpoint. Not in the audit trail, pre-screening or the offer |

Two wider gaps:

- **The offer check's bureau condition has no test.** Its message, "The credit report isn't in yet", and the
  "recommend a decline" refusal appear in no Django, parity or Node test.
- **The tests that issue an offer pass because of sample data.** Parity runs with `CRB_PROVIDER=demo`
  (`parity/node.env:39`), as do Node's tests (`vitest.config.js:18`). A sample row opens the check in
  `test_case_pre_approval.py:68-96`.

Also untested: a report about another person at the offer check, the bureau switched off after submission,
and an offer issued from a page showing an older report.

In this phase I ran `test_crb_soap.py` and `test_crb_compat.py`: 23 passed. Neither needs a database. I
didn't run the tests that do.

## 10. Potentially affected records and investigation limitations

### What the local database shows

It is the isolated test database, filled with sample data. It says nothing about production.

| Count | Value |
|---|---|
| Applications, all marked as demo data | 60 |
| Cases on the pre-approved route | 0 |
| Saved bureau reports | 2, on one demo case |
| …of which contain a profile | 2, both about the bureau's test person, `responseCode` 200 |
| …of which have only a code, are empty or are sample reports | 0 |
| Bureau audit entries, bureau events, bureau error reports | 0 |

Those two reports weren't produced by a bureau check: a check would have left an audit entry and an event.
They look like test data put in by hand. So "provider `product109`, code 200" doesn't prove that a report
came from the bureau.

### What saved records can and can't tell apart

| Kind | Can it be recognised? |
|---|---|
| Sample report | Yes: `sample` is true |
| About the bureau's test person | Yes: `testIdentity` is present |
| Valid profile | Yes: `found` is true, an NRC is reported and it matches |
| About someone else, or nobody named | Yes: `identity.mismatch`, or no `reportedNrc` |
| No profile, with or without a code | Yes: `found` is false |
| Only a code, or a code with lists the system drops | **No.** Both look the same, because those lists and the raw XML aren't kept |
| Failed request | Not in `crb_reports`. Count `application.crb_failed` in the audit trail |
| **Why** there was no profile | **No.** The code's meaning isn't confirmed, so 109 rows must not be treated as one group |

Rows with no profile and none of the 12 sections also share one `fingerprint`, whatever their code. The
timeline can therefore say "unchanged since the previous report" when the code did change.

### Counting production safely

Someone authorised would run these on the production database, in a read-only session
(`SET default_transaction_read_only = on;`). They return counts only. I checked that they run on the local
database, and that query 2 sorts 33 made-up cases as the new rule does. To list the offers behind a count,
replace query 2's last `SELECT` with `SELECT id, reference, status, at, report_id FROM checked` and the same
conditions, and keep the result where case files are kept.

Query 2 compares with the application as it is **now**: an NRC corrected after the offer shows as
`identity_mismatch`. Nothing here changes or withdraws an offer. What to do about any that are found is a
separate decision.

```sql
-- 1. Saved answers by kind.
SELECT CASE WHEN (report->>'sample')::boolean IS TRUE THEN 'sample'
            WHEN report ? 'testIdentity' THEN 'bureau test person'
            WHEN report->>'found' = 'false' AND report->>'responseCode' IS NULL THEN 'no profile, no code'
            WHEN report->>'found' = 'false' THEN 'no profile, code ' || (report->>'responseCode')
            WHEN (report->'identity'->>'mismatch')::boolean IS TRUE THEN 'another person'
            WHEN report->'identity'->>'reportedNrc' IS NULL THEN 'does not say whose'
            ELSE 'profile' END AS kind,
       count(*) AS reports, count(DISTINCT application_id) AS cases, min(created_at)::date AS first, max(created_at)::date AS last
FROM crb_reports GROUP BY 1 ORDER BY 2 DESC;

-- 2. Pre-approved offers already issued, by whether the newest report at that moment would be usable today.
--    'sample' covers sample data and the bureau's test person.
WITH offers AS (
  SELECT id, reference, status, loan_type,
         CASE WHEN loan_type = 'personal' THEN data->'employmentInfo'->>'nationality' ELSE data->'directorInfo'->>'applicantNationality' END AS nationality,
         data->'personalInfo' AS p, data->'directorInfo' AS d,
         COALESCE((pre_approval->'issued'->>'at')::timestamptz, decided_at) AS at
  FROM applications
  WHERE pre_approval->>'stage' = 'issued'
     OR (pre_approval->>'stage' IN ('prescreen', 'partner', 'issue') AND approved_amount IS NOT NULL)
), checked AS (
  SELECT o.id, o.reference, o.status, o.at, n.id AS report_id, n.provider, n.report AS r,
         regexp_replace(COALESCE(CASE WHEN o.loan_type = 'personal' THEN o.p->>'nrc' ELSE o.d->>'applicantNrc' END, ''), '\D', '', 'g') AS nrc,
         COALESCE(CASE WHEN o.loan_type = 'personal' THEN o.p->>'firstName' ELSE o.d->>'applicantFirstName' END, '') AS first_name,
         COALESCE(CASE WHEN o.loan_type = 'personal' THEN o.p->>'surname' ELSE o.d->>'applicantLastName' END, '') AS surname,
         COALESCE(NULLIF(o.nationality, ''), 'Zambia') <> 'Zambia' AS passport_holder
  FROM offers o LEFT JOIN LATERAL (
    SELECT id, provider, report FROM crb_reports c WHERE c.application_id = o.id AND c.created_at <= o.at ORDER BY c.created_at DESC LIMIT 1
  ) n ON true
)
SELECT CASE
    WHEN passport_holder OR length(nrc) <> 9 OR first_name = '' OR surname = '' THEN 'applicant_unverified'
    WHEN report_id IS NULL THEN 'no_report'
    WHEN provider = 'demo' OR r->>'sample' = 'true' OR r ? 'testIdentity' THEN 'sample'
    WHEN r->>'found' IS DISTINCT FROM 'true' THEN 'no_profile'
    WHEN r->'identity'->>'mismatch' = 'true' OR regexp_replace(r->'identity'->>'reportedNrc', '\D', '', 'g') <> nrc THEN 'identity_mismatch'
    WHEN COALESCE(r->'identity'->>'reportedNrc', '') = '' OR COALESCE(r->'identity'->>'reportedName', '') = ''
      OR NOT jsonb_path_exists(jsonb_build_array(r->'reportData'->'scoreOutput', r->'reportData'->'accountList', r->'reportData'->'summary'),
                               'strict $.** ? (@.type() == "number" || @.type() == "string" && @ != "")') THEN 'incomplete'
    ELSE 'usable' END AS report_at_issue,
  status, count(*) AS offers, min(at)::date AS first, max(at)::date AS last
FROM checked GROUP BY 1, 2 ORDER BY 3 DESC;

-- 3. Cases where an answer with no profile now hides an earlier one that had a profile.
WITH ranked AS (SELECT application_id, report->>'found' AS found,
                       row_number() OVER (PARTITION BY application_id ORDER BY created_at DESC) AS n FROM crb_reports)
SELECT count(*) AS cases FROM (SELECT application_id FROM ranked GROUP BY 1
  HAVING bool_or(n = 1 AND found = 'false') AND bool_or(n > 1 AND found = 'true')) hidden;
```

**Don't use the sanitised rehearsal copy for this.** `deploy/rehearsal/sanitize.sql:90` replaces every saved
report with `{}`, so the answer is lost.

### Limitations

- Production's data, settings and logs weren't available. Nothing here says whether anyone was affected.
- The end-to-end run used the real Django code with an in-memory substitute for the database. The Node
  findings come from reading its code.
- Only one live answer exists, from 15 December 2026, about the bureau's own test person.

## 11. Immediate containment options

None of these is implemented.

| | A. Offer check | B. Report wording and state | C. Saving | D. All three |
|---|---|---|---|---|
| **What changes** | `issue_blocker` reads the newest answer and needs a usable report about the applicant | Say "no profile returned" instead of "No record at the bureau"; put the outcome in the audit entry and on the case page | An answer with no profile is kept as an attempt, but readers use the latest usable report | A, then B, then C |
| **What it protects** | The offer, including for answers already saved | Staff from reading an unexplained answer as a clean record | A good report, its score and the pre-screening result | Everything listed |
| **What it doesn't** | The ordinary approval route; the hidden good report | The offer | The offer, for answers already saved | The ordinary route |
| **Could it hold up a legitimate application?** | **Yes.** Anyone with no usable profile goes to full review instead. That is everyone, while the bureau returns none | No | Not by itself | As A |
| **Business approval?** | Yes: what counts as usable, and that full review is the way out | Wording only | Yes: whether an older report may be relied on after an empty refresh, and for how long | Yes |
| **Independent?** | Yes | Yes | Yes, but weak alone | |
| **Reports already saved** | Work as they are: the outcome is worked out when read | Read the same way. Stored text stays, so the page should use the outcome | Work as they are | Work as they are |
| **Effort and risk** | Small: one check, no database change | Small; Node comparison tests would need updating | Larger: several readers, and the contract if the endpoint changes | |

Notes on A:

- The narrowest version refuses only answers with no profile. It is the closest to what the check already
  says, "The credit report isn't in yet". Refusing other people's reports and unnamed ones is a small
  addition, and both are already recognised.
- "Full review" already exists, as the "Send to full review" button. Until the ordinary route also asks
  about the bureau, full review relies on the officer noticing.
- Sample data should keep passing outside production, or the existing tests and demos stop working.

### Interim steps that need no code change

These still need the owner's approval, because they change how production behaves.

| Step | Effect | Cost |
|---|---|---|
| Tell officers not to issue an offer unless the credit panel shows a real report with accounts or a score | Immediate | Relies on people |
| Remove `offers.issue` from the roles that have it | Stops pre-approved offers. Administrators keep the permission | Also stops legitimate ones |
| Publish a credit rule "bureau score is unknown: decline" | Closed the check for the 109-only answer when I ran it. "Refer" did not | Also stops people with a profile but no score, passport holders and anyone without consent. **Never with automatic decline on:** the rules run before the bureau is asked, so every new application would be declined |

## 12. Required bureau clarifications

Put these to TransUnion Zambia. Don't send any credential with them.

| # | Question | Why it matters |
|---|---|---|
| 1 | What does `responseCode` 109 mean in the Zambian Product109 service? | It decides whether people or the connection are the problem |
| 2 | Is it an account lock, a sign-in problem, a service failure or something else? | Who has to act |
| 3 | Is the account our Django system uses locked, expired or limited? | If so, every check fails the same way until it is fixed |
| 4 | Does ABSA's system use the same account and sign-in details? | If so, both are affected together. ABSA's team can also answer this |
| 5 | Which code means "confirmed: no record of this person"? | Without it, no answer may be called "no record" |
| 6 | What does a successful Product109 answer contain, and which code does it carry? | So that success can be checked instead of guessed |
| 7 | Is a full profile always returned when a credit history exists? | Whether a missing profile can ever be read as "nothing there" |
| 8 | Is an enquiry billed when no profile is returned? | The case page repeats enquiries |
| 9 | Is there a full list of response codes for Zambia, and can one come with a partial profile? | Covers the codes not seen yet |

## 13. Recommended remediation sequence

1. **Find out if production is exposed** (owner). Does the live site use the real bureau, and is any product
   pre-approved? If both, run the counts in section 10 and choose an interim step from section 11.
2. **Send the bureau questions** (owner). The steps below don't have to wait for the answers.
3. **Option A** in Node and Django together, with tests for every row of the table in section 4. Node is what
   production runs, so changing only Django protects nobody today.
4. **Option B.** Correct the wording, and record the outcome in the audit trail.
5. **Option C**, once credit policy has decided on older reports.
6. **The ordinary approval route and the remaining decisions** in
   [OFFER-CREDIT-CHECK.md](../proposals/OFFER-CREDIT-CHECK.md).
7. **Classification**, only when the bureau has answered in writing. Until then `NO_RECORD_CODES` stays
   empty and 109 isn't added to it.

### Decisions needed from the business

| Decision | Needed for |
|---|---|
| Must a pre-approved offer have a usable, latest report about the applicant? | A |
| Is full review the right route for someone with no usable report, and what must the reviewer do? | A |
| May an older good report be used after an empty refresh, and for how many days? | C |
| What happens when the bureau confirms that it has no record? | Later classification |
| Should no consent, or no connected bureau, still skip the check? | Later |
| Should sample data count in production? | A, or later |
| Should offers already issued without a usable report be reviewed? | After the counts |

## 14. Files and methods involved

| File | Method and lines | Role today | Change under |
|---|---|---|---|
| `workflow/case_view.py` | `issue_blocker` 52-74 | Decides whether the offer may go | A |
| `workflow/utility_actions.py` | `issue_offer` 29-55 | Issues the offer | none; it uses `issue_blocker` |
| `applications/crb_outcome.py` | `outcome_of` 16-25, `found_of` 28-31 | Names an answer when read | A: shared "is it usable" test |
| `applications/credit_pull.py` | `pull_credit_report` 39-74, `event_message` 22-36 | Asks, saves, audits | B, C |
| `applications/crb_normalize.py` | `build_stored_report` 124-144 | Builds what is saved | B |
| `applications/prescreen.py` | `load_fact_inputs` 23-27, `run_prescreen` 30-76 | Takes the newest score | C |
| `applications/fact_reasons.py` | 95-96 | Explains a missing score | B |
| `applications/cases.py` | `crb_report_for` 44-48, `load_case` 51-68 | Sends reports to the case page | B, C |
| `applications/credit_report.py` | `get_credit_report` 200-207 | Returns the newest report | C |
| `applications/crb_provider.py` | `fetch_report` 256-276 | Accepts any answer that isn't empty | none needed for A or B |
| `api/_lib/workflow.js` | `issueBlocker` 625-648 | Same check in Node, **live on `main`** | A |
| `api/_lib/crb/pull.js`, `api/_lib/crb/normalize.js`, `api/_lib/prescreen/run.js` | 109; 174-199; 26 | Same saving and reading in Node | B, C |
| `src/admin/case/CasePage.jsx`, `CasePanels.jsx`, `PrescreenStats.jsx` | 232-239; 590-648; 134-189 | Automatic enquiry; what staff read | B, and the 24-hour enquiry |
| `contract/openapi.django.yaml` | `GET /applications/{id}/crb` | Describes the endpoint | only if C changes it |

Tests to extend: `tests/test_credit_report.py`, `tests/test_submission_services.py`,
`parity/tests/test_case_pre_approval.py`, `tests/crb.test.js`, `tests/preApproval.test.js`.

## 15. Confirmed facts, likely explanations and unknowns

### Confirmed

| Fact | How |
|---|---|
| A 109-only answer is saved as a report and opens the pre-approved offer | Run end to end on the real Django code |
| So does any answer with a code and no profile, another person's report, an unnamed one and sample data | Same run |
| Failed, unreadable and empty answers aren't saved | Same run |
| Earlier reports aren't altered; the newest one hides them | Same run, and the only write is an `INSERT` |
| A later 109-only answer can turn a score-based decline into a pass | Same run, with the score rule set to decline |
| `responseCode` affects no decision | Every use of it in the code |
| Node has the same offer check, and it is on `main`, which production deploys | Code on `origin/main`, `HANDOFF.md`, `docs/DEPLOY-CUTOVER.md` §0 |
| In the bureau's published schema every field of a Product109 answer is optional, including `responseCode` | Saved copy of the schema |
| The one live answer, about the bureau's test person, held only `responseCode` 109 | Record of the request of 15 December 2026 |

### Likely, not confirmed

| Explanation | Why it seems likely | What would settle it |
|---|---|---|
| `responseCode` is a status, not the product's number | Other answer types in the schema that have no product number also carry it. A comment in Node's code calls it "the bureau's own status for the enquiry" | Question 1 |
| The missing profile is about the account or the request, not the test person | ABSA's system holds a full printed profile for that same test person | Questions 2-4 |
| The two local reports were put in by hand | No audit entry or event goes with them | Whoever set up that database |

An unofficial client library for the *Kenyan* service lists 109 as "Account locked". It is one source, for
another country's service. It is a reason to ask question 2, not evidence of the meaning in Zambia.

### Unknown

- What 109 means in Zambia.
- Whether our account works, and whether ABSA's is the same one.
- Whether any real applicant has received such an answer, or an offer after one.
- Whether the live site uses the real bureau, has a pre-approved product, or has the score rule on.
- Whether enquiries that return no profile are billed.
