# Node: no demo sign-in on a deployment, and no guessed environment (proposed)

**Status: PROPOSED on 15 December 2026. Not approved, not applied, not deployed.** No Node file has
been changed. The diff is in `node-fail-closed.patch`. It was tried in a scratch copy of this branch
only. Django already behaves this way (fix #19 in [coverage/README.md](../coverage/README.md)).

This page has two parts: how to find out whether the live site is affected, without touching it,
and the change to approve.

## The problem

Demo sign-in signs anyone in, without a password, as any role, administrator included. Node decides
whether to offer it in `demoEnabled()` (`api/_handlers/auth.js`):

| `NODE_ENV` | `VERCEL` | `LOS_DEMO_ENABLED` | Demo sign-in |
|---|---|---|---|
| `production` | any | unset or `false` | off |
| `production` | any | `true` | **on** |
| missing, empty, or misspelt (`prod`, `Production`, `staging`) | unset | unset | **on** |
| anything | set | unset or `false` | off |
| anything | set | `true` | **on** |

So there are two ways to open a live site by accident: one variable set to `true`, or, on a Linux or
Docker server, `NODE_ENV` missing or misspelt.

A missing `NODE_ENV` also does this on a Linux or Docker server:

- secrets in the database are encrypted with the fixed development key, if `LOS_SECRETS_KEY` is unset;
- the data wipe and retention settings are shown to administrators;
- session cookies are sent without `Secure`;
- sign-in codes can be printed to the log (`LOS_DEV_LOG_CODES=true`);
- the daily job runs for anyone when `CRON_SECRET` is unset;
- password links can be built from the address the caller claims, if `APP_URL` is unset.

Switching demo sign-in off doesn't end the sessions it made. They last up to 12 hours.

## Checking a live server safely

Nobody has checked the live site as part of this work. These steps only read. **Never use
`POST /api/v1/auth/demo` as the check, and don't press a sample role on the sign-in page.** If demo
sign-in is on, either one creates an administrator session, a user and an audit entry on the live site.

### 1. From outside: what each address says now

Anyone can do this. It is the request every visitor's sign-in page makes. Send no cookie:

```bash
date -u; curl -sS -i https://<host>/api/v1/auth/me
```

Do it for every address that reaches Node: the public domain, the project's `vercel.app` address, any
preview that opens without a Vercel login, and each Linux or Docker server.

| `demoEnabled` | `features` | Meaning |
|---|---|---|
| `false` | any | Demo sign-in is off at this address now. |
| `true` | both `false` | It is on because `LOS_DEMO_ENABLED=true`. |
| `true` | both `true` | It is on, most likely because `NODE_ENV` is missing or misspelt. |

Ask Node itself. Once Django serves `/api/v1/auth`, the same address always answers `false`, whatever
Node would say.

The request changes nothing. On a local stack, three of them left every Postgres row and Redis key
identical. One demo sign-in, as a control, changed five rows. The host's own access log will show it.

### 2. From inside: why, and for how long

The owner, or someone with their access, reads the following. None of the commands prints a secret.

- **Vercel:** Project → Settings → Environment Variables. Is `LOS_DEMO_ENABLED` listed, with what
  value, for which environments (Production, Preview), and when was it last changed? Compare that
  with the creation time of the live deployment: a changed variable applies only to deployments
  made after it.
- **Linux:** the file, and what the running process was started with:
  ```bash
  sudo grep -E '^(NODE_ENV|LOS_DEMO_ENABLED)=' /etc/los.env
  sudo cat "/proc/$(systemctl show -p MainPID --value los)/environ" | tr '\0' '\n' | grep -E '^(NODE_ENV|LOS_DEMO_ENABLED)='
  ```
- **Docker:** from `deploy/docker`:
  ```bash
  docker compose exec -T app node -p "[process.env.NODE_ENV, process.env.LOS_DEMO_ENABLED]"
  ```

### 3. From the database: was it ever used

Counts only, in a transaction that can't write:

```sql
begin transaction read only;
select count(*) as sample_users, count(*) filter (where password_hash is not null) as with_password
  from users where is_demo;
select count(*) as live_sample_sessions, max(s.last_seen_at) as last_seen
  from sessions s join users u on u.id = s.user_id where u.is_demo and s.expires_at > now();
select count(*) as demo_sign_ins, min(at) as first, max(at) as last
  from audit_log where action = 'auth.demo_login';
select action, count(*) from audit_log a join users u on u.id = a.actor_id
  where u.is_demo group by action order by 2 desc;
rollback;
```

The last query shows what sample users changed. Anything besides `auth.demo_login`, an invited user
or a changed setting above all, needs a person to review it.

### What settles it

| To state that | You need |
|---|---|
| Demo sign-in is **on** | One address answering `demoEnabled: true`. |
| Demo sign-in is **off** | Every address answering `false`, and step 2 showing no `LOS_DEMO_ENABLED=true` in any environment, with `NODE_ENV=production` on Linux and Docker. |
| It was **never used** | No `demo_sign_ins`, no sample users, and an audit log that hasn't been wiped. |

Keep with the cut-over record: each address, the UTC time, the full response, the deployment's id or
commit, the values from step 2 and the counts from step 3.

If it's on, the remedy changes production, so it needs the owner's approval: remove
`LOS_DEMO_ENABLED` (or set `NODE_ENV=production`), redeploy or restart, end the sample users'
sessions, and review the last query of step 3.

## The proposed change

- **`api/_lib/runtime.js`:** `isDeployed()` is true unless `NODE_ENV` is exactly `development` or
  `test`. It stays true on Vercel. Every fallback that asks it then fails closed.
- **`api/_handlers/auth.js`:** `demoEnabled()` is false on any deployment, whatever the flag says.
- **`api/_lib/auth/sessions.js`:** a sample user's session is ended on a deployment. The `Secure`
  cookie default follows `isDeployed()`.
- **`api/_lib/http.js`, `api/_lib/crb/product109.js`:** the password-link and bureau test-identity
  checks follow `isDeployed()` instead of reading `NODE_ENV` themselves.
- **`server.js`:** refuses to start unless `NODE_ENV` is `production`, `test` or `development`.
- **`tests/environment.test.js`:** 4 new tests for the rules above.

The Node unit suite with the change, in the scratch copy: 592 passed, the
588 existing tests and the 4 new ones.

To apply it after approval: `git apply backend/docs/proposals/node-fail-closed.patch`.

### What else changes with it

- **Test servers:** `DEPLOY-LINUX.md` ("For a test server") suggests `LOS_DEMO_ENABLED=true` with
  `NODE_ENV=production`. That would stop working. Such a server would use `NODE_ENV=test`, with
  `DATABASE_URL`, `REDIS_URL`, `LOS_SECRETS_KEY` and `CRON_SECRET` set, because `test` allows the
  local fallbacks. The guide would be corrected in the same change.
- **Vercel previews** would have no demo sign-in either.
- **`npm start` on a developer's machine** would need `NODE_ENV=development`. `npm run dev` sets it itself.
- **Parity tests:** Node's stacks run as production with the flag on. The tests marked `demo` would
  run on a test-environment stack for Node too, as they already do for Django. The `/auth/me`
  snapshots would be recorded again, and `harness/demo_fix.py` removed.

## Decisions for the owner

1. **Check the live site** with the steps above. This doesn't depend on the change.
2. **Approve this change for Node?** Recommended. Until it is deployed, the live site depends on two
   variables being right. During the cut-over, the routes still on Node stay open to demo sign-in
   even where Django refuses it.
3. **Is demo sign-in needed on any server with a public address?** If so, it should be a separate
   server with `NODE_ENV=test` and no customer data.
