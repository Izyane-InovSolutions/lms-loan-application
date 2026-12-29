"""Policy versions, reapprovals, manual LMS bookings and reminders for loan buyouts, and the checks the database
itself keeps for them (docs/loan-buyouts.md).

Only adds, as 0002 does: no column of the 24 tables Node also uses changes. `applications` gains one trigger. It
looks at a case only when its status or LMS state changes, and stops nothing on a case without a buyout, a clearance
letter or a non-performing account, so every other loan moves exactly as before, whichever backend moves it. For the
cases it does guard, an approval, a payout or a booking goes through only in a transaction where
applications/obligations.py has made its checks: Node, which doesn't know those rules, gets an error instead.

Reversing drops the new tables, columns and triggers. It refuses while a case uses a value only this version knows
(a LOAN_CONSOLIDATION, a delinquent account, a reapproval), rather than change what was recorded.
"""

import db.models
import django.contrib.postgres.functions
import django.db.models.deletion
from django.db import migrations, models


CASCADE, SET_NULL = "CASCADE", "SET NULL"
FOREIGN_KEYS = [
    ("loan_reapprovals", "application_id", "applications", CASCADE),
    ("lms_manual_bookings", "application_id", "applications", CASCADE),
    ("lms_manual_bookings", "document_id", "application_documents", SET_NULL),
    ("obligation_reminders", "application_id", "applications", CASCADE),
]


def foreign_key(table, column, target, rule):
    name = f"{table}_{column}_{target}_id_fk"[:63]
    return migrations.RunSQL(
        f"ALTER TABLE {table} ADD CONSTRAINT {name} FOREIGN KEY ({column}) REFERENCES {target} (id) ON DELETE {rule}",
        f"ALTER TABLE {table} DROP CONSTRAINT {name}",
    )


GUARD = """
CREATE FUNCTION los_has_obligations(id uuid) RETURNS boolean LANGUAGE sql STABLE AS $$
  SELECT EXISTS (SELECT 1 FROM application_purposes p WHERE p.application_id = $1 AND p.purpose <> 'NORMAL_LOAN')
    OR EXISTS (SELECT 1 FROM loan_buyouts b WHERE b.application_id = $1)
    OR EXISTS (SELECT 1 FROM non_performing_accounts a WHERE a.application_id = $1)
$$;
CREATE FUNCTION los_obligations_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  passed text[] := ARRAY['approved', 'accepted', 'disbursed'];
  checked boolean := coalesce(current_setting('los.obligations_checked', true) = NEW.id::text, false);
BEGIN
  IF NEW.status IN ('declined', 'withdrawn', 'expired') AND NEW.status <> OLD.status AND EXISTS (
    SELECT 1 FROM loan_settlements s WHERE s.application_id = NEW.id AND s.status IN ('initiated', 'confirmed', 'partial')) THEN
    RAISE EXCEPTION 'Application %: a payment has been made or started, so it can not be closed', NEW.id USING ERRCODE = 'check_violation', CONSTRAINT = 'los_obligations_guard';
  END IF;
  IF NOT checked AND (
      -- A reply to a request for information puts an approved case back where it was: that approves nothing.
      NEW.status = ANY (passed) AND NOT OLD.status = ANY (passed) AND NOT (OLD.status = 'info_requested' AND OLD.approved_amount IS NOT NULL AND NEW.state = OLD.state)
      OR NEW.status = 'disbursed' AND OLD.status <> 'disbursed'
      OR NEW.lms_sync_status = 'sending' AND OLD.lms_sync_status IS DISTINCT FROM 'sending')
    AND los_has_obligations(NEW.id) THEN
    RAISE EXCEPTION 'Application % settles other loans or has a non-performing account: it can only be approved, booked or paid out once those are checked', NEW.id USING ERRCODE = 'check_violation', CONSTRAINT = 'los_obligations_guard';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER los_obligations_guard BEFORE UPDATE OF status, lms_sync_status ON applications FOR EACH ROW
  WHEN (OLD.status IS DISTINCT FROM NEW.status OR OLD.lms_sync_status IS DISTINCT FROM NEW.lms_sync_status) EXECUTE FUNCTION los_obligations_guard();
"""
UNGUARD = "DROP TRIGGER los_obligations_guard ON applications; DROP FUNCTION los_obligations_guard(); DROP FUNCTION los_has_obligations(uuid);"

# Reviews and assessments go only with their application (erasure, retention); nothing edits one. A payment keeps
# whom it was for and how much: what happened to it is added beside that.
HISTORY = """
CREATE FUNCTION los_added_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' AND NOT EXISTS (SELECT 1 FROM applications WHERE id = OLD.application_id) THEN RETURN OLD; END IF;
  RAISE EXCEPTION '% is only ever added to', TG_TABLE_NAME USING ERRCODE = 'check_violation', CONSTRAINT = 'los_added_only';
END $$;
CREATE TRIGGER los_added_only BEFORE UPDATE OR DELETE ON obligation_reviews FOR EACH ROW EXECUTE FUNCTION los_added_only();
CREATE TRIGGER los_added_only BEFORE UPDATE OR DELETE ON affordability_assessments FOR EACH ROW EXECUTE FUNCTION los_added_only();
CREATE FUNCTION los_payment_fixed() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (NEW.application_id, NEW.buyout_id, NEW.component, NEW.idempotency_key, NEW.amount, NEW.beneficiary, NEW.initiated_by, NEW.initiated_at)
    IS DISTINCT FROM (OLD.application_id, OLD.buyout_id, OLD.component, OLD.idempotency_key, OLD.amount, OLD.beneficiary, OLD.initiated_by, OLD.initiated_at)
    OR OLD.status IN ('failed', 'reversed') AND NEW.status <> OLD.status
    OR OLD.confirmed_amount IS NOT NULL AND NEW.confirmed_amount IS DISTINCT FROM OLD.confirmed_amount THEN
    RAISE EXCEPTION 'A payment is never changed into another' USING ERRCODE = 'check_violation', CONSTRAINT = 'los_payment_fixed';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER los_payment_fixed BEFORE UPDATE ON loan_settlements FOR EACH ROW EXECUTE FUNCTION los_payment_fixed();
CREATE FUNCTION los_policy_fixed() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' OR NEW.policy IS DISTINCT FROM OLD.policy OR NEW.version <> OLD.version THEN
    RAISE EXCEPTION 'A saved policy version is never changed: save a new one' USING ERRCODE = 'check_violation', CONSTRAINT = 'los_policy_fixed';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER los_policy_fixed BEFORE UPDATE OR DELETE ON loan_policy_versions FOR EACH ROW EXECUTE FUNCTION los_policy_fixed();
"""
UNHISTORY = """
DROP TRIGGER los_policy_fixed ON loan_policy_versions; DROP FUNCTION los_policy_fixed();
DROP TRIGGER los_payment_fixed ON loan_settlements; DROP FUNCTION los_payment_fixed();
DROP TRIGGER los_added_only ON affordability_assessments; DROP TRIGGER los_added_only ON obligation_reviews; DROP FUNCTION los_added_only();
"""


class Migration(migrations.Migration):

    dependencies = [
        ("db", "0002_loan_buyouts"),
    ]

    operations = [
        migrations.CreateModel(
            name="LmsManualBooking",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        db_default=django.contrib.postgres.functions.RandomUUID(),
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("status", models.TextField(db_column="status", db_default="pending")),
                ("lms_reference", models.TextField(db_column="lms_reference")),
                ("booked_on", models.DateField(db_column="booked_on")),
                (
                    "amount",
                    models.DecimalField(
                        db_column="amount", decimal_places=2, max_digits=14
                    ),
                ),
                (
                    "file_hash",
                    models.TextField(blank=True, db_column="file_hash", null=True),
                ),
                ("note", models.TextField(blank=True, db_column="note", null=True)),
                (
                    "recorded_by",
                    models.UUIDField(blank=True, db_column="recorded_by", null=True),
                ),
                (
                    "recorded_by_name",
                    models.TextField(
                        blank=True, db_column="recorded_by_name", null=True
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
                "db_table": "lms_manual_bookings",
            },
        ),
        migrations.CreateModel(
            name="LoanPolicyVersion",
            fields=[
                (
                    "version",
                    models.AutoField(
                        db_column="version", primary_key=True, serialize=False
                    ),
                ),
                ("status", models.TextField(db_column="status", db_default="draft")),
                ("policy", models.JSONField(db_column="policy")),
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
                "db_table": "loan_policy_versions",
            },
        ),
        migrations.CreateModel(
            name="LoanReapproval",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        db_default=django.contrib.postgres.functions.RandomUUID(),
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("status", models.TextField(db_column="status", db_default="pending")),
                ("before", models.JSONField(db_column="before")),
                ("proposed", models.JSONField(db_column="proposed")),
                ("reason", models.TextField(db_column="reason")),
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
                    "answered_at",
                    models.DateTimeField(
                        blank=True, db_column="answered_at", null=True
                    ),
                ),
            ],
            options={
                "db_table": "loan_reapprovals",
            },
        ),
        migrations.CreateModel(
            name="ObligationReminder",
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
                (
                    "subject_id",
                    models.UUIDField(blank=True, db_column="subject_id", null=True),
                ),
                ("sent", models.IntegerField(db_column="sent", db_default=0)),
                (
                    "first_seen_at",
                    models.DateTimeField(
                        db_column="first_seen_at", db_default=db.models.DbNow()
                    ),
                ),
                (
                    "last_sent_at",
                    models.DateTimeField(
                        blank=True, db_column="last_sent_at", null=True
                    ),
                ),
            ],
            options={
                "db_table": "obligation_reminders",
            },
        ),
        migrations.RemoveConstraint(
            model_name="affordabilityassessment",
            name="affordability_assessments_stage_check",
        ),
        migrations.RemoveConstraint(
            model_name="applicationpurpose",
            name="application_purposes_purpose_check",
        ),
        migrations.RemoveConstraint(
            model_name="nonperformingaccount",
            name="non_performing_accounts_category_check",
        ),
        migrations.RemoveConstraint(
            model_name="obligationreview",
            name="obligation_reviews_subject_check",
        ),
        migrations.AddField(
            model_name="applicationpurpose",
            name="policy_version",
            field=models.IntegerField(
                blank=True, db_column="policy_version", null=True
            ),
        ),
        migrations.AddField(
            model_name="clearanceletter",
            name="file_hash",
            field=models.TextField(blank=True, db_column="file_hash", null=True),
        ),
        migrations.AddField(
            model_name="loanbuyout",
            name="quotation_hash",
            field=models.TextField(blank=True, db_column="quotation_hash", null=True),
        ),
        migrations.AddField(
            model_name="loanbuyout",
            name="verified_until",
            field=models.DateField(blank=True, db_column="verified_until", null=True),
        ),
        migrations.AddField(
            model_name="loansettlement",
            name="confirmation_hash",
            field=models.TextField(
                blank=True, db_column="confirmation_hash", null=True
            ),
        ),
        migrations.AddField(
            model_name="loansettlement",
            name="proof_hash",
            field=models.TextField(blank=True, db_column="proof_hash", null=True),
        ),
        migrations.AddField(
            model_name="loansettlement",
            name="reconciled_at",
            field=models.DateTimeField(
                blank=True, db_column="reconciled_at", null=True
            ),
        ),
        migrations.AddField(
            model_name="loansettlement",
            name="reconciled_by",
            field=models.UUIDField(blank=True, db_column="reconciled_by", null=True),
        ),
        migrations.AddField(
            model_name="loansettlement",
            name="reconciled_by_name",
            field=models.TextField(
                blank=True, db_column="reconciled_by_name", null=True
            ),
        ),
        migrations.AddField(
            model_name="loansettlement",
            name="reconciliation_reference",
            field=models.TextField(
                blank=True, db_column="reconciliation_reference", null=True
            ),
        ),
        migrations.AddConstraint(
            model_name="affordabilityassessment",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("stage__in", ["submission", "approval", "reapproval"])
                ),
                name="affordability_assessments_stage_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="applicationpurpose",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "purpose__in",
                        [
                            "NORMAL_LOAN",
                            "INTERNAL_LOAN_BUYOUT",
                            "EXTERNAL_LOAN_BUYOUT",
                            "BUYOUT_WITH_TOPUP",
                            "NON_PERFORMING_ACCOUNT_CLEARANCE",
                            "NON_PERFORMING_ACCOUNT_BUYOUT",
                            "LOAN_CONSOLIDATION",
                        ],
                    )
                ),
                name="application_purposes_purpose_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="nonperformingaccount",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "category__in",
                        ["delinquent", "non_performing", "written_off", "restructured"],
                    )
                ),
                name="non_performing_accounts_category_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="obligationreview",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "subject__in",
                        [
                            "buyout",
                            "letter",
                            "account",
                            "payment",
                            "policy",
                            "reapproval",
                            "booking",
                        ],
                    )
                ),
                name="obligation_reviews_subject_check",
            ),
        ),
        migrations.AddField(
            model_name="lmsmanualbooking",
            name="application",
            field=models.ForeignKey(
                db_column="application_id",
                db_constraint=False,
                db_index=False,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="lms_manual_bookings",
                to="db.application",
            ),
        ),
        migrations.AddField(
            model_name="lmsmanualbooking",
            name="document",
            field=models.ForeignKey(
                blank=True,
                db_column="document_id",
                db_constraint=False,
                db_index=False,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to="db.applicationdocument",
            ),
        ),
        migrations.AddConstraint(
            model_name="loanpolicyversion",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "status__in",
                        ["draft", "current", "replaced", "rejected", "withdrawn"],
                    )
                ),
                name="loan_policy_versions_status_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="loanpolicyversion",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status__in", ["draft", "current"])),
                fields=("status",),
                name="loan_policy_versions_one_of_each_key",
            ),
        ),
        migrations.AddField(
            model_name="loanreapproval",
            name="application",
            field=models.ForeignKey(
                db_column="application_id",
                db_constraint=False,
                db_index=False,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="reapprovals",
                to="db.application",
            ),
        ),
        migrations.AddField(
            model_name="obligationreminder",
            name="application",
            field=models.ForeignKey(
                db_column="application_id",
                db_constraint=False,
                db_index=False,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="obligation_reminders",
                to="db.application",
            ),
        ),
        migrations.AddIndex(
            model_name="lmsmanualbooking",
            index=db.models.NamedIndex(
                fields=["application", "created_at"],
                name="lms_manual_bookings_application_idx",
            ),
        ),
        migrations.AddConstraint(
            model_name="lmsmanualbooking",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("status__in", ["pending", "confirmed", "rejected"])
                ),
                name="lms_manual_bookings_status_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="lmsmanualbooking",
            constraint=models.CheckConstraint(
                condition=models.Q(("amount__gt", 0)),
                name="lms_manual_bookings_amount_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="lmsmanualbooking",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status__in", ["pending", "confirmed"])),
                fields=("application",),
                name="lms_manual_bookings_open_key",
            ),
        ),
        migrations.AddConstraint(
            model_name="lmsmanualbooking",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status__in", ["pending", "confirmed"])),
                fields=("lms_reference",),
                name="lms_manual_bookings_reference_key",
            ),
        ),
        migrations.AddIndex(
            model_name="loanreapproval",
            index=db.models.NamedIndex(
                fields=["application", "created_at"],
                name="loan_reapprovals_application_idx",
            ),
        ),
        migrations.AddConstraint(
            model_name="loanreapproval",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "status__in",
                        [
                            "pending",
                            "awaiting_applicant",
                            "approved",
                            "rejected",
                            "refused",
                            "superseded",
                        ],
                    )
                ),
                name="loan_reapprovals_status_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="loanreapproval",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status__in", ["pending", "awaiting_applicant"])),
                fields=("application",),
                name="loan_reapprovals_open_key",
            ),
        ),
        migrations.AddConstraint(
            model_name="obligationreminder",
            constraint=models.UniqueConstraint(
                fields=("application", "kind", "subject_id"),
                name="obligation_reminders_kind_key",
                nulls_distinct=False,
            ),
        ),
        *[foreign_key(*entry) for entry in FOREIGN_KEYS],
        migrations.RunSQL(GUARD, UNGUARD),
        migrations.RunSQL(HISTORY, UNHISTORY),
    ]
