"""The tables for configuration from other systems (docs/integrations/ARCHITECTURE.md), and what the database keeps of
it by itself.

Only adds. No table Node knows changes: an application's own copies point to it, and go with it when it is erased.
Whatever was decided or agreed is fixed here as well as in the code: a saved version, a mapping, a decided change and
a copy an application was made under can't be edited, whoever is connected.

Reversing drops these tables. An application that kept its configuration then follows Settings again, so it is refused
while one does (docs/integrations/OPERATIONS.md says how to go back instead)."""

import db.models
import django.contrib.postgres.functions
import django.db.models.deletion
from django.db import migrations, models


FOREIGN_KEY = """ALTER TABLE application_configurations ADD CONSTRAINT application_configurations_application_id_applications_id_fk
  FOREIGN KEY (application_id) REFERENCES applications (id) ON DELETE CASCADE"""
# Each trigger names the columns that may still change: who decided, when, and with what result. A row that has been
# decided doesn't change at all.
FIXED = """
CREATE FUNCTION los_configuration_fixed() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  free text[] := coalesce(TG_ARGV, '{}');  -- without arguments TG_ARGV is NULL, and so would be every comparison
BEGIN
  IF TG_OP = 'DELETE' OR to_jsonb(NEW) - free IS DISTINCT FROM to_jsonb(OLD) - free
    OR to_jsonb(OLD) ->> 'status' IN ('approved', 'applied', 'rejected', 'replaced', 'withdrawn') AND NEW IS DISTINCT FROM OLD THEN
    RAISE EXCEPTION 'A row of % is never changed: a new one is added', TG_TABLE_NAME USING ERRCODE = 'check_violation', CONSTRAINT = 'los_configuration_fixed';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER los_configuration_fixed BEFORE UPDATE OR DELETE ON configuration_record_versions FOR EACH ROW
  EXECUTE FUNCTION los_configuration_fixed('status', 'decided_by', 'decided_by_name', 'decided_at', 'decision_note');
CREATE TRIGGER los_configuration_fixed BEFORE UPDATE OR DELETE ON integration_mappings FOR EACH ROW EXECUTE FUNCTION los_configuration_fixed('status', 'activated_by_name', 'activated_at');
CREATE TRIGGER los_configuration_fixed BEFORE UPDATE OR DELETE ON integration_changes FOR EACH ROW
  EXECUTE FUNCTION los_configuration_fixed('status', 'decided_by', 'decided_by_name', 'decided_at', 'decision_note');
CREATE TRIGGER los_configuration_fixed BEFORE UPDATE ON configuration_snapshots FOR EACH ROW EXECUTE FUNCTION los_configuration_fixed();
CREATE TRIGGER los_added_only BEFORE UPDATE OR DELETE ON application_configurations FOR EACH ROW EXECUTE FUNCTION los_added_only();
"""
UNFIXED = "".join(f"DROP TRIGGER los_configuration_fixed ON {table}; " for table in ("configuration_record_versions", "integration_mappings", "integration_changes", "configuration_snapshots")) + (
    "DROP TRIGGER los_added_only ON application_configurations; DROP FUNCTION los_configuration_fixed();")


def refuse_while_kept(apps, schema_editor):
    if apps.get_model("integrations", "ApplicationConfiguration").objects.using(schema_editor.connection.alias).filter(pinned=True).exists():
        raise RuntimeError("Some applications keep the configuration they were made under. Dropping it would change what they are worked from.")


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ("db", "0003_buyout_controls"),
    ]

    operations = [
        migrations.CreateModel(
            name="Change",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        db_default=django.contrib.postgres.functions.RandomUUID(),
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("kind", models.TextField(db_column="kind")),
                ("subject", models.TextField(db_column="subject")),
                ("title", models.TextField(db_column="title")),
                ("payload", models.JSONField(db_column="payload", db_default={})),
                ("before", models.JSONField(blank=True, db_column="before", null=True)),
                ("after", models.JSONField(blank=True, db_column="after", null=True)),
                ("checks", models.JSONField(blank=True, db_column="checks", null=True)),
                ("reason", models.TextField(db_column="reason")),
                ("status", models.TextField(db_column="status", db_default="pending")),
                ("authors", models.JSONField(db_column="authors", db_default=[])),
                (
                    "created_by",
                    models.UUIDField(blank=True, db_column="created_by", null=True),
                ),
                (
                    "created_by_name",
                    models.TextField(
                        blank=True, db_column="created_by_name", null=True
                    ),
                ),
                (
                    "created_at",
                    models.DateTimeField(
                        db_column="created_at", db_default=db.models.DbNow()
                    ),
                ),
                (
                    "decided_by",
                    models.UUIDField(blank=True, db_column="decided_by", null=True),
                ),
                (
                    "decided_by_name",
                    models.TextField(
                        blank=True, db_column="decided_by_name", null=True
                    ),
                ),
                (
                    "decided_at",
                    models.DateTimeField(blank=True, db_column="decided_at", null=True),
                ),
                (
                    "decision_note",
                    models.TextField(blank=True, db_column="decision_note", null=True),
                ),
            ],
            options={
                "db_table": "integration_changes",
                "indexes": [
                    db.models.NamedIndex(
                        fields=["status", "-created_at"],
                        name="integration_changes_status_created_at_idx",
                    )
                ],
                "constraints": [
                    models.UniqueConstraint(
                        condition=models.Q(("status", "pending")),
                        fields=("kind", "subject"),
                        name="integration_changes_pending_key",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            (
                                "status__in",
                                ("pending", "applied", "rejected", "withdrawn"),
                            )
                        ),
                        name="integration_changes_status_check",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="Connection",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        db_default=django.contrib.postgres.functions.RandomUUID(),
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("key", models.TextField(db_column="key")),
                ("name", models.TextField(db_column="name")),
                ("adapter", models.TextField(db_column="adapter")),
                ("system_type", models.TextField(db_column="system_type")),
                ("environment", models.TextField(db_column="environment")),
                ("base_url", models.TextField(db_column="base_url")),
                (
                    "api_version",
                    models.TextField(blank=True, db_column="api_version", null=True),
                ),
                (
                    "test_path",
                    models.TextField(blank=True, db_column="test_path", null=True),
                ),
                (
                    "auth_type",
                    models.TextField(db_column="auth_type", db_default="none"),
                ),
                (
                    "auth_settings",
                    models.JSONField(db_column="auth_settings", db_default={}),
                ),
                ("headers", models.JSONField(db_column="headers", db_default={})),
                ("secrets", models.JSONField(db_column="secrets", db_default={})),
                (
                    "ca_certificate",
                    models.TextField(blank=True, db_column="ca_certificate", null=True),
                ),
                ("limits", models.JSONField(db_column="limits", db_default={})),
                (
                    "capabilities",
                    models.JSONField(db_column="capabilities", db_default=[]),
                ),
                ("status", models.TextField(db_column="status", db_default="draft")),
                (
                    "config_version",
                    models.IntegerField(db_column="config_version", db_default=1),
                ),
                (
                    "tested_version",
                    models.IntegerField(
                        blank=True, db_column="tested_version", null=True
                    ),
                ),
                (
                    "tested_at",
                    models.DateTimeField(blank=True, db_column="tested_at", null=True),
                ),
                (
                    "test_ok",
                    models.BooleanField(blank=True, db_column="test_ok", null=True),
                ),
                (
                    "test_detail",
                    models.TextField(blank=True, db_column="test_detail", null=True),
                ),
                (
                    "created_by",
                    models.UUIDField(blank=True, db_column="created_by", null=True),
                ),
                (
                    "created_by_name",
                    models.TextField(
                        blank=True, db_column="created_by_name", null=True
                    ),
                ),
                (
                    "created_at",
                    models.DateTimeField(
                        db_column="created_at", db_default=db.models.DbNow()
                    ),
                ),
                (
                    "updated_by",
                    models.UUIDField(blank=True, db_column="updated_by", null=True),
                ),
                (
                    "updated_by_name",
                    models.TextField(
                        blank=True, db_column="updated_by_name", null=True
                    ),
                ),
                (
                    "updated_at",
                    models.DateTimeField(
                        db_column="updated_at", db_default=db.models.DbNow()
                    ),
                ),
                ("editors", models.JSONField(db_column="editors", db_default=[])),
            ],
            options={
                "db_table": "integration_connections",
                "constraints": [
                    models.UniqueConstraint(
                        fields=("key",), name="integration_connections_key_key"
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("status__in", ("draft", "active", "inactive"))
                        ),
                        name="integration_connections_status_check",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ("system_type__in", ("lms", "core_banking", "other"))
                        ),
                        name="integration_connections_system_type_check",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            (
                                "environment__in",
                                ("production", "uat", "test", "development"),
                            )
                        ),
                        name="integration_connections_environment_check",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            (
                                "auth_type__in",
                                (
                                    "none",
                                    "basic",
                                    "bearer",
                                    "api_key",
                                    "oauth2_client_credentials",
                                ),
                            )
                        ),
                        name="integration_connections_auth_type_check",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="Governance",
            fields=[
                (
                    "id",
                    models.SmallIntegerField(
                        db_column="id", db_default=1, primary_key=True, serialize=False
                    ),
                ),
                ("policy", models.JSONField(db_column="policy", db_default={})),
                ("version", models.IntegerField(db_column="version", db_default=1)),
                (
                    "updated_by_name",
                    models.TextField(
                        blank=True, db_column="updated_by_name", null=True
                    ),
                ),
                (
                    "updated_at",
                    models.DateTimeField(
                        db_column="updated_at", db_default=db.models.DbNow()
                    ),
                ),
            ],
            options={
                "db_table": "integration_governance",
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("id", 1)),
                        name="integration_governance_one_row_check",
                    )
                ],
            },
        ),
        migrations.CreateModel(
            name="Mapping",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        db_default=django.contrib.postgres.functions.RandomUUID(),
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("category", models.TextField(db_column="category")),
                ("number", models.IntegerField(db_column="number")),
                ("status", models.TextField(db_column="status", db_default="draft")),
                ("request", models.JSONField(db_column="request")),
                ("record", models.JSONField(db_column="record")),
                ("fields", models.JSONField(db_column="fields")),
                ("note", models.TextField(blank=True, db_column="note", null=True)),
                (
                    "created_by",
                    models.UUIDField(blank=True, db_column="created_by", null=True),
                ),
                (
                    "created_by_name",
                    models.TextField(
                        blank=True, db_column="created_by_name", null=True
                    ),
                ),
                (
                    "created_at",
                    models.DateTimeField(
                        db_column="created_at", db_default=db.models.DbNow()
                    ),
                ),
                (
                    "activated_by_name",
                    models.TextField(
                        blank=True, db_column="activated_by_name", null=True
                    ),
                ),
                (
                    "activated_at",
                    models.DateTimeField(
                        blank=True, db_column="activated_at", null=True
                    ),
                ),
                (
                    "connection",
                    models.ForeignKey(
                        db_column="connection_id",
                        db_index=False,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="mappings",
                        to="integrations.connection",
                    ),
                ),
            ],
            options={
                "db_table": "integration_mappings",
            },
        ),
        migrations.CreateModel(
            name="Record",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        db_default=django.contrib.postgres.functions.RandomUUID(),
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("category", models.TextField(db_column="category")),
                (
                    "external_id",
                    models.TextField(blank=True, db_column="external_id", null=True),
                ),
                (
                    "external_code",
                    models.TextField(blank=True, db_column="external_code", null=True),
                ),
                ("label", models.TextField(blank=True, db_column="label", null=True)),
                (
                    "internal_key",
                    models.TextField(blank=True, db_column="internal_key", null=True),
                ),
                ("ignored", models.BooleanField(db_column="ignored", db_default=False)),
                ("status", models.TextField(db_column="status", db_default="active")),
                (
                    "sync_status",
                    models.TextField(db_column="sync_status", db_default="never"),
                ),
                (
                    "sync_errors",
                    models.JSONField(blank=True, db_column="sync_errors", null=True),
                ),
                (
                    "source_version",
                    models.TextField(blank=True, db_column="source_version", null=True),
                ),
                (
                    "checksum",
                    models.TextField(blank=True, db_column="checksum", null=True),
                ),
                (
                    "missing_count",
                    models.IntegerField(db_column="missing_count", db_default=0),
                ),
                (
                    "last_sync_at",
                    models.DateTimeField(
                        blank=True, db_column="last_sync_at", null=True
                    ),
                ),
                (
                    "confirmed_at",
                    models.DateTimeField(
                        blank=True, db_column="confirmed_at", null=True
                    ),
                ),
                (
                    "discontinued_at",
                    models.DateTimeField(
                        blank=True, db_column="discontinued_at", null=True
                    ),
                ),
                (
                    "suspended_at",
                    models.DateTimeField(
                        blank=True, db_column="suspended_at", null=True
                    ),
                ),
                (
                    "suspended_reason",
                    models.TextField(
                        blank=True, db_column="suspended_reason", null=True
                    ),
                ),
                (
                    "suspended_by_name",
                    models.TextField(
                        blank=True, db_column="suspended_by_name", null=True
                    ),
                ),
                (
                    "created_at",
                    models.DateTimeField(
                        db_column="created_at", db_default=db.models.DbNow()
                    ),
                ),
                (
                    "updated_at",
                    models.DateTimeField(
                        db_column="updated_at", db_default=db.models.DbNow()
                    ),
                ),
                (
                    "connection",
                    models.ForeignKey(
                        blank=True,
                        db_column="connection_id",
                        db_index=False,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="records",
                        to="integrations.connection",
                    ),
                ),
            ],
            options={
                "db_table": "configuration_records",
            },
        ),
        migrations.CreateModel(
            name="Override",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        db_default=django.contrib.postgres.functions.RandomUUID(),
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("field", models.TextField(db_column="field")),
                ("value", models.JSONField(db_column="value")),
                (
                    "external_value",
                    models.JSONField(blank=True, db_column="external_value", null=True),
                ),
                ("reason", models.TextField(db_column="reason")),
                ("status", models.TextField(db_column="status", db_default="active")),
                (
                    "expires_at",
                    models.DateTimeField(blank=True, db_column="expires_at", null=True),
                ),
                (
                    "created_by",
                    models.UUIDField(blank=True, db_column="created_by", null=True),
                ),
                (
                    "created_by_name",
                    models.TextField(
                        blank=True, db_column="created_by_name", null=True
                    ),
                ),
                (
                    "approved_by",
                    models.UUIDField(blank=True, db_column="approved_by", null=True),
                ),
                (
                    "approved_by_name",
                    models.TextField(
                        blank=True, db_column="approved_by_name", null=True
                    ),
                ),
                (
                    "created_at",
                    models.DateTimeField(
                        db_column="created_at", db_default=db.models.DbNow()
                    ),
                ),
                (
                    "ended_at",
                    models.DateTimeField(blank=True, db_column="ended_at", null=True),
                ),
                (
                    "ended_by_name",
                    models.TextField(blank=True, db_column="ended_by_name", null=True),
                ),
                (
                    "ended_reason",
                    models.TextField(blank=True, db_column="ended_reason", null=True),
                ),
                (
                    "record",
                    models.ForeignKey(
                        db_column="record_id",
                        db_index=False,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="overrides",
                        to="integrations.record",
                    ),
                ),
            ],
            options={
                "db_table": "configuration_overrides",
            },
        ),
        migrations.CreateModel(
            name="Snapshot",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        db_default=django.contrib.postgres.functions.RandomUUID(),
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("checksum", models.TextField(db_column="checksum")),
                ("content", models.JSONField(db_column="content")),
                (
                    "created_at",
                    models.DateTimeField(
                        db_column="created_at", db_default=db.models.DbNow()
                    ),
                ),
            ],
            options={
                "db_table": "configuration_snapshots",
                "constraints": [
                    models.UniqueConstraint(
                        fields=("checksum",),
                        name="configuration_snapshots_checksum_key",
                    )
                ],
            },
        ),
        migrations.CreateModel(
            name="ApplicationConfiguration",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        db_column="id", primary_key=True, serialize=False
                    ),
                ),
                ("number", models.IntegerField(db_column="number")),
                ("reason", models.TextField(db_column="reason")),
                ("pinned", models.BooleanField(db_column="pinned")),
                ("note", models.TextField(blank=True, db_column="note", null=True)),
                (
                    "created_by",
                    models.UUIDField(blank=True, db_column="created_by", null=True),
                ),
                (
                    "created_by_name",
                    models.TextField(
                        blank=True, db_column="created_by_name", null=True
                    ),
                ),
                (
                    "created_at",
                    models.DateTimeField(
                        db_column="created_at", db_default=db.models.DbNow()
                    ),
                ),
                (
                    "application",
                    models.ForeignKey(
                        db_column="application_id",
                        db_constraint=False,
                        db_index=False,
                        on_delete=django.db.models.deletion.DO_NOTHING,
                        related_name="+",
                        to="db.application",
                    ),
                ),
                (
                    "snapshot",
                    models.ForeignKey(
                        db_column="snapshot_id",
                        db_index=False,
                        on_delete=django.db.models.deletion.PROTECT,
                        to="integrations.snapshot",
                    ),
                ),
            ],
            options={
                "db_table": "application_configurations",
            },
        ),
        migrations.CreateModel(
            name="Source",
            fields=[
                (
                    "category",
                    models.TextField(
                        db_column="category", primary_key=True, serialize=False
                    ),
                ),
                (
                    "ownership",
                    models.TextField(
                        db_column="ownership", db_default="external_read_only"
                    ),
                ),
                (
                    "activation",
                    models.TextField(
                        db_column="activation", db_default="approval_required"
                    ),
                ),
                (
                    "conflicts",
                    models.TextField(db_column="conflicts", db_default="manual"),
                ),
                (
                    "when_unavailable",
                    models.TextField(
                        db_column="when_unavailable", db_default="suspend"
                    ),
                ),
                (
                    "internal_records",
                    models.TextField(
                        db_column="internal_records", db_default="withdraw"
                    ),
                ),
                (
                    "max_age_minutes",
                    models.IntegerField(
                        blank=True, db_column="max_age_minutes", null=True
                    ),
                ),
                (
                    "sync_every_minutes",
                    models.IntegerField(
                        blank=True, db_column="sync_every_minutes", null=True
                    ),
                ),
                (
                    "full_every_hours",
                    models.IntegerField(db_column="full_every_hours", db_default=24),
                ),
                (
                    "missing_after",
                    models.IntegerField(
                        blank=True, db_column="missing_after", null=True
                    ),
                ),
                (
                    "max_loss_share",
                    models.IntegerField(db_column="max_loss_share", db_default=20),
                ),
                (
                    "suspended_at",
                    models.DateTimeField(
                        blank=True, db_column="suspended_at", null=True
                    ),
                ),
                (
                    "suspended_reason",
                    models.TextField(
                        blank=True, db_column="suspended_reason", null=True
                    ),
                ),
                (
                    "suspended_by_name",
                    models.TextField(
                        blank=True, db_column="suspended_by_name", null=True
                    ),
                ),
                (
                    "previous",
                    models.JSONField(blank=True, db_column="previous", null=True),
                ),
                ("version", models.IntegerField(db_column="version", db_default=1)),
                (
                    "switched_at",
                    models.DateTimeField(
                        blank=True, db_column="switched_at", null=True
                    ),
                ),
                (
                    "switched_by_name",
                    models.TextField(
                        blank=True, db_column="switched_by_name", null=True
                    ),
                ),
                (
                    "updated_at",
                    models.DateTimeField(
                        db_column="updated_at", db_default=db.models.DbNow()
                    ),
                ),
                (
                    "connection",
                    models.ForeignKey(
                        blank=True,
                        db_column="connection_id",
                        db_index=False,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="sources",
                        to="integrations.connection",
                    ),
                ),
            ],
            options={
                "db_table": "configuration_sources",
            },
        ),
        migrations.CreateModel(
            name="SyncRun",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        db_default=django.contrib.postgres.functions.RandomUUID(),
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("category", models.TextField(db_column="category")),
                ("kind", models.TextField(db_column="kind")),
                ("trigger", models.TextField(db_column="trigger")),
                (
                    "external_id",
                    models.TextField(blank=True, db_column="external_id", null=True),
                ),
                (
                    "accept_losses",
                    models.BooleanField(db_column="accept_losses", db_default=False),
                ),
                (
                    "request_key",
                    models.TextField(blank=True, db_column="request_key", null=True),
                ),
                ("status", models.TextField(db_column="status", db_default="queued")),
                ("attempt", models.IntegerField(db_column="attempt", db_default=0)),
                (
                    "next_attempt_at",
                    models.DateTimeField(
                        blank=True, db_column="next_attempt_at", null=True
                    ),
                ),
                ("lease", models.UUIDField(blank=True, db_column="lease", null=True)),
                (
                    "heartbeat_at",
                    models.DateTimeField(
                        blank=True, db_column="heartbeat_at", null=True
                    ),
                ),
                ("counts", models.JSONField(db_column="counts", db_default={})),
                (
                    "error_code",
                    models.TextField(blank=True, db_column="error_code", null=True),
                ),
                (
                    "error_message",
                    models.TextField(blank=True, db_column="error_message", null=True),
                ),
                (
                    "requested_by",
                    models.UUIDField(blank=True, db_column="requested_by", null=True),
                ),
                (
                    "requested_by_name",
                    models.TextField(
                        blank=True, db_column="requested_by_name", null=True
                    ),
                ),
                (
                    "created_at",
                    models.DateTimeField(
                        db_column="created_at", db_default=db.models.DbNow()
                    ),
                ),
                (
                    "started_at",
                    models.DateTimeField(blank=True, db_column="started_at", null=True),
                ),
                (
                    "finished_at",
                    models.DateTimeField(
                        blank=True, db_column="finished_at", null=True
                    ),
                ),
                (
                    "connection",
                    models.ForeignKey(
                        db_column="connection_id",
                        db_index=False,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="runs",
                        to="integrations.connection",
                    ),
                ),
                (
                    "mapping",
                    models.ForeignKey(
                        blank=True,
                        db_column="mapping_id",
                        db_index=False,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        to="integrations.mapping",
                    ),
                ),
            ],
            options={
                "db_table": "integration_sync_runs",
            },
        ),
        migrations.CreateModel(
            name="SyncItem",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        db_column="id", primary_key=True, serialize=False
                    ),
                ),
                (
                    "external_id",
                    models.TextField(blank=True, db_column="external_id", null=True),
                ),
                ("outcome", models.TextField(db_column="outcome")),
                ("detail", models.JSONField(db_column="detail", db_default={})),
                (
                    "created_at",
                    models.DateTimeField(
                        db_column="created_at", db_default=db.models.DbNow()
                    ),
                ),
                (
                    "record",
                    models.ForeignKey(
                        blank=True,
                        db_column="record_id",
                        db_index=False,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        to="integrations.record",
                    ),
                ),
                (
                    "run",
                    models.ForeignKey(
                        db_column="run_id",
                        db_index=False,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="items",
                        to="integrations.syncrun",
                    ),
                ),
            ],
            options={
                "db_table": "integration_sync_items",
            },
        ),
        migrations.CreateModel(
            name="RecordVersion",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        db_default=django.contrib.postgres.functions.RandomUUID(),
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("number", models.IntegerField(db_column="number")),
                ("values", models.JSONField(db_column="values")),
                ("checksum", models.TextField(db_column="checksum")),
                ("changes", models.JSONField(db_column="changes", db_default={})),
                (
                    "source_version",
                    models.TextField(blank=True, db_column="source_version", null=True),
                ),
                (
                    "effective_from",
                    models.DateTimeField(
                        blank=True, db_column="effective_from", null=True
                    ),
                ),
                (
                    "effective_to",
                    models.DateTimeField(
                        blank=True, db_column="effective_to", null=True
                    ),
                ),
                ("status", models.TextField(db_column="status", db_default="pending")),
                (
                    "created_by",
                    models.UUIDField(blank=True, db_column="created_by", null=True),
                ),
                (
                    "created_by_name",
                    models.TextField(
                        blank=True, db_column="created_by_name", null=True
                    ),
                ),
                (
                    "created_at",
                    models.DateTimeField(
                        db_column="created_at", db_default=db.models.DbNow()
                    ),
                ),
                (
                    "decided_by",
                    models.UUIDField(blank=True, db_column="decided_by", null=True),
                ),
                (
                    "decided_by_name",
                    models.TextField(
                        blank=True, db_column="decided_by_name", null=True
                    ),
                ),
                (
                    "decided_at",
                    models.DateTimeField(blank=True, db_column="decided_at", null=True),
                ),
                (
                    "decision_note",
                    models.TextField(blank=True, db_column="decision_note", null=True),
                ),
                (
                    "mapping",
                    models.ForeignKey(
                        blank=True,
                        db_column="mapping_id",
                        db_index=False,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        to="integrations.mapping",
                    ),
                ),
                (
                    "record",
                    models.ForeignKey(
                        db_column="record_id",
                        db_index=False,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="versions",
                        to="integrations.record",
                    ),
                ),
                (
                    "run",
                    models.ForeignKey(
                        blank=True,
                        db_column="run_id",
                        db_index=False,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        to="integrations.syncrun",
                    ),
                ),
            ],
            options={
                "db_table": "configuration_record_versions",
            },
        ),
        migrations.CreateModel(
            name="Conflict",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        db_default=django.contrib.postgres.functions.RandomUUID(),
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("kind", models.TextField(db_column="kind")),
                ("field", models.TextField(db_column="field", db_default="")),
                (
                    "external_value",
                    models.JSONField(blank=True, db_column="external_value", null=True),
                ),
                (
                    "local_value",
                    models.JSONField(blank=True, db_column="local_value", null=True),
                ),
                ("status", models.TextField(db_column="status", db_default="open")),
                (
                    "resolution",
                    models.TextField(blank=True, db_column="resolution", null=True),
                ),
                ("note", models.TextField(blank=True, db_column="note", null=True)),
                (
                    "resolved_by",
                    models.UUIDField(blank=True, db_column="resolved_by", null=True),
                ),
                (
                    "resolved_by_name",
                    models.TextField(
                        blank=True, db_column="resolved_by_name", null=True
                    ),
                ),
                (
                    "resolved_at",
                    models.DateTimeField(
                        blank=True, db_column="resolved_at", null=True
                    ),
                ),
                (
                    "created_at",
                    models.DateTimeField(
                        db_column="created_at", db_default=db.models.DbNow()
                    ),
                ),
                (
                    "record",
                    models.ForeignKey(
                        db_column="record_id",
                        db_index=False,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="conflicts",
                        to="integrations.record",
                    ),
                ),
                (
                    "run",
                    models.ForeignKey(
                        blank=True,
                        db_column="run_id",
                        db_index=False,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        to="integrations.syncrun",
                    ),
                ),
            ],
            options={
                "db_table": "configuration_conflicts",
            },
        ),
        migrations.CreateModel(
            name="SyncState",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        db_column="id", primary_key=True, serialize=False
                    ),
                ),
                ("category", models.TextField(db_column="category")),
                ("cursor", models.TextField(blank=True, db_column="cursor", null=True)),
                (
                    "last_attempt_at",
                    models.DateTimeField(
                        blank=True, db_column="last_attempt_at", null=True
                    ),
                ),
                (
                    "last_success_at",
                    models.DateTimeField(
                        blank=True, db_column="last_success_at", null=True
                    ),
                ),
                (
                    "last_full_at",
                    models.DateTimeField(
                        blank=True, db_column="last_full_at", null=True
                    ),
                ),
                (
                    "last_full_mapping",
                    models.UUIDField(
                        blank=True, db_column="last_full_mapping", null=True
                    ),
                ),
                ("failures", models.IntegerField(db_column="failures", db_default=0)),
                (
                    "noticed_at",
                    models.DateTimeField(blank=True, db_column="noticed_at", null=True),
                ),
                (
                    "connection",
                    models.ForeignKey(
                        db_column="connection_id",
                        db_index=False,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="states",
                        to="integrations.connection",
                    ),
                ),
            ],
            options={
                "db_table": "integration_sync_states",
            },
        ),
        migrations.AddConstraint(
            model_name="mapping",
            constraint=models.UniqueConstraint(
                fields=("connection", "category", "number"),
                name="integration_mappings_number_key",
            ),
        ),
        migrations.AddConstraint(
            model_name="mapping",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status", "active")),
                fields=("connection", "category"),
                name="integration_mappings_active_key",
            ),
        ),
        migrations.AddConstraint(
            model_name="mapping",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status", "draft")),
                fields=("connection", "category"),
                name="integration_mappings_draft_key",
            ),
        ),
        migrations.AddConstraint(
            model_name="mapping",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("status__in", ("draft", "active", "replaced", "withdrawn"))
                ),
                name="integration_mappings_status_check",
            ),
        ),
        migrations.AddIndex(
            model_name="record",
            index=db.models.NamedIndex(
                fields=["connection", "category"],
                name="configuration_records_connection_category_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="record",
            index=db.models.NamedIndex(
                fields=["category", "internal_key"],
                name="configuration_records_category_internal_key_idx",
            ),
        ),
        migrations.AddConstraint(
            model_name="record",
            constraint=models.UniqueConstraint(
                condition=models.Q(("connection__isnull", False)),
                fields=("category", "connection", "external_id"),
                name="configuration_records_external_key",
            ),
        ),
        migrations.AddConstraint(
            model_name="record",
            constraint=models.UniqueConstraint(
                condition=models.Q(
                    ("connection__isnull", False), ("internal_key__isnull", False)
                ),
                fields=("category", "connection", "internal_key"),
                name="configuration_records_matched_key",
            ),
        ),
        migrations.AddConstraint(
            model_name="record",
            constraint=models.UniqueConstraint(
                condition=models.Q(("connection__isnull", True)),
                fields=("category", "internal_key"),
                name="configuration_records_internal_key",
            ),
        ),
        migrations.AddConstraint(
            model_name="record",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("connection__isnull", True), ("internal_key__isnull", False)
                    ),
                    models.Q(
                        ("connection__isnull", False), ("external_id__isnull", False)
                    ),
                    _connector="OR",
                ),
                name="configuration_records_identity_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="record",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("status__in", ("active", "missing", "discontinued"))
                ),
                name="configuration_records_status_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="record",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "sync_status__in",
                        ("never", "synced", "invalid", "missing", "conflict"),
                    )
                ),
                name="configuration_records_sync_status_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="override",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status", "active")),
                fields=("record", "field"),
                name="configuration_overrides_active_key",
            ),
        ),
        migrations.AddConstraint(
            model_name="override",
            constraint=models.CheckConstraint(
                condition=models.Q(("status__in", ("active", "ended"))),
                name="configuration_overrides_status_check",
            ),
        ),
        migrations.AddIndex(
            model_name="applicationconfiguration",
            index=db.models.NamedIndex(
                fields=["snapshot"], name="application_configurations_snapshot_idx"
            ),
        ),
        migrations.AddConstraint(
            model_name="applicationconfiguration",
            constraint=models.UniqueConstraint(
                fields=("application", "number"),
                name="application_configurations_number_key",
            ),
        ),
        migrations.AddConstraint(
            model_name="applicationconfiguration",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("reason__in", ("submitted", "switched", "approved", "amended"))
                ),
                name="application_configurations_reason_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="source",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("ownership__in", ("external_read_only", "local_override"))
                ),
                name="configuration_sources_ownership_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="source",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("activation__in", ("approval_required", "automatic"))
                ),
                name="configuration_sources_activation_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="source",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("conflicts__in", ("manual", "external_wins", "local_wins"))
                ),
                name="configuration_sources_conflicts_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="source",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("when_unavailable__in", ("suspend", "use_internal"))
                ),
                name="configuration_sources_when_unavailable_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="source",
            constraint=models.CheckConstraint(
                condition=models.Q(("internal_records__in", ("keep", "withdraw"))),
                name="configuration_sources_internal_records_check",
            ),
        ),
        migrations.AddIndex(
            model_name="syncrun",
            index=db.models.NamedIndex(
                fields=["connection", "category", "-created_at"],
                name="integration_sync_runs_connection_category_created_at_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="syncrun",
            index=db.models.NamedIndex(
                fields=["status", "next_attempt_at"],
                name="integration_sync_runs_status_next_attempt_at_idx",
            ),
        ),
        migrations.AddConstraint(
            model_name="syncrun",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status__in", ("queued", "running", "retrying"))),
                fields=("connection", "category"),
                name="integration_sync_runs_open_key",
            ),
        ),
        migrations.AddConstraint(
            model_name="syncrun",
            constraint=models.UniqueConstraint(
                fields=("request_key",), name="integration_sync_runs_request_key"
            ),
        ),
        migrations.AddConstraint(
            model_name="syncrun",
            constraint=models.CheckConstraint(
                condition=models.Q(("kind__in", ("full", "incremental", "single"))),
                name="integration_sync_runs_kind_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="syncrun",
            constraint=models.CheckConstraint(
                condition=models.Q(("trigger__in", ("manual", "schedule"))),
                name="integration_sync_runs_trigger_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="syncrun",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "status__in",
                        (
                            "queued",
                            "running",
                            "retrying",
                            "succeeded",
                            "partial",
                            "failed",
                            "cancelled",
                        ),
                    )
                ),
                name="integration_sync_runs_status_check",
            ),
        ),
        migrations.AddIndex(
            model_name="syncitem",
            index=db.models.NamedIndex(
                fields=["run", "outcome"], name="integration_sync_items_run_outcome_idx"
            ),
        ),
        migrations.AddConstraint(
            model_name="syncitem",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "outcome__in",
                        (
                            "new",
                            "modified",
                            "reinstated",
                            "discontinued",
                            "missing",
                            "invalid",
                            "conflict",
                        ),
                    )
                ),
                name="integration_sync_items_outcome_check",
            ),
        ),
        migrations.AddIndex(
            model_name="recordversion",
            index=db.models.NamedIndex(
                fields=["status", "created_at"],
                name="configuration_record_versions_status_created_at_idx",
            ),
        ),
        migrations.AddConstraint(
            model_name="recordversion",
            constraint=models.UniqueConstraint(
                fields=("record", "number"),
                name="configuration_record_versions_number_key",
            ),
        ),
        migrations.AddConstraint(
            model_name="recordversion",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status", "pending")),
                fields=("record",),
                name="configuration_record_versions_pending_key",
            ),
        ),
        migrations.AddConstraint(
            model_name="recordversion",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("status__in", ("pending", "approved", "rejected", "replaced"))
                ),
                name="configuration_record_versions_status_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="conflict",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status", "open")),
                fields=("record", "kind", "field"),
                name="configuration_conflicts_open_key",
            ),
        ),
        migrations.AddConstraint(
            model_name="conflict",
            constraint=models.CheckConstraint(
                condition=models.Q(("kind__in", ("override", "duplicate_code"))),
                name="configuration_conflicts_kind_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="conflict",
            constraint=models.CheckConstraint(
                condition=models.Q(("status__in", ("open", "resolved"))),
                name="configuration_conflicts_status_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="syncstate",
            constraint=models.UniqueConstraint(
                fields=("connection", "category"), name="integration_sync_states_key"
            ),
        ),
        migrations.RunSQL(FOREIGN_KEY, "ALTER TABLE application_configurations DROP CONSTRAINT application_configurations_application_id_applications_id_fk"),
        migrations.RunSQL(FIXED, UNFIXED),
        migrations.RunPython(migrations.RunPython.noop, refuse_while_kept),
    ]
