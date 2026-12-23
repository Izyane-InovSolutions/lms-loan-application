"""Models for the 24 existing tables, created by the Node backend's Drizzle migrations, and at the
end for the tables only Django has.

For the 24, the database is the source of truth: every column name, type, nullability, database default,
foreign key and index here mirrors `api/_lib/db/schema.js` and the SQL in `db/sql/` (see
`backend/docs/coverage/platform.md` §1). Rules followed throughout:

- Column names are given with `db_column`, so the Python names can stay readable.
- Defaults are database defaults (`db_default`), exactly as the SQL declares them; Django sends
  `DEFAULT` on insert and reads the value back with `RETURNING`.
- Only the columns that have a foreign key in the database are `ForeignKey`s. Columns that hold
  a user id without a constraint (`created_by`, `actor_id`, `updated_by`, ...) stay plain
  `UUIDField`s, so deleting a user behaves as it does today.
- Foreign keys get `db_index=False`: Postgres does not index them by itself, and the indexes
  that do exist are declared by name in `Meta.indexes`.
- Uniqueness is always a named `CREATE UNIQUE INDEX` in the database (never a constraint); it is
  modelled with `UniqueConstraint(name=...)`. platform.md §1.3: a later change to one of these
  must be written as `RunSQL` (`DROP INDEX` / `CREATE UNIQUE INDEX`).
- Django cannot name foreign-key constraints. The real names (`<table>_<column>_<ref>_id_fk`)
  exist in the database; `0001_initial` never creates them through Django.

The sequence `application_reference_seq` (application references) is not a table and has no
model; it is created by `db/sql/0001_applications.sql`.
"""

from django.contrib.postgres.functions import RandomUUID
from django.db import models
from django.db.models import Func


class DbNow(Func):
    """The SQL `now()` default (Django's `Now()` renders `STATEMENT_TIMESTAMP()` instead)."""

    template = "now()"
    arity = 0
    output_field = models.DateTimeField()
    allowed_default = True


class DbNowPlus30Days(Func):
    """The SQL default `(now() + '30 days'::interval)` of `data_requests.due_at`."""

    template = "(now() + '30 days'::interval)"
    arity = 0
    output_field = models.DateTimeField()
    allowed_default = True


class NamedIndex(models.Index):
    """A plain btree index with its real Postgres name, which may be up to 63 characters
    (Django's own limit of 30 exists only for portability to other databases)."""

    max_name_length = 63


def uuid_pk():
    return models.UUIDField(primary_key=True, db_default=RandomUUID(), serialize=False)


def now_column(column):
    return models.DateTimeField(db_column=column, db_default=DbNow())


class User(models.Model):
    """Every person who signs in: staff, partner staff and customers (`users`)."""

    id = uuid_pk()
    email = models.TextField(db_column="email")
    name = models.TextField(db_column="name")
    phone = models.TextField(db_column="phone", null=True, blank=True)
    role = models.TextField(db_column="role")
    status = models.TextField(db_column="status", db_default="invited")
    password_hash = models.TextField(db_column="password_hash", null=True, blank=True)
    manager = models.ForeignKey(
        "self", models.SET_NULL, db_column="manager_id", null=True, blank=True,
        db_index=False, related_name="reports",
    )
    referral_code = models.TextField(db_column="referral_code", null=True, blank=True)
    is_demo = models.BooleanField(db_column="is_demo", db_default=False)
    created_by = models.UUIDField(db_column="created_by", null=True, blank=True)
    last_login_at = models.DateTimeField(db_column="last_login_at", null=True, blank=True)
    created_at = now_column("created_at")
    updated_at = now_column("updated_at")
    totp_secret = models.TextField(db_column="totp_secret", null=True, blank=True)
    totp_enabled_at = models.DateTimeField(db_column="totp_enabled_at", null=True, blank=True)
    recovery_codes = models.JSONField(db_column="recovery_codes", null=True, blank=True)
    notification_prefs = models.JSONField(db_column="notification_prefs", db_default={})
    approval_min = models.IntegerField(db_column="approval_min", db_default=0)
    approval_max = models.IntegerField(db_column="approval_max", null=True, blank=True)
    partner_id = models.TextField(db_column="partner_id", null=True, blank=True)
    branch_id = models.TextField(db_column="branch_id", null=True, blank=True)

    class Meta:
        db_table = "users"
        indexes = [
            NamedIndex(fields=["role"], name="users_role_idx"),
            NamedIndex(fields=["manager"], name="users_manager_idx"),
            NamedIndex(fields=["branch_id"], name="users_branch_idx"),
        ]
        constraints = [
            models.UniqueConstraint(fields=["email"], name="users_email_key"),
            models.UniqueConstraint(fields=["referral_code"], name="users_referral_code_key"),
        ]


class Role(models.Model):
    """Role definitions: label, data scope and permission list, keyed by role name (`roles`)."""

    key = models.TextField(db_column="key", primary_key=True, serialize=False)
    label = models.TextField(db_column="label")
    description = models.TextField(db_column="description", null=True, blank=True)
    scope = models.TextField(db_column="scope", db_default="own")
    permissions = models.JSONField(db_column="permissions", db_default=[])
    updated_by = models.UUIDField(db_column="updated_by", null=True, blank=True)
    created_at = now_column("created_at")
    updated_at = now_column("updated_at")

    class Meta:
        db_table = "roles"


class Session(models.Model):
    """Signed-in sessions; `id` is the SHA-256 of the `los_session` cookie token (`sessions`)."""

    id = models.TextField(db_column="id", primary_key=True, serialize=False)
    user = models.ForeignKey(
        User, models.CASCADE, db_column="user_id", db_index=False, related_name="sessions",
    )
    created_at = now_column("created_at")
    last_seen_at = now_column("last_seen_at")
    expires_at = models.DateTimeField(db_column="expires_at")
    ip = models.TextField(db_column="ip", null=True, blank=True)
    user_agent = models.TextField(db_column="user_agent", null=True, blank=True)

    class Meta:
        db_table = "sessions"
        indexes = [NamedIndex(fields=["user"], name="sessions_user_idx")]


class PasswordToken(models.Model):
    """One-time password-reset and invitation tokens, stored hashed (`password_tokens`)."""

    id = models.TextField(db_column="id", primary_key=True, serialize=False)
    user = models.ForeignKey(
        User, models.CASCADE, db_column="user_id", db_index=False, related_name="password_tokens",
    )
    purpose = models.TextField(db_column="purpose")
    expires_at = models.DateTimeField(db_column="expires_at")
    used_at = models.DateTimeField(db_column="used_at", null=True, blank=True)
    created_by = models.UUIDField(db_column="created_by", null=True, blank=True)
    created_at = now_column("created_at")

    class Meta:
        db_table = "password_tokens"
        indexes = [NamedIndex(fields=["user"], name="password_tokens_user_idx")]


class AuditLog(models.Model):
    """Append-only audit trail of staff and system actions (`audit_log`)."""

    id = models.BigAutoField(db_column="id", primary_key=True, serialize=False)
    at = now_column("at")
    actor_id = models.UUIDField(db_column="actor_id", null=True, blank=True)
    actor_label = models.TextField(db_column="actor_label")
    action = models.TextField(db_column="action")
    entity_type = models.TextField(db_column="entity_type", null=True, blank=True)
    entity_id = models.TextField(db_column="entity_id", null=True, blank=True)
    detail = models.JSONField(db_column="detail", db_default={})
    ip = models.TextField(db_column="ip", null=True, blank=True)
    user_agent = models.TextField(db_column="user_agent", null=True, blank=True)

    class Meta:
        db_table = "audit_log"
        indexes = [
            NamedIndex(fields=["at"], name="audit_log_at_idx"),
            NamedIndex(fields=["actor_id"], name="audit_log_actor_idx"),
            NamedIndex(fields=["entity_type", "entity_id"], name="audit_log_entity_idx"),
        ]


class Setting(models.Model):
    """Key/value system settings (branding, security, integrations...) as JSON (`settings`)."""

    key = models.TextField(db_column="key", primary_key=True, serialize=False)
    value = models.JSONField(db_column="value")
    updated_by = models.UUIDField(db_column="updated_by", null=True, blank=True)
    updated_at = now_column("updated_at")

    class Meta:
        db_table = "settings"


class Application(models.Model):
    """Submitted loan applications with their workflow state, checks and offer (`applications`)."""

    id = uuid_pk()
    reference = models.TextField(db_column="reference")
    submission_key = models.TextField(db_column="submission_key")
    loan_type = models.TextField(db_column="loan_type")
    status = models.TextField(db_column="status", db_default="submitted")
    version = models.IntegerField(db_column="version", db_default=0)
    customer = models.ForeignKey(
        User, models.SET_NULL, db_column="customer_id", null=True, blank=True,
        db_index=False, related_name="customer_applications",
    )
    applicant_email = models.TextField(db_column="applicant_email")
    applicant_name = models.TextField(db_column="applicant_name")
    applicant_phone = models.TextField(db_column="applicant_phone", null=True, blank=True)
    company_name = models.TextField(db_column="company_name", null=True, blank=True)
    amount = models.DecimalField(db_column="amount", max_digits=14, decimal_places=2)
    tenure = models.IntegerField(db_column="tenure")
    total_repayable = models.DecimalField(db_column="total_repayable", max_digits=14, decimal_places=2)
    monthly_instalment = models.DecimalField(
        db_column="monthly_instalment", max_digits=14, decimal_places=2,
    )
    data = models.JSONField(db_column="data")
    channel = models.TextField(db_column="channel", db_default="self")
    sourced_by = models.ForeignKey(
        User, models.SET_NULL, db_column="sourced_by", null=True, blank=True,
        db_index=False, related_name="sourced_applications",
    )
    assigned_rm = models.ForeignKey(
        User, models.SET_NULL, db_column="assigned_rm", null=True, blank=True,
        db_index=False, related_name="rm_applications",
    )
    assigned_officer = models.ForeignKey(
        User, models.SET_NULL, db_column="assigned_officer", null=True, blank=True,
        db_index=False, related_name="officer_applications",
    )
    referral_code = models.TextField(db_column="referral_code", null=True, blank=True)
    info_request = models.JSONField(db_column="info_request", null=True, blank=True)
    lms_sync_status = models.TextField(db_column="lms_sync_status", db_default="not_configured")
    lms_reference = models.TextField(db_column="lms_reference", null=True, blank=True)
    lms_error = models.TextField(db_column="lms_error", null=True, blank=True)
    lms_attempts = models.IntegerField(db_column="lms_attempts", db_default=0)
    lms_synced_at = models.DateTimeField(db_column="lms_synced_at", null=True, blank=True)
    submitted_at = now_column("submitted_at")
    decided_at = models.DateTimeField(db_column="decided_at", null=True, blank=True)
    created_at = now_column("created_at")
    updated_at = now_column("updated_at")
    checks = models.JSONField(db_column="checks", db_default={})
    approved_amount = models.DecimalField(
        db_column="approved_amount", max_digits=14, decimal_places=2, null=True, blank=True,
    )
    approved_tenure = models.IntegerField(db_column="approved_tenure", null=True, blank=True)
    offer_expires_at = models.DateTimeField(db_column="offer_expires_at", null=True, blank=True)
    accepted_at = models.DateTimeField(db_column="accepted_at", null=True, blank=True)
    withdrawn_at = models.DateTimeField(db_column="withdrawn_at", null=True, blank=True)
    closed_reason = models.TextField(db_column="closed_reason", null=True, blank=True)
    stage_progress = models.JSONField(db_column="stage_progress", db_default={})
    state = models.TextField(db_column="state", null=True, blank=True)
    workflow_version = models.IntegerField(db_column="workflow_version", null=True, blank=True)
    state_assignee = models.ForeignKey(
        User, models.SET_NULL, db_column="state_assignee", null=True, blank=True,
        db_index=False, related_name="state_assigned_applications",
    )
    state_entered_at = models.DateTimeField(db_column="state_entered_at", null=True, blank=True)
    product_id = models.TextField(db_column="product_id", null=True, blank=True)
    verifications = models.JSONField(db_column="verifications", db_default={})
    valuations = models.JSONField(db_column="valuations", db_default={})
    pre_approval = models.JSONField(db_column="pre_approval", null=True, blank=True)
    contact_verification = models.JSONField(db_column="contact_verification", null=True, blank=True)
    identity_flags = models.JSONField(db_column="identity_flags", null=True, blank=True)
    kyc = models.JSONField(db_column="kyc", null=True, blank=True)
    terms = models.JSONField(db_column="terms", null=True, blank=True)
    branch_id = models.TextField(db_column="branch_id", null=True, blank=True)

    class Meta:
        db_table = "applications"
        indexes = [
            NamedIndex(fields=["status"], name="applications_status_idx"),
            NamedIndex(fields=["applicant_email"], name="applications_email_idx"),
            NamedIndex(fields=["applicant_phone"], name="applications_phone_idx"),
            NamedIndex(fields=["sourced_by"], name="applications_sourced_by_idx"),
            NamedIndex(fields=["assigned_rm"], name="applications_assigned_rm_idx"),
            NamedIndex(fields=["assigned_officer"], name="applications_assigned_officer_idx"),
            NamedIndex(fields=["lms_sync_status"], name="applications_lms_sync_idx"),
            NamedIndex(fields=["submitted_at"], name="applications_submitted_at_idx"),
            NamedIndex(fields=["workflow_version", "state"], name="applications_state_idx"),
            NamedIndex(fields=["product_id"], name="applications_product_idx"),
            NamedIndex(fields=["branch_id"], name="applications_branch_idx"),
        ]
        constraints = [
            models.UniqueConstraint(fields=["reference"], name="applications_reference_key"),
            models.UniqueConstraint(fields=["submission_key"], name="applications_submission_key"),
        ]


class PartnerStaff(models.Model):
    """Uploaded staff lists of partner employers, one row per employee per list version
    (`partner_staff`)."""

    id = uuid_pk()
    partner_id = models.TextField(db_column="partner_id")
    list_version = models.IntegerField(db_column="list_version")
    nrc = models.TextField(db_column="nrc")
    employee_number = models.TextField(db_column="employee_number", null=True, blank=True)
    name = models.TextField(db_column="name", null=True, blank=True)
    created_at = now_column("created_at")

    class Meta:
        db_table = "partner_staff"
        indexes = [NamedIndex(fields=["partner_id", "nrc"], name="partner_staff_lookup_idx")]


class ApplicationDraft(models.Model):
    """Index of saved, unfinished applications; the draft body itself lives in Redis, and `id`
    is the draft's id there, so it has no default (`application_drafts`)."""

    id = models.UUIDField(db_column="id", primary_key=True, serialize=False)
    email = models.TextField(db_column="email")
    loan_type = models.TextField(db_column="loan_type")
    applicant_name = models.TextField(db_column="applicant_name", null=True, blank=True)
    applicant_phone = models.TextField(db_column="applicant_phone", null=True, blank=True)
    company_name = models.TextField(db_column="company_name", null=True, blank=True)
    amount = models.DecimalField(
        db_column="amount", max_digits=14, decimal_places=2, null=True, blank=True,
    )
    tenure = models.IntegerField(db_column="tenure", null=True, blank=True)
    current_step = models.IntegerField(db_column="current_step", db_default=0)
    step_count = models.IntegerField(db_column="step_count", db_default=5)
    document_count = models.IntegerField(db_column="document_count", db_default=0)
    channel = models.TextField(db_column="channel", db_default="self")
    sourced_by = models.ForeignKey(
        User, models.SET_NULL, db_column="sourced_by", null=True, blank=True,
        db_index=False, related_name="sourced_drafts",
    )
    assigned_rm = models.ForeignKey(
        User, models.SET_NULL, db_column="assigned_rm", null=True, blank=True,
        db_index=False, related_name="rm_drafts",
    )
    started_by_staff = models.BooleanField(db_column="started_by_staff", db_default=False)
    contact_consent_at = models.DateTimeField(db_column="contact_consent_at", null=True, blank=True)
    contact_consent_version = models.TextField(
        db_column="contact_consent_version", null=True, blank=True,
    )
    reminded_at = models.DateTimeField(db_column="reminded_at", null=True, blank=True)
    last_saved_at = now_column("last_saved_at")
    expires_at = models.DateTimeField(db_column="expires_at")
    created_at = now_column("created_at")
    updated_at = now_column("updated_at")

    class Meta:
        db_table = "application_drafts"
        indexes = [
            NamedIndex(fields=["email"], name="application_drafts_email_idx"),
            NamedIndex(fields=["sourced_by"], name="application_drafts_sourced_by_idx"),
            NamedIndex(fields=["expires_at"], name="application_drafts_expires_at_idx"),
        ]


class ApplicationDocument(models.Model):
    """Files uploaded for an application (blob pathname, type, AI analysis)
    (`application_documents`)."""

    id = uuid_pk()
    application = models.ForeignKey(
        Application, models.CASCADE, db_column="application_id", db_index=False,
        related_name="documents",
    )
    slot = models.TextField(db_column="slot")
    doc_type = models.TextField(db_column="doc_type")
    label = models.TextField(db_column="label")
    pathname = models.TextField(db_column="pathname")
    url = models.TextField(db_column="url")
    filename = models.TextField(db_column="filename")
    content_type = models.TextField(db_column="content_type", null=True, blank=True)
    size = models.IntegerField(db_column="size", null=True, blank=True)
    source = models.TextField(db_column="source", db_default="applicant")
    ai_analysis = models.JSONField(db_column="ai_analysis", null=True, blank=True)
    lms_file_url = models.TextField(db_column="lms_file_url", null=True, blank=True)
    uploaded_by = models.UUIDField(db_column="uploaded_by", null=True, blank=True)
    created_at = now_column("created_at")
    meta = models.JSONField(db_column="meta", db_default={})

    class Meta:
        db_table = "application_documents"
        indexes = [
            NamedIndex(fields=["application"], name="application_documents_application_idx"),
        ]


class ApplicationEvent(models.Model):
    """Timeline of an application: status changes, notes and actions (`application_events`)."""

    id = models.BigAutoField(db_column="id", primary_key=True, serialize=False)
    application = models.ForeignKey(
        Application, models.CASCADE, db_column="application_id", db_index=False,
        related_name="events",
    )
    at = now_column("at")
    actor_id = models.UUIDField(db_column="actor_id", null=True, blank=True)
    actor_label = models.TextField(db_column="actor_label")
    type = models.TextField(db_column="type")
    from_status = models.TextField(db_column="from_status", null=True, blank=True)
    to_status = models.TextField(db_column="to_status", null=True, blank=True)
    message = models.TextField(db_column="message", null=True, blank=True)
    detail = models.JSONField(db_column="detail", db_default={})
    visible_to_customer = models.BooleanField(db_column="visible_to_customer", db_default=False)

    class Meta:
        db_table = "application_events"
        indexes = [
            NamedIndex(fields=["application", "at"], name="application_events_application_idx"),
        ]


class Ruleset(models.Model):
    """Versions of the credit pre-screen rules; drafts have no version number (`rulesets`)."""

    id = uuid_pk()
    version = models.IntegerField(db_column="version", null=True, blank=True)
    status = models.TextField(db_column="status")
    rules = models.JSONField(db_column="rules")
    note = models.TextField(db_column="note", null=True, blank=True)
    created_by = models.UUIDField(db_column="created_by", null=True, blank=True)
    published_by = models.UUIDField(db_column="published_by", null=True, blank=True)
    published_at = models.DateTimeField(db_column="published_at", null=True, blank=True)
    created_at = now_column("created_at")
    updated_at = now_column("updated_at")

    class Meta:
        db_table = "rulesets"
        indexes = [NamedIndex(fields=["status"], name="rulesets_status_idx")]
        constraints = [models.UniqueConstraint(fields=["version"], name="rulesets_version_key")]


class WorkflowVersion(models.Model):
    """Versions of the configurable approval workflow definition (`workflow_versions`)."""

    id = uuid_pk()
    version = models.IntegerField(db_column="version", null=True, blank=True)
    status = models.TextField(db_column="status")
    definition = models.JSONField(db_column="definition")
    legacy = models.BooleanField(db_column="legacy", db_default=False)
    note = models.TextField(db_column="note", null=True, blank=True)
    created_by = models.UUIDField(db_column="created_by", null=True, blank=True)
    published_by = models.UUIDField(db_column="published_by", null=True, blank=True)
    published_at = models.DateTimeField(db_column="published_at", null=True, blank=True)
    created_at = now_column("created_at")
    updated_at = now_column("updated_at")

    class Meta:
        db_table = "workflow_versions"
        indexes = [NamedIndex(fields=["status"], name="workflow_versions_status_idx")]
        constraints = [
            models.UniqueConstraint(fields=["version"], name="workflow_versions_version_key"),
        ]


class Prescreen(models.Model):
    """The automatic pre-screen of an application against a ruleset, at most one per
    application (`prescreens`)."""

    id = uuid_pk()
    application = models.ForeignKey(
        Application, models.CASCADE, db_column="application_id", db_index=False,
        related_name="prescreens",
    )
    ruleset_version = models.IntegerField(db_column="ruleset_version")
    facts = models.JSONField(db_column="facts")
    rule_results = models.JSONField(db_column="rule_results")
    outcome = models.TextField(db_column="outcome")
    ai_review = models.JSONField(db_column="ai_review", null=True, blank=True)
    ai_error = models.TextField(db_column="ai_error", null=True, blank=True)
    created_at = now_column("created_at")
    updated_at = now_column("updated_at")

    class Meta:
        db_table = "prescreens"
        indexes = [NamedIndex(fields=["outcome"], name="prescreens_outcome_idx")]
        constraints = [
            models.UniqueConstraint(fields=["application"], name="prescreens_application_key"),
        ]


class Appraisal(models.Model):
    """Officers' appraisals and recommendations on an application (`appraisals`)."""

    id = uuid_pk()
    application = models.ForeignKey(
        Application, models.CASCADE, db_column="application_id", db_index=False,
        related_name="appraisals",
    )
    kind = models.TextField(db_column="kind")
    verdict = models.TextField(db_column="verdict")
    amount = models.DecimalField(
        db_column="amount", max_digits=14, decimal_places=2, null=True, blank=True,
    )
    tenure = models.IntegerField(db_column="tenure", null=True, blank=True)
    conditions = models.TextField(db_column="conditions", null=True, blank=True)
    rationale = models.TextField(db_column="rationale")
    officer_id = models.UUIDField(db_column="officer_id", null=True, blank=True)
    officer_name = models.TextField(db_column="officer_name")
    created_at = now_column("created_at")

    class Meta:
        db_table = "appraisals"
        indexes = [NamedIndex(fields=["application"], name="appraisals_application_idx")]


class Consent(models.Model):
    """Consents given or refused by the applicant (CRB check, data processing...)
    (`consents`)."""

    id = uuid_pk()
    application = models.ForeignKey(
        Application, models.CASCADE, db_column="application_id", db_index=False,
        related_name="consents",
    )
    type = models.TextField(db_column="type")
    granted = models.BooleanField(db_column="granted")
    notice_version = models.TextField(db_column="notice_version")
    method = models.TextField(db_column="method")
    captured_by = models.UUIDField(db_column="captured_by", null=True, blank=True)
    ip = models.TextField(db_column="ip", null=True, blank=True)
    created_at = now_column("created_at")

    class Meta:
        db_table = "consents"
        indexes = [NamedIndex(fields=["application"], name="consents_application_idx")]


class Location(models.Model):
    """Geographic positions captured for an application (`locations`)."""

    id = uuid_pk()
    application = models.ForeignKey(
        Application, models.CASCADE, db_column="application_id", db_index=False,
        related_name="locations",
    )
    source = models.TextField(db_column="source")
    latitude = models.DecimalField(db_column="latitude", max_digits=9, decimal_places=6)
    longitude = models.DecimalField(db_column="longitude", max_digits=9, decimal_places=6)
    accuracy_meters = models.IntegerField(db_column="accuracy_meters", null=True, blank=True)
    note = models.TextField(db_column="note", null=True, blank=True)
    captured_by = models.UUIDField(db_column="captured_by", null=True, blank=True)
    captured_by_name = models.TextField(db_column="captured_by_name", null=True, blank=True)
    captured_at = now_column("captured_at")

    class Meta:
        db_table = "locations"
        indexes = [NamedIndex(fields=["application"], name="locations_application_idx")]


class CrbReport(models.Model):
    """Credit bureau (CRB) reports fetched for an application (`crb_reports`)."""

    id = uuid_pk()
    application = models.ForeignKey(
        Application, models.CASCADE, db_column="application_id", db_index=False,
        related_name="crb_reports",
    )
    provider = models.TextField(db_column="provider")
    score = models.IntegerField(db_column="score", null=True, blank=True)
    report = models.JSONField(db_column="report")
    requested_by = models.UUIDField(db_column="requested_by", null=True, blank=True)
    created_at = now_column("created_at")

    class Meta:
        db_table = "crb_reports"
        indexes = [NamedIndex(fields=["application"], name="crb_reports_application_idx")]


class Notification(models.Model):
    """In-app notifications for a user, optionally about an application (`notifications`)."""

    id = uuid_pk()
    user = models.ForeignKey(
        User, models.CASCADE, db_column="user_id", db_index=False, related_name="notifications",
    )
    type = models.TextField(db_column="type")
    title = models.TextField(db_column="title")
    body = models.TextField(db_column="body", null=True, blank=True)
    application = models.ForeignKey(
        Application, models.CASCADE, db_column="application_id", null=True, blank=True,
        db_index=False, related_name="notifications",
    )
    read_at = models.DateTimeField(db_column="read_at", null=True, blank=True)
    emailed_at = models.DateTimeField(db_column="emailed_at", null=True, blank=True)
    created_at = now_column("created_at")

    class Meta:
        db_table = "notifications"
        indexes = [NamedIndex(fields=["user", "created_at"], name="notifications_user_idx")]


class LegalDocument(models.Model):
    """Versions of the legal texts (privacy notice, terms...); drafts have no version
    (`legal_documents`)."""

    id = uuid_pk()
    kind = models.TextField(db_column="kind")
    version = models.IntegerField(db_column="version", null=True, blank=True)
    status = models.TextField(db_column="status")
    title = models.TextField(db_column="title")
    body = models.TextField(db_column="body")
    published_by = models.UUIDField(db_column="published_by", null=True, blank=True)
    published_at = models.DateTimeField(db_column="published_at", null=True, blank=True)
    created_at = now_column("created_at")
    updated_at = now_column("updated_at")

    class Meta:
        db_table = "legal_documents"
        indexes = [NamedIndex(fields=["kind", "status"], name="legal_documents_kind_idx")]
        constraints = [
            models.UniqueConstraint(fields=["kind", "version"], name="legal_documents_version_key"),
        ]


class DocumentTemplate(models.Model):
    """Versions of the generated-document templates (offer letter...), as text or as a PDF
    with placed fields (`document_templates`)."""

    id = uuid_pk()
    kind = models.TextField(db_column="kind")
    version = models.IntegerField(db_column="version")
    status = models.TextField(db_column="status")
    source = models.TextField(db_column="source", db_default="text")
    title = models.TextField(db_column="title")
    body = models.TextField(db_column="body", null=True, blank=True)
    pdf_pathname = models.TextField(db_column="pdf_pathname", null=True, blank=True)
    pdf_url = models.TextField(db_column="pdf_url", null=True, blank=True)
    pdf_filename = models.TextField(db_column="pdf_filename", null=True, blank=True)
    fields = models.JSONField(db_column="fields", db_default=[])
    created_by = models.UUIDField(db_column="created_by", null=True, blank=True)
    published_by = models.UUIDField(db_column="published_by", null=True, blank=True)
    published_at = models.DateTimeField(db_column="published_at", null=True, blank=True)
    created_at = now_column("created_at")
    updated_at = now_column("updated_at")

    class Meta:
        db_table = "document_templates"
        indexes = [
            NamedIndex(fields=["kind", "status"], name="document_templates_kind_status_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["kind", "version"], name="document_templates_kind_version_key",
            ),
        ]


class Signature(models.Model):
    """Signatures captured on an application's documents, with their HMAC seal
    (`signatures`)."""

    id = uuid_pk()
    application = models.ForeignKey(
        Application, models.CASCADE, db_column="application_id", db_index=False,
        related_name="signatures",
    )
    signer_name = models.TextField(db_column="signer_name")
    signer_email = models.TextField(db_column="signer_email")
    method = models.TextField(db_column="method")
    image = models.TextField(db_column="image")
    code_verified = models.BooleanField(db_column="code_verified", db_default=False)
    captured_by = models.ForeignKey(
        User, models.SET_NULL, db_column="captured_by", null=True, blank=True,
        db_index=False, related_name="captured_signatures",
    )
    ip = models.TextField(db_column="ip", null=True, blank=True)
    user_agent = models.TextField(db_column="user_agent", null=True, blank=True)
    documents = models.JSONField(db_column="documents", db_default=[])
    signed_at = now_column("signed_at")
    seal = models.TextField(db_column="seal", null=True, blank=True)

    class Meta:
        db_table = "signatures"
        indexes = [NamedIndex(fields=["application"], name="signatures_application_idx")]


class ErrorReport(models.Model):
    """Client and server errors, grouped by fingerprint with a counter (`error_reports`)."""

    id = models.BigAutoField(db_column="id", primary_key=True, serialize=False)
    fingerprint = models.TextField(db_column="fingerprint")
    source = models.TextField(db_column="source")
    message = models.TextField(db_column="message")
    stack = models.TextField(db_column="stack", null=True, blank=True)
    route = models.TextField(db_column="route", null=True, blank=True)
    count = models.IntegerField(db_column="count", db_default=1)
    first_seen_at = now_column("first_seen_at")
    last_seen_at = now_column("last_seen_at")
    resolved_at = models.DateTimeField(db_column="resolved_at", null=True, blank=True)
    detail = models.JSONField(db_column="detail", db_default={})

    class Meta:
        db_table = "error_reports"
        indexes = [NamedIndex(fields=["last_seen_at"], name="error_reports_last_seen_idx")]
        constraints = [
            models.UniqueConstraint(fields=["fingerprint"], name="error_reports_fingerprint_key"),
        ]


class DataRequest(models.Model):
    """Ledger of data-subject requests (access, erasure...), keyed by a hash of the email
    (`data_requests`)."""

    id = uuid_pk()
    email_hash = models.TextField(db_column="email_hash")
    type = models.TextField(db_column="type")
    received_at = now_column("received_at")
    due_at = models.DateTimeField(db_column="due_at", db_default=DbNowPlus30Days())
    status = models.TextField(db_column="status", db_default="open")
    handled_by = models.ForeignKey(
        User, models.SET_NULL, db_column="handled_by", null=True, blank=True,
        db_index=False, related_name="handled_data_requests",
    )
    outcome = models.TextField(db_column="outcome", null=True, blank=True)
    completed_at = models.DateTimeField(db_column="completed_at", null=True, blank=True)
    created_at = now_column("created_at")
    updated_at = now_column("updated_at")

    class Meta:
        db_table = "data_requests"
        indexes = [
            NamedIndex(fields=["email_hash"], name="data_requests_email_hash_idx"),
            NamedIndex(fields=["status", "due_at"], name="data_requests_status_due_idx"),
        ]


# ---------------------------------------------------------------------------
# Loan purposes, buyouts and non-performing accounts (docs/loan-buyouts.md)
#
# Only Django has these tables: 0002 adds them beside the 24 above, which stay as Node made them.
# Every one hangs off an application and goes with it. Retention, erasure and Node delete
# applications with plain SQL, so the database has to apply ON DELETE itself, which Django can't
# declare: 0002 writes these foreign keys, and the models say db_constraint=False.
# Money is numeric(14,2).
# ---------------------------------------------------------------------------


def owner(to, column, related_name, **options):
    """The row goes with the one it belongs to (ON DELETE CASCADE)."""
    return models.ForeignKey(to, models.CASCADE, db_column=column, db_constraint=False, db_index=False, related_name=related_name, **options)


def link(to, column, related_name):
    """The row stays when what it points at goes (ON DELETE SET NULL)."""
    return models.ForeignKey(to, models.SET_NULL, db_column=column, null=True, blank=True, db_constraint=False, db_index=False, related_name=related_name)


def money_column(column, **options):
    return models.DecimalField(db_column=column, max_digits=14, decimal_places=2, **{"null": True, "blank": True, **options})


def text_column(column):
    return models.TextField(db_column=column, null=True, blank=True)


def user_column(column):
    """A user's id, kept without a constraint as elsewhere: the record outlives the account."""
    return models.UUIDField(db_column=column, null=True, blank=True)


def one_of(field, values, name):
    return models.CheckConstraint(condition=models.Q(**{f"{field}__in": values}), name=name)


def never_negative(name, *fields):
    """Amounts of money. One that isn't known yet is null, which passes."""
    return models.CheckConstraint(condition=models.Q(**{f"{field}__gte": 0 for field in fields}), name=name)


LOAN_PURPOSES = [
    "NORMAL_LOAN", "INTERNAL_LOAN_BUYOUT", "EXTERNAL_LOAN_BUYOUT", "BUYOUT_WITH_TOPUP",
    "NON_PERFORMING_ACCOUNT_CLEARANCE", "NON_PERFORMING_ACCOUNT_BUYOUT", "LOAN_CONSOLIDATION",
]
VERIFICATION_STATUSES = ["PENDING_VERIFICATION", "VERIFIED", "REJECTED", "MORE_INFORMATION_REQUIRED", "EXPIRED"]


class ApplicationPurpose(models.Model):
    """What a loan is for, when it isn't a normal loan (`application_purposes`). An application
    without a row is a NORMAL_LOAN, as every one made before this table was. `policy_version` is
    the credit policy the case is judged by, whatever is saved later (`loan_policy_versions`)."""

    application = models.OneToOneField(
        Application, models.CASCADE, db_column="application_id", primary_key=True, db_constraint=False, related_name="purpose",
    )
    purpose = models.TextField(db_column="purpose")
    stated = models.JSONField(db_column="stated", db_default={})
    policy_version = models.IntegerField(db_column="policy_version", null=True, blank=True)
    set_by = user_column("set_by")
    set_by_name = text_column("set_by_name")
    created_at = now_column("created_at")
    updated_at = now_column("updated_at")

    class Meta:
        db_table = "application_purposes"
        indexes = [NamedIndex(fields=["purpose"], name="application_purposes_purpose_idx")]
        constraints = [one_of("purpose", LOAN_PURPOSES, "application_purposes_purpose_check")]


class NonPerformingAccount(models.Model):
    """An account the bureau reports as non-performing, or that the applicant says it does
    (`non_performing_accounts`). `bureau` is the account as first reported and is never changed;
    `latest` is how a later report shows it. The report itself stays in `crb_reports`."""

    id = uuid_pk()
    application = owner(Application, "application_id", "non_performing_accounts")
    crb_report = link(CrbReport, "crb_report_id", "+")
    source = models.TextField(db_column="source")
    account_key = models.TextField(db_column="account_key")
    institution = text_column("institution")
    account_reference = text_column("account_reference")
    classification = text_column("classification")
    category = models.TextField(db_column="category")
    currency = text_column("currency")
    balance = money_column("balance")
    classified_on = models.DateField(db_column="classified_on", null=True, blank=True)
    bureau = models.JSONField(db_column="bureau", null=True, blank=True)
    latest = models.JSONField(db_column="latest", null=True, blank=True)
    assessment = models.TextField(db_column="assessment", null=True, blank=True)
    assessment_note = text_column("assessment_note")
    assessed_by = user_column("assessed_by")
    assessed_by_name = text_column("assessed_by_name")
    assessed_at = models.DateTimeField(db_column="assessed_at", null=True, blank=True)
    created_at = now_column("created_at")
    updated_at = now_column("updated_at")

    class Meta:
        db_table = "non_performing_accounts"
        constraints = [
            models.UniqueConstraint(fields=["application", "account_key"], name="non_performing_accounts_account_key"),
            one_of("source", ["bureau", "declared"], "non_performing_accounts_source_check"),
            one_of("category", ["delinquent", "non_performing", "written_off", "restructured"], "non_performing_accounts_category_check"),
            one_of("assessment", ["acceptable", "unacceptable"], "non_performing_accounts_assessment_check"),
            never_negative("non_performing_accounts_balance_check", "balance"),
        ]


class ClearanceLetter(models.Model):
    """A clearance letter uploaded for a non-performing account (`clearance_letters`). Each upload
    is its own row and the newest one counts, so a replaced letter keeps its decision."""

    id = uuid_pk()
    application = owner(Application, "application_id", "clearance_letters")
    account = owner(NonPerformingAccount, "account_id", "letters")
    document = link(ApplicationDocument, "document_id", "+")
    file_hash = text_column("file_hash")
    status = models.TextField(db_column="status", db_default="PENDING_VERIFICATION")
    issuer = text_column("issuer")
    reference_no = text_column("reference_no")
    issued_on = models.DateField(db_column="issued_on", null=True, blank=True)
    cleared_on = models.DateField(db_column="cleared_on", null=True, blank=True)
    expires_on = models.DateField(db_column="expires_on", null=True, blank=True)
    uploaded_by = user_column("uploaded_by")
    uploaded_by_name = text_column("uploaded_by_name")
    verified_by = user_column("verified_by")
    verified_by_name = text_column("verified_by_name")
    verified_at = models.DateTimeField(db_column="verified_at", null=True, blank=True)
    comments = text_column("comments")
    created_at = now_column("created_at")

    class Meta:
        db_table = "clearance_letters"
        indexes = [
            NamedIndex(fields=["account", "created_at"], name="clearance_letters_account_idx"),
            NamedIndex(fields=["application"], name="clearance_letters_application_idx"),
            NamedIndex(fields=["status"], name="clearance_letters_status_idx"),
        ]
        constraints = [one_of("status", VERIFICATION_STATUSES, "clearance_letters_status_check")]


class LoanBuyout(models.Model):
    """One existing loan this application settles (`loan_buyouts`). `stated_*` is what the applicant
    gave, `recorded_*` what an officer read in the LMS, `verified_*` what a verification officer
    confirmed; only the last is ever used to lend or pay. `facility_key` names the loan, and a
    partial unique index allows one active buyout of it."""

    id = uuid_pk()
    application = owner(Application, "application_id", "buyouts")
    kind = models.TextField(db_column="kind")
    status = models.TextField(db_column="status", db_default="active")
    facility_key = models.TextField(db_column="facility_key")
    facility_application = link(Application, "facility_application_id", "bought_out_by")
    account = link(NonPerformingAccount, "account_id", "buyouts")
    lms_reference = text_column("lms_reference")
    institution = models.TextField(db_column="institution")
    institution_contact = models.JSONField(db_column="institution_contact", db_default={})
    account_reference = text_column("account_reference")
    original_amount = money_column("original_amount")
    remaining_tenure = models.IntegerField(db_column="remaining_tenure", null=True, blank=True)
    stated_balance = money_column("stated_balance")
    stated_settlement = money_column("stated_settlement")
    stated_repayment = money_column("stated_repayment")
    quotation_document = link(ApplicationDocument, "quotation_document_id", "+")
    quotation_hash = text_column("quotation_hash")
    quotation_issued_on = models.DateField(db_column="quotation_issued_on", null=True, blank=True)
    quotation_expires_on = models.DateField(db_column="quotation_expires_on", null=True, blank=True)
    quotation_by = user_column("quotation_by")
    recorded = models.JSONField(db_column="recorded", null=True, blank=True)
    verification_status = models.TextField(db_column="verification_status", db_default="PENDING_VERIFICATION")
    verified_balance = money_column("verified_balance")
    verified_settlement = money_column("verified_settlement")
    verified_repayment = money_column("verified_repayment")
    verified_until = models.DateField(db_column="verified_until", null=True, blank=True)
    creditor_accepts = models.BooleanField(db_column="creditor_accepts", null=True, blank=True)
    verified_by = user_column("verified_by")
    verified_by_name = text_column("verified_by_name")
    verified_at = models.DateTimeField(db_column="verified_at", null=True, blank=True)
    verification_note = text_column("verification_note")
    closed_by = user_column("closed_by")
    closed_by_name = text_column("closed_by_name")
    closed_at = models.DateTimeField(db_column="closed_at", null=True, blank=True)
    closing_reference = text_column("closing_reference")
    created_by = user_column("created_by")
    created_by_name = text_column("created_by_name")
    created_at = now_column("created_at")
    updated_at = now_column("updated_at")

    class Meta:
        db_table = "loan_buyouts"
        indexes = [
            NamedIndex(fields=["application"], name="loan_buyouts_application_idx"),
            NamedIndex(fields=["facility_application"], name="loan_buyouts_facility_application_idx"),
            NamedIndex(fields=["status", "verification_status"], name="loan_buyouts_status_idx"),
        ]
        constraints = [
            models.UniqueConstraint(fields=["facility_key"], condition=models.Q(status="active"), name="loan_buyouts_active_facility_key"),
            one_of("kind", ["internal", "external", "non_performing"], "loan_buyouts_kind_check"),
            one_of("status", ["active", "settled", "released"], "loan_buyouts_status_check"),
            one_of("verification_status", VERIFICATION_STATUSES, "loan_buyouts_verification_check"),
            models.CheckConstraint(
                condition=~models.Q(verification_status="VERIFIED") | models.Q(verified_settlement__gt=0, verified_by__isnull=False),
                name="loan_buyouts_verified_check",
            ),
            never_negative(
                "loan_buyouts_amounts_check", "original_amount", "stated_balance", "stated_settlement", "stated_repayment",
                "verified_balance", "verified_settlement", "verified_repayment",
            ),
        ]


class LoanSettlement(models.Model):
    """One payment out of a buyout loan (`loan_settlements`): a settlement to a creditor, or the
    top-up to the applicant. A payment is never edited into another: a failed or reversed one
    stays, and the next attempt is a new row."""

    id = uuid_pk()
    application = owner(Application, "application_id", "settlements")
    buyout = owner(LoanBuyout, "buyout_id", "settlements", null=True, blank=True)  # none for the top-up
    component = models.TextField(db_column="component")
    status = models.TextField(db_column="status", db_default="initiated")
    idempotency_key = models.TextField(db_column="idempotency_key")
    amount = models.DecimalField(db_column="amount", max_digits=14, decimal_places=2)
    confirmed_amount = money_column("confirmed_amount")
    beneficiary = models.TextField(db_column="beneficiary")
    beneficiary_account = text_column("beneficiary_account")
    payment_reference = text_column("payment_reference")
    payment_date = models.DateField(db_column="payment_date", null=True, blank=True)
    confirmation_reference = text_column("confirmation_reference")
    proof_document = link(ApplicationDocument, "proof_document_id", "+")
    confirmation_document = link(ApplicationDocument, "confirmation_document_id", "+")
    proof_hash = text_column("proof_hash")
    confirmation_hash = text_column("confirmation_hash")
    initiated_by = user_column("initiated_by")
    initiated_by_name = text_column("initiated_by_name")
    initiated_at = now_column("initiated_at")
    confirmed_by = user_column("confirmed_by")
    confirmed_by_name = text_column("confirmed_by_name")
    confirmed_at = models.DateTimeField(db_column="confirmed_at", null=True, blank=True)
    failure_reason = text_column("failure_reason")
    failed_by_name = text_column("failed_by_name")
    failed_at = models.DateTimeField(db_column="failed_at", null=True, blank=True)
    reconciled_by = user_column("reconciled_by")
    reconciled_by_name = text_column("reconciled_by_name")
    reconciled_at = models.DateTimeField(db_column="reconciled_at", null=True, blank=True)
    reconciliation_reference = text_column("reconciliation_reference")

    class Meta:
        db_table = "loan_settlements"
        indexes = [
            NamedIndex(fields=["application"], name="loan_settlements_application_idx"),
            NamedIndex(fields=["status"], name="loan_settlements_status_idx"),
        ]
        constraints = [
            models.UniqueConstraint(fields=["idempotency_key"], name="loan_settlements_idempotency_key"),
            # One payment in flight per loan, and one top-up in flight or paid per application.
            models.UniqueConstraint(fields=["buyout"], condition=models.Q(status="initiated"), name="loan_settlements_in_flight_key"),
            models.UniqueConstraint(
                fields=["application"], condition=models.Q(component="top_up", status__in=["initiated", "confirmed"]), name="loan_settlements_top_up_key",
            ),
            one_of("component", ["settlement", "top_up"], "loan_settlements_component_check"),
            one_of("status", ["initiated", "confirmed", "partial", "failed", "reversed"], "loan_settlements_status_check"),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="loan_settlements_amount_check"),
            models.CheckConstraint(
                condition=models.Q(component="settlement", buyout__isnull=False) | models.Q(component="top_up", buyout__isnull=True),
                name="loan_settlements_buyout_check",
            ),
            models.CheckConstraint(
                condition=~models.Q(status__in=["confirmed", "partial"]) | models.Q(confirmed_amount__gt=0, confirmed_by__isnull=False),
                name="loan_settlements_confirmed_check",
            ),
            models.CheckConstraint(condition=models.Q(confirmed_amount__lte=models.F("amount")), name="loan_settlements_within_amount_check"),
        ]


class ObligationReview(models.Model):
    """Every decision on a buyout, a clearance letter or a non-performing account
    (`obligation_reviews`). Rows are only ever added."""

    id = uuid_pk()
    application = owner(Application, "application_id", "obligation_reviews")
    subject = models.TextField(db_column="subject")
    subject_id = models.UUIDField(db_column="subject_id")
    from_status = text_column("from_status")
    to_status = models.TextField(db_column="to_status")
    comments = text_column("comments")
    detail = models.JSONField(db_column="detail", db_default={})
    officer_id = user_column("officer_id")
    officer_name = text_column("officer_name")
    created_at = now_column("created_at")

    class Meta:
        db_table = "obligation_reviews"
        indexes = [NamedIndex(fields=["application", "created_at"], name="obligation_reviews_application_idx")]
        constraints = [one_of("subject", ["buyout", "letter", "account", "payment", "policy", "reapproval", "booking"], "obligation_reviews_subject_check")]


class AffordabilityAssessment(models.Model):
    """How affordability was worked out at one point of a buyout application
    (`affordability_assessments`): every commitment, how it was treated and why, so the answer can
    be reproduced. Rows are only ever added."""

    id = uuid_pk()
    application = owner(Application, "application_id", "affordability_assessments")
    stage = models.TextField(db_column="stage")
    passes = models.BooleanField(db_column="passes")
    result = models.JSONField(db_column="result")
    assessed_by = user_column("assessed_by")
    assessed_by_name = text_column("assessed_by_name")
    created_at = now_column("created_at")

    class Meta:
        db_table = "affordability_assessments"
        indexes = [NamedIndex(fields=["application", "created_at"], name="affordability_assessments_application_idx")]
        constraints = [one_of("stage", ["submission", "approval", "reapproval"], "affordability_assessments_stage_check")]

class LoanPolicyVersion(models.Model):
    """One version of the buyout and non-performing account rules (`loan_policy_versions`). A draft
    takes effect only once somebody other than its author approves it, and the version a case was
    filed under stays with that case."""

    version = models.AutoField(db_column="version", primary_key=True)
    status = models.TextField(db_column="status", db_default="draft")
    policy = models.JSONField(db_column="policy")
    note = text_column("note")
    created_by = user_column("created_by")
    created_by_name = text_column("created_by_name")
    created_at = now_column("created_at")
    decided_by = user_column("decided_by")
    decided_by_name = text_column("decided_by_name")
    decided_at = models.DateTimeField(db_column="decided_at", null=True, blank=True)
    decision_note = text_column("decision_note")

    class Meta:
        db_table = "loan_policy_versions"
        constraints = [
            one_of("status", ["draft", "current", "replaced", "rejected", "withdrawn"], "loan_policy_versions_status_check"),
            models.UniqueConstraint(fields=["status"], condition=models.Q(status__in=["draft", "current"]), name="loan_policy_versions_one_of_each_key"),
        ]


class LoanReapproval(models.Model):
    """The split of an approved loan, approved again after a settlement changed
    (`loan_reapprovals`). The applicant agrees as well when it leaves them less."""

    id = uuid_pk()
    application = owner(Application, "application_id", "reapprovals")
    status = models.TextField(db_column="status", db_default="pending")
    before = models.JSONField(db_column="before")
    proposed = models.JSONField(db_column="proposed")
    reason = models.TextField(db_column="reason")
    requested_by = user_column("requested_by")
    requested_by_name = text_column("requested_by_name")
    created_at = now_column("created_at")
    decided_by = user_column("decided_by")
    decided_by_name = text_column("decided_by_name")
    decided_at = models.DateTimeField(db_column="decided_at", null=True, blank=True)
    decision_note = text_column("decision_note")
    answered_at = models.DateTimeField(db_column="answered_at", null=True, blank=True)

    class Meta:
        db_table = "loan_reapprovals"
        indexes = [NamedIndex(fields=["application", "created_at"], name="loan_reapprovals_application_idx")]
        constraints = [
            one_of("status", ["pending", "awaiting_applicant", "approved", "rejected", "refused", "superseded"], "loan_reapprovals_status_check"),
            models.UniqueConstraint(fields=["application"], condition=models.Q(status__in=["pending", "awaiting_applicant"]), name="loan_reapprovals_open_key"),
        ]


class LmsManualBooking(models.Model):
    """A consolidated loan booked in the LMS by hand (`lms_manual_bookings`): one person records it
    with evidence, another checks it there. Nothing here claims the LMS answered."""

    id = uuid_pk()
    application = owner(Application, "application_id", "lms_manual_bookings")
    status = models.TextField(db_column="status", db_default="pending")
    lms_reference = models.TextField(db_column="lms_reference")
    booked_on = models.DateField(db_column="booked_on")
    amount = models.DecimalField(db_column="amount", max_digits=14, decimal_places=2)
    document = link(ApplicationDocument, "document_id", "+")
    file_hash = text_column("file_hash")
    note = text_column("note")
    recorded_by = user_column("recorded_by")
    recorded_by_name = text_column("recorded_by_name")
    created_at = now_column("created_at")
    decided_by = user_column("decided_by")
    decided_by_name = text_column("decided_by_name")
    decided_at = models.DateTimeField(db_column="decided_at", null=True, blank=True)
    decision_note = text_column("decision_note")

    class Meta:
        db_table = "lms_manual_bookings"
        indexes = [NamedIndex(fields=["application", "created_at"], name="lms_manual_bookings_application_idx")]
        constraints = [
            one_of("status", ["pending", "confirmed", "rejected"], "lms_manual_bookings_status_check"),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="lms_manual_bookings_amount_check"),
            models.UniqueConstraint(fields=["application"], condition=models.Q(status__in=["pending", "confirmed"]), name="lms_manual_bookings_open_key"),
            models.UniqueConstraint(fields=["lms_reference"], condition=models.Q(status__in=["pending", "confirmed"]), name="lms_manual_bookings_reference_key"),
        ]


class ObligationReminder(models.Model):
    """When somebody was last reminded of one outstanding thing (`obligation_reminders`), so a
    reminder that runs twice is sent once."""

    id = uuid_pk()
    application = owner(Application, "application_id", "obligation_reminders")
    kind = models.TextField(db_column="kind")
    subject_id = models.UUIDField(db_column="subject_id", null=True, blank=True)
    sent = models.IntegerField(db_column="sent", db_default=0)
    first_seen_at = now_column("first_seen_at")
    last_sent_at = models.DateTimeField(db_column="last_sent_at", null=True, blank=True)

    class Meta:
        db_table = "obligation_reminders"
        constraints = [models.UniqueConstraint(fields=["application", "kind", "subject_id"], nulls_distinct=False, name="obligation_reminders_kind_key")]
