# Platform coverage: everything that is not an HTTP endpoint

Phase 0 inventory for the Django port (`backend/`). This file covers the parts of the Node backend that sit
underneath the endpoints: the database, the crypto and token formats that must match byte for byte, the KV
(Redis) key space, background work and schedules, outside integrations, environment variables, the shared
`src/` modules the API imports, server-level behaviour, the existing tests, and the risks.

The Django backend runs against the **same PostgreSQL database** and the **same Redis**, and must accept the
**same session cookies, password hashes, one-time tokens, encrypted secrets and signature seals** that Node
wrote. Every statement cites `file:line` in the Node code (repo root `lms-loan-application/`). Nothing here is
aspirational. Where this file says "Django should", that is a recommendation for the port and is marked as such.

> **Correction to `backend/contract/README.md`.** The README says Postgres `numeric` columns come back as
> strings. That is not true for the money and coordinate columns. They are declared
> `numeric(..., { mode: 'number' })` (`api/_lib/db/schema.js:174`, `:546-547`), and drizzle-orm 0.45.3 maps
> them with `Number(value)` (`node_modules/drizzle-orm/pg-core/columns/numeric.js`, class `PgNumericNumber`,
> `mapFromDriverValue`). So `amount`, `total_repayable`, `monthly_instalment`, `approved_amount`,
> `application_drafts.amount`, `appraisals.amount`, `latitude` and `longitude` reach JSON as **numbers**. Only raw
> `sql\`...\`` aggregates (`sum(...)` and similar), which skip the column mapper, come back as strings.

---

## 1. Database

### 1.1 Engine, connection and local PGlite

| Mode | What happens | Source |
|---|---|---|
| `DATABASE_URL` set | node-postgres `Pool`, `max = DB_POOL_MAX` or 5 on Vercel / 10 elsewhere, `idleTimeoutMillis: 10000`; idle-client errors are logged, never fatal. **Not** migrated on connect. | `api/_lib/db/client.js:40-52`, `:64-66` |
| unset, local dev | In-process **PGlite** persisted to `.local-pg/` (or `LOS_PGLITE_DIR`, e.g. `memory://` in tests), **migrated on first use** with the same migration folder. | `api/_lib/db/client.js:22-24`, `:54-62`, `vitest.config.js:13` |
| unset, deployed (`VERCEL` or `NODE_ENV=production`) | Rejects on first use with "No database is configured…". | `api/_lib/db/client.js:67-74`, `api/_lib/runtime.js:7` |
| startup check | Compares `max(created_at)` in `drizzle.__drizzle_migrations` with the newest journal `when` and logs "The database is behind the code" if lower. | `api/_lib/db/client.js:30-38` |

The handle is a process singleton on `globalThis.__losDb`; a failed connect is not cached (`api/_lib/db/client.js:78-87`).
**Django:** PGlite has no Python driver. Local development needs a real Postgres (the `postgres` service in
`deploy/docker/compose.yaml:24-40`). `.local-pg/` data cannot be read by Django. Developers who need it must
`pg_dump` it from Node first, or start again.

### 1.2 How migrations are tracked (and how Django takes over)

- 23 SQL migrations, `0000_foundation.sql` … `0022_branches.sql`, written by `drizzle-kit generate`
  (`drizzle.config.js`, `api/_lib/db/schema.js:21-23`). The journal is `api/_lib/db/migrations/meta/_journal.json`
  (23 entries, last `0022_branches`, `when: 1795800000000`).
- Applied by `scripts/db-migrate.js:41-42` (`npm run db:migrate`). It waits up to 30 × 2 s for an unreachable
  database (`scripts/db-migrate.js:26-39`). Docker runs it as the one-shot `migrate` service
  (`deploy/docker/compose.yaml:58-60`).
- **Tracking table:** `drizzle.__drizzle_migrations (id serial PRIMARY KEY, hash text NOT NULL, created_at bigint)`,
  in schema `drizzle` (`node_modules/drizzle-orm/pg-core/dialect.js:44-55`). `hash` is the SHA-256 hex of the
  migration file's SQL, and `created_at` is the journal's `when` (`node_modules/drizzle-orm/migrator.js:22-23`).
  A migration runs when `last.created_at < when`, and all pending migrations run in **one transaction**
  (`dialect.js:56-70`).
- Statement splitting uses `--> statement-breakpoint`. Migrations contain no `DROP`, `RENAME` or `ALTER COLUMN`.
  `0006_glossy_warbird.sql:5` is the only data change: it sets `approval_max = 100000` for every user whose role
  is not admin or customer.

**Django take-over (recommendation):**
1. Model all 24 tables plus the sequence `application_reference_seq` (`0001_applications.sql:1`) in one app,
   with `db_table` set to the existing names and the existing index and constraint names (`Meta.indexes` /
   `UniqueConstraint(name=...)`), so that `makemigrations` produces an initial migration that matches the DB.
2. On the existing database, run `python manage.py migrate <app> 0001 --fake` (or `--fake-initial`, which only
   fakes when **every** table in the initial migration already exists). Django's own tables (`django_migrations`,
   `django_content_type`, …) are new and don't collide. **Do not install `django.contrib.sessions`'s table under
   the name `sessions`**: its default table is `django_session`, which is fine, but the LOS's own `sessions`
   table must not be managed by Django's session app.
3. Leave `drizzle.__drizzle_migrations` alone. Freeze `api/_lib/db/migrations` at `0022`. From cut-over on, only
   one system may change the schema.
4. Verify with `python manage.py makemigrations --check --dry-run` and a schema diff
   (`pg_dump --schema-only` before and after).

### 1.3 Drift check (schema.js vs migrations 0000–0022)

**No drift.** Every column, type, nullability, default, primary key, index and foreign key in
`api/_lib/db/schema.js` exists in the SQL migrations, and the other way round. It was checked three ways:
- column by column, each column traced to the migration that adds it ("Added in" below; no column is missing);
- schema.js against the final snapshot `meta/0022_snapshot.json`: 24 tables, 0 enums, 0 views, no difference
  in type, nullability, PK, index or FK;
- counts: 24 `CREATE TABLE`, 49 index names, 22 FK constraints in the SQL, and 49 indexes, 22 FKs and 304
  columns in schema.js.

Things worth knowing:
- **No CHECK constraints and no UNIQUE constraints anywhere.** Uniqueness is always a `CREATE UNIQUE INDEX`.
  Django's `UniqueConstraint(name=...)` describes a *constraint*. Faked, it is harmless, but any later Django
  migration that alters or drops one would issue `ALTER TABLE … DROP CONSTRAINT` and fail. Changes to these 10
  unique indexes must be written as `RunSQL` (`DROP INDEX` / `CREATE UNIQUE INDEX`).
- `users.email` is unique on the **raw** value (`users_email_key`). Lower-casing is done by the app
  (`api/_lib/db/schema.js:36`, `api/_lib/token.js:5-8`, `api/_lib/http.js:166-170`), not by a `lower()` index.
- `users.referral_code` is unique and nullable, so several NULLs are allowed.
- `rulesets.version`, `workflow_versions.version`, and `legal_documents (kind, version)` are unique and
  nullable: drafts carry `version = NULL`.
- `application_drafts.id` has **no default**: it is the id inside the Redis draft (`api/_lib/drafts.js:21-24`).
- `data_requests.due_at` defaults to `now() + interval '30 days'` (`0013_data_requests_ledger.sql:6`).
- Every `created_at` / `updated_at` defaults to `now()`. `updated_at` has **no trigger**: the code sets it
  explicitly on each update.
- FKs are all `ON UPDATE no action`. Only these columns have FKs: `users.manager_id`, `sessions.user_id`,
  `password_tokens.user_id`, the `applications` user columns, `application_drafts.sourced_by/assigned_rm`,
  child-of-application tables, `notifications.*`, `signatures.captured_by`, and `data_requests.handled_by`. Many
  other uuid columns that hold user ids (`created_by`, `actor_id`, `updated_by`, `officer_id`, `captured_by` on
  consents and locations, `uploaded_by`, `requested_by`, `published_by`) are **plain uuids without FKs**. In
  Django they must be `UUIDField`, not `ForeignKey`, or deleting users would behave differently.
- Sequence: `application_reference_seq` (`INCREMENT 1 START 1 CACHE 1`) feeds
  `LOS-<local year>-<6-digit n>` (`api/_lib/applications.js:96-98`). The year comes from the server's **local
  time zone**.
- Docker sets `TZ=Africa/Lusaka` on the app and the DB (`deploy/docker/compose.yaml:30`, `:84`).

### 1.4 Tables (24)

Columns as the code declares them, with the migration that added each one. "JS name" is the camelCase key that
Drizzle returns and that the API emits. `jsonb` defaults are SQL literals. Timestamps are all
`timestamp with time zone`, returned as JS `Date`, which serialises as an ISO string with milliseconds and `Z`.

#### `users` (JS export `users`, `api/_lib/db/schema.js:32-82`)
| SQL column | Type | Null | Default | JS name | schema.js | Added in |
|---|---|---|---|---|---|---|
| `id` | uuid **PK** | NOT NULL | `gen_random_uuid()` | `id` | 35 | 0000 |
| `email` | text | NOT NULL |  | `email` | 37 | 0000 |
| `name` | text | NOT NULL |  | `name` | 38 | 0000 |
| `phone` | text | null |  | `phone` | 39 | 0000 |
| `role` | text | NOT NULL |  | `role` | 40 | 0000 |
| `status` | text | NOT NULL | `'invited'` | `status` | 42 | 0000 |
| `password_hash` | text | null |  | `passwordHash` | 44 | 0000 |
| `manager_id` | uuid | null |  | `managerId` | 46 | 0000 |
| `referral_code` | text | null |  | `referralCode` | 48 | 0000 |
| `partner_id` | text | null |  | `partnerId` | 50 | 0017 |
| `branch_id` | text | null |  | `branchId` | 52 | 0022 |
| `approval_min` | integer | NOT NULL | `0` | `approvalMin` | 55 | 0006 |
| `approval_max` | integer | null |  | `approvalMax` | 56 | 0006 |
| `is_demo` | boolean | NOT NULL | `false` | `isDemo` | 57 | 0000 |
| `totp_secret` | text | null |  | `totpSecret` | 60 | 0005 |
| `totp_enabled_at` | timestamp with time zone | null |  | `totpEnabledAt` | 61 | 0005 |
| `recovery_codes` | jsonb | null |  | `recoveryCodes` | 62 | 0005 |
| `notification_prefs` | jsonb | NOT NULL | `'{}'::jsonb` | `notificationPrefs` | 64 | 0005 |
| `created_by` | uuid | null |  | `createdBy` | 65 | 0000 |
| `last_login_at` | timestamp with time zone | null |  | `lastLoginAt` | 66 | 0000 |
| `created_at` | timestamp with time zone | NOT NULL | `now()` | `createdAt` | 27 | 0000 |
| `updated_at` | timestamp with time zone | NOT NULL | `now()` | `updatedAt` | 28 | 0000 |
- FK `users_manager_id_users_id_fk`: (manager_id) -> users(id) ON DELETE set null [0000]
- UNIQUE INDEX `users_email_key` (email) [0000]
- UNIQUE INDEX `users_referral_code_key` (referral_code) [0000]
- INDEX `users_role_idx` (role) [0000]
- INDEX `users_manager_idx` (manager_id) [0000]
- INDEX `users_branch_idx` (branch_id) [0022]

#### `roles` (JS export `roles`, `api/_lib/db/schema.js:83-94`)
| SQL column | Type | Null | Default | JS name | schema.js | Added in |
|---|---|---|---|---|---|---|
| `key` | text **PK** | NOT NULL |  | `key` | 84 | 0007 |
| `label` | text | NOT NULL |  | `label` | 85 | 0007 |
| `description` | text | null |  | `description` | 86 | 0007 |
| `scope` | text | NOT NULL | `'own'` | `scope` | 88 | 0007 |
| `permissions` | jsonb | NOT NULL | `'[]'::jsonb` | `permissions` | 89 | 0007 |
| `updated_by` | uuid | null |  | `updatedBy` | 90 | 0007 |
| `created_at` | timestamp with time zone | NOT NULL | `now()` | `createdAt` | 27 | 0007 |
| `updated_at` | timestamp with time zone | NOT NULL | `now()` | `updatedAt` | 28 | 0007 |

#### `sessions` (JS export `sessions`, `api/_lib/db/schema.js:95-114`)
| SQL column | Type | Null | Default | JS name | schema.js | Added in |
|---|---|---|---|---|---|---|
| `id` | text **PK** | NOT NULL |  | `id` | 98 | 0000 |
| `user_id` | uuid | NOT NULL |  | `userId` | 99 | 0000 |
| `created_at` | timestamp with time zone | NOT NULL | `now()` | `createdAt` | 102 | 0000 |
| `last_seen_at` | timestamp with time zone | NOT NULL | `now()` | `lastSeenAt` | 103 | 0000 |
| `expires_at` | timestamp with time zone | NOT NULL |  | `expiresAt` | 104 | 0000 |
| `ip` | text | null |  | `ip` | 105 | 0000 |
| `user_agent` | text | null |  | `userAgent` | 106 | 0000 |
- FK `sessions_user_id_users_id_fk`: (user_id) -> users(id) ON DELETE cascade [0000]
- INDEX `sessions_user_idx` (user_id) [0000]

#### `password_tokens` (JS export `passwordTokens`, `api/_lib/db/schema.js:115-135`)
| SQL column | Type | Null | Default | JS name | schema.js | Added in |
|---|---|---|---|---|---|---|
| `id` | text **PK** | NOT NULL |  | `id` | 118 | 0000 |
| `user_id` | uuid | NOT NULL |  | `userId` | 119 | 0000 |
| `purpose` | text | NOT NULL |  | `purpose` | 122 | 0000 |
| `expires_at` | timestamp with time zone | NOT NULL |  | `expiresAt` | 123 | 0000 |
| `used_at` | timestamp with time zone | null |  | `usedAt` | 124 | 0000 |
| `created_by` | uuid | null |  | `createdBy` | 125 | 0000 |
| `created_at` | timestamp with time zone | NOT NULL | `now()` | `createdAt` | 126 | 0000 |
- FK `password_tokens_user_id_users_id_fk`: (user_id) -> users(id) ON DELETE cascade [0000]
- INDEX `password_tokens_user_idx` (user_id) [0000]

#### `audit_log` (JS export `auditLog`, `api/_lib/db/schema.js:136-159`)
| SQL column | Type | Null | Default | JS name | schema.js | Added in |
|---|---|---|---|---|---|---|
| `id` | bigserial **PK** | NOT NULL | `nextval(<table>_id_seq)` (bigserial) | `id` | 139 | 0000 |
| `at` | timestamp with time zone | NOT NULL | `now()` | `at` | 140 | 0000 |
| `actor_id` | uuid | null |  | `actorId` | 141 | 0000 |
| `actor_label` | text | NOT NULL |  | `actorLabel` | 143 | 0000 |
| `action` | text | NOT NULL |  | `action` | 144 | 0000 |
| `entity_type` | text | null |  | `entityType` | 145 | 0000 |
| `entity_id` | text | null |  | `entityId` | 146 | 0000 |
| `detail` | jsonb | NOT NULL | `'{}'::jsonb` | `detail` | 147 | 0000 |
| `ip` | text | null |  | `ip` | 148 | 0000 |
| `user_agent` | text | null |  | `userAgent` | 150 | 0020 |
- INDEX `audit_log_at_idx` (at) [0000]
- INDEX `audit_log_actor_idx` (actor_id) [0000]
- INDEX `audit_log_entity_idx` (entity_type, entity_id) [0000]

#### `settings` (JS export `settings`, `api/_lib/db/schema.js:160-171`)
| SQL column | Type | Null | Default | JS name | schema.js | Added in |
|---|---|---|---|---|---|---|
| `key` | text **PK** | NOT NULL |  | `key` | 161 | 0000 |
| `value` | jsonb | NOT NULL |  | `value` | 162 | 0000 |
| `updated_by` | uuid | null |  | `updatedBy` | 163 | 0000 |
| `updated_at` | timestamp with time zone | NOT NULL | `now()` | `updatedAt` | 164 | 0000 |

#### `applications` (JS export `applications`, `api/_lib/db/schema.js:181-293`)
| SQL column | Type | Null | Default | JS name | schema.js | Added in |
|---|---|---|---|---|---|---|
| `id` | uuid **PK** | NOT NULL | `gen_random_uuid()` | `id` | 184 | 0001 |
| `reference` | text | NOT NULL |  | `reference` | 185 | 0001 |
| `submission_key` | text | NOT NULL |  | `submissionKey` | 188 | 0001 |
| `loan_type` | text | NOT NULL |  | `loanType` | 190 | 0001 |
| `product_id` | text | null |  | `productId` | 192 | 0014 |
| `status` | text | NOT NULL | `'submitted'` | `status` | 193 | 0001 |
| `version` | integer | NOT NULL | `0` | `version` | 194 | 0001 |
| `customer_id` | uuid | null |  | `customerId` | 196 | 0001 |
| `applicant_email` | text | NOT NULL |  | `applicantEmail` | 197 | 0001 |
| `applicant_name` | text | NOT NULL |  | `applicantName` | 198 | 0001 |
| `applicant_phone` | text | null |  | `applicantPhone` | 199 | 0001 |
| `company_name` | text | null |  | `companyName` | 201 | 0001 |
| `amount` | numeric(14, 2) | NOT NULL |  | `amount` | 203 | 0001 |
| `tenure` | integer | NOT NULL |  | `tenure` | 204 | 0001 |
| `total_repayable` | numeric(14, 2) | NOT NULL |  | `totalRepayable` | 205 | 0001 |
| `monthly_instalment` | numeric(14, 2) | NOT NULL |  | `monthlyInstalment` | 206 | 0001 |
| `data` | jsonb | NOT NULL |  | `data` | 208 | 0001 |
| `channel` | text | NOT NULL | `'self'` | `channel` | 211 | 0001 |
| `sourced_by` | uuid | null |  | `sourcedBy` | 212 | 0001 |
| `assigned_rm` | uuid | null |  | `assignedRm` | 213 | 0001 |
| `assigned_officer` | uuid | null |  | `assignedOfficer` | 214 | 0001 |
| `referral_code` | text | null |  | `referralCode` | 215 | 0001 |
| `info_request` | jsonb | null |  | `infoRequest` | 218 | 0001 |
| `checks` | jsonb | NOT NULL | `'{}'::jsonb` | `checks` | 220 | 0003 |
| `stage_progress` | jsonb | NOT NULL | `'{}'::jsonb` | `stageProgress` | 222 | 0009 |
| `verifications` | jsonb | NOT NULL | `'{}'::jsonb` | `verifications` | 225 | 0015 |
| `valuations` | jsonb | NOT NULL | `'{}'::jsonb` | `valuations` | 228 | 0016 |
| `pre_approval` | jsonb | null |  | `preApproval` | 232 | 0017 |
| `terms` | jsonb | null |  | `terms` | 234 | 0021 |
| `contact_verification` | jsonb | null |  | `contactVerification` | 237 | 0018 |
| `identity_flags` | jsonb | null |  | `identityFlags` | 239 | 0018 |
| `kyc` | jsonb | null |  | `kyc` | 242 | 0019 |
| `state` | text | null |  | `state` | 245 | 0012 |
| `workflow_version` | integer | null |  | `workflowVersion` | 246 | 0012 |
| `state_assignee` | uuid | null |  | `stateAssignee` | 248 | 0012 |
| `state_entered_at` | timestamp with time zone | null |  | `stateEnteredAt` | 249 | 0012 |
| `approved_amount` | numeric(14, 2) | null |  | `approvedAmount` | 251 | 0003 |
| `approved_tenure` | integer | null |  | `approvedTenure` | 252 | 0003 |
| `lms_sync_status` | text | NOT NULL | `'not_configured'` | `lmsSyncStatus` | 256 | 0001 |
| `lms_reference` | text | null |  | `lmsReference` | 257 | 0001 |
| `lms_error` | text | null |  | `lmsError` | 258 | 0001 |
| `lms_attempts` | integer | NOT NULL | `0` | `lmsAttempts` | 259 | 0001 |
| `lms_synced_at` | timestamp with time zone | null |  | `lmsSyncedAt` | 260 | 0001 |
| `submitted_at` | timestamp with time zone | NOT NULL | `now()` | `submittedAt` | 262 | 0001 |
| `decided_at` | timestamp with time zone | null |  | `decidedAt` | 263 | 0001 |
| `offer_expires_at` | timestamp with time zone | null |  | `offerExpiresAt` | 265 | 0005 |
| `accepted_at` | timestamp with time zone | null |  | `acceptedAt` | 266 | 0005 |
| `withdrawn_at` | timestamp with time zone | null |  | `withdrawnAt` | 267 | 0005 |
| `closed_reason` | text | null |  | `closedReason` | 268 | 0005 |
| `branch_id` | text | null |  | `branchId` | 270 | 0022 |
| `created_at` | timestamp with time zone | NOT NULL | `now()` | `createdAt` | 27 | 0001 |
| `updated_at` | timestamp with time zone | NOT NULL | `now()` | `updatedAt` | 28 | 0001 |
- FK `applications_customer_id_users_id_fk`: (customer_id) -> users(id) ON DELETE set null [0001]
- FK `applications_sourced_by_users_id_fk`: (sourced_by) -> users(id) ON DELETE set null [0001]
- FK `applications_assigned_rm_users_id_fk`: (assigned_rm) -> users(id) ON DELETE set null [0001]
- FK `applications_assigned_officer_users_id_fk`: (assigned_officer) -> users(id) ON DELETE set null [0001]
- FK `applications_state_assignee_users_id_fk`: (state_assignee) -> users(id) ON DELETE set null [0012]
- UNIQUE INDEX `applications_reference_key` (reference) [0001]
- UNIQUE INDEX `applications_submission_key` (submission_key) [0001]
- INDEX `applications_status_idx` (status) [0001]
- INDEX `applications_branch_idx` (branch_id) [0022]
- INDEX `applications_product_idx` (product_id) [0014]
- INDEX `applications_state_idx` (workflow_version, state) [0012]
- INDEX `applications_email_idx` (applicant_email) [0001]
- INDEX `applications_phone_idx` (applicant_phone) [0018]
- INDEX `applications_sourced_by_idx` (sourced_by) [0001]
- INDEX `applications_assigned_rm_idx` (assigned_rm) [0001]
- INDEX `applications_assigned_officer_idx` (assigned_officer) [0001]
- INDEX `applications_submitted_at_idx` (submitted_at) [0001]
- INDEX `applications_lms_sync_idx` (lms_sync_status) [0001]

#### `partner_staff` (JS export `partnerStaff`, `api/_lib/db/schema.js:294-315`)
| SQL column | Type | Null | Default | JS name | schema.js | Added in |
|---|---|---|---|---|---|---|
| `id` | uuid **PK** | NOT NULL | `gen_random_uuid()` | `id` | 297 | 0017 |
| `partner_id` | text | NOT NULL |  | `partnerId` | 298 | 0017 |
| `list_version` | integer | NOT NULL |  | `listVersion` | 299 | 0017 |
| `nrc` | text | NOT NULL |  | `nrc` | 300 | 0017 |
| `employee_number` | text | null |  | `employeeNumber` | 301 | 0017 |
| `name` | text | null |  | `name` | 302 | 0017 |
| `created_at` | timestamp with time zone | NOT NULL | `now()` | `createdAt` | 303 | 0017 |
- INDEX `partner_staff_lookup_idx` (partner_id, nrc) [0017]

#### `application_drafts` (JS export `applicationDrafts`, `api/_lib/db/schema.js:316-353`)
| SQL column | Type | Null | Default | JS name | schema.js | Added in |
|---|---|---|---|---|---|---|
| `id` | uuid **PK** | NOT NULL |  | `id` | 320 | 0008 |
| `email` | text | NOT NULL |  | `email` | 321 | 0008 |
| `loan_type` | text | NOT NULL |  | `loanType` | 322 | 0008 |
| `applicant_name` | text | null |  | `applicantName` | 323 | 0008 |
| `applicant_phone` | text | null |  | `applicantPhone` | 324 | 0008 |
| `company_name` | text | null |  | `companyName` | 325 | 0008 |
| `amount` | numeric(14, 2) | null |  | `amount` | 326 | 0008 |
| `tenure` | integer | null |  | `tenure` | 327 | 0008 |
| `current_step` | integer | NOT NULL | `0` | `currentStep` | 329 | 0008 |
| `step_count` | integer | NOT NULL | `5` | `stepCount` | 330 | 0008 |
| `document_count` | integer | NOT NULL | `0` | `documentCount` | 331 | 0008 |
| `channel` | text | NOT NULL | `'self'` | `channel` | 332 | 0008 |
| `sourced_by` | uuid | null |  | `sourcedBy` | 333 | 0008 |
| `assigned_rm` | uuid | null |  | `assignedRm` | 334 | 0008 |
| `started_by_staff` | boolean | NOT NULL | `false` | `startedByStaff` | 335 | 0008 |
| `contact_consent_at` | timestamp with time zone | null |  | `contactConsentAt` | 336 | 0008 |
| `contact_consent_version` | text | null |  | `contactConsentVersion` | 337 | 0008 |
| `reminded_at` | timestamp with time zone | null |  | `remindedAt` | 338 | 0008 |
| `last_saved_at` | timestamp with time zone | NOT NULL | `now()` | `lastSavedAt` | 339 | 0008 |
| `expires_at` | timestamp with time zone | NOT NULL |  | `expiresAt` | 340 | 0008 |
| `created_at` | timestamp with time zone | NOT NULL | `now()` | `createdAt` | 27 | 0008 |
| `updated_at` | timestamp with time zone | NOT NULL | `now()` | `updatedAt` | 28 | 0008 |
- FK `application_drafts_sourced_by_users_id_fk`: (sourced_by) -> users(id) ON DELETE set null [0008]
- FK `application_drafts_assigned_rm_users_id_fk`: (assigned_rm) -> users(id) ON DELETE set null [0008]
- INDEX `application_drafts_email_idx` (email) [0008]
- INDEX `application_drafts_sourced_by_idx` (sourced_by) [0008]
- INDEX `application_drafts_expires_at_idx` (expires_at) [0008]

#### `application_documents` (JS export `applicationDocuments`, `api/_lib/db/schema.js:354-384`)
| SQL column | Type | Null | Default | JS name | schema.js | Added in |
|---|---|---|---|---|---|---|
| `id` | uuid **PK** | NOT NULL | `gen_random_uuid()` | `id` | 357 | 0001 |
| `application_id` | uuid | NOT NULL |  | `applicationId` | 358 | 0001 |
| `slot` | text | NOT NULL |  | `slot` | 361 | 0001 |
| `doc_type` | text | NOT NULL |  | `docType` | 362 | 0001 |
| `label` | text | NOT NULL |  | `label` | 363 | 0001 |
| `pathname` | text | NOT NULL |  | `pathname` | 364 | 0001 |
| `url` | text | NOT NULL |  | `url` | 365 | 0001 |
| `filename` | text | NOT NULL |  | `filename` | 366 | 0001 |
| `content_type` | text | null |  | `contentType` | 367 | 0001 |
| `size` | integer | null |  | `size` | 368 | 0001 |
| `source` | text | NOT NULL | `'applicant'` | `source` | 371 | 0001 |
| `ai_analysis` | jsonb | null |  | `aiAnalysis` | 373 | 0001 |
| `lms_file_url` | text | null |  | `lmsFileUrl` | 375 | 0001 |
| `meta` | jsonb | NOT NULL | `'{}'::jsonb` | `meta` | 377 | 0010 |
| `uploaded_by` | uuid | null |  | `uploadedBy` | 378 | 0001 |
| `created_at` | timestamp with time zone | NOT NULL | `now()` | `createdAt` | 379 | 0001 |
- FK `application_documents_application_id_applications_id_fk`: (application_id) -> applications(id) ON DELETE cascade [0001]
- INDEX `application_documents_application_idx` (application_id) [0001]

#### `application_events` (JS export `applicationEvents`, `api/_lib/db/schema.js:385-413`)
| SQL column | Type | Null | Default | JS name | schema.js | Added in |
|---|---|---|---|---|---|---|
| `id` | bigserial **PK** | NOT NULL | `nextval(<table>_id_seq)` (bigserial) | `id` | 388 | 0001 |
| `application_id` | uuid | NOT NULL |  | `applicationId` | 389 | 0001 |
| `at` | timestamp with time zone | NOT NULL | `now()` | `at` | 392 | 0001 |
| `actor_id` | uuid | null |  | `actorId` | 393 | 0001 |
| `actor_label` | text | NOT NULL |  | `actorLabel` | 394 | 0001 |
| `type` | text | NOT NULL |  | `type` | 395 | 0001 |
| `from_status` | text | null |  | `fromStatus` | 396 | 0001 |
| `to_status` | text | null |  | `toStatus` | 397 | 0001 |
| `message` | text | null |  | `message` | 398 | 0001 |
| `detail` | jsonb | NOT NULL | `'{}'::jsonb` | `detail` | 399 | 0001 |
| `visible_to_customer` | boolean | NOT NULL | `false` | `visibleToCustomer` | 400 | 0001 |
- FK `application_events_application_id_applications_id_fk`: (application_id) -> applications(id) ON DELETE cascade [0001]
- INDEX `application_events_application_idx` (application_id, at) [0001]

#### `rulesets` (JS export `rulesets`, `api/_lib/db/schema.js:414-435`)
| SQL column | Type | Null | Default | JS name | schema.js | Added in |
|---|---|---|---|---|---|---|
| `id` | uuid **PK** | NOT NULL | `gen_random_uuid()` | `id` | 417 | 0002 |
| `version` | integer | null |  | `version` | 418 | 0002 |
| `status` | text | NOT NULL |  | `status` | 419 | 0002 |
| `rules` | jsonb | NOT NULL |  | `rules` | 420 | 0002 |
| `note` | text | null |  | `note` | 421 | 0002 |
| `created_by` | uuid | null |  | `createdBy` | 422 | 0002 |
| `published_by` | uuid | null |  | `publishedBy` | 423 | 0002 |
| `published_at` | timestamp with time zone | null |  | `publishedAt` | 424 | 0002 |
| `created_at` | timestamp with time zone | NOT NULL | `now()` | `createdAt` | 27 | 0002 |
| `updated_at` | timestamp with time zone | NOT NULL | `now()` | `updatedAt` | 28 | 0002 |
- INDEX `rulesets_status_idx` (status) [0002]
- UNIQUE INDEX `rulesets_version_key` (version) [0002]

#### `workflow_versions` (JS export `workflowVersions`, `api/_lib/db/schema.js:436-454`)
| SQL column | Type | Null | Default | JS name | schema.js | Added in |
|---|---|---|---|---|---|---|
| `id` | uuid **PK** | NOT NULL | `gen_random_uuid()` | `id` | 439 | 0012 |
| `version` | integer | null |  | `version` | 440 | 0012 |
| `status` | text | NOT NULL |  | `status` | 442 | 0012 |
| `definition` | jsonb | NOT NULL |  | `definition` | 443 | 0012 |
| `legacy` | boolean | NOT NULL | `false` | `legacy` | 444 | 0012 |
| `note` | text | null |  | `note` | 445 | 0012 |
| `created_by` | uuid | null |  | `createdBy` | 446 | 0012 |
| `published_by` | uuid | null |  | `publishedBy` | 447 | 0012 |
| `published_at` | timestamp with time zone | null |  | `publishedAt` | 448 | 0012 |
| `created_at` | timestamp with time zone | NOT NULL | `now()` | `createdAt` | 27 | 0012 |
| `updated_at` | timestamp with time zone | NOT NULL | `now()` | `updatedAt` | 28 | 0012 |
- INDEX `workflow_versions_status_idx` (status) [0012]
- UNIQUE INDEX `workflow_versions_version_key` (version) [0012]

#### `prescreens` (JS export `prescreens`, `api/_lib/db/schema.js:455-482`)
| SQL column | Type | Null | Default | JS name | schema.js | Added in |
|---|---|---|---|---|---|---|
| `id` | uuid **PK** | NOT NULL | `gen_random_uuid()` | `id` | 458 | 0002 |
| `application_id` | uuid | NOT NULL |  | `applicationId` | 459 | 0002 |
| `ruleset_version` | integer | NOT NULL |  | `rulesetVersion` | 462 | 0002 |
| `facts` | jsonb | NOT NULL |  | `facts` | 463 | 0002 |
| `rule_results` | jsonb | NOT NULL |  | `ruleResults` | 464 | 0002 |
| `outcome` | text | NOT NULL |  | `outcome` | 466 | 0002 |
| `ai_review` | jsonb | null |  | `aiReview` | 467 | 0002 |
| `ai_error` | text | null |  | `aiError` | 468 | 0002 |
| `created_at` | timestamp with time zone | NOT NULL | `now()` | `createdAt` | 27 | 0002 |
| `updated_at` | timestamp with time zone | NOT NULL | `now()` | `updatedAt` | 28 | 0002 |
- FK `prescreens_application_id_applications_id_fk`: (application_id) -> applications(id) ON DELETE cascade [0002]
- UNIQUE INDEX `prescreens_application_key` (application_id) [0002]
- INDEX `prescreens_outcome_idx` (outcome) [0002]

#### `appraisals` (JS export `appraisals`, `api/_lib/db/schema.js:483-511`)
| SQL column | Type | Null | Default | JS name | schema.js | Added in |
|---|---|---|---|---|---|---|
| `id` | uuid **PK** | NOT NULL | `gen_random_uuid()` | `id` | 486 | 0003 |
| `application_id` | uuid | NOT NULL |  | `applicationId` | 487 | 0003 |
| `kind` | text | NOT NULL |  | `kind` | 490 | 0003 |
| `verdict` | text | NOT NULL |  | `verdict` | 492 | 0003 |
| `amount` | numeric(14, 2) | null |  | `amount` | 493 | 0003 |
| `tenure` | integer | null |  | `tenure` | 494 | 0003 |
| `conditions` | text | null |  | `conditions` | 495 | 0003 |
| `rationale` | text | NOT NULL |  | `rationale` | 496 | 0003 |
| `officer_id` | uuid | null |  | `officerId` | 497 | 0003 |
| `officer_name` | text | NOT NULL |  | `officerName` | 498 | 0003 |
| `created_at` | timestamp with time zone | NOT NULL | `now()` | `createdAt` | 499 | 0003 |
- FK `appraisals_application_id_applications_id_fk`: (application_id) -> applications(id) ON DELETE cascade [0003]
- INDEX `appraisals_application_idx` (application_id) [0003]

#### `consents` (JS export `consents`, `api/_lib/db/schema.js:512-536`)
| SQL column | Type | Null | Default | JS name | schema.js | Added in |
|---|---|---|---|---|---|---|
| `id` | uuid **PK** | NOT NULL | `gen_random_uuid()` | `id` | 515 | 0004 |
| `application_id` | uuid | NOT NULL |  | `applicationId` | 516 | 0004 |
| `type` | text | NOT NULL |  | `type` | 520 | 0004 |
| `granted` | boolean | NOT NULL |  | `granted` | 521 | 0004 |
| `notice_version` | text | NOT NULL |  | `noticeVersion` | 522 | 0004 |
| `method` | text | NOT NULL |  | `method` | 525 | 0004 |
| `captured_by` | uuid | null |  | `capturedBy` | 526 | 0004 |
| `ip` | text | null |  | `ip` | 527 | 0004 |
| `created_at` | timestamp with time zone | NOT NULL | `now()` | `createdAt` | 528 | 0004 |
- FK `consents_application_id_applications_id_fk`: (application_id) -> applications(id) ON DELETE cascade [0004]
- INDEX `consents_application_idx` (application_id) [0004]

#### `locations` (JS export `locations`, `api/_lib/db/schema.js:537-557`)
| SQL column | Type | Null | Default | JS name | schema.js | Added in |
|---|---|---|---|---|---|---|
| `id` | uuid **PK** | NOT NULL | `gen_random_uuid()` | `id` | 540 | 0004 |
| `application_id` | uuid | NOT NULL |  | `applicationId` | 541 | 0004 |
| `source` | text | NOT NULL |  | `source` | 545 | 0004 |
| `latitude` | numeric(9, 6) | NOT NULL |  | `latitude` | 546 | 0004 |
| `longitude` | numeric(9, 6) | NOT NULL |  | `longitude` | 547 | 0004 |
| `accuracy_meters` | integer | null |  | `accuracyMeters` | 548 | 0004 |
| `note` | text | null |  | `note` | 549 | 0004 |
| `captured_by` | uuid | null |  | `capturedBy` | 550 | 0004 |
| `captured_by_name` | text | null |  | `capturedByName` | 551 | 0004 |
| `captured_at` | timestamp with time zone | NOT NULL | `now()` | `capturedAt` | 552 | 0004 |
- FK `locations_application_id_applications_id_fk`: (application_id) -> applications(id) ON DELETE cascade [0004]
- INDEX `locations_application_idx` (application_id) [0004]

#### `crb_reports` (JS export `crbReports`, `api/_lib/db/schema.js:558-578`)
| SQL column | Type | Null | Default | JS name | schema.js | Added in |
|---|---|---|---|---|---|---|
| `id` | uuid **PK** | NOT NULL | `gen_random_uuid()` | `id` | 561 | 0004 |
| `application_id` | uuid | NOT NULL |  | `applicationId` | 562 | 0004 |
| `provider` | text | NOT NULL |  | `provider` | 565 | 0004 |
| `score` | integer | null |  | `score` | 566 | 0004 |
| `report` | jsonb | NOT NULL |  | `report` | 567 | 0004 |
| `requested_by` | uuid | null |  | `requestedBy` | 568 | 0004 |
| `created_at` | timestamp with time zone | NOT NULL | `now()` | `createdAt` | 569 | 0004 |
- FK `crb_reports_application_id_applications_id_fk`: (application_id) -> applications(id) ON DELETE cascade [0004]
- INDEX `crb_reports_application_idx` (application_id) [0004]

#### `notifications` (JS export `notifications`, `api/_lib/db/schema.js:579-600`)
| SQL column | Type | Null | Default | JS name | schema.js | Added in |
|---|---|---|---|---|---|---|
| `id` | uuid **PK** | NOT NULL | `gen_random_uuid()` | `id` | 582 | 0005 |
| `user_id` | uuid | NOT NULL |  | `userId` | 583 | 0005 |
| `type` | text | NOT NULL |  | `type` | 586 | 0005 |
| `title` | text | NOT NULL |  | `title` | 587 | 0005 |
| `body` | text | null |  | `body` | 588 | 0005 |
| `application_id` | uuid | null |  | `applicationId` | 589 | 0005 |
| `read_at` | timestamp with time zone | null |  | `readAt` | 590 | 0005 |
| `emailed_at` | timestamp with time zone | null |  | `emailedAt` | 591 | 0005 |
| `created_at` | timestamp with time zone | NOT NULL | `now()` | `createdAt` | 592 | 0005 |
- FK `notifications_user_id_users_id_fk`: (user_id) -> users(id) ON DELETE cascade [0005]
- FK `notifications_application_id_applications_id_fk`: (application_id) -> applications(id) ON DELETE cascade [0005]
- INDEX `notifications_user_idx` (user_id, created_at) [0005]

#### `legal_documents` (JS export `legalDocuments`, `api/_lib/db/schema.js:601-623`)
| SQL column | Type | Null | Default | JS name | schema.js | Added in |
|---|---|---|---|---|---|---|
| `id` | uuid **PK** | NOT NULL | `gen_random_uuid()` | `id` | 604 | 0005 |
| `kind` | text | NOT NULL |  | `kind` | 606 | 0005 |
| `version` | integer | null |  | `version` | 607 | 0005 |
| `status` | text | NOT NULL |  | `status` | 608 | 0005 |
| `title` | text | NOT NULL |  | `title` | 609 | 0005 |
| `body` | text | NOT NULL |  | `body` | 610 | 0005 |
| `published_by` | uuid | null |  | `publishedBy` | 611 | 0005 |
| `published_at` | timestamp with time zone | null |  | `publishedAt` | 612 | 0005 |
| `created_at` | timestamp with time zone | NOT NULL | `now()` | `createdAt` | 27 | 0005 |
| `updated_at` | timestamp with time zone | NOT NULL | `now()` | `updatedAt` | 28 | 0005 |
- INDEX `legal_documents_kind_idx` (kind, status) [0005]
- UNIQUE INDEX `legal_documents_version_key` (kind, version) [0005]

#### `document_templates` (JS export `documentTemplates`, `api/_lib/db/schema.js:624-651`)
| SQL column | Type | Null | Default | JS name | schema.js | Added in |
|---|---|---|---|---|---|---|
| `id` | uuid **PK** | NOT NULL | `gen_random_uuid()` | `id` | 627 | 0010 |
| `kind` | text | NOT NULL |  | `kind` | 628 | 0010 |
| `version` | integer | NOT NULL |  | `version` | 629 | 0010 |
| `status` | text | NOT NULL |  | `status` | 631 | 0010 |
| `source` | text | NOT NULL | `'text'` | `source` | 632 | 0010 |
| `title` | text | NOT NULL |  | `title` | 633 | 0010 |
| `body` | text | null |  | `body` | 634 | 0010 |
| `pdf_pathname` | text | null |  | `pdfPathname` | 635 | 0010 |
| `pdf_url` | text | null |  | `pdfUrl` | 636 | 0010 |
| `pdf_filename` | text | null |  | `pdfFilename` | 637 | 0010 |
| `fields` | jsonb | NOT NULL | `'[]'::jsonb` | `fields` | 638 | 0010 |
| `created_by` | uuid | null |  | `createdBy` | 639 | 0010 |
| `published_by` | uuid | null |  | `publishedBy` | 640 | 0010 |
| `published_at` | timestamp with time zone | null |  | `publishedAt` | 641 | 0010 |
| `created_at` | timestamp with time zone | NOT NULL | `now()` | `createdAt` | 27 | 0010 |
| `updated_at` | timestamp with time zone | NOT NULL | `now()` | `updatedAt` | 28 | 0010 |
- UNIQUE INDEX `document_templates_kind_version_key` (kind, version) [0010]
- INDEX `document_templates_kind_status_idx` (kind, status) [0010]

#### `signatures` (JS export `signatures`, `api/_lib/db/schema.js:652-680`)
| SQL column | Type | Null | Default | JS name | schema.js | Added in |
|---|---|---|---|---|---|---|
| `id` | uuid **PK** | NOT NULL | `gen_random_uuid()` | `id` | 655 | 0010 |
| `application_id` | uuid | NOT NULL |  | `applicationId` | 656 | 0010 |
| `signer_name` | text | NOT NULL |  | `signerName` | 659 | 0010 |
| `signer_email` | text | NOT NULL |  | `signerEmail` | 660 | 0010 |
| `method` | text | NOT NULL |  | `method` | 662 | 0010 |
| `image` | text | NOT NULL |  | `image` | 663 | 0010 |
| `code_verified` | boolean | NOT NULL | `false` | `codeVerified` | 665 | 0010 |
| `captured_by` | uuid | null |  | `capturedBy` | 667 | 0010 |
| `ip` | text | null |  | `ip` | 668 | 0010 |
| `user_agent` | text | null |  | `userAgent` | 669 | 0010 |
| `documents` | jsonb | NOT NULL | `'[]'::jsonb` | `documents` | 671 | 0010 |
| `signed_at` | timestamp with time zone | NOT NULL | `now()` | `signedAt` | 672 | 0010 |
| `seal` | text | null |  | `seal` | 675 | 0011 |
- FK `signatures_application_id_applications_id_fk`: (application_id) -> applications(id) ON DELETE cascade [0010]
- FK `signatures_captured_by_users_id_fk`: (captured_by) -> users(id) ON DELETE set null [0010]
- INDEX `signatures_application_idx` (application_id) [0010]

#### `error_reports` (JS export `errorReports`, `api/_lib/db/schema.js:681-702`)
| SQL column | Type | Null | Default | JS name | schema.js | Added in |
|---|---|---|---|---|---|---|
| `id` | bigserial **PK** | NOT NULL | `nextval(<table>_id_seq)` (bigserial) | `id` | 684 | 0005 |
| `fingerprint` | text | NOT NULL |  | `fingerprint` | 685 | 0005 |
| `source` | text | NOT NULL |  | `source` | 686 | 0005 |
| `message` | text | NOT NULL |  | `message` | 687 | 0005 |
| `stack` | text | null |  | `stack` | 688 | 0005 |
| `route` | text | null |  | `route` | 689 | 0005 |
| `count` | integer | NOT NULL | `1` | `count` | 690 | 0005 |
| `first_seen_at` | timestamp with time zone | NOT NULL | `now()` | `firstSeenAt` | 691 | 0005 |
| `last_seen_at` | timestamp with time zone | NOT NULL | `now()` | `lastSeenAt` | 692 | 0005 |
| `resolved_at` | timestamp with time zone | null |  | `resolvedAt` | 693 | 0005 |
| `detail` | jsonb | NOT NULL | `'{}'::jsonb` | `detail` | 694 | 0005 |
- UNIQUE INDEX `error_reports_fingerprint_key` (fingerprint) [0005]
- INDEX `error_reports_last_seen_idx` (last_seen_at) [0005]

#### `data_requests` (JS export `dataRequests`, `api/_lib/db/schema.js:703-725`)
| SQL column | Type | Null | Default | JS name | schema.js | Added in |
|---|---|---|---|---|---|---|
| `id` | uuid **PK** | NOT NULL | `gen_random_uuid()` | `id` | 706 | 0013 |
| `email_hash` | text | NOT NULL |  | `emailHash` | 707 | 0013 |
| `type` | text | NOT NULL |  | `type` | 709 | 0013 |
| `received_at` | timestamp with time zone | NOT NULL | `now()` | `receivedAt` | 710 | 0013 |
| `due_at` | timestamp with time zone | NOT NULL | `now() + interval '30 days'` | `dueAt` | 712 | 0013 |
| `status` | text | NOT NULL | `'open'` | `status` | 716 | 0013 |
| `handled_by` | uuid | null |  | `handledBy` | 717 | 0013 |
| `outcome` | text | null |  | `outcome` | 718 | 0013 |
| `completed_at` | timestamp with time zone | null |  | `completedAt` | 719 | 0013 |
| `created_at` | timestamp with time zone | NOT NULL | `now()` | `createdAt` | 720 | 0013 |
| `updated_at` | timestamp with time zone | NOT NULL | `now()` | `updatedAt` | 721 | 0013 |
- FK `data_requests_handled_by_users_id_fk`: (handled_by) -> users(id) ON DELETE set null [0013]
- INDEX `data_requests_status_due_idx` (status, due_at) [0013]
- INDEX `data_requests_email_hash_idx` (email_hash) [0013]

---

## 2. Must match Node exactly

> **No HMAC-signed links exist.** Every link or token the app hands out (session cookie, password link, draft
> token, verification ticket, KYC lookup reference, 2FA challenge) is a **random token stored server-side** and
> looked up. `api/_lib/token.js` generates codes and tokens. `api/_lib/signing.js` is the **e-signature** module
> (signed PDFs and the seal), not link signing. The only HMACs in the code are the signature seal (§2.6), the
> data-request subject hash (§2.6), TOTP (§2.7) and AWS SigV4 (§5).

### 2.1 Password hashing (`api/_lib/auth/password.js`)

```js
const KEY_LENGTH = 64                                            // :6
export const hashPassword = async (password) => {               // :20-25
  validatePassword(password)
  const salt = crypto.randomBytes(16).toString('hex')            // 32 hex chars
  const derived = await scrypt(password, salt, KEY_LENGTH)       // salt passed as the hex STRING
  return `${salt}:${derived.toString('hex')}`
}
export const verifyPassword = async (password, stored) => {     // :27-34
  if (!stored || typeof password !== 'string' || password.length > MAX_PASSWORD_LENGTH) return false
  const [salt, encoded] = stored.split(':')
  if (!salt || !encoded) return false
  const expected = Buffer.from(encoded, 'hex')
  const actual = await scrypt(password, salt, expected.length)
  return crypto.timingSafeEqual(actual, expected)
}
```

- **Algorithm:** scrypt with Node's defaults, **N = 16384, r = 8, p = 1**, `dkLen = 64`.
- **Salt:** 16 random bytes, hex-encoded, and the **32-character hex string itself (its ASCII bytes) is the
  salt** given to scrypt, not the 16 raw bytes. Python:
  `hashlib.scrypt(pw.encode('utf-8'), salt=salt_hex.encode('ascii'), n=16384, r=8, p=1, dklen=64)`.
  The password is UTF-8.
- **Stored format:** `"<32 hex salt>:<128 hex derived key>"`. No algorithm prefix, so Django's `PasswordHasher`
  framework (`algorithm$…`) cannot read it unchanged. Use a custom check function, or a hasher that accepts
  the bare `salt:hash` format.
- **Rules:** length 12–128 (`:10-17`, error `400 weak_password`). Over 128 is never hashed on verify (`:28`).
- **Timing:** an unknown email still runs a scrypt against a dummy hash (`:38-43`, used at
  `api/_handlers/auth.js:122-125`).
- The same hash is written by `scripts/create-admin.js:30-37` and the bootstrap admin
  (`api/_handlers/auth.js:59-88`, from `LOS_ADMIN_EMAIL`/`LOS_ADMIN_PASSWORD`, only while no non-demo staff user exists).

### 2.2 Session tokens and cookie (`api/_lib/auth/sessions.js`, `api/_lib/auth/tokens.js`)

| Aspect | Exact behaviour | Source |
|---|---|---|
| Token | `crypto.randomBytes(32).toString('base64url')`: 43 characters, URL-safe alphabet, **no `=` padding** | `tokens.js:4` |
| Stored id | `sha256(token string).hex()`, lowercase. The row's PK `sessions.id` is this hash and the raw token is never stored | `tokens.js:6`, `sessions.js:72-78` |
| Cookie name | `los_session` | `sessions.js:10` |
| Cookie attributes, in order | `los_session=<token>; Path=/; HttpOnly; SameSite=Lax; Max-Age=<s>[; Secure]`. No `Domain`, no `Expires` | `sessions.js:31-41` |
| `Max-Age` | absolute lifetime in seconds, `43200` (12 h) for **both** staff and customers, set once at sign-in and never slid | `sessions.js:14-17`, `:80` |
| Secure | `SESSION_COOKIE_SECURE` = `true` or `false` (case-insensitive, trimmed); any other non-empty value **throws**; unset means `Boolean(VERCEL) \|\| NODE_ENV === 'production'` | `sessions.js:23-29` |
| Row | `expires_at = now + 12 h`, `ip = clientIp(req)`, `user_agent` cut to 300 chars; also sets `users.last_login_at = now` | `sessions.js:68-81` |
| Idle limit | staff **4 h**, customer **1 h**, by `isStaffRole(role)` (`src/config/roles.js`) | `sessions.js:14-18` |
| Expiry check | expired if `expires_at <= now` **or** `last_seen_at + idle <= now` **or** `users.status !== 'active'`. An expired row is **deleted** as it is found and the request is treated as anonymous | `sessions.js:101-107` |
| Touch | `last_seen_at` is updated only if more than 5 minutes have passed since the last update | `sessions.js:21`, `:109-111` |
| Cookie parsing | split on `;`, trim, value `decodeURIComponent`d | `api/_lib/http.js:20-30` |
| Logout | deletes the row and sends `los_session=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0[; Secure]` | `sessions.js:115-122` |
| Sign-out everywhere | deletes all of a user's rows on password set, disable or role change | `sessions.js:125-128`, `api/_handlers/auth.js:356` |
| Rotation | **none**. Each sign-in inserts a new row; existing sessions are left alone; nothing is re-issued on use | `sessions.js:68-81` |
| Purge job | deletes rows with `expires_at < now` or `last_seen_at < now − 4 h` | `sessions.js:131-136` |

Client IP (`api/_lib/http.js:39-43`): if `CLIENT_IP_HEADER` is set, the first comma-separated entry of that header;
otherwise the first entry of `X-Forwarded-For`; otherwise the socket address. Django must not use `REMOTE_ADDR`
behind the proxy.

### 2.3 Password reset and invite tokens (`api/_handlers/auth.js`)

- Token is `newToken()` (same as the session token). Stored as `password_tokens.id = sha256 hex`
  (`auth.js:271-281`).
- TTL: `invite` is 7 days, `reset` is 1 hour (`auth.js:29`, `:272`).
- Issuing a link **deletes every unused token** of that user first (`auth.js:273-274`).
- Link: `${origin}/admin/set-password?token=${encodeURIComponent(token)}` (`auth.js:282`). `origin` is
  `secretLinkOrigin`: `APP_URL` (trailing `/` stripped), else the Vercel URL. In production without either it
  fails `500 app_url_missing`. In dev it falls back to the Host header (`api/_lib/http.js:45-82`).
- Valid if the hash matches, `used_at IS NULL`, `expires_at > now`, and the user's status is not
  `disabled`/`deleted` (`auth.js:316-332`).
- Use: sets `used_at`, writes the new hash and `status = 'active'`, signs the user out everywhere, then either
  starts a 2FA challenge or creates a session (`auth.js:340-369`).
- Forgot-password limit: 3 per email per hour (`auth.js:301`). An invited user gets a fresh invite instead of a
  reset (`auth.js:307-309`).

### 2.4 `api/_lib/token.js` (codes and opaque tokens)

```js
export const normalizeEmail = (email) => { const t = String(email || '').trim().toLowerCase(); return EMAIL_PATTERN.test(t) ? t : null } // :5-8, pattern :3 /^[^\s@]+@[^\s@]+\.[^\s@]+$/
export const generateOtpCode = () => String(crypto.randomInt(100000, 1000000))   // :12  six digits, 100000-999999, never a leading 0
export const generateToken = () => crypto.randomBytes(24).toString('hex')        // :14  48 lowercase hex chars
```

`generateToken` is used for draft tokens (`api/draft/index.js:207`), verification tickets
(`api/_lib/verification.js:54`) and KYC lookup references (`api/_lib/kyc/lookups.js:74`). Readers check them
against `/^[0-9a-f]{48}$/` (`verification.js:61`, `kyc/lookups.js:79`). Referral codes are 8 characters from
`ABCDEFGHJKLMNPQRSTUVWXYZ23456789`, using `crypto.randomInt` (`api/_lib/auth/tokens.js:9-11`).

### 2.5 Encrypted secrets (`api/_lib/secrets.js`)

```js
const PREFIX = 'enc:v1:'                                                         // :16
const DEV_KEY = 'los-development-only-key-do-not-use-in-production'               // :17
const keyMaterial = () => (process.env.LOS_SECRETS_KEY || '').trim() || (isDeployed() ? throw : DEV_KEY)  // :19-26 (paraphrased)
const key = () => crypto.createHash('sha256').update(keyMaterial()).digest()     // :28  32-byte AES key
export const encryptSecret = (plain) => {                                        // :32-38
  if (plain === null || plain === undefined || plain === '') return null
  const iv = crypto.randomBytes(12)
  const cipher = crypto.createCipheriv('aes-256-gcm', key(), iv)
  const data = Buffer.concat([cipher.update(String(plain), 'utf8'), cipher.final()])
  return `${PREFIX}${iv.toString('base64')}:${cipher.getAuthTag().toString('base64')}:${data.toString('base64')}`
}
```

- **Cipher:** AES-256-GCM. 12-byte random IV, 16-byte tag, no AAD.
- **Key derivation:** `SHA-256(UTF-8 of LOS_SECRETS_KEY.trim())`. There is no KDF and no salt.
- **Format:** `enc:v1:<b64(iv)>:<b64(tag)>:<b64(ciphertext)>`, standard base64 **with** padding. The tag is a
  **separate** field. Python `cryptography`'s `AESGCM.encrypt` returns `ciphertext || tag`, so split off the
  last 16 bytes when writing and concatenate them when reading.
- **Decrypt:** returns `null` for anything without the prefix and on any failure (wrong key, tampering)
  (`:41-51`). It never throws.
- **Where it is used:** the setting fields in `SECRET_FIELDS` (`api/_lib/settings.js:228-235`: `lmsConnection.apiSecret/password`,
  `zra.apiKey/username/password`, `crb.transportPassword/messagePassword`, `sms.apiKey`,
  `kyc.apiKey/bearerToken/password/clientSecret`, every AI field marked `secret` in `src/config/aiProviders.js:123`);
  `users.totp_secret` (`api/_handlers/auth.js:197`); the ZRA token blob in `settings` (`api/_lib/zra/client.js:214-222`).
  Saving: an empty string keeps the stored value, `null` clears it (`api/_lib/settings.js:273-282`).

### 2.6 Signature seal and data-request hash (`api/_lib/signing.js`, migration 0011, `api/_handlers/privacy.js`)

Migration `0011_signature_seal.sql:1` adds `signatures.seal text` (nullable).

**Seal key:** `HMAC-SHA256(key = LOS_SECRETS_KEY.trim() or DEV_KEY, message = "los-seal:" + purpose)`, the raw
32 bytes (`api/_lib/secrets.js:58-62`). If `LOS_SECRETS_KEY` is unset on a deployment it returns `null`, and the
record is stored **unsealed** (`seal = NULL`). Purposes in use: `signature` (`signing.js:57`) and
`data-request-subject` (`privacy.js:32`).

**What is hashed** (`signing.js:41-59`): `hex(HMAC-SHA256(sealKey('signature'), JSON.stringify(fields)))`, where
`fields` is this **array, in this order**:

```js
[ row.id,                                   // uuid string
  row.applicationId,                        // uuid string
  row.signerName,
  row.signerEmail,
  row.method,                               // 'drawn' | 'typed'
  Boolean(row.codeVerified),                // true/false
  row.capturedBy ?? null,                   // uuid or null
  row.ip ?? null,
  new Date(row.signedAt).toISOString(),     // "2026-12-03T10:15:42.123Z": always milliseconds, always Z
  sha256hex(String(row.image || '')),       // hash of the whole "data:image/png;base64,…" string
  (row.documents || []).map((e) => [e.kind, e.documentId, e.sha256, e.signedDocumentId, e.signedSha256]) ]
```

Canonicalisation rules a Python port must reproduce:
- **Compact JSON**: `json.dumps(fields, separators=(',', ':'), ensure_ascii=False)`. JS does not escape non-ASCII
  or `/`. Both escape control characters as `\uXXXX` in lowercase hex. A key or value that is missing must become
  `null` (JS `undefined` inside an array serialises as `null`).
- `templateVersion` and `label` in `documents` are **not** sealed.
- **Timestamp precision**: Postgres keeps microseconds, but JS `Date` keeps milliseconds. Rows written by Node have
  `signed_at` with whole milliseconds. Django must **truncate `signed_at` to milliseconds before both inserting
  and sealing**, or Node and Django will disagree when verifying.
- `verifySeal` returns `null` when unsealed or when there is no key, and compares the lowercase hex strings with
  a constant-time compare (`signing.js:62-68`). The API exposes `sealValid` and never `seal` (`signing.js:217-221`).
- The record that is sealed is the insert payload (`signing.js:140-157`): `signedAt` is the JS `Date` taken at
  `:82`, and `capturedBy` is the staff user's id or null.

Document fingerprints are `sha256(bytes).hex()` of the stored PDF (`api/_lib/pdf.js:21`). Signing refuses with
`409 document_changed` if the stored original no longer matches `meta.sha256` (`signing.js:90-92`).
Signature images must be PNG data URLs of at most 300 KB with the PNG magic bytes (`signing.js:21-34`).

**Data-request subject hash** (`api/_handlers/privacy.js:32`):
`hex(HMAC-SHA256(sealKey('data-request-subject'), email.trim().toLowerCase()))`, stored in
`data_requests.email_hash`. On a deployment without `LOS_SECRETS_KEY` the key is `null` and `createHmac` throws.
Reproduce that, or fail cleanly, but never use a different key.

**Error fingerprint** (so that rows keep grouping across Node and Django, `api/_lib/errors.js:15-19`):
`sha1("<source>|<normalise(message)>|<route or ''>")`. `normalise` replaces `/[0-9a-f]{8,}|\d+/gi` with `#` and
cuts the result to 200 characters. The message is cut to 500 characters and the stack to 4000. An upsert on
`fingerprint` adds 1 to `count`, sets `last_seen_at`, and clears `resolved_at`.

### 2.7 TOTP and recovery codes (`api/_lib/auth/totp.js`)

- RFC 6238: **HMAC-SHA1, 6 digits, 30 s step** (`:9-11`, `:49-56`). The counter is
  `floor(ms / 1000 / 30)`, written as an 8-byte big-endian integer. Truncation is the standard dynamic
  truncation (`& 0x7f`… `% 10**6`, zero-padded).
- **Secret:** 20 random bytes, **base32 (RFC 4648 alphabet) without padding**, 32 characters (`:13-27`, `:47`).
  Decoding drops trailing `=` and whitespace and upper-cases (`:29-45`). It is stored encrypted (§2.5) in
  `users.totp_secret`.
- **Window:** steps −1, 0, +1. The code must match `/^\d{6}$/` after whitespace is removed. Comparison is
  constant-time (`:64-70`).
- **Replay guard:** a matched step is stored in KV as `los:totp-used:<userId>` (number, 5 min TTL). A code whose
  step is `<=` the stored one is refused (`api/_handlers/auth.js:52`, `:168-182`).
- **otpauth URL:** `otpauth://totp/<enc(issuer:email)>?secret=…&issuer=<enc(issuer)>&algorithm=SHA1&digits=6&period=30`.
  The issuer is the brand name (`:75-76`, `api/_handlers/auth.js:198`).
- **Recovery codes:** 10 codes, each `base32(randomBytes(5)).slice(0,8)` formatted `XXXX-XXXX` (`:81-87`).
  Stored as a JSON array of `sha256hex(code without '-' and upper-cased)` in `users.recovery_codes` (`:78`,
  `api/_handlers/auth.js:209`). A code is used up by removing its hash (`:90-94`, `auth.js:173-178`).
- **Challenge:** after a correct password, `los:2fa-challenge:<sha256(challengeToken)>` →
  `{ userId, loginRateKey }` (5 min). At most **5 attempts per challenge** (counter key `…:attempts`) and
  **10 failures per account per 15 min** (`los:2fa-fail:<sha>`). Success clears the challenge, the account
  failures and the login limit key (`auth.js:100-189`).
- Which roles must use it: setting `security.requireTwoFactorRoles`, cached for 30 s per process
  (`api/_lib/auth/twoFactor.js:8-25`). Demo users are exempt.

### 2.8 Emailed one-time codes (`api/_lib/otp.js`, `api/otp/request.js`, `api/_handlers/verification.js`)

| Aspect | Value | Source |
|---|---|---|
| Purposes | `resume`, `login`, `consent`, `offer`, `sign`, `start`. A code works only for its own purpose | `otp.js:18` |
| Code | 6 digits, `crypto.randomInt(100000, 1000000)` | `token.js:12` |
| Storage | KV `otp:<purpose>:<email>` (for `start`: `<email\|phone>:<value>`) → `{ id: uuid, code, createdAt: ms }`, `EX 600` | `otp.js:28`, `:49`, `api/_lib/verification.js:46` |
| Re-request cooldown | 60 s since `createdAt`, then 429 | `otp/request.js:10`, `:32-35`; `verification.js` handler `:72-73` |
| Request limits | per IP 30/h (`los:otp-request-ip`), per email 15/day (`los:otp-request-email`); start codes: per IP 30/h, per contact 15/day | `otp/request.js:12-13`, `:36-41`; `_handlers/verification.js:28-29`, `:74-79` |
| Per-code attempts | counted **before** comparing, atomic INCR on `otp-attempts:<purpose>:<email>:<record.id>` (EX 600). Attempt 6 deletes the code and returns 429 | `otp.js:21`, `:30`, `:70-74` |
| Lockouts | 20 failures per email per day (`los:otp-fail-email`), 50 per IP per hour (`los:otp-fail-ip`). Checked first, giving 429 | `otp.js:23-25`, `:43-46`, `:68`, `:77` |
| Compare | `String(code).trim()`, constant-time, lengths must match | `otp.js:34-38`, `:76` |
| Consume | explicit `DEL` by the caller, sometimes only after the rest of the request succeeds | `otp.js:84` |
| Send failure | the code is deleted and the request answers 502, unless `LOS_DEV_LOG_CODES=true` and not deployed (then the code is logged) | `otp/request.js:50-61` |

Error messages are part of the contract: `otp.js:40`, `:66`, `:73`, `:78`.

### 2.9 Rate limiting (`api/_lib/rateLimit.js`)

- **Fixed window:** `count = INCR key`; if `count == 1`, `EXPIRE key window` (`:14-18`). `underLimit` is
  `count <= max` (`:21`). Every call counts, including allowed ones.
- **Key:** `los:<scope>:<sha256hex(String(value))>` (`:11`). IP is `clientIp(req) || 'unknown'` (`:24`).
- There is no sliding window and no token bucket. The Python port should use the same two Redis commands
  (pipeline `INCR` + conditional `EXPIRE`).
- Every limit in use is listed in §3.

---

## 3. KV / Redis

### 3.1 The abstraction

| Backend | Chosen when | Source |
|---|---|---|
| ioredis (`REDIS_URL`) | `REDIS_URL` set (first choice); `maxRetriesPerRequest: 3`, `connectTimeout: 5000` | `api/_lib/kv.js:22`, `:42-43`; `api/_lib/redisKv.js:56-73` |
| Upstash REST (`@vercel/kv`) | `KV_REST_API_URL`+`KV_REST_API_TOKEN` (or `UPSTASH_REDIS_REST_*`) | `kv.js:23-24`, `:44-45` |
| JSON file `.local-kv.json` (or `LOS_LOCAL_KV_FILE`) | not deployed, or deployed with `LOS_LOCAL_KV_FILE` set | `kv.js:46-48`; `api/_lib/memoryKv.js:14-38` |
| throwing proxy | deployed with none of these | `kv.js:26-40` |

Surface: `get, set(key, value, {ex, px, nx, xx, keepTtl}), del, incr, expire, exists` (`redisKv.js:23-50`).
**Encoding (must match):** every value is `JSON.stringify`ed on write and `JSON.parse`d on read, falling back to the
raw string if it isn't JSON (`redisKv.js:13-20`, `:29-37`). So objects are JSON, a string `"1"` is stored as
`"\"1\""`, and the number `1` as `"1"`. `INCR` works on a JSON number, so counters are plain integers. `set`
with `nx` returns `null` when the key exists, otherwise `"OK"`.
**Python:** a thin wrapper over `redis-py` that does `json.dumps` / `json.loads` and keeps these semantics.
Don't use `django-redis`'s pickle serializer on these keys. The local file store keeps TTLs as absolute ms
timestamps (`memoryKv.js:40`, `:63-77`). Its `del` deletes only the first key (`memoryKv.js:78-81`). Nothing
depends on multi-key `del`.

### 3.2 Every key namespace

| Key | Value | TTL | Written by | Read / deleted by |
|---|---|---|---|---|
| `draft:<email>` | whole wizard draft: `{ id, loanType, currentStep, personalData, businessData, loanData, documents: {<fieldKey>: {url, pathname, filename, contentType, size, uploadedAt}}, savedAt, attribution, contactConsent, verified, kyc, aliases[] }`. Written under **every alias** (max 5) | 7 d (`DRAFT_TTL_SECONDS`, `api/_lib/drafts.js:18`) | `api/draft/index.js:200-201` (NX on create), `:254`; `api/draft/documents.js:101`; `api/otp/verify.js:46` | `api/draft/index.js:144,152,160,177,182,220,243`; `api/draft/documents.js:55,81,97`; `api/otp/verify.js:26,42`; `api/_handlers/applications.js:100,182,934,978`; `api/_handlers/drafts.js:42`; `api/_handlers/dataWipe.js:56-59`; `api/_handlers/privacy.js:99,195`; `api/_lib/maintenance.js:111` (`exists`, with the path-safe folder name) |
| `draftToken:<48 hex>` | email (JSON string) | 7 d | `api/draft/index.js:208,255`; `api/otp/verify.js:56`; `api/_handlers/drafts.js:96` | `api/draft/index.js:109,161`; `api/draft/documents.js:21`; `api/ai/analyze-document.js:19`; `api/ai/prescreen.js:10`; `api/_handlers/applications.js:76,101` |
| `aiAnalysis:<email>:<fieldKey>` | `{ analysis, docType, filename, size, at }` | 7 d (`api/ai/analyze-document.js:13`) | `api/ai/analyze-document.js:111-115` | `api/_handlers/applications.js:233,284`; `api/_lib/matching.js:27` |
| `aiQuota:<email>`, `aiQuota:global`, `los:ai-ip:<sha>` | counters | 24 h | `api/_lib/aiQuota.js:18-26` (limits 60 / 300 / 5000 from env) | same |
| `otp:<purpose>:<email\|subject>` | `{ id, code, createdAt }` | 600 s | `api/_lib/otp.js:49` | `otp.js:64,72,84`; `api/otp/request.js:32,59`; `api/_handlers/verification.js:72` |
| `otp-attempts:<purpose>:<email>:<id>` | counter | 600 s | `otp.js:30,70` | same |
| `los:otp-fail-email:<sha>` / `los:otp-fail-ip:<sha>` | counters | 24 h / 1 h | `otp.js:31-32,77` | `otp.js:44` |
| `los:otp-request-ip:<sha>` / `los:otp-request-email:<sha>` | counters (30/h, 15/day) | 1 h / 24 h | `api/otp/request.js:37-38` | same |
| `los:verify-start-ip:<sha>` / `los:verify-start-contact:<sha>` | counters (30/h, 15/day) | 1 h / 24 h | `api/_handlers/verification.js:75-76` | same |
| `verify-ticket:<48 hex>` | `{ channel, value, kyc? }`, single use | 30 min | `api/_lib/verification.js:55` | `verification.js:62-64` |
| `kyc-lookup:<48 hex>` | lookup entry `{ found, failed, idType, id, form, idField, values, contacts, source, by, at }` | 30 min | `api/_lib/kyc/lookups.js:74-75` | `kyc/lookups.js:79` |
| `kyc-draft:<draftId>` | entry + `contact` | 7 d | `kyc/lookups.js:97` | `kyc/lookups.js:101-102` |
| `los:kyc-lookup-ip:<sha>` / `los:kyc-lookup-id:<sha(idType:id)>` | counters (setting `kyc.limits`, defaults 20/h and 5/h) | 1 h | `api/_handlers/kyc.js:37-38`; defaults `api/_handlers/settings.js:519-520` | same |
| `los:login:<sha(email\|ip)>` / `los:login-ip:<sha>` | counters (10 and 50 per 15 min) | 15 min | `api/_handlers/auth.js:46-47,108-113` | cleared at `auth.js:136,185` |
| `los:2fa-challenge:<sha256(token)>` and `…:attempts` | `{ userId, loginRateKey }` / counter (max 5) | 5 min | `auth.js:101,145,156` | `auth.js:153,159,183` |
| `los:2fa-fail:<sha(userId)>` | counter (max 10) | 15 min | `auth.js:51,175` | `auth.js:157,184` |
| `los:totp-used:<userId>` | last used TOTP step (number) | 5 min | `auth.js:181` | `auth.js:170` |
| `los:forgot:<sha(email)>` | counter (max 3) | 1 h | `auth.js:301` | same |
| `los:viewed:<viewerId>:<applicationId>` | `1`, deduplicates the "application.viewed" audit entry | 30 min | `api/_handlers/applications.js:556-558` | same |
| `los:crb-pull:<applicationId>` | actor id or `'system'`, a **NX lock** | 180 s | `api/_lib/crb/pull.js:25,81-82` | deleted `crb/pull.js:97` |
| `los:zra:uat-lookup-rate` | `'1'`, NX | 2 s | `api/_handlers/zra.js:12-13,277` | same |
| `los:zra-applicant:<sha(ip)>` | counter (5 per 15 min) | 15 min | `api/_handlers/zra.js:14-15,321` | same |
| `los:zra:request-gate` | uuid, NX (one ZRA request per 2 s across processes; polled every 100 ms until the request timeout) | 2 s | `api/_lib/zra/client.js:9,104-115` | same |
| `los:zra:tokens:<sha256(json[baseUrl,apiKey,username])[:24]>:lock` | owner uuid, NX lock for refreshing ZRA tokens (deleted only by its owner) | 60 s | `zra/client.js:10,136-138,230` | `zra/client.js:251` |
| `los:client-errors:<sha256(ip)>` | counter (browser error reports, 30/h; **not** `rateKey`, there's no scope segment) | 1 h | `api/_handlers/health.js:21-26` | same |
| `los:health:probe` | never written; `EXISTS` is a liveness probe | — | — | `api/_handlers/health.js:64` |
| `los:cron:last-run` | `{ at, scanned, deleted, sessionsPurged, draftsExpired, lms, offersExpired, retention, overdue }` | 30 d | `api/_lib/maintenance.js:12,22-24` | `api/_handlers/health.js:60` |
| `los:cron:daily:<YYYY-MM-DD local>` | `{ startedAt, pid }`, **NX** day lock | 36 h | `api/_lib/scheduler.js:16,25-26` | same |

**Not in KV but looks like it:** ZRA OAuth tokens are stored in the **`settings` table** under the key
`los:zra:tokens:<sha24>` with value `{ "encrypted": "enc:v1:…" }`, where the plaintext is
`{ accessToken, refreshToken, accessExpiresAt, refreshExpiresAt }` (`api/_lib/zra/tokenStore.js:4-30`,
`api/_lib/zra/client.js:195-222`). Django's settings model must tolerate these non-setting rows. The settings API
must never list or overwrite them.

---

## 4. Background work and schedules

### 4.1 `afterResponse` (`api/_lib/after.js`)

`afterResponse(label, task)` runs `task` after the response, **in the same process** and not durably. On Vercel
`waitUntil` keeps the instance alive (`after.js:12-28`). A failure is logged and recorded with
`reportError({ source: 'background', message, stack, route: label })` (`after.js:15-17`). Pending tasks are
tracked so that shutdown can wait for them (`after.js:34-41`, `server.js:151`).

**Celery mapping (recommendation):** one task per label below, enqueued with `transaction.on_commit(...)`.
Arguments must be serialisable: pass ids, the `origin` string, the actor id, and the request's
**ip + user-agent** where Node passes `req`. Failures should call the same `reportError(source='background',
route=<label>)` so that System health looks the same.

| # | Call site | Label | Does | Idempotency / concurrency |
|---|---|---|---|---|
| 1 | `api/_handlers/applications.js:421` | `ZRA taxpayer check` | `verifyApplicationWithZra(id)`: ZRA lookup by NRC, passport or TPIN, result kept in `checks.zra` (`api/_lib/zra/verifyApplication.js:17-40`) | re-runnable (overwrites the check) |
| 2 | `applications.js:422-434` | `prescreen and LMS hand-off` | `runPrescreen`, then `autoPullCreditReport`, `enterPreApproval`, `notifyUsers(new_application)`, `notifyUsers(team_application)` to the RM, and if the start state hands to the LMS, `queueLmsSync` + `syncApplicationToLms` | prescreen upserts (unique `prescreens_application_key`); CRB has a NX lock (`crb/pull.js:81`); LMS claims the row atomically (`api/_lib/lms/sync.js:139-144`); **notifications are not idempotent** |
| 3 | `applications.js:435` | `stage documents` | `issueStageDocuments(id, {origin, actor, req})`: generates the start state's documents and emails them | one run per application **per process** (`api/_lib/stageDocuments.js:187-198`). Across workers this needs a Redis lock |
| 4 | `api/_handlers/stageDocuments.js:41` (callers `:62`, `:93`) | `staff notifications` | `customer_replied` notification when a stage document is signed or uploaded | not idempotent |
| 5 | `api/_handlers/workflow.js:66` | `LMS hand-off` | `syncApplicationToLms(id, {actor})` after `queueLmsSync` | atomic claim; never re-sent blind (see §5 LMS) |
| 6 | `workflow.js:113` | `staff notifications` | `offer_accepted` (early offer accepted) | not idempotent |
| 7 | `workflow.js:135` (callers `:116`, `:240`, `:904`) | `stage documents` | `issueStageDocuments` for the new state | per-process serial queue (as #3) |
| 8 | `workflow.js:138` (caller `:242`) | `customer email` | `sendApplicationUpdateEmail` + `textCustomer` SMS | not idempotent |
| 9 | `workflow.js:151` (caller `:241`) | `staff notifications` | `notifyStaffAbout`: assigned, awaiting_decision and the like | not idempotent |
| 10 | `workflow.js:239` | `offer documents` | `ensureOfferDocuments(id)` after approval | one generation per application **per process** (`api/_lib/offerDocuments.js:283-295`); needs a Redis lock |
| 11 | `workflow.js:840` | `staff notifications` | `customer_replied` after an info response | not idempotent |
| 12 | `workflow.js:844` | `prescreen after response` | `runPrescreen(id)` | upsert, re-runnable |
| 13 | `workflow.js:901` | `staff notifications` | `offer_accepted` (offer accepted by the customer) | not idempotent |

For tasks that are not idempotent, use `acks_late=False` and no automatic retry, which matches Node's at-most-once,
or add a dedupe key.

**Django implementation (8 December 2026).** Every call site goes through `core.after.enqueue`, which refuses a
payload naming a secret (`core.task_payload.assert_safe`), then queues **after the transaction commits**
(`transaction.on_commit`). `los.celery.LosCelery.send_task` repeats the refusal for any direct `delay()`. A broker
that cannot take a task makes it run in a background thread of the web process (Node's in-process behaviour) instead
of being lost. Failures reach `error_reports` with `source='background'` and the task name as the route. Users travel
as `actor_ref` `{id, name}` and are reloaded (id, name, email only) by the worker; applications as ids; Node's `req`
as `request_context` `{ip, userAgent}` for audit rows. Tests: `tests/test_task_payloads.py` (including the bytes in
a real Redis queue), `tests/test_plumbing.py`.

| # | Django call site | Task (`applications/tasks.py`) | Arguments | Acks / retry | Duplicate guard |
|---|---|---|---|---|---|
| 1 | `applications/submission.py` `submit` | `los.application.zra` | application id | late (idempotent), no retry | overwrites `checks.zra` |
| 2 | same | `los.application.submitted` | id, origin, staff name | early, no retry | `submissionKey` makes one application; prescreen upsert, CRB NX lock, LMS atomic claim |
| 3 | same | `los.application.stage_documents` | id, origin, `actor_ref`, `request_context` | early, no retry | Postgres advisory lock per application (`stage_documents.issue_stage_documents`) |
| 4 | `workflow/stage_document_routes.py` `tell_staff` (sign, upload) | `los.application.notify_staff` | recipient ids, notification text, origin | early | the sign/upload itself refuses a second time (`already_done`) |
| 5 | `workflow/action_routes.py` `hand_to_lms` | `los.application.lms` | id, `actor_ref` | early; maintenance retries | atomic claim; stale `sending` → `uncertain` |
| 6 | `workflow/case_work_routes.py` `accept_early_offer` | `los.application.notify_staff` | ids, text, origin | early | version-checked transition: a repeat finds no offer (409) |
| 7 | action/customer/early-offer routes | `los.application.stage_documents` | as #3 (early offer: no actor, as Node) | early | advisory lock |
| 8 | `action_routes.act` | `los.application.customer_update` | id, `{headline, body}`, origin | early | version-checked action: a repeat is `stale` |
| 9 | `action_routes.act` | `los.application.action_notifications` | `actor_ref`, action, `{recommended, decided, accepted}`, id, `{status, assignedOfficer}` at the action, origin | early | as #8 |
| 10 | `action_routes.act` (approval) | `los.application.offer_documents` | id | late (idempotent) | advisory lock + "already generated" check |
| 11 | `workflow/customer_routes.py` `respond` | `los.application.notify_staff` | ids, text, origin | early | version-checked reply |
| 12 | same | `los.application.rescreen` | id | late (idempotent) | prescreen upsert |
| 13 | `customer_routes.accept_offer` | `los.application.notify_staff` | ids, text, origin | early | `expect_state` transition |

### 4.2 The daily maintenance run (`api/_lib/maintenance.js:20-86`)

The steps are independent: a failure is logged and the next step still runs.

| Step | Function | What it does | Idempotent? |
|---|---|---|---|
| 1 | `purgeExpiredSessions` (`api/_lib/auth/sessions.js:131-136`) | delete expired or idle-past-4 h sessions | yes |
| 2 | `purgeExpiredDraftSummaries` (`api/_lib/drafts.js:89-93`) | delete `application_drafts` rows past `expires_at` | yes |
| 3 | `expireOffers(origin)` (`api/_handlers/workflow.js:928-953`) | `status='approved' AND offer_expires_at < now` → `systemTransition(..., 'expired')` with an optimistic `version` check (`api/_lib/workflow.js:1032-1043`), then emails "Your loan offer has expired" | yes: a case already moved is skipped; the email goes once per transition |
| 4 | `sendOverdueDigest({origin})` (`api/_lib/notify.js:80-96`) | open cases older than `workflow.slaDays`, grouped by officer and branch → `overdue` notifications (and emails) | **no**: every run notifies again. Relies on the once-a-day lock |
| 5 | `applyRetention()` (`api/_lib/retention.js:39-64`) | per status (declined/withdrawn/expired/disbursed) older than the `retention` setting: deletes at most **500 per status per run**, files first (except `demo/`), then rows (cascade); prunes `audit_log` older than `auditLogDays`; writes `retention.purged` audit | yes |
| 6 | `releaseStaleSends` / `retryDueSyncs` / `pullDisbursements` (`api/_lib/lms/sync.js:281-287`, `:231-252`, `:258-278`) | `sending` older than 15 min → `uncertain`; retry up to 25 `pending`/`failed` (at most 3 automatic attempts); check up to 50 synced approved or accepted loans against the LMS and move paid-out ones to `paid_out` | yes (atomic claim, version-checked transition) |
| 7 | `sweepDraftFiles` (`maintenance.js:95-117`) | delete `drafts/<folder>/…` blobs older than 7 d whose folder has no live indexed draft and no `draft:<folder>` key | yes |
| — | `finish` | writes the summary to `los:cron:last-run` (30 d) | — |

**Triggers today:**
- Vercel cron `0 3 * * *` UTC → `GET /api/cron/purge-expired-drafts` (`vercel.json:2-7`, `maxDuration 60`).
  The handler requires `Authorization: Bearer $CRON_SECRET` (constant-time compare). With no `CRON_SECRET` it
  answers 503 on a deployment and runs anyway locally. A wrong token gets 401. On success it returns the summary
  JSON (`api/cron/purge-expired-drafts.js:6-22`).
- Linux/systemd: `deploy/los-cron:2`, `0 3 * * *` server time, curl to `http://127.0.0.1:3001/api/cron/purge-expired-drafts`.
  nginx and Caddy both block the path from outside (`deploy/nginx.conf:15`, `deploy/docker/Caddyfile:12-13`).
- Docker: in-process scheduler, `LOS_SCHEDULER=true` (`deploy/docker/compose.yaml:83`, `server.js:129-133`, which
  needs `APP_URL`). It checks every 10 min (first check after 60 s). Once the local hour (`TZ`) is
  `>= LOS_MAINTENANCE_HOUR` (default 3), it takes `SET los:cron:daily:<local date> NX EX 129600` and runs. A missed
  day runs at the next check (`api/_lib/scheduler.js:14-43`).
- Manually: `POST /api/v1/admin/health/run-maintenance` (`api/_handlers/health.js:101`, `:107`). It takes **no**
  day lock.

**Django implementation (8 December 2026):** `staff/maintenance.py` runs the seven steps in Node's order
(offer expiry in `workflow/maintenance.py`, retention in `privacy/retention.py`, LMS in `applications/lms_sync.py`).
`staff/scheduler.py` decides when: Celery beat sends `los.maintenance.daily_check` (queue `los-maintenance`) every
10 minutes; after `LOS_MAINTENANCE_HOUR` local time the first worker to take the run mutex `los:cron:running`
(owner token, 2 h, compare-and-delete release) and `SET los:cron:daily:<date> NX EX 129600` runs it. A Node claim
`{startedAt, pid}` counts as done, so the two backends never both run a day. A Django claim left "running" without
the mutex (a killed worker) is taken over and rerun by the next check. The HTTP cron endpoint (`staff/cron.py`) runs
on every authorised call, as Node does, claims the day so beat does not repeat it, and answers with the stored
summary instead of running again when a scheduled run already did the day. Admin → "Run maintenance" runs at once
(after waiting for a run in progress). The task's hard time limit (110 min) is below the mutex expiry.
Tests: `tests/test_scheduler.py` (real Redis: concurrency, Node claims, interruption, ownership).

**Original recommendation (kept for reference):**
- `los.maintenance.tick`: every 10 minutes. It reproduces `scheduler.js` exactly: if the local hour is `>=
  LOS_MAINTENANCE_HOUR`, take the same `los:cron:daily:<date>` NX lock, then run `los.maintenance.daily`. Using
  the same key means that during cut-over Node and Django can't both run it.
- `los.maintenance.daily(origin=APP_URL)`: runs steps 1–7 in order, each in its own try/except, and writes
  `los:cron:last-run` with the same shape. Set `CELERY_TIMEZONE`/`TIME_ZONE` to `TZ` (Africa/Lusaka). Give it a
  soft time limit (Vercel allowed 60 s; the LMS steps can take longer, so 15 min is reasonable).
- Keep `GET /api/cron/purge-expired-drafts` with the `CRON_SECRET` check for the systemd cron until
  `deploy/los-cron` is retired.
- Optional finer tasks (`los.lms.retry_due`, `los.offers.expire`) are fine, but only if the summary key is still
  written.

### 4.3 Graceful shutdown

On SIGTERM or SIGINT: stop the scheduler, `server.close()` plus `closeIdleConnections()`, wait for background tasks
up to `LOS_SHUTDOWN_GRACE_MS` (20 s), and force-exit at grace + 2 s (`server.js:43`, `:138-154`). Compose
`stop_grace_period: 30s` (`deploy/docker/compose.yaml:90`). Equivalents: gunicorn `graceful_timeout`, and a Celery
warm shutdown with a `stop_grace_period` above the longest task.

---

## 5. Outside integrations

"Cache" means in-process module state. With several gunicorn or Celery processes, each has its own copy. Every
cache below is either a TTL cache (≤ 30 s stale) or a cache of immutable or credential data, so **staleness is
bounded**. The exceptions are flagged.

| Integration | Protocol / endpoint | Auth | Config source | Timeouts / retries | Caches | Python |
|---|---|---|---|---|---|---|
| **AI models** (`api/_lib/ai/index.js`) | Gemini `https://generativelanguage.googleapis.com/v1beta/models/<m>:generateContent` (`providers/gemini.js:4,69-73`); Vertex `https://<host>/v1/projects/<p>/locations/<l>/publishers/google/models/<m>:generateContent` (`gemini.js:92-98`); Mistral `https://api.mistral.ai/v1/chat/completions` (`providers/mistral.js:3,30`); Anthropic SDK `messages.create` with `output_config.format` json_schema, `max_tokens 16000`, effort medium on some models, server-side fallback beta on some (`providers/anthropic.js:17-49`); OpenAI `https://api.openai.com/v1/chat/completions`; Azure OpenAI v1 (`api-key`); any OpenAI-compatible base URL (`providers/openaiCompatible.js:42-104`); Bedrock Converse `bedrock-runtime.<region>.amazonaws.com/model/<m>/converse` (`providers/bedrock.js:45-46`) | `x-goog-api-key`; Google service-account JWT bearer (`cloud/google.js`); Bearer; Anthropic key; `api-key`; AWS SigV4, hand-rolled (`cloud/aws.js:20-52`) | `settings.ai`, where each blank field falls back to its env var, then its default (`index.js:50-51`; env names `src/config/aiProviders.js:19-97`); provider `environment` → `AI_PROVIDER` (default `gemini`) (`index.js:87`). Read **per call** | whole budget `AI_TIMEOUT_SECONDS` (85 s) (`index.js:17`); 40 s held back for fallbacks; retries 1.5 s and 4 s on 429/5xx (`errors.js:30`) only while ≥ 15 s remains (`index.js:146-160`); SDK `maxRetries: 0` (`anthropic.js:27`); test 30 s | Google access token per `client_email`, until 60 s before expiry (`cloud/google.js:12,32-33,52`): safe | `anthropic` SDK (`max_retries=0`); `httpx` for the rest; `google-auth` for the service account; `botocore.auth.SigV4Auth` or a port of `cloud/aws.js` (it has a test vector in `tests/configurable.test.js`) |
| **OCR** (`api/_lib/ai/ocr.js`) | Mistral `POST https://api.mistral.ai/v1/ocr` (`:35`); Azure Document Intelligence `…/documentintelligence/documentModels/<m>:analyze?api-version=2024-11-30`, then polls `Operation-Location` (`:59-78`); Google Document AI `https://<loc>-documentai.googleapis.com/v1/projects/…/processors/<id>:process` (`:94-100`); AWS Textract `textract.<region>.amazonaws.com` (SigV4, `:114-122`) | Bearer (Mistral) / `Ocp-Apim-Subscription-Key` (Azure, `ocr.js:58`) / Google token / SigV4 | `settings.ai.ocr` (`off` by default) and `ocrMode` (`when_needed`/`always`) (`api/_lib/settings.js:222-223`) | 30 s, capped by the budget (`index.js:23`, `:209`); OCR text cut to 100 000 chars; failures are logged, not fatal (`index.js:163-175`) | — | `httpx`, `google-auth`, `botocore` |
| **AI quota** | — | — | env `AI_DAILY_LIMIT_*` | — | — | Redis counters (§3) |
| **CRB** (`api/_lib/crb/*`) | **SOAP** via `soap` (node-soap), operation `getProduct109` (`product109.js:9`). WSDL from the setting or `CRB_WSDL_URL`; the docker example points at `https://secure3.crbafrica.com/crbws/zm?wsdl` (`deploy/docker/.env.example:50`). Arguments built **in the WSDL's input order** from `username, password, code, infinityCode, nationalID, name1, name2, reportReason, reportSector`; refused if the WSDL lacks any of them (`product109.js:138-170`). The response is unwrapped from `return` (`:241`) and normalised (`crb/normalize.js`) | HTTP Basic (transport user/password) on the WSDL fetch **and** on every request (`product109.js:184-199`); message credentials inside the body | `settings.crb` (`provider`: `environment`/`none`/`demo`/`product109`); `environment` → `CRB_*` env (`crb/index.js:83-88`; `product109.js:40-56`). `CRB_CA_FILE` is env-only (`crb/index.js:76-77`) | axios: `timeout` = `timeoutSeconds` (30), `maxRedirects: 0`, `proxy: false`, keep-alive, extra CA (`product109.js:74-98`); HTTPS required except localhost; 401/403 → `crb_auth_failed`. WSDL load retried 3× on transient errors (500 ms, 1 s) (`:180-209`); **the enquiry is never retried** (billed) (`:250-270`); `crb_timeout` etc. are flagged `uncertain` | WSDL client cached per `wsdl|user|caFile|timeout` until a failure (`product109.js:178-217`); the `crb` setting is cached 30 s (`crb/index.js:53-62`), and `getCrb()` is **synchronous** and reads that cache | `zeep` with a `requests.Session` (`HTTPBasicAuth`, `verify=<bundle>`, redirects off via a custom `Transport`); `zeep.cache.InMemoryCache` per process. The `demo` provider is a deterministic SHA-256 of the NRC (`crb/index.js:22-46`) and must be ported exactly |
| **ZRA** (`api/_lib/zra/*`) | REST JSON on `ZRA_BASE_URL` (an HTTPS origin, no path); every path must start with `/zws/` (`client.js:47-70`). `POST /zws/auth/login`, `POST /zws/auth/refresh-token`, `POST /zws/v1/taxpayer-lookup` (`{lookupType: TPIN\|NRC\|PASSPORT\|BRN, lookupValue}`); 404 or `header.errorCode '5000'` means not found (`:100`, `:304-336`) | `X-Api-Key` on every call; then `Authorization: Bearer <accessToken>` (`:149-154`); a 401 forces one re-login and retry (`:278-285`) | `settings.zra` when `enabled`, else env `ZRA_*` (`zra/config.js:4-16`, `client.js:31-37`). Requires `LOS_SECRETS_KEY` (`client.js:263-265`) | per request `ZRA_REQUEST_TIMEOUT_SECONDS` (10) or 15 s; `redirect: 'error'`; **cluster-wide pacing**: one request per 2 s through the `los:zra:request-gate` NX key (`:104-115`); token refresh under a 60 s NX lock, waiting up to 30 s (`:224-260`); refresh 60 s before expiry | tokens in memory **and** encrypted in `settings` (`los:zra:tokens:*`), shared by every process (`tokenStore.js`): safe | `httpx`; the same Redis keys; the same settings row format |
| **KYC (customer records)** (`api/_lib/kyc/client.js`) | admin-described HTTP/JSON: GET or POST to `baseUrl + path` with `{id}` substituted; HTTPS required on a deployment except localhost (`:23-36`); body capped at 512 KB; 404 means not found; found when `readPath(foundPath) == foundValue`; record at `recordPath`; mapped by `applyMapping` from `src/config/kyc.js` (`:73-113`) | `apiKey` header, Bearer, Basic, or OAuth client-credentials (`:38-60`); extra headers | `settings.kyc` only | `timeoutSeconds` clamped to 1–60 (default 10); `redirect: 'error'`; no retries; never throws (returns `{status:'error'}`) | OAuth token per `tokenUrl|clientId|scope` until 30 s before expiry (`:16`, `:38-49`): safe | `httpx`; port `readPath`/`applyMapping` from `src/config/kyc.js` |
| **LMS (Frappe)** (`api/_lib/lms/*`) | Frappe REST: method paths from `settings.lmsConnection.methods` (`login`, `byEmail`, `create`, `upload`), resolved against `baseUrl` and **refused if they leave its origin** (`frappe.js:56-60`). Upload as multipart `file` + `is_private=1` (`:131-139`); create `POST` JSON (`:142-147`); duplicate guard by `referenceField` (`:155-159`); disbursement via `statusField`/`disbursedStatuses` (`:162-168`) | `Authorization: token <key>:<secret>`, or a login (`{usr,pwd}` in the body) giving a `sid` cookie, signing in again once on 401/403 (`:62-75`, `:88-105`) | `settings.lmsConnection` when `enabled && baseUrl`, else env `LMS_*` (`lms/index.js:14-34`) | default `timeoutSeconds` (≥ 5, default 60); upload 120 s, create 180 s (`frappe.js:14-15`, `:51`); safe calls retried 3× on no response or 502–504, with 600 ms × 2^n backoff (`:81-114`); **create never retried**, and a lost reply becomes `uncertain` (`lms/sync.js:191-212`) | `sid` per client instance (one per sync) | `httpx` (multipart). Status machine in `lms/sync.js:130-222` |
| **Email** (`api/_lib/email.js`, `emailLayout.js`) | SMTP via nodemailer. `secure = EMAIL_USE_SSL` (implicit TLS), `requireTLS = !ssl && EMAIL_USE_TLS` (`email.js:7-24`). Each mail is plain text plus branded HTML with the logo as an inline `cid:brand-logo` attachment (`emailLayout.js:27`, `:306-310`); `from = DEFAULT_FROM_EMAIL \|\| EMAIL_HOST_USER` | SMTP AUTH user/password | env only (`EMAIL_*`). "Configured" means `EMAIL_HOST && EMAIL_HOST_USER` (`api/_handlers/health.js:71`) | nodemailer defaults (connect 2 min, greeting 30 s, socket 10 min); no retry; callers decide (OTP send failure gives 502) | transporter built once, reading env at import time (`email.js:7-27`); logo-transparency map by sha1 (`emailLayout.js:31-40`): safe | `django.core.mail.EmailMultiAlternatives` + `MIMEImage` with `Content-ID: <brand-logo>`, `Content-Disposition: inline`; the `EMAIL_*` names are already Django's. Set `EMAIL_TIMEOUT` |
| **SMS** (`api/_lib/sms.js`) | Africa's Talking `POST https://api[.sandbox].africastalking.com/version1/messaging`, form `username,to,message[,from]` (`:22-41`); the sandbox is used when `username === 'sandbox'` | `apiKey` header | `settings.sms` (`provider`, `username`, `apiKey` encrypted, `senderId`); customer texts gated by `settings.notifications.customerSms` (`:44-63`) | 15 s, no retry; `textCustomer` never throws; message cut to 300 chars; number normalised to `+260…` (`:14-20`) | — | `httpx` |
| **File storage** (`api/_lib/blob.js`) | `BLOB_READ_WRITE_TOKEN` set → Vercel Blob (`put` with `addRandomSuffix: true`, `access` = `BLOB_ACCESS` public/private, `get`, `copy`, `list` 1000 per page, `del`) (`:12-17`, `:65-66`, `:104-209`); otherwise **local disk** under `LOS_LOCAL_BLOB_DIR` (default `./.local-blob`, Docker `/data/blob`), URL `"/local-blob/<pathname>"` (`:19-20`, `:89-94`) | Vercel token | env only | — | — | local: `pathlib` with the **same layout**; Vercel Blob has no Python SDK, so use its REST API, or migrate the files |
| **Virus scan** (`api/_lib/fileChecks.js:83-99`) | clamd INSTREAM to `CLAMAV_HOST:CLAMAV_PORT` (3310) | — | env | fails open unless `CLAMAV_REQUIRED=true` (then 503 `scan_unavailable`); an infected file gives 400 `infected` | — | `clamd` package or a raw socket |
| **Geocoder** (`api/_lib/geo.js:26-30`, `:71`) | Nominatim `GET <GEOCODER_URL or https://nominatim.openstreetmap.org>/<path>?format=json…`, `User-Agent: LoanOrigination/1.0 (contact via APP_URL)` | — | `GEOCODER=nominatim` turns it on | — | — | `httpx` |

**Blob pathname scheme** (put through `sanitizePathname`: each segment `[^A-Za-z0-9._@-]+` becomes `-`, `..+` becomes
`.`, `--+` becomes `-`, leading and trailing `-`/`.` are stripped, empty becomes `file`, segments are capped at 120
characters keeping an extension of up to 12; `api/_lib/blob.js:35-59`):
`drafts/<email>/<fieldKey>-<filename>` (`api/draft/documents.js:74`); `applications/<id>/<slot>-<filename>`
(copied out of the draft on submit, `api/_handlers/applications.js:283`);
`applications/<id>/<slot>-<Date.now()>-<filename>` (`_handlers/stageDocuments.js:76`);
`applications/<id>/valuation-<n>-…`, `legal-<n>-<key>-…`, `extra-…`, `response-…` (`_handlers/workflow.js:446,570,638,780`);
`applications/<id>/<slot>-<filename>` for generated offer and stage PDFs (`_lib/offerDocuments.js:312`, `_lib/stageDocuments.js:152`);
`applications/<id>/<slot>-signed-<name>-signed.pdf` (`_lib/signing.js:119-120`);
`branding/logo-<version>.<ext>` (`_handlers/branding.js:44`); `templates/<kind>/<Date.now()>-<filename>`
(`_handlers/templates.js:90`); `demo/sample-<docType>.pdf`, never deleted by retention (`_handlers/demo.js:99`,
`_lib/retention.js:19`). The DB keeps both `pathname` and `url`, and reads use `url || pathname`
(`blob.js:112-139`). In dev, files are served at `/local-blob/*` by the Vite plugin only (`vite.config.js:66-85`).
In production they are **never** served directly (`deploy/nginx.conf:18`). Documents stream through the API with
`Cache-Control: private, no-store` and `Content-Disposition` (`api/_handlers/applications.js:695-707`).
Uploads are capped at **4.5 MB** (`api/_lib/upload.js:7`, `api/draft/documents.js:15`,
`api/ai/analyze-document.js:12`).

**Other in-process state that matters for multi-process Django:**
- roles: 30 s cache (`api/_lib/roles.js:20-24`, `:63-73`). Cleared on write **only on the instance that
  wrote**, so other processes see the change within 30 s.
- 2FA roles: 30 s cache (`api/_lib/auth/twoFactor.js:8-17`).
- workflow versions by number: kept forever, since a published version is immutable
  (`api/_lib/workflowVersions.js:20`, `:37-40`).
- **Once-per-process data fix-ups that write to the DB:** `ensuring`, `refreshedLegacy`, `renamedStages`
  (`workflowVersions.js:97-99`), and `movedMinimums` in rulesets (`api/_lib/prescreen/rulesets.js:22-30`). These
  must be ported as idempotent routines at the same entry points, or run once as Django data migrations.
- In-flight document generation maps (`offerDocuments.js:285`, `stageDocuments.js:187`) protect only within a
  process. **Django needs a Redis lock**, for example `los:lock:offer-docs:<id>`.

---

## 6. Environment variables

"Keep" means Django reads the same name. "Drop" means it is Vercel-only or replaced. Values from `.env`,
`.env.local` and `.env.e2e` were deliberately not read. Only the three example files were.

| Variable | Default | Meaning | Source | Without Vercel |
|---|---|---|---|---|
| `NODE_ENV` | — | `production` makes `isDeployed()` true, which turns off dev fallbacks (PGlite, file KV, DEV_KEY, demo, logged codes) and makes the cookie Secure by default | `api/_lib/runtime.js:7`; `sessions.js:28`; `http.js:61,78`; `auth.js:39`; `zra.js:31`; `zra/client.js:27`; `product109.js:230` | Keep, but Django never guesses: it starts only when `NODE_ENV` (or `DJANGO_ENV`) is exactly `production`, `test` or `development` (`los/settings.py`, `tests/test_environment.py`). Node treats a missing or misspelt one as a developer's machine ([proposal](../proposals/NODE-FAIL-CLOSED.md)) |
| `DJANGO_ENV` | `NODE_ENV` | Django only: names the environment instead of `NODE_ENV`. When both are set they must agree. | `backend/los/settings.py` | New; not needed where `NODE_ENV` is set |
| `DJANGO_DEBUG` | `false` | Django only: its debug error pages. Django refuses to start with it on in production. | `backend/los/settings.py` | New |
| `VERCEL`, `VERCEL_ENV`, `VERCEL_URL`, `VERCEL_PROJECT_PRODUCTION_URL` | — | set by Vercel: "deployed", the link origin fallback, blob mode | `runtime.js:7`; `http.js:47`; `blob.js:107…218`; `db/client.js:46` | Drop |
| `APP_URL` | — | site origin for emailed links (trailing `/` stripped); needed by the scheduler; `https://` turns on HSTS | `http.js:46`; `lms/sync.js:204`; `server.js:76,130` | **Keep (required)** |
| `HOST`, `PORT` | `127.0.0.1`, `3001` | listen address | `server.js:37-38` | Keep as gunicorn bind |
| `LOS_SHUTDOWN_GRACE_MS` | 20000 | shutdown wait | `server.js:43` | Keep (gunicorn `graceful_timeout`) |
| `LOS_SCHEDULER` | — | `true` runs daily maintenance in-process | `server.js:129` | Replace with Celery beat (the flag can turn beat on or off) |
| `LOS_MAINTENANCE_HOUR` | 3 | local hour the daily run starts | `scheduler.js:21` | Keep |
| `TZ` | `Africa/Lusaka` (compose) | local time for the scheduler, reference year and dates | `compose.yaml:30,84` | Keep. Set Django `TIME_ZONE` from it |
| `CRON_SECRET` | — | bearer for `/api/cron/purge-expired-drafts` | `api/cron/purge-expired-drafts.js:7,16` | Keep while the systemd cron exists |
| `DATABASE_URL` | — (PGlite locally) | Postgres | `db/client.js:65`; `scripts/db-migrate.js:15`; `scripts/create-admin.js:18`; `health.js:68` | Keep (required) |
| `DB_POOL_MAX` | 10 (5 on Vercel) | pool size | `db/client.js:46` | Keep (map to the psycopg pool / `CONN_MAX_AGE` sizing) |
| `LOS_PGLITE_DIR` | `.local-pg` | PGlite directory | `db/client.js:24` | Drop |
| `REDIS_URL` | — | Redis | `kv.js:22`; `health.js:70` | **Keep (required, also the Celery broker)** |
| `KV_REST_API_URL`/`_TOKEN`, `UPSTASH_REDIS_REST_URL`/`_TOKEN` | — | Upstash REST | `kv.js:23-24`; `health.js:70` | Drop (unless still on Upstash: `upstash-redis`) |
| `LOS_LOCAL_KV_FILE` | `.local-kv.json` | file KV, single server | `kv.js:46`; `memoryKv.js:14` | Drop. **But `deploy/los.env.example` uses it**: the systemd deployment has no Redis today (see risks) |
| `BLOB_READ_WRITE_TOKEN`, `BLOB_ACCESS` | —, `public` | Vercel Blob | `blob.js:12,17` | Drop, after migrating any files held in Vercel Blob |
| `LOS_LOCAL_BLOB_DIR` | `./.local-blob` | file store root | `blob.js:19`; `Dockerfile` ENV; `compose.yaml:18,81` | Keep (required self-hosted) |
| `LOS_SECRETS_KEY` | DEV_KEY locally | AES key material and seal key | `secrets.js:20,59`; `zra/client.js:263`; `health.js:81`; `settings.js:711` | **Keep (required)** |
| `SESSION_COOKIE_SECURE` | auto | `true`/`false` | `sessions.js:24` | Keep (don't confuse with Django's `SESSION_COOKIE_SECURE` setting; read it explicitly) |
| `CLIENT_IP_HEADER` | — | the one trusted client-IP header (`cf-connecting-ip`) | `http.js:40` | Keep |
| `LOS_ADMIN_EMAIL`, `LOS_ADMIN_PASSWORD`, `LOS_ADMIN_NAME` | —, —, `Administrator` | first admin, made on the first sign-in attempt | `auth.js:60-61,82` | Keep |
| `LOS_DEMO_ENABLED` | on locally, off deployed | demo sign-in | `auth.js:37-39` | Keep, but Django ignores it in production: demo sign-in is always off there (fix #19). In development and test it is on by default only at this machine's own address (`APP_URL` empty or localhost); elsewhere it needs `true` |
| `LOS_API_DOCS_ENABLED` | on in development and test on this machine, off elsewhere | Django only: `/api/docs` (Swagger UI), `/api/redoc`, `/api/schema` and their scripts and styles. Off means 404. On, production shows them only to signed-in administrators (`settings.manage`). | `backend/core/api_docs.py` | New |
| `LOS_DEV_LOG_CODES` | — | log OTP codes when email fails (never when deployed) | `otp/request.js:55`; `_handlers/verification.js:88` | Keep |
| `LOS_DATA_WIPE_ENABLED`, `LOS_RETENTION_SETTINGS_ENABLED` | on locally, off deployed | feature flags | `api/_lib/features.js:15-20` | Keep |
| `LOS_BUILD_ID` | `Date.now()` base36 | front-end build stamp | `vite.config.js:89` | Front-end build only |
| `EMAIL_HOST`, `EMAIL_PORT` (587), `EMAIL_USE_TLS`, `EMAIL_USE_SSL`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL` (falls back to user) | see left | SMTP | `email.js:7-23`; `health.js:71`; `settings.js:710` | Keep (Django-native names) |
| `AI_PROVIDER` | `gemini` | provider when `settings.ai.provider = environment` | `ai/index.js:87,133` | Keep |
| `AI_TIMEOUT_SECONDS` | 85 | whole AI call budget | `ai/index.js:17` | Keep |
| `AI_DAILY_LIMIT_PER_APPLICANT` / `_PER_IP` / `_GLOBAL` | 60 / 300 / 5000 | AI quotas | `aiQuota.js:13-15` | Keep |
| AI field fallbacks: `GEMINI_API_KEY`, `GEMINI_MODEL`, `MISTRAL_API_KEY`, `MISTRAL_MODEL`, `MISTRAL_OCR_MODEL`, `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL`, `OPENAI_API_KEY`, `OPENAI_MODEL`, `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_DEPLOYMENT`, `GOOGLE_SERVICE_ACCOUNT_JSON`, `GOOGLE_CLOUD_PROJECT`, `VERTEX_LOCATION` (`global`), `VERTEX_MODEL`, `DOCUMENT_AI_LOCATION` (`us`), `DOCUMENT_AI_PROCESSOR_ID`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_REGION` (`us-east-1`), `BEDROCK_MODEL`, `AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT`, `AZURE_DOCUMENT_INTELLIGENCE_KEY`, `AZURE_DOCUMENT_INTELLIGENCE_MODEL` (`prebuilt-read`), `AI_BASE_URL`, `AI_MODEL`, `AI_API_KEY` | per field | read through `env(field.env)` | `src/config/aiProviders.js:19-97`; `ai/index.js:50-51` | Keep |
| `CRB_PROVIDER`, `CRB_WSDL_URL`, `CRB_TRANSPORT_USERNAME`, `CRB_TRANSPORT_PASSWORD`, `CRB_MESSAGE_USERNAME`, `CRB_MESSAGE_PASSWORD`, `CRB_CODE`, `CRB_INFINITY_CODE`, `CRB_REPORT_REASON` (2), `CRB_REPORT_SECTOR` (2), `CRB_TIMEOUT_SECONDS` (30), `CRB_CA_FILE`, `CRB_TEST_IDENTITY` | see left | CRB connection (passwords are **not** trimmed) | `crb/index.js:77,85`; `crb/product109.js:40-56` | Keep |
| `ZRA_BASE_URL`, `ZRA_API_KEY`, `ZRA_USERNAME`, `ZRA_PASSWORD`, `ZRA_REQUEST_TIMEOUT_SECONDS` (10) | — | ZRA connection | `zra/client.js:31-37` | Keep |
| `ZRA_UAT_MODE`, `ZRA_UAT_SMOKE_ENABLED`, `ZRA_ALLOW_HTTP_UAT`, `ZRA_APPLICATION_LOOKUP_ENABLED` | — | UAT and smoke-test gates | `zra/client.js:23-29`; `_handlers/zra.js:29-33,308` | Keep |
| `ZRA_TEST_LOOKUP_TYPE`, `ZRA_TEST_LOOKUP_VALUE` | — | smoke script only | `scripts/zra-smoke-test.js:18-19` | Script only |
| `ZRA_DEBUG` | — | listed in `.env.example`, **not read by any code** | — | Drop |
| `LMS_PROVIDER`, `LMS_BASE_URL`, `LMS_API_KEY`, `LMS_API_SECRET`, `LMS_USERNAME`, `LMS_PASSWORD` | — | LMS when not set in Settings | `lms/index.js:18-32` | Keep |
| `GEOCODER`, `GEOCODER_URL` | —, nominatim.openstreetmap.org | `nominatim` turns on reverse geocoding | `geo.js:26,71`; `settings.js:708` | Keep |
| `CLAMAV_HOST`, `CLAMAV_PORT` (3310), `CLAMAV_REQUIRED` | — | virus scan | `fileChecks.js:85,88,96`; `health.js:80` | Keep |
| `LENDER_NAME` | brand name | legal lender name on documents | `offerDocuments.js:28` | Keep |
| `VITE_CRB_ENABLED`, `VITE_API_URL`, `VITE_LMS_API_URL`, `VITE_MAP_TILE_URL`, `VITE_MAP_ATTRIBUTION` | — | front-end build | `.env.example`, `deploy/docker/.env.example` | Front-end only |
| Docker stack only: `COMPOSE_PROFILES`, `TUNNEL_TOKEN`, `DOMAIN`, `APP_PORT`, `POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `BACKUP_HOUR`, `BACKUP_KEEP_DAYS` | — | compose, Caddy, backup | `deploy/docker/.env.example`, `compose.yaml` | Keep for the stack |

---

## 7. Shared front-end modules imported by the backend

`api/` imports 31 modules from `src/` directly, plus `src/config/legalReview.js` transitively. All of them are
**pure functions and constants with no I/O**. The only things a port must watch are the parts that depend on time,
locale or the server's time zone, marked below. **These must be ported to Python and kept in sync.** The
recommendation is golden-fixture tests: a Node script dumps inputs and outputs for each exported function, and
Python asserts the same results in CI.

| Module | Exported names the backend uses | What it computes | Pure? |
|---|---|---|---|
| `src/config/aiProviders.js` | `AI_CONNECTIONS, AI_FIELDS, AI_MODEL_PROVIDERS, OCR_ENGINES, isServiceReady, AI_SECRET_FIELDS` | catalogue of AI and OCR backends, their fields, env names and defaults; readiness check | yes |
| `src/config/applicantRules.js` | `crbApplies, positionLabel, CRB_NOT_APPLICABLE, isZambian, isValidPassportNumber, isSalaried` | answers that change what the form asks (employment, nationality, passport format, whether CRB applies) | yes |
| `src/config/applicationSteps.js` | `STEP_TITLES, STEP_SLUGS` | wizard step ids and titles | yes |
| `src/config/applications.js` | `slotFromDraftPath, APPLICATION_STATUSES, APPROVED_STATUSES, OPEN_STATUSES, WITHDRAWABLE_STATUSES, describeSlot, isCollateralProofSlot, requestableSlots, requiredSlots, supersededDocuments, DOCUMENT_SLOTS, LOAN_TYPE_LABELS, statusLabel, currentDocuments` | status vocabulary, document slots, current-vs-superseded documents | yes (compares `createdAt` dates, `:215`) |
| `src/config/appraisal.js` | `approvalHold, valuationHold` | what holds a case at appraisal or approval | yes |
| `src/config/branches.js` | `branchLabel, BRANCH_ID_PATTERN` | branch labels and id pattern | yes |
| `src/config/branding.js` | `LOGO_MAX_BYTES, LOGO_TYPES, BRAND_NAME_MAX, DEFAULT_BRAND_NAME` | constants | yes |
| `src/config/collateral.js` | `activeCatalog, collateralErrors, collateralRequirement, stampCollateral, COLLATERAL_CODE_PATTERN, COLLATERAL_REQUIREMENTS, buildCollateralCatalog, collateralItems, itemLabel, lendingValue, appraisedItems, describeCollateral, pledgeTerms, typeLabel, collateralLendingValue, collateralValue, DEFAULT_COLLATERAL_CATALOG` | collateral catalogue, validation, lending values (`round2 = Math.round(v*100)/100`, `:125`) | yes; **JS rounding** |
| `src/config/conditions.js` | `openConditions, conditionsOf, parseConditions` | offer conditions | yes |
| `src/config/consent.js` | `CONSENT_NOTICES` | exact consent wording and versions | yes |
| `src/config/creditRules.js` | `evaluateRules, FACTS, flattenPolicies, rulesToPolicies, validatePolicies, DEFAULT_POLICIES, countPolicyRules, isEligibilityRule` | the credit rules engine | yes; **locale**: `toLocaleString('en-ZM')`, `toFixed` in reason text (`:229-233`) |
| `src/config/dataWipe.js` | `WIPE_CATEGORIES, WIPE_KEYS, WIPE_PHRASE` | constants | yes |
| `src/config/eligibility.js` | `affordabilityError, eligibilityFor, readFigures` | product eligibility and maximum lending | yes |
| `src/config/guarantors.js` | `asksForGuarantors, cleanGuarantors, guarantorErrors, GUARANTOR_REQUIREMENTS, guarantorsOf, describeGuarantors` | guarantor rules | yes |
| `src/config/kyc.js` | `readPath, KYC_ID_TYPES, AUTH_TYPES, CONTACT_TARGETS, FORM_TARGETS, KYC_PRESETS, LOOKUP_LIMIT_RANGE, OTHER_CONTACT_POLICIES, TIDY_UPS, applyMapping, ID_FIELDS, maskContactEmail, maskMobile, DEFAULT_KYC` | KYC record mapping, dotted-path reads, masking | yes |
| `src/config/legalReview.js` (transitive) | via `appraisal.js` and `underwriting.js` | legal officer checks | yes |
| `src/config/loanProducts.js` | `BUILT_IN_PRODUCT_IDS, buildLoanTypes, priceLoan, productFor, isMatchingId, APPLICANT_FORMS, DOCUMENT_CATALOGUE, INTEREST_TYPES, LOAN_PURPOSES, LOAN_TYPE_KEY_PATTERN, OTHER_PURPOSE, OTHER_PURPOSE_MAX, PRODUCT_ID_PATTERN, STANDARD_PRODUCTS, buildProducts, defaultDocuments, liveProducts, subcategoryOf, describeInterest, repaymentSchedule, FORMER_STANDARD_MIN_INCOME, DEFAULT_LOAN_TYPES, DEFAULT_PRICING` | products, pricing, repayment schedule | **time**: `repaymentSchedule(..., payoutDate = new Date())` uses local dates (`:75-81`); **locale**: `formatKwacha` uses `toLocaleString()` with the **server default locale** (`:16`); `round2` (`:58`) |
| `src/config/loanTerms.js` | `summarizeTerms, chargeAmount, lusakaDate, scheduleFor, CALCULATIONS, FREQUENCIES, INTEREST_TYPES, monthlyEquivalent, checkTerms, defaultTerms, termsHold` | the loan terms engine (schedules, charges, annual rate) | **time**: `lusakaDate` via `Intl.DateTimeFormat('en-CA', {timeZone:'Africa/Lusaka'})` (`:59-62`), `defaultTerms(today = new Date())` (`:76`); UTC date maths (`:37-48`); `round2` (`:28`); `toLocaleString('en-US')` (`:128`) |
| `src/config/partners.js` | `STAFF_LIST_MAX_ROWS, isNrc, parseStaffCsv, PARTNER_ID_PATTERN, heldForPartner, mayActOnHeldCase, normaliseNrc, PARTNER_DOCUMENT_SLOTS, heldReason, partnerInactiveReason, ACTIVE_PRE_APPROVAL_STAGES, isOnPreApprovalRoute` | pre-approved partner loans, NRC format, CSV parsing | **time**: `partnerActive(today = new Date())` (`:79-82`) |
| `src/config/productEligibility.js` | `ELIGIBILITY_FACTS, rulesetEligibility, validateEligibilityRules, INCOME_FACTS, checkRules, incomeFor, matchProducts, onlyDocumentIssues, withIncome, DEFAULT_ELIGIBILITY_RULES, policyEligibilityRules` | product eligibility rules | yes |
| `src/config/reportPeriods.js` | `COMPARED_PERIODS, DEFAULT_PERIOD, isPeriod, periodDates, periodLabel, periodRange` | report periods on the Lusaka calendar (fixed UTC+2 offset) | **time** (`now = new Date()` defaults) and `toLocaleDateString('en-GB')` labels (`:38-97`) |
| `src/config/roles.js` | `isStaffRole, ROLES, roleLabel, PERMISSIONS, ADMIN_PERMISSIONS, BUILT_IN_ROLES, SCOPES, isPermission` | RBAC catalogue | yes |
| `src/config/stages.js` | `DEFAULT_STAGES_CONFIG, PHASE_KEYS, RENAMABLE_STATUSES` | legacy stages config | yes |
| `src/config/templates.js` | `TEMPLATE_KIND_KEYS, MERGE_FIELDS, SAMPLE_VALUES, SIGNATURE_FIELD, fieldKeyFor, unknownPlaceholders, OFFER_DOCUMENT_KINDS, TEMPLATE_KINDS, fillPlaceholders, documentKindKey, starterTemplate` | document template kinds and `{{placeholder}}` filling | yes |
| `src/config/theme.js` | `isHexColour, normaliseTheme, FONT_OPTIONS, DEFAULT_THEME, RADIUS_OPTIONS, takesWhiteText` | theme normalisation (also used by email colours) | yes |
| `src/config/underwriting.js` | `LEGAL_CHECKS, LEGAL_ROLES, LEGAL_SLOT_PATTERN, VALUATION_METHODS, legalDocumentsOf, requiredDocumentsFor, assetHold, underwritingStatus` | underwriting checklist | yes |
| `src/config/workflow.js` (691 lines) | `isOfferDocument, stateDocuments, resolveState, stateForStatus, missingForState, ACTION_KINDS, STATE_TYPES, SYSTEM_FINAL_IDS, stateById, validateWorkflow, PHASES, actionPermission, caseSubject, actionTarget, appliesTo, awaitsDocuments, forwardEdges, DEFAULT_STAGE_NAMES, analyzeWorkflow, legacyStateOf, legacyToWorkflow` | the workflow graph engine | yes |
| `src/utils/applicationPrefillMapper.js` | `mapApplicationToFormState, selectLatestApplication` | maps an LMS application to the wizard's form | yes (date compare) |
| `src/utils/documentChecks.js` | `findFormMismatches, companiesMatch, namesMatch` | deterministic name and company matching | yes |
| `src/utils/documentSlots.js` | `acceptsPhotos` | which slots take photos | yes |
| `src/utils/loanPayloadMapper.js` | `buildPersonalPayload, buildBusinessPayload` | LMS payload builders (uses `dayjs` for dates) | yes; **date formatting** |

Porting rules that apply to all of these: JS `Math.round` rounds .5 **up toward +∞** (`Math.round(-2.5) = -2`).
Python `round` uses banker's rounding, so use a `js_round` helper. JS number formatting through `toLocaleString`
and `Intl` must be reproduced exactly where the text reaches users or PDFs. Use JS-style `JSON.stringify` when
comparing canonical JSON (`workflowVersions.js:23-32` keeps a sorted-key canonical form).

---

## 8. Server-level behaviour

**`server.js` (self-hosted production):**
- **Routes:** fixed `/api/otp/request`, `/api/otp/verify`, `/api/otp/verify-email`, `/api/draft`,
  `/api/draft/documents`, `/api/ai/analyze-document`, `/api/ai/prescreen`, `/api/cron/purge-expired-drafts`; plus
  everything under `/api/v1/` to the catch-all router (`server.js:24-35`, `:84`). Any other `/api/*` path gets
  `404` with the **plain-text** body `Not found` (`:85-88`).
- **Security headers on every response:** `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`,
  `Referrer-Policy: strict-origin-when-cross-origin`, and `Strict-Transport-Security: max-age=31536000` only when
  `APP_URL` starts with `https://` (`:70-81`). The v1 router also sets `Cache-Control: no-store` and `nosniff`
  (`api/_lib/http.js:126-127`).
- **Body:** every non-multipart `POST/PUT/PATCH/DELETE` body is read and parsed as JSON **whatever its
  Content-Type**. An empty body becomes `{}`. Over 6 MB gives `413 {"message":"The request is too large."}`.
  Bad JSON gives `400 {"message":"Invalid JSON body."}` (`:39-40`, `:101-117`). Multipart is left to the handler
  (formidable, 4.5 MB per file, `413` with "That file is too large. Upload a file of 4 MB or less.",
  `api/draft/documents.js:41-47`).
- **Unhandled error:** `500 {"message":"Something went wrong on our side."}` (`:120-123`). The v1 router's own is
  `500 {"code":"server_error","message":"Something went wrong on our side. Please try again."}` and records an
  `error_reports` row (`api/_lib/http.js:146-158`).
- **`/healthz`** (any method): `select 1`, then `200 {"ok":true}`, or `503 {"ok":false}` (`:59-68`, `:82`). Used by the
  Dockerfile `HEALTHCHECK` (`Dockerfile:47`).
- **Static site:** `sirv(dist, {single: true, etag: true})` for GET and HEAD outside `/api/`. `/assets/*` gets
  `public, max-age=31536000, immutable`; everything else (including the SPA fallback `index.html`) gets
  `no-cache` (`:45-57`, `:86`).
- **Shutdown:** see §4.3.

**`localApiDevPlugin` (`vite.config.js:10-63`), development only:** the same fixed routes except **no cron route**;
no body limit; bad JSON **throws**, giving `500 {"message":"Local dev API error","detail":…}`; no security
headers; no `/healthz`. `/local-blob/*` is served from `.local-blob` (`:66-85`). `__APP_BUILD__` is replaced in
`index.html` with `LOS_BUILD_ID` or a per-start stamp (`:89-94`). All `.env` values are copied into
`process.env` (`:100-101`).

**`deploy/nginx.conf` (systemd):** `client_max_body_size 6m`; proxies `/api/` with `Host`,
`X-Forwarded-For $remote_addr` and `X-Forwarded-Proto`, plus `proxy_read_timeout 130s`; blocks
`/api/cron/purge-expired-drafts` and `/local-blob/`; everything else is `try_files $uri /index.html` from
`/opt/los/app/dist` (`:1-21`).

> **Confirmed: stale branding and theme after deploys on the nginx setup.** nginx serves `index.html` (and
> `/assets/*`) **with no `Cache-Control` or `Expires`** (`deploy/nginx.conf:20`), only `Last-Modified`/`ETag`. With no
> freshness information, browsers apply **heuristic freshness** (RFC 9111 §4.2.2, usually 10 % of the time since
> `Last-Modified`), so an old `index.html` can be reused without revalidating for hours after a deploy. That old
> page carries the **old `__APP_BUILD__` stamp** and points at the old bundles. The stamp is exactly what decides
> whether the cached theme and branding are cleared (`index.html:20-35` clears `los:theme-css`, `los:theme-font`,
> `los:branding`, `los:workflow-view` and `los:pipeline:*` only when the stamp changes). So users keep the old theme
> and branding until the heuristic expires. Docker/Caddy does not have this problem: Caddy proxies everything to
> `server.js`, which sends `no-cache` for the page (`server.js:54`). **Fix (outside `backend/`, for the deploy
> owner):** in nginx add `location = /index.html { add_header Cache-Control "no-cache"; }` (the `try_files`
> fallback lands there), and `location /assets/ { add_header Cache-Control "public, max-age=31536000, immutable"; }`.
> **Done for Django (8 December 2026):** `backend/deploy/linux/nginx-django.conf` and the Docker edge
> (`backend/deploy/docker/Caddyfile.edge`) do exactly this, and `GET /branding` is now versioned with an ETag (fix #17), so
> `BrandingProvider` revalidates on every load and gets a 304 when nothing changed. Node's `deploy/nginx.conf` is unchanged.
> Also note that **nginx adds no security headers to the static page**: `server.js` only adds them to the `/api`
> responses it serves. The branding logo itself is `max-age=300`, or immutable when `?v=` matches
> (`api/_handlers/branding.js:30`).

**`deploy/docker/Caddyfile`:** automatic HTTPS for `{$DOMAIN}`; `encode zstd gzip`; `request_body max_size 6MB`;
`/api/cron/*` gives 404; `reverse_proxy app:3001` with `header_up -CF-Connecting-IP` (so it can't be spoofed
unless Cloudflare is in front and `CLIENT_IP_HEADER` is set); response headers HSTS, `nosniff`,
`X-Frame-Options SAMEORIGIN`, `Referrer-Policy`, `-Server` (`:1-27`). Caddy replaces `X-Forwarded-For`, which
`clientIp` relies on (`api/_lib/http.js:32-38`).

**Django equivalents (recommendation):** a custom JSON parser registered for **every** content type (or a middleware
that sets `request.data`), with the 6 MB limit (`DATA_UPLOAD_MAX_MEMORY_SIZE`) and the same 413/400 bodies;
`APPEND_SLASH = False` and URL patterns with an optional trailing slash (the Node router accepts `/x` and `/x/`,
`api/_lib/http.js:112`); `SECURE_CONTENT_TYPE_NOSNIFF`, `X_FRAME_OPTIONS='SAMEORIGIN'`,
`SECURE_REFERRER_POLICY`, HSTS only when `APP_URL` is https; a `/healthz` view outside DRF; serve `dist/` with
WhiteNoise using the same cache rules, or keep nginx or Caddy in front.

### 8.1 Writes made by GET requests (Django audit, 8 December 2026)

> The full per-item register, with Node and Django behaviour, security, retry implications and the
> owner decisions D1–D3, is in [../GET-WRITES-REGISTER.md](../GET-WRITES-REGISTER.md). It adds three items this
> table omits: the session touch, Node's lazy offer letter generation (not ported; decision D3)
> and the throttle key on `application.viewed`.

Every Django GET handler was searched for `execute(`, `record_audit`, `add_event`, `kv.set`, `enqueue` and
service calls that write. The table below lists every write that a GET can trigger and says why it stays.
No GET creates business records any more.

| GET operation | Write | Kind | Decision |
|---|---|---|---|
| `GET /roles` | `kv.set` of the role cache | Cache population | Kept: approved Redis cache (in-process caches move to Redis, README "Infrastructure notes"). |
| `GET /applications/{id}`, `/applications/{id}/documents`, `/drafts/{id}`, privacy summary/export/preview, partner staff/requests | `audit_log` row (`*_viewed`, `*_exported`) | Access auditing | Kept: Node writes the same rows. Read auditing is a compliance requirement, not a side effect. |
| `GET /applications/{id}/documents/{docId}` (stage document) | `meta.viewedAt` set once on a system stage document (`applications/files.py:68-71`) | Read receipt | Kept for Node parity: the document's status becomes "viewed". The write is idempotent: it sets the value only when none is recorded. |
| `GET /drafts/{id}` (staff), public draft reads | `unindex` deletes a stale summary key (`applications/draft_store.py:65`) | Index self-repair | Kept: it removes only a dangling Redis index entry for a draft that no longer exists. |
| Privacy `GET .../summary`, `GET .../export` | `data_requests.status` open → `in_progress` (`privacy/views.py:83`, `mark_started`) | Workflow state | Kept for Node parity. Opening a request marks it as being worked on. **Flagged for the owner:** if they prefer an explicit "start" action, it becomes an approved correction. |
| `GET /api/cron/purge-expired-drafts` | Runs daily maintenance (§4.2) | Scheduled job | Kept: Vercel Cron only sends GET, and the contract fixes the method. Bearer secret, daily lock and run mutex guard it. |
| ~~`GET` offer letter / case documents~~ | ~~Lazily generated a missing offer letter~~ | — | **Removed.** Generation happens only in the background `offer_documents` task. Cases created before that task existed are repaired with `manage.py recover_offer_documents` (dry run by default, `--apply` to generate, `--id` for one case). |

---

## 9. Existing tests

Runner: Vitest (`vitest.config.js`). Tests run against in-memory PGlite, a temporary blob directory, `CRB_PROVIDER=demo`,
no LMS, Redis, email or AI (`:11-34`). **54 files. 42 of them** replace `api/_lib/kv.js` with an in-memory KV
(`vi.mock('../api/_lib/kv.js', …)`) and drive handlers **in-process over a fake `req`/`res`** through
`tests/helpers.js` `client(handler)` (`:85-133`). That client sends method, path, JSON body, cookie and Origin to the
`api/v1/[...path].js` router or a fixed handler, and keeps the `los_session` cookie. These are **HTTP-shaped**:
swap `client()` for an HTTP client pointed at Django, and replace direct KV/DB pokes (such as `emailCode()` writing
`otp:<purpose>:<email>`, `helpers.js:212`) with Redis and Postgres writes in the same formats, and most become
parity tests. Files marked "module" import library functions directly; they are good for golden-vector tests of
the Python ports.

| File | Covers | Style |
|---|---|---|
| `aiInsights.test.js` | AI review of a whole application | HTTP (v1 + `/api/ai/prescreen`) |
| `applications.test.js` | credit rules evaluation; application lifecycle end to end | HTTP + module (`creditRules`) |
| `applyProducts.test.js` | wizard URLs and document slots for products | module (front end) |
| `branchReports.test.js` | branch performance report | HTTP |
| `branches.test.js` | branches setting, staff branch, branch visibility, filing branch for drafts | HTTP (v1 + `api/draft`) |
| `branding.test.js` | branding and theme, logo, emails and documents using them | HTTP + module (`emailLayout`, `offerDocuments`) |
| `caseOwnership.test.js` | case-page "whose case" buttons | module (front end) |
| `configurable.test.js` | AI and OCR building blocks, **SigV4 test vector**, TOTP, secrets, file checks, ZRA settings | module + HTTP |
| `crb.test.js` | Product 109 processing and pulls against a **stand-in SOAP bureau** | module + HTTP |
| `dataRequests.test.js` | data request ledger, erasure preview | HTTP |
| `dataWipe.test.js` | wipe data; switched-off admin tools | HTTP |
| `draftClient.test.js` | front-end draft save runner | module (front end) |
| `drafts.test.js` | drafts in the pipeline; submitting a draft | HTTP (`api/draft` + v1) |
| `earlyOffer.test.js` | the document that accepts the offer at prescreening | HTTP |
| `email.test.js` | email rendering, logo backgrounds | module (nodemailer mocked) |
| `facilityLetter.test.js` | facility letter generation | module |
| `figures.test.js` | location at submission; figures the rules can't check | HTTP + module (`geo`) |
| `foundation.test.js` | **password hashing**, router, auth basics | module + HTTP |
| `kyc.test.js` | KYC mapping and Settings → Customer records | HTTP + module |
| `legalReview.test.js` | legal officer verification before approval | HTTP |
| `lmsPayout.test.js` | payout reported by the LMS (`pullDisbursements`) | HTTP + module |
| `loanTerms.test.js` | loan terms engine | module |
| `loanTermsCase.test.js` | loan terms on the case and in the decision | HTTP |
| `matching.test.js` | product eligibility rules, net pay bands | HTTP + module |
| `nrc.test.js` | NRC formatting | module (front end) |
| `offerStage.test.js` | the offer stage and document routing | HTTP |
| `pdf.test.js` | templates, letterhead, signature block | module |
| `preApproval.test.js` | partners and the pre-approval route | HTTP |
| `products.test.js` | product and collateral rules, income qualification | HTTP + module |
| `reports.test.js` | agent performance, report periods | HTTP + module |
| `roles.test.js` | built-in and custom roles, administrators | HTTP |
| `rulesDiff.test.js` | rules diff and CSV (admin UI) | module (front end) |
| `rulesVersions.test.js` | ruleset versions and restore | HTTP |
| `scheduler.test.js` | in-process daily maintenance lock | module (maintenance mocked) |
| `security.test.js` | **drafts and emailed-code security, OTP limits, cron auth, TOTP** | HTTP (fixed handlers + v1) |
| `selfHosted.test.js` | **Redis KV encoding**, store selection on a deployment, blob, `clientIp` | module |
| `signing.test.js` | customer signing, signing in person, signed PDFs | HTTP |
| `staffListFile.test.js` | partner staff list as Excel | module (front end) |
| `stageDocuments.test.js` | stage documents, custom document kinds | HTTP |
| `stageVisibility.test.js` | what each role sees per stage | HTTP |
| `stages.test.js` | configuring the flow, a case through the stages | HTTP |
| `templates.test.js` | templates in the workspace, an approved loan's documents | HTTP |
| `underwriting.test.js` | underwriting unsecured and secured loans | HTTP |
| `userAgent.test.js` | User-Agent parsing (front end) | module |
| `userDelete.test.js` | deleting a staff account | HTTP |
| `verification.test.js` | start code, ticket, starting a draft, identity flags | HTTP |
| `workflow.test.js` | workflow from settings and from the editor | module (`src/config/workflow.js`) |
| `workflowEditing.test.js` | list-view moves, turning steps off | module (front end + `workflowVersions`) |
| `workflowEditor.test.js` | workflow editor API, restoring a version | HTTP |
| `workflowEngine.test.js` | the default graph end to end | HTTP |
| `zra.test.js` | ZRA client: tokens, gate, lookups (fake fetch and KV) | module |
| `zraRoutes.test.js` | ZRA UAT routes | HTTP (client mocked) |
| `zraTokenStore.test.js` | DB token store | module |
| `zraVerify.test.js` | ZRA check after submission; TPIN on tax documents | HTTP |

**End-to-end (Playwright, `playwright.config.js`)** runs real Chrome against `vite --mode e2e` on port 4317
(in-memory DB, local stores in `.e2e/`). These work **through real HTTP** and are the best black-box parity suite:
point `baseURL` at the Django-backed build.
- `tests/e2e/admin.spec.js`: pricing change visible on the public site; adding a product; publishing new terms.
- `tests/e2e/business-and-assisted.spec.js`: business application with directors and documents; an agent-assisted
  application confirmed with a code; an RM starting a business loan.
- `tests/e2e/personal-loan.spec.js`: referred personal loan from application to payout.
- `tests/e2e/workflow.spec.js`: workflow built in the editor and cases following it; list-view drag and toggle.
- `tests/e2e/fixtures/sample.pdf`. The e2e flows read emailed codes through the dev setup, so the Django e2e mode
  needs the same `LOS_DEV_LOG_CODES` behaviour or a test hook.

---

## 10. Risk list (top 15)

| # | Risk | Mitigation |
|---|---|---|
| 1 | **Password hashes stop verifying.** The scrypt salt is the *hex string*, not the bytes; the parameters are Node defaults (N=16384, r=8, p=1, dk=64); the format has no Django prefix (§2.1). | A custom verifier. Golden vectors made with `hashPassword` in Node, checked in pytest. A smoke test that signs in with a real staff account on staging. |
| 2 | **Sessions don't carry over.** The cookie is `los_session` with a base64url token, the table stores `sha256 hex`, there are role-based idle limits, a 5-minute touch, and no sliding Max-Age (§2.2). Django's session framework would ignore all of it. | A custom DRF authentication class on the `sessions` table. Don't use `django.contrib.sessions`. Test with cookies Node created, running both side by side. |
| 3 | **Redis value or key format differs**, so drafts, OTPs, limits and locks vanish or double-count during cut-over (§3). | A shared `kv` module doing JSON encode and decode; the same key strings, including the odd ones (`los:client-errors:<sha>` without a scope, `otp-attempts:…` without `los:`); run Node and Django on one Redis in staging and cross-read every namespace. |
| 4 | **Signature seals fail to verify.** This needs compact JSON, field order, ISO timestamps with milliseconds, a hash of the whole data URL, `capturedBy`/`ip` as `null`, and microsecond vs millisecond `signed_at` (§2.6). | Truncate `signed_at` to milliseconds; port `sealedFields` exactly; before go-live, run Python `verify_seal` over **every** `signatures` row and require it to equal Node's result. |
| 5 | **Secrets can't be decrypted.** That covers settings credentials, TOTP secrets and ZRA tokens. Causes: the tag is stored separately, the key is SHA-256 of the *trimmed* env string, the IV is 12 bytes (§2.5). | Port it, then do a dry run that decrypts every `enc:v1:` value in `settings` and `users.totp_secret` with the production key. A count of `None` results must be 0. |
| 6 | **Numbers in JSON change type.** Money and coordinates are JS numbers (drizzle `mode: 'number'`), not strings, contrary to the README; DRF renders `Decimal` as a string by default. | `COERCE_DECIMAL_TO_STRING = False` plus a float renderer for these fields; JSON-diff Node and Django responses for every endpoint in the contract. |
| 7 | **Rounding and formatting drift** in shared logic: `Math.round` half-up vs Python's banker's rounding, `toLocaleString` with the default, `en-ZM` or `en-US` locale, and `Intl` Lusaka dates (§7). | A `js_round` helper and explicit formatters; golden fixtures generated from the JS modules in CI, so any JS change fails the Python side until it is ported. |
| 8 | **The duplicated `src/config` logic** (about 5 000 lines, including the 691-line workflow engine) drifts between JS and Python after go-live. | Same golden-fixture CI. Longer term, move constants to JSON shared by both. |
| 9 | **Background tasks change semantics.** Node runs them in-process at most once; Celery is at least once with acks_late. In-flight dedupe maps only work per process. Tasks currently receive `req` (§4.1, §5). | Enqueue on commit; pass ip, UA and origin explicitly; Redis locks per application for offer and stage documents; no retry or acks_late for notification and email tasks; keep `reportError(source='background', route=label)`. |
| 10 | **Daily maintenance runs twice, or never,** during cut-over: Node's scheduler, the systemd cron, the Vercel cron and Celery beat could all fire. The overdue digest isn't idempotent (§4.2). | Celery uses the **same** `los:cron:daily:<local date>` NX lock and catch-up semantics; turn off `LOS_SCHEDULER` and `deploy/los-cron` when beat goes live; keep the `CRON_SECRET` endpoint until then. |
| 11 | **Request parsing and URL differences**: Node parses any non-multipart body as JSON whatever the Content-Type, `{}` when empty, 6 MB limit with exact 413/400 bodies; routes accept a trailing slash; same-origin check on mutating requests (§8, README). | A custom any-content-type JSON parser; `APPEND_SLASH=False`; optional-slash routes; port `assertSameOrigin`; contract tests for the 400/413/403/404/405 bodies. |
| 12 | **Runtime data fix-ups not ported** (`ensuring`, `refreshedLegacy`, `renamedStages`, `movedMinimums`) and per-process caches (roles 30 s, 2FA 30 s, CRB 30 s, workflow versions): a fresh or partly migrated DB would behave differently (§5). | Port them as idempotent functions at the same call sites; test on a copy of production data; keep the TTLs, or use Redis-backed caches with explicit invalidation. |
| 13 | **Schema ownership confusion.** Django `migrate` tries to create existing tables, or a later drizzle migration and Django migrations both change the schema (§1.2). | Fake the initial migration (`--fake`); freeze drizzle at 0022; check that `makemigrations --check` is clean and diff `pg_dump --schema-only`; put unique-index changes in `RunSQL`. |
| 14 | **The CRB SOAP behaviour changes between node-soap and zeep**: argument order, Basic auth on the WSDL **and** its imports, no redirects, HTTPS only, CA bundle, error-code classification, and the "never retry an enquiry" rule (§5). | Port the classifier codes; capture the SOAP envelopes Node sends to the stand-in bureau (`tests/crb.test.js`) and compare them byte for byte with zeep's; only ever call `testConnection` (WSDL load only) against the real bureau before go-live. |
| 15 | **Deployment gaps**: the systemd setup runs with **no Redis** (`LOS_LOCAL_KV_FILE` in `deploy/los.env.example`), but Celery needs one; any files in Vercel Blob need moving; local time zone dependence (reference year, scheduler date, repayment dates); and the nginx `index.html` caching issue (§8). | Add Redis to `deploy/setup.sh` and migrate `.local-kv.json` keys into it with a one-off script; a Vercel Blob → local copy script that rewrites `url`; set `TZ`/`TIME_ZONE=Africa/Lusaka` everywhere; the nginx cache-header fix. |
