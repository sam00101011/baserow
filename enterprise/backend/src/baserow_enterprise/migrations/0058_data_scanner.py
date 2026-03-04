import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("baserow_enterprise", "0057_role_hidden"),
        ("database", "0199_field_rules"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("core", "0097_userprofile_completed_guided_tours"),
    ]

    operations = [
        migrations.CreateModel(
            name="DataScan",
            fields=[
                (
                    "id",
                    models.AutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("name", models.CharField(max_length=255)),
                (
                    "scan_type",
                    models.CharField(
                        choices=[
                            ("pattern", "Pattern"),
                            ("list_upload", "List Upload"),
                            ("list_table", "List Table"),
                        ],
                        max_length=20,
                    ),
                ),
                ("pattern", models.TextField(blank=True, null=True)),
                (
                    "frequency",
                    models.CharField(
                        choices=[
                            ("manual", "Manual"),
                            ("hourly", "Hourly"),
                            ("daily", "Daily"),
                            ("weekly", "Weekly"),
                        ],
                        default="manual",
                        max_length=10,
                    ),
                ),
                ("scan_all_workspaces", models.BooleanField(default=True)),
                ("is_running", models.BooleanField(default=False)),
                (
                    "last_run_started_at",
                    models.DateTimeField(blank=True, null=True),
                ),
                (
                    "last_run_finished_at",
                    models.DateTimeField(blank=True, null=True),
                ),
                ("last_error", models.TextField(blank=True, null=True)),
                ("created_on", models.DateTimeField(auto_now_add=True)),
                ("updated_on", models.DateTimeField(auto_now=True)),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "workspaces",
                    models.ManyToManyField(blank=True, to="core.workspace"),
                ),
            ],
            options={
                "ordering": ["-created_on"],
            },
        ),
        migrations.CreateModel(
            name="DataScanListItem",
            fields=[
                (
                    "id",
                    models.AutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("value", models.TextField()),
                (
                    "scan",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="list_items",
                        to="baserow_enterprise.datascan",
                    ),
                ),
            ],
        ),
        migrations.CreateModel(
            name="DataScanTableSource",
            fields=[
                (
                    "id",
                    models.AutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "scan",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="table_source",
                        to="baserow_enterprise.datascan",
                    ),
                ),
                (
                    "source_table",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        to="database.table",
                    ),
                ),
                (
                    "source_field",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        to="database.field",
                    ),
                ),
            ],
        ),
        migrations.CreateModel(
            name="DataScanResult",
            fields=[
                (
                    "id",
                    models.AutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("row_id", models.IntegerField()),
                ("matched_value", models.TextField()),
                ("first_identified_on", models.DateTimeField()),
                ("last_identified_on", models.DateTimeField()),
                (
                    "field",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        to="database.field",
                    ),
                ),
                (
                    "scan",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="results",
                        to="baserow_enterprise.datascan",
                    ),
                ),
                (
                    "table",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        to="database.table",
                    ),
                ),
            ],
            options={
                "ordering": ["-first_identified_on"],
                "unique_together": {("scan", "table", "row_id", "field")},
                "indexes": [
                    models.Index(
                        fields=["scan", "first_identified_on"],
                        name="baserow_ent_scan_id_first_idx",
                    ),
                ],
            },
        ),
    ]
