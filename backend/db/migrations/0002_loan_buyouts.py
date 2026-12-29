"""The tables for loan purposes, buyouts, clearance letters and settlements (docs/loan-buyouts.md).

Only adds: the 24 tables Node also uses are not touched, so Node keeps working on the same database
(its migrations don't know these tables, and never drop what they don't know). Every table starts
empty and no existing application changes: one without an `application_purposes` row is a normal loan.

The foreign keys are written here because the database must apply ON DELETE (db/models.py says why).
Their names follow Drizzle's, as the other tables' do. Reversing drops the new tables and what is in them.
"""

import db.models
import django.contrib.postgres.functions
import django.db.models.deletion
from django.db import migrations, models


CASCADE, SET_NULL = "CASCADE", "SET NULL"
FOREIGN_KEYS = [
    ("application_purposes", "application_id", "applications", CASCADE),
    ("non_performing_accounts", "application_id", "applications", CASCADE),
    ("non_performing_accounts", "crb_report_id", "crb_reports", SET_NULL),
    ("clearance_letters", "application_id", "applications", CASCADE),
    ("clearance_letters", "account_id", "non_performing_accounts", CASCADE),
    ("clearance_letters", "document_id", "application_documents", SET_NULL),
    ("loan_buyouts", "application_id", "applications", CASCADE),
    ("loan_buyouts", "facility_application_id", "applications", SET_NULL),
    ("loan_buyouts", "account_id", "non_performing_accounts", SET_NULL),
    ("loan_buyouts", "quotation_document_id", "application_documents", SET_NULL),
    ("loan_settlements", "application_id", "applications", CASCADE),
    ("loan_settlements", "buyout_id", "loan_buyouts", CASCADE),
    ("loan_settlements", "proof_document_id", "application_documents", SET_NULL),
    ("loan_settlements", "confirmation_document_id", "application_documents", SET_NULL),
    ("obligation_reviews", "application_id", "applications", CASCADE),
    ("affordability_assessments", "application_id", "applications", CASCADE),
]


def foreign_key(table, column, target, rule):
    name = f"{table}_{column}_{target}_id_fk"[:63]
    return migrations.RunSQL(
        f"ALTER TABLE {table} ADD CONSTRAINT {name} FOREIGN KEY ({column}) REFERENCES {target} (id) ON DELETE {rule}",
        f"ALTER TABLE {table} DROP CONSTRAINT {name}",
    )


class Migration(migrations.Migration):

    dependencies = [
        ("db", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="ApplicationPurpose",
            fields=[
                (
                    "application",
                    models.OneToOneField(
                        db_column="application_id",
                        db_constraint=False,
                        on_delete=django.db.models.deletion.CASCADE,
                        primary_key=True,
                        related_name="purpose",
                        serialize=False,
                        to="db.application",
                    ),
                ),
                ("purpose", models.TextField(db_column="purpose")),
                ("stated", models.JSONField(db_column="stated", db_default={})),
                ("set_by", models.UUIDField(blank=True, db_column="set_by", null=True)),
                (
                    "set_by_name",
                    models.TextField(blank=True, db_column="set_by_name", null=True),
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
            ],
            options={
                "db_table": "application_purposes",
                "indexes": [
                    db.models.NamedIndex(
                        fields=["purpose"], name="application_purposes_purpose_idx"
                    )
                ],
                "constraints": [
                    models.CheckConstraint(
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
                                ],
                            )
                        ),
                        name="application_purposes_purpose_check",
                    )
                ],
            },
        ),
        migrations.CreateModel(
            name="NonPerformingAccount",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        db_default=django.contrib.postgres.functions.RandomUUID(),
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("source", models.TextField(db_column="source")),
                ("account_key", models.TextField(db_column="account_key")),
                (
                    "institution",
                    models.TextField(blank=True, db_column="institution", null=True),
                ),
                (
                    "account_reference",
                    models.TextField(
                        blank=True, db_column="account_reference", null=True
                    ),
                ),
                (
                    "classification",
                    models.TextField(blank=True, db_column="classification", null=True),
                ),
                ("category", models.TextField(db_column="category")),
                (
                    "currency",
                    models.TextField(blank=True, db_column="currency", null=True),
                ),
                (
                    "balance",
                    models.DecimalField(
                        blank=True,
                        db_column="balance",
                        decimal_places=2,
                        max_digits=14,
                        null=True,
                    ),
                ),
                (
                    "classified_on",
                    models.DateField(blank=True, db_column="classified_on", null=True),
                ),
                ("bureau", models.JSONField(blank=True, db_column="bureau", null=True)),
                ("latest", models.JSONField(blank=True, db_column="latest", null=True)),
                (
                    "assessment",
                    models.TextField(blank=True, db_column="assessment", null=True),
                ),
                (
                    "assessment_note",
                    models.TextField(
                        blank=True, db_column="assessment_note", null=True
                    ),
                ),
                (
                    "assessed_by",
                    models.UUIDField(blank=True, db_column="assessed_by", null=True),
                ),
                (
                    "assessed_by_name",
                    models.TextField(
                        blank=True, db_column="assessed_by_name", null=True
                    ),
                ),
                (
                    "assessed_at",
                    models.DateTimeField(
                        blank=True, db_column="assessed_at", null=True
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
                    "application",
                    models.ForeignKey(
                        db_column="application_id",
                        db_constraint=False,
                        db_index=False,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="non_performing_accounts",
                        to="db.application",
                    ),
                ),
                (
                    "crb_report",
                    models.ForeignKey(
                        blank=True,
                        db_column="crb_report_id",
                        db_constraint=False,
                        db_index=False,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to="db.crbreport",
                    ),
                ),
            ],
            options={
                "db_table": "non_performing_accounts",
            },
        ),
        migrations.CreateModel(
            name="LoanBuyout",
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
                ("status", models.TextField(db_column="status", db_default="active")),
                ("facility_key", models.TextField(db_column="facility_key")),
                (
                    "lms_reference",
                    models.TextField(blank=True, db_column="lms_reference", null=True),
                ),
                ("institution", models.TextField(db_column="institution")),
                (
                    "institution_contact",
                    models.JSONField(db_column="institution_contact", db_default={}),
                ),
                (
                    "account_reference",
                    models.TextField(
                        blank=True, db_column="account_reference", null=True
                    ),
                ),
                (
                    "original_amount",
                    models.DecimalField(
                        blank=True,
                        db_column="original_amount",
                        decimal_places=2,
                        max_digits=14,
                        null=True,
                    ),
                ),
                (
                    "remaining_tenure",
                    models.IntegerField(
                        blank=True, db_column="remaining_tenure", null=True
                    ),
                ),
                (
                    "stated_balance",
                    models.DecimalField(
                        blank=True,
                        db_column="stated_balance",
                        decimal_places=2,
                        max_digits=14,
                        null=True,
                    ),
                ),
                (
                    "stated_settlement",
                    models.DecimalField(
                        blank=True,
                        db_column="stated_settlement",
                        decimal_places=2,
                        max_digits=14,
                        null=True,
                    ),
                ),
                (
                    "stated_repayment",
                    models.DecimalField(
                        blank=True,
                        db_column="stated_repayment",
                        decimal_places=2,
                        max_digits=14,
                        null=True,
                    ),
                ),
                (
                    "quotation_issued_on",
                    models.DateField(
                        blank=True, db_column="quotation_issued_on", null=True
                    ),
                ),
                (
                    "quotation_expires_on",
                    models.DateField(
                        blank=True, db_column="quotation_expires_on", null=True
                    ),
                ),
                (
                    "quotation_by",
                    models.UUIDField(blank=True, db_column="quotation_by", null=True),
                ),
                (
                    "recorded",
                    models.JSONField(blank=True, db_column="recorded", null=True),
                ),
                (
                    "verification_status",
                    models.TextField(
                        db_column="verification_status",
                        db_default="PENDING_VERIFICATION",
                    ),
                ),
                (
                    "verified_balance",
                    models.DecimalField(
                        blank=True,
                        db_column="verified_balance",
                        decimal_places=2,
                        max_digits=14,
                        null=True,
                    ),
                ),
                (
                    "verified_settlement",
                    models.DecimalField(
                        blank=True,
                        db_column="verified_settlement",
                        decimal_places=2,
                        max_digits=14,
                        null=True,
                    ),
                ),
                (
                    "verified_repayment",
                    models.DecimalField(
                        blank=True,
                        db_column="verified_repayment",
                        decimal_places=2,
                        max_digits=14,
                        null=True,
                    ),
                ),
                (
                    "creditor_accepts",
                    models.BooleanField(
                        blank=True, db_column="creditor_accepts", null=True
                    ),
                ),
                (
                    "verified_by",
                    models.UUIDField(blank=True, db_column="verified_by", null=True),
                ),
                (
                    "verified_by_name",
                    models.TextField(
                        blank=True, db_column="verified_by_name", null=True
                    ),
                ),
                (
                    "verified_at",
                    models.DateTimeField(
                        blank=True, db_column="verified_at", null=True
                    ),
                ),
                (
                    "verification_note",
                    models.TextField(
                        blank=True, db_column="verification_note", null=True
                    ),
                ),
                (
                    "closed_by",
                    models.UUIDField(blank=True, db_column="closed_by", null=True),
                ),
                (
                    "closed_by_name",
                    models.TextField(blank=True, db_column="closed_by_name", null=True),
                ),
                (
                    "closed_at",
                    models.DateTimeField(blank=True, db_column="closed_at", null=True),
                ),
                (
                    "closing_reference",
                    models.TextField(
                        blank=True, db_column="closing_reference", null=True
                    ),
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
                    "updated_at",
                    models.DateTimeField(
                        db_column="updated_at", db_default=db.models.DbNow()
                    ),
                ),
                (
                    "application",
                    models.ForeignKey(
                        db_column="application_id",
                        db_constraint=False,
                        db_index=False,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="buyouts",
                        to="db.application",
                    ),
                ),
                (
                    "facility_application",
                    models.ForeignKey(
                        blank=True,
                        db_column="facility_application_id",
                        db_constraint=False,
                        db_index=False,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="bought_out_by",
                        to="db.application",
                    ),
                ),
                (
                    "quotation_document",
                    models.ForeignKey(
                        blank=True,
                        db_column="quotation_document_id",
                        db_constraint=False,
                        db_index=False,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to="db.applicationdocument",
                    ),
                ),
                (
                    "account",
                    models.ForeignKey(
                        blank=True,
                        db_column="account_id",
                        db_constraint=False,
                        db_index=False,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="buyouts",
                        to="db.nonperformingaccount",
                    ),
                ),
            ],
            options={
                "db_table": "loan_buyouts",
            },
        ),
        migrations.CreateModel(
            name="ClearanceLetter",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        db_default=django.contrib.postgres.functions.RandomUUID(),
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                (
                    "status",
                    models.TextField(
                        db_column="status", db_default="PENDING_VERIFICATION"
                    ),
                ),
                ("issuer", models.TextField(blank=True, db_column="issuer", null=True)),
                (
                    "reference_no",
                    models.TextField(blank=True, db_column="reference_no", null=True),
                ),
                (
                    "issued_on",
                    models.DateField(blank=True, db_column="issued_on", null=True),
                ),
                (
                    "cleared_on",
                    models.DateField(blank=True, db_column="cleared_on", null=True),
                ),
                (
                    "expires_on",
                    models.DateField(blank=True, db_column="expires_on", null=True),
                ),
                (
                    "uploaded_by",
                    models.UUIDField(blank=True, db_column="uploaded_by", null=True),
                ),
                (
                    "uploaded_by_name",
                    models.TextField(
                        blank=True, db_column="uploaded_by_name", null=True
                    ),
                ),
                (
                    "verified_by",
                    models.UUIDField(blank=True, db_column="verified_by", null=True),
                ),
                (
                    "verified_by_name",
                    models.TextField(
                        blank=True, db_column="verified_by_name", null=True
                    ),
                ),
                (
                    "verified_at",
                    models.DateTimeField(
                        blank=True, db_column="verified_at", null=True
                    ),
                ),
                (
                    "comments",
                    models.TextField(blank=True, db_column="comments", null=True),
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
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="clearance_letters",
                        to="db.application",
                    ),
                ),
                (
                    "document",
                    models.ForeignKey(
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
                (
                    "account",
                    models.ForeignKey(
                        db_column="account_id",
                        db_constraint=False,
                        db_index=False,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="letters",
                        to="db.nonperformingaccount",
                    ),
                ),
            ],
            options={
                "db_table": "clearance_letters",
            },
        ),
        migrations.CreateModel(
            name="ObligationReview",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        db_default=django.contrib.postgres.functions.RandomUUID(),
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("subject", models.TextField(db_column="subject")),
                ("subject_id", models.UUIDField(db_column="subject_id")),
                (
                    "from_status",
                    models.TextField(blank=True, db_column="from_status", null=True),
                ),
                ("to_status", models.TextField(db_column="to_status")),
                (
                    "comments",
                    models.TextField(blank=True, db_column="comments", null=True),
                ),
                ("detail", models.JSONField(db_column="detail", db_default={})),
                (
                    "officer_id",
                    models.UUIDField(blank=True, db_column="officer_id", null=True),
                ),
                (
                    "officer_name",
                    models.TextField(blank=True, db_column="officer_name", null=True),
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
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="obligation_reviews",
                        to="db.application",
                    ),
                ),
            ],
            options={
                "db_table": "obligation_reviews",
            },
        ),
        migrations.CreateModel(
            name="AffordabilityAssessment",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        db_default=django.contrib.postgres.functions.RandomUUID(),
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("stage", models.TextField(db_column="stage")),
                ("passes", models.BooleanField(db_column="passes")),
                ("result", models.JSONField(db_column="result")),
                (
                    "assessed_by",
                    models.UUIDField(blank=True, db_column="assessed_by", null=True),
                ),
                (
                    "assessed_by_name",
                    models.TextField(
                        blank=True, db_column="assessed_by_name", null=True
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
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="affordability_assessments",
                        to="db.application",
                    ),
                ),
            ],
            options={
                "db_table": "affordability_assessments",
                "indexes": [
                    db.models.NamedIndex(
                        fields=["application", "created_at"],
                        name="affordability_assessments_application_idx",
                    )
                ],
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(("stage__in", ["submission", "approval"])),
                        name="affordability_assessments_stage_check",
                    )
                ],
            },
        ),
        migrations.CreateModel(
            name="LoanSettlement",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        db_default=django.contrib.postgres.functions.RandomUUID(),
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("component", models.TextField(db_column="component")),
                (
                    "status",
                    models.TextField(db_column="status", db_default="initiated"),
                ),
                ("idempotency_key", models.TextField(db_column="idempotency_key")),
                (
                    "amount",
                    models.DecimalField(
                        db_column="amount", decimal_places=2, max_digits=14
                    ),
                ),
                (
                    "confirmed_amount",
                    models.DecimalField(
                        blank=True,
                        db_column="confirmed_amount",
                        decimal_places=2,
                        max_digits=14,
                        null=True,
                    ),
                ),
                ("beneficiary", models.TextField(db_column="beneficiary")),
                (
                    "beneficiary_account",
                    models.TextField(
                        blank=True, db_column="beneficiary_account", null=True
                    ),
                ),
                (
                    "payment_reference",
                    models.TextField(
                        blank=True, db_column="payment_reference", null=True
                    ),
                ),
                (
                    "payment_date",
                    models.DateField(blank=True, db_column="payment_date", null=True),
                ),
                (
                    "confirmation_reference",
                    models.TextField(
                        blank=True, db_column="confirmation_reference", null=True
                    ),
                ),
                (
                    "initiated_by",
                    models.UUIDField(blank=True, db_column="initiated_by", null=True),
                ),
                (
                    "initiated_by_name",
                    models.TextField(
                        blank=True, db_column="initiated_by_name", null=True
                    ),
                ),
                (
                    "initiated_at",
                    models.DateTimeField(
                        db_column="initiated_at", db_default=db.models.DbNow()
                    ),
                ),
                (
                    "confirmed_by",
                    models.UUIDField(blank=True, db_column="confirmed_by", null=True),
                ),
                (
                    "confirmed_by_name",
                    models.TextField(
                        blank=True, db_column="confirmed_by_name", null=True
                    ),
                ),
                (
                    "confirmed_at",
                    models.DateTimeField(
                        blank=True, db_column="confirmed_at", null=True
                    ),
                ),
                (
                    "failure_reason",
                    models.TextField(blank=True, db_column="failure_reason", null=True),
                ),
                (
                    "failed_by_name",
                    models.TextField(blank=True, db_column="failed_by_name", null=True),
                ),
                (
                    "failed_at",
                    models.DateTimeField(blank=True, db_column="failed_at", null=True),
                ),
                (
                    "application",
                    models.ForeignKey(
                        db_column="application_id",
                        db_constraint=False,
                        db_index=False,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="settlements",
                        to="db.application",
                    ),
                ),
                (
                    "buyout",
                    models.ForeignKey(
                        blank=True,
                        db_column="buyout_id",
                        db_constraint=False,
                        db_index=False,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="settlements",
                        to="db.loanbuyout",
                    ),
                ),
                (
                    "confirmation_document",
                    models.ForeignKey(
                        blank=True,
                        db_column="confirmation_document_id",
                        db_constraint=False,
                        db_index=False,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to="db.applicationdocument",
                    ),
                ),
                (
                    "proof_document",
                    models.ForeignKey(
                        blank=True,
                        db_column="proof_document_id",
                        db_constraint=False,
                        db_index=False,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to="db.applicationdocument",
                    ),
                ),
            ],
            options={
                "db_table": "loan_settlements",
                "indexes": [
                    db.models.NamedIndex(
                        fields=["application"], name="loan_settlements_application_idx"
                    ),
                    db.models.NamedIndex(
                        fields=["status"], name="loan_settlements_status_idx"
                    ),
                ],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("idempotency_key",),
                        name="loan_settlements_idempotency_key",
                    ),
                    models.UniqueConstraint(
                        condition=models.Q(("status", "initiated")),
                        fields=("buyout",),
                        name="loan_settlements_in_flight_key",
                    ),
                    models.UniqueConstraint(
                        condition=models.Q(
                            ("component", "top_up"),
                            ("status__in", ["initiated", "confirmed"]),
                        ),
                        fields=("application",),
                        name="loan_settlements_top_up_key",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("component__in", ["settlement", "top_up"])),
                        name="loan_settlements_component_check",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            (
                                "status__in",
                                [
                                    "initiated",
                                    "confirmed",
                                    "partial",
                                    "failed",
                                    "reversed",
                                ],
                            )
                        ),
                        name="loan_settlements_status_check",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(("amount__gt", 0)),
                        name="loan_settlements_amount_check",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(
                                ("buyout__isnull", False), ("component", "settlement")
                            ),
                            models.Q(("buyout__isnull", True), ("component", "top_up")),
                            _connector="OR",
                        ),
                        name="loan_settlements_buyout_check",
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            models.Q(
                                ("status__in", ["confirmed", "partial"]), _negated=True
                            ),
                            models.Q(
                                ("confirmed_amount__gt", 0),
                                ("confirmed_by__isnull", False),
                            ),
                            _connector="OR",
                        ),
                        name="loan_settlements_confirmed_check",
                    ),
                ],
            },
        ),
        migrations.AddConstraint(
            model_name="nonperformingaccount",
            constraint=models.UniqueConstraint(
                fields=("application", "account_key"),
                name="non_performing_accounts_account_key",
            ),
        ),
        migrations.AddConstraint(
            model_name="nonperformingaccount",
            constraint=models.CheckConstraint(
                condition=models.Q(("source__in", ["bureau", "declared"])),
                name="non_performing_accounts_source_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="nonperformingaccount",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("category__in", ["non_performing", "written_off", "restructured"])
                ),
                name="non_performing_accounts_category_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="nonperformingaccount",
            constraint=models.CheckConstraint(
                condition=models.Q(("assessment__in", ["acceptable", "unacceptable"])),
                name="non_performing_accounts_assessment_check",
            ),
        ),
        migrations.AddIndex(
            model_name="loanbuyout",
            index=db.models.NamedIndex(
                fields=["application"], name="loan_buyouts_application_idx"
            ),
        ),
        migrations.AddIndex(
            model_name="loanbuyout",
            index=db.models.NamedIndex(
                fields=["facility_application"],
                name="loan_buyouts_facility_application_idx",
            ),
        ),
        migrations.AddIndex(
            model_name="loanbuyout",
            index=db.models.NamedIndex(
                fields=["status", "verification_status"], name="loan_buyouts_status_idx"
            ),
        ),
        migrations.AddConstraint(
            model_name="loanbuyout",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status", "active")),
                fields=("facility_key",),
                name="loan_buyouts_active_facility_key",
            ),
        ),
        migrations.AddConstraint(
            model_name="loanbuyout",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("kind__in", ["internal", "external", "non_performing"])
                ),
                name="loan_buyouts_kind_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="loanbuyout",
            constraint=models.CheckConstraint(
                condition=models.Q(("status__in", ["active", "settled", "released"])),
                name="loan_buyouts_status_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="loanbuyout",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "verification_status__in",
                        [
                            "PENDING_VERIFICATION",
                            "VERIFIED",
                            "REJECTED",
                            "MORE_INFORMATION_REQUIRED",
                            "EXPIRED",
                        ],
                    )
                ),
                name="loan_buyouts_verification_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="loanbuyout",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("verification_status", "VERIFIED"), _negated=True),
                    models.Q(
                        ("verified_by__isnull", False), ("verified_settlement__gt", 0)
                    ),
                    _connector="OR",
                ),
                name="loan_buyouts_verified_check",
            ),
        ),
        migrations.AddIndex(
            model_name="clearanceletter",
            index=db.models.NamedIndex(
                fields=["account", "created_at"], name="clearance_letters_account_idx"
            ),
        ),
        migrations.AddIndex(
            model_name="clearanceletter",
            index=db.models.NamedIndex(
                fields=["application"], name="clearance_letters_application_idx"
            ),
        ),
        migrations.AddIndex(
            model_name="clearanceletter",
            index=db.models.NamedIndex(
                fields=["status"], name="clearance_letters_status_idx"
            ),
        ),
        migrations.AddConstraint(
            model_name="clearanceletter",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "status__in",
                        [
                            "PENDING_VERIFICATION",
                            "VERIFIED",
                            "REJECTED",
                            "MORE_INFORMATION_REQUIRED",
                            "EXPIRED",
                        ],
                    )
                ),
                name="clearance_letters_status_check",
            ),
        ),
        migrations.AddIndex(
            model_name="obligationreview",
            index=db.models.NamedIndex(
                fields=["application", "created_at"],
                name="obligation_reviews_application_idx",
            ),
        ),
        migrations.AddConstraint(
            model_name="obligationreview",
            constraint=models.CheckConstraint(
                condition=models.Q(("subject__in", ["buyout", "letter", "account"])),
                name="obligation_reviews_subject_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="nonperformingaccount",
            constraint=models.CheckConstraint(
                condition=models.Q(("balance__gte", 0)),
                name="non_performing_accounts_balance_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="loanbuyout",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("original_amount__gte", 0),
                    ("stated_balance__gte", 0),
                    ("stated_repayment__gte", 0),
                    ("stated_settlement__gte", 0),
                    ("verified_balance__gte", 0),
                    ("verified_repayment__gte", 0),
                    ("verified_settlement__gte", 0),
                ),
                name="loan_buyouts_amounts_check",
            ),
        ),
        migrations.AddConstraint(
            model_name="loansettlement",
            constraint=models.CheckConstraint(
                condition=models.Q(("confirmed_amount__lte", models.F("amount"))),
                name="loan_settlements_within_amount_check",
            ),
        ),
        *[foreign_key(*entry) for entry in FOREIGN_KEYS],
    ]
