"""The tables of the integration framework. Only Django has them: Node knows none, and none of Node's change.

A few rules the database keeps itself (migrations/0001_initial.py): one open run per connection and category, one
active mapping, one waiting change per subject, one internal key per source, and version and snapshot rows that are
never edited. Who did something is kept as an id and a name, without a foreign key, as the audit trail does, so
removing an account never removes the record of what it did."""
from django.db import models
from django.db.models import Q

from db.models import NamedIndex, now_column, uuid_pk


def text(column, **options):
    return models.TextField(db_column=column, **options)


def optional(column):
    return models.TextField(db_column=column, null=True, blank=True)


def moment(column):
    return models.DateTimeField(db_column=column, null=True, blank=True)


def person(column):
    return models.UUIDField(db_column=column, null=True, blank=True)


def one_of(table, column, allowed):
    return models.CheckConstraint(condition=Q(**{f"{column}__in": allowed}), name=f"{table}_{column}_check")


def indexed(table, *fields):
    return NamedIndex(fields=list(fields), name=f"{table}_{'_'.join(field.strip('-') for field in fields)}_idx"[:63])


CONNECTION_SYSTEMS = ("lms", "core_banking", "other")
CONNECTION_ENVIRONMENTS = ("production", "uat", "test", "development")
CONNECTION_AUTH = ("none", "basic", "bearer", "api_key", "oauth2_client_credentials")
CONNECTION_STATUSES = ("draft", "active", "inactive")


class Connection(models.Model):
    """How one system is reached. `secrets` holds only values encrypted by core.security.secrets.

    `config_version` goes up with every change to anything that decides where or as whom we connect. A test counts
    only for the version it ran against, and changing an active connection takes it out of service."""

    SYSTEMS = CONNECTION_SYSTEMS
    ENVIRONMENTS = CONNECTION_ENVIRONMENTS
    AUTH = CONNECTION_AUTH
    STATUSES = CONNECTION_STATUSES

    id = uuid_pk()
    key = text("key")
    name = text("name")
    adapter = text("adapter")
    system_type = text("system_type")
    environment = text("environment")
    base_url = text("base_url")
    api_version = optional("api_version")
    test_path = optional("test_path")
    auth_type = text("auth_type", db_default="none")
    auth_settings = models.JSONField(db_column="auth_settings", db_default={})
    headers = models.JSONField(db_column="headers", db_default={})
    secrets = models.JSONField(db_column="secrets", db_default={})
    ca_certificate = optional("ca_certificate")
    limits = models.JSONField(db_column="limits", db_default={})
    capabilities = models.JSONField(db_column="capabilities", db_default=[])
    status = text("status", db_default="draft")
    config_version = models.IntegerField(db_column="config_version", db_default=1)
    tested_version = models.IntegerField(db_column="tested_version", null=True, blank=True)
    tested_at = moment("tested_at")
    test_ok = models.BooleanField(db_column="test_ok", null=True, blank=True)
    test_detail = optional("test_detail")
    created_by = person("created_by")
    created_by_name = optional("created_by_name")
    created_at = now_column("created_at")
    updated_by = person("updated_by")
    updated_by_name = optional("updated_by_name")
    updated_at = now_column("updated_at")
    editors = models.JSONField(db_column="editors", db_default=[])  # everybody who changed it since it was last put into service

    class Meta:
        db_table = "integration_connections"
        constraints = [models.UniqueConstraint(fields=["key"], name="integration_connections_key_key"), one_of("integration_connections", "status", CONNECTION_STATUSES),
            one_of("integration_connections", "system_type", CONNECTION_SYSTEMS), one_of("integration_connections", "environment", CONNECTION_ENVIRONMENTS), one_of("integration_connections", "auth_type", CONNECTION_AUTH)]

    @property
    def tested(self):
        return bool(self.test_ok) and self.tested_version == self.config_version


MAPPING_STATUSES = ("draft", "active", "replaced", "withdrawn")


class Mapping(models.Model):
    """What to ask a connection for, and which of its fields are ours, for one category. Versions are never edited:
    a new one is drafted and published."""

    STATUSES = MAPPING_STATUSES

    id = uuid_pk()
    connection = models.ForeignKey(Connection, models.PROTECT, db_column="connection_id", related_name="mappings", db_index=False)
    category = text("category")
    number = models.IntegerField(db_column="number")
    status = text("status", db_default="draft")
    request = models.JSONField(db_column="request")
    record = models.JSONField(db_column="record")
    fields = models.JSONField(db_column="fields")
    note = optional("note")
    created_by = person("created_by")
    created_by_name = optional("created_by_name")
    created_at = now_column("created_at")
    activated_by_name = optional("activated_by_name")
    activated_at = moment("activated_at")

    class Meta:
        db_table = "integration_mappings"
        constraints = [models.UniqueConstraint(fields=["connection", "category", "number"], name="integration_mappings_number_key"),
            models.UniqueConstraint(fields=["connection", "category"], condition=Q(status="active"), name="integration_mappings_active_key"),
            models.UniqueConstraint(fields=["connection", "category"], condition=Q(status="draft"), name="integration_mappings_draft_key"), one_of("integration_mappings", "status", MAPPING_STATUSES)]


SOURCE_OWNERSHIP = ("external_read_only", "local_override")
SOURCE_ACTIVATION = ("approval_required", "automatic")
SOURCE_CONFLICTS = ("manual", "external_wins", "local_wins")
SOURCE_UNAVAILABLE = ("suspend", "use_internal")
SOURCE_INTERNAL_RECORDS = ("keep", "withdraw")


class Source(models.Model):
    """Where one category comes from. No row, or no connection, is the LOS itself.

    `previous` is the whole arrangement before the last switch, for a rollback."""

    OWNERSHIP = SOURCE_OWNERSHIP
    ACTIVATION = SOURCE_ACTIVATION
    CONFLICTS = SOURCE_CONFLICTS
    UNAVAILABLE = SOURCE_UNAVAILABLE
    INTERNAL_RECORDS = SOURCE_INTERNAL_RECORDS

    category = text("category", primary_key=True)
    connection = models.ForeignKey(Connection, models.PROTECT, db_column="connection_id", null=True, blank=True, related_name="sources", db_index=False)
    ownership = text("ownership", db_default="external_read_only")
    activation = text("activation", db_default="approval_required")
    conflicts = text("conflicts", db_default="manual")
    when_unavailable = text("when_unavailable", db_default="suspend")
    internal_records = text("internal_records", db_default="withdraw")
    max_age_minutes = models.IntegerField(db_column="max_age_minutes", null=True, blank=True)
    sync_every_minutes = models.IntegerField(db_column="sync_every_minutes", null=True, blank=True)
    full_every_hours = models.IntegerField(db_column="full_every_hours", db_default=24)
    missing_after = models.IntegerField(db_column="missing_after", null=True, blank=True)
    max_loss_share = models.IntegerField(db_column="max_loss_share", db_default=20)
    overridable_fields = models.JSONField(db_column="overridable_fields", null=True, blank=True)  # what `local_override` lets ours replace; null: any field
    suspended_at = moment("suspended_at")
    suspended_reason = optional("suspended_reason")
    suspended_by_name = optional("suspended_by_name")
    previous = models.JSONField(db_column="previous", null=True, blank=True)
    version = models.IntegerField(db_column="version", db_default=1)
    switched_at = moment("switched_at")
    switched_by_name = optional("switched_by_name")
    updated_at = now_column("updated_at")

    class Meta:
        db_table = "configuration_sources"
        constraints = [one_of("configuration_sources", "ownership", SOURCE_OWNERSHIP), one_of("configuration_sources", "activation", SOURCE_ACTIVATION), one_of("configuration_sources", "conflicts", SOURCE_CONFLICTS),
            one_of("configuration_sources", "when_unavailable", SOURCE_UNAVAILABLE), one_of("configuration_sources", "internal_records", SOURCE_INTERNAL_RECORDS)]


RECORD_STATUSES = ("active", "missing", "discontinued")
RECORD_SYNC = ("never", "synced", "invalid", "missing", "conflict")


class Record(models.Model):
    """One product, collateral type or set of rules of one category, as one source has it. With no connection it is
    kept here, for a category no other setting holds.

    `internal_key` is ours (a product id, a collateral type key, or `default`), `external_id` is theirs; neither
    ever stands in for the other. What the record says is in its versions."""

    STATUSES = RECORD_STATUSES
    SYNC = RECORD_SYNC

    id = uuid_pk()
    category = text("category")
    connection = models.ForeignKey(Connection, models.PROTECT, db_column="connection_id", null=True, blank=True, related_name="records", db_index=False)
    external_id = optional("external_id")
    external_code = optional("external_code")
    label = optional("label")
    internal_key = optional("internal_key")
    ignored = models.BooleanField(db_column="ignored", db_default=False)
    status = text("status", db_default="active")
    sync_status = text("sync_status", db_default="never")
    sync_errors = models.JSONField(db_column="sync_errors", null=True, blank=True)
    source_version = optional("source_version")
    checksum = optional("checksum")
    missing_count = models.IntegerField(db_column="missing_count", db_default=0)
    last_sync_at = moment("last_sync_at")
    confirmed_at = moment("confirmed_at")
    discontinued_at = moment("discontinued_at")
    suspended_at = moment("suspended_at")
    suspended_reason = optional("suspended_reason")
    suspended_by_name = optional("suspended_by_name")
    created_at = now_column("created_at")
    updated_at = now_column("updated_at")

    class Meta:
        db_table = "configuration_records"
        constraints = [models.UniqueConstraint(fields=["category", "connection", "external_id"], condition=Q(connection__isnull=False), name="configuration_records_external_key"),
            models.UniqueConstraint(fields=["category", "connection", "internal_key"], condition=Q(connection__isnull=False, internal_key__isnull=False), name="configuration_records_matched_key"),
            models.UniqueConstraint(fields=["category", "internal_key"], condition=Q(connection__isnull=True), name="configuration_records_internal_key"),
            models.CheckConstraint(condition=Q(connection__isnull=True, internal_key__isnull=False) | Q(connection__isnull=False, external_id__isnull=False), name="configuration_records_identity_check"),
            one_of("configuration_records", "status", RECORD_STATUSES), one_of("configuration_records", "sync_status", RECORD_SYNC)]
        indexes = [indexed("configuration_records", "connection", "category"), indexed("configuration_records", "category", "internal_key")]


RECORD_VERSION_STATUSES = ("pending", "approved", "rejected", "replaced")


class RecordVersion(models.Model):
    """What a record said at one time. Its values are never changed (los_configuration_fixed): a new version is."""

    STATUSES = RECORD_VERSION_STATUSES

    id = uuid_pk()
    record = models.ForeignKey(Record, models.PROTECT, db_column="record_id", related_name="versions", db_index=False)
    number = models.IntegerField(db_column="number")
    values = models.JSONField(db_column="values")
    checksum = text("checksum")
    changes = models.JSONField(db_column="changes", db_default={})
    source_version = optional("source_version")
    mapping = models.ForeignKey(Mapping, models.PROTECT, db_column="mapping_id", null=True, blank=True, db_index=False)
    run = models.ForeignKey("SyncRun", models.SET_NULL, db_column="run_id", null=True, blank=True, db_index=False)
    effective_from = moment("effective_from")
    effective_to = moment("effective_to")
    status = text("status", db_default="pending")
    created_by = person("created_by")
    created_by_name = optional("created_by_name")
    created_at = now_column("created_at")
    decided_by = person("decided_by")
    decided_by_name = optional("decided_by_name")
    decided_at = moment("decided_at")
    decision_note = optional("decision_note")

    class Meta:
        db_table = "configuration_record_versions"
        constraints = [models.UniqueConstraint(fields=["record", "number"], name="configuration_record_versions_number_key"),
            models.UniqueConstraint(fields=["record"], condition=Q(status="pending"), name="configuration_record_versions_pending_key"), one_of("configuration_record_versions", "status", RECORD_VERSION_STATUSES)]
        indexes = [indexed("configuration_record_versions", "status", "created_at")]


OVERRIDE_STATUSES = ("active", "ended")


class Override(models.Model):
    """A value of ours used in place of theirs. `external_value` is what theirs was when this was decided."""

    STATUSES = OVERRIDE_STATUSES

    id = uuid_pk()
    record = models.ForeignKey(Record, models.PROTECT, db_column="record_id", related_name="overrides", db_index=False)
    field = text("field")
    value = models.JSONField(db_column="value")
    external_value = models.JSONField(db_column="external_value", null=True, blank=True)
    reason = text("reason")
    status = text("status", db_default="active")
    expires_at = moment("expires_at")
    created_by = person("created_by")
    created_by_name = optional("created_by_name")
    approved_by = person("approved_by")
    approved_by_name = optional("approved_by_name")
    created_at = now_column("created_at")
    ended_at = moment("ended_at")
    ended_by_name = optional("ended_by_name")
    ended_reason = optional("ended_reason")

    class Meta:
        db_table = "configuration_overrides"
        constraints = [models.UniqueConstraint(fields=["record", "field"], condition=Q(status="active"), name="configuration_overrides_active_key"), one_of("configuration_overrides", "status", OVERRIDE_STATUSES)]


CONFLICT_KINDS = ("override", "duplicate_code")
CONFLICT_STATUSES = ("open", "resolved")


class Conflict(models.Model):
    """Something a person has to settle: their value moved under our override, or two of their records claim one code."""

    KINDS = CONFLICT_KINDS
    STATUSES = CONFLICT_STATUSES

    id = uuid_pk()
    record = models.ForeignKey(Record, models.PROTECT, db_column="record_id", related_name="conflicts", db_index=False)
    kind = text("kind")
    field = text("field", db_default="")
    external_value = models.JSONField(db_column="external_value", null=True, blank=True)
    local_value = models.JSONField(db_column="local_value", null=True, blank=True)
    run = models.ForeignKey("SyncRun", models.SET_NULL, db_column="run_id", null=True, blank=True, db_index=False)
    status = text("status", db_default="open")
    resolution = optional("resolution")
    note = optional("note")
    resolved_by = person("resolved_by")
    resolved_by_name = optional("resolved_by_name")
    resolved_at = moment("resolved_at")
    created_at = now_column("created_at")

    class Meta:
        db_table = "configuration_conflicts"
        constraints = [models.UniqueConstraint(fields=["record", "kind", "field"], condition=Q(status="open"), name="configuration_conflicts_open_key"),
            one_of("configuration_conflicts", "kind", CONFLICT_KINDS), one_of("configuration_conflicts", "status", CONFLICT_STATUSES)]


class SyncState(models.Model):
    """Where the retrieval of one category from one connection stands."""

    id = models.BigAutoField(primary_key=True, db_column="id")
    connection = models.ForeignKey(Connection, models.CASCADE, db_column="connection_id", related_name="states", db_index=False)
    category = text("category")
    cursor = optional("cursor")
    last_attempt_at = moment("last_attempt_at")
    last_success_at = moment("last_success_at")
    last_full_at = moment("last_full_at")
    last_full_mapping = models.UUIDField(db_column="last_full_mapping", null=True, blank=True)
    failures = models.IntegerField(db_column="failures", db_default=0)
    noticed_at = moment("noticed_at")

    class Meta:
        db_table = "integration_sync_states"
        constraints = [models.UniqueConstraint(fields=["connection", "category"], name="integration_sync_states_key")]


SYNC_RUN_KINDS = ("full", "incremental", "single")
SYNC_RUN_TRIGGERS = ("manual", "schedule")
SYNC_RUN_OPEN = ("queued", "running", "retrying")
SYNC_RUN_STATUSES = (*SYNC_RUN_OPEN, "succeeded", "partial", "failed", "cancelled")


class SyncRun(models.Model):
    """One retrieval. `lease` belongs to the worker that has it: a worker that lost its lease can't write anything."""

    KINDS = SYNC_RUN_KINDS
    TRIGGERS = SYNC_RUN_TRIGGERS
    OPEN = SYNC_RUN_OPEN
    STATUSES = SYNC_RUN_STATUSES

    id = uuid_pk()
    connection = models.ForeignKey(Connection, models.PROTECT, db_column="connection_id", related_name="runs", db_index=False)
    category = text("category")
    kind = text("kind")
    trigger = text("trigger")
    external_id = optional("external_id")
    accept_losses = models.BooleanField(db_column="accept_losses", db_default=False)
    request_key = optional("request_key")
    status = text("status", db_default="queued")
    attempt = models.IntegerField(db_column="attempt", db_default=0)
    next_attempt_at = moment("next_attempt_at")
    lease = models.UUIDField(db_column="lease", null=True, blank=True)
    heartbeat_at = moment("heartbeat_at")
    mapping = models.ForeignKey(Mapping, models.PROTECT, db_column="mapping_id", null=True, blank=True, db_index=False)
    counts = models.JSONField(db_column="counts", db_default={})
    error_code = optional("error_code")
    error_message = optional("error_message")
    requested_by = person("requested_by")
    requested_by_name = optional("requested_by_name")
    created_at = now_column("created_at")
    started_at = moment("started_at")
    finished_at = moment("finished_at")

    class Meta:
        db_table = "integration_sync_runs"
        constraints = [models.UniqueConstraint(fields=["connection", "category"], condition=Q(status__in=SYNC_RUN_OPEN), name="integration_sync_runs_open_key"),
            models.UniqueConstraint(fields=["request_key"], name="integration_sync_runs_request_key"), one_of("integration_sync_runs", "kind", SYNC_RUN_KINDS), one_of("integration_sync_runs", "trigger", SYNC_RUN_TRIGGERS),
            one_of("integration_sync_runs", "status", SYNC_RUN_STATUSES)]
        indexes = [indexed("integration_sync_runs", "connection", "category", "-created_at"), indexed("integration_sync_runs", "status", "next_attempt_at")]


SYNC_ITEM_OUTCOMES = ("new", "modified", "reinstated", "discontinued", "missing", "invalid", "conflict")


class SyncItem(models.Model):
    """What a run found out about one record. Unchanged records are only counted."""

    OUTCOMES = SYNC_ITEM_OUTCOMES

    id = models.BigAutoField(primary_key=True, db_column="id")
    run = models.ForeignKey(SyncRun, models.CASCADE, db_column="run_id", related_name="items", db_index=False)
    record = models.ForeignKey(Record, models.SET_NULL, db_column="record_id", null=True, blank=True, db_index=False)
    external_id = optional("external_id")
    outcome = text("outcome")
    detail = models.JSONField(db_column="detail", db_default={})
    created_at = now_column("created_at")

    class Meta:
        db_table = "integration_sync_items"
        constraints = [one_of("integration_sync_items", "outcome", SYNC_ITEM_OUTCOMES)]
        indexes = [indexed("integration_sync_items", "run", "outcome")]


CHANGE_STATUSES = ("pending", "applied", "rejected", "withdrawn")


class Change(models.Model):
    """Something one person proposed and another decides. `payload` is what will be done; it never holds a secret."""

    STATUSES = CHANGE_STATUSES

    id = uuid_pk()
    kind = text("kind")
    subject = text("subject")
    title = text("title")
    payload = models.JSONField(db_column="payload", db_default={})
    before = models.JSONField(db_column="before", null=True, blank=True)
    after = models.JSONField(db_column="after", null=True, blank=True)
    checks = models.JSONField(db_column="checks", null=True, blank=True)
    reason = text("reason")
    status = text("status", db_default="pending")
    authors = models.JSONField(db_column="authors", db_default=[])
    created_by = person("created_by")
    created_by_name = optional("created_by_name")
    created_at = now_column("created_at")
    decided_by = person("decided_by")
    decided_by_name = optional("decided_by_name")
    decided_at = moment("decided_at")
    decision_note = optional("decision_note")

    class Meta:
        db_table = "integration_changes"
        constraints = [models.UniqueConstraint(fields=["kind", "subject"], condition=Q(status="pending"), name="integration_changes_pending_key"), one_of("integration_changes", "status", CHANGE_STATUSES)]
        indexes = [indexed("integration_changes", "status", "-created_at")]


class Governance(models.Model):
    """The one row of rules about changing all of this (governance.py)."""

    id = models.SmallIntegerField(primary_key=True, db_column="id", db_default=1)
    policy = models.JSONField(db_column="policy", db_default={})
    version = models.IntegerField(db_column="version", db_default=1)
    updated_by_name = optional("updated_by_name")
    updated_at = now_column("updated_at")

    class Meta:
        db_table = "integration_governance"
        constraints = [models.CheckConstraint(condition=Q(id=1), name="integration_governance_one_row_check")]


class Snapshot(models.Model):
    """A product with every rule that applied to it, kept once however many applications share it. Never changed."""

    id = uuid_pk()
    checksum = text("checksum")
    content = models.JSONField(db_column="content")
    created_at = now_column("created_at")

    class Meta:
        db_table = "configuration_snapshots"
        constraints = [models.UniqueConstraint(fields=["checksum"], name="configuration_snapshots_checksum_key")]


APPLICATION_CONFIGURATION_REASONS = ("submitted", "switched", "approved", "amended")


class ApplicationConfiguration(models.Model):
    """Which snapshot an application has. The latest row is the one in force for it; earlier ones are its history.
    `pinned` says the case is worked from the snapshot, not from the configuration of the day (snapshots.py)."""

    REASONS = APPLICATION_CONFIGURATION_REASONS

    id = models.BigAutoField(primary_key=True, db_column="id")
    application = models.ForeignKey("db.Application", models.DO_NOTHING, db_column="application_id", db_constraint=False, related_name="+", db_index=False)
    number = models.IntegerField(db_column="number")
    snapshot = models.ForeignKey(Snapshot, models.PROTECT, db_column="snapshot_id", db_index=False)
    reason = text("reason")
    pinned = models.BooleanField(db_column="pinned")
    note = optional("note")
    created_by = person("created_by")
    created_by_name = optional("created_by_name")
    created_at = now_column("created_at")

    class Meta:
        db_table = "application_configurations"
        constraints = [models.UniqueConstraint(fields=["application", "number"], name="application_configurations_number_key"), one_of("application_configurations", "reason", APPLICATION_CONFIGURATION_REASONS)]
        indexes = [indexed("application_configurations", "snapshot")]
