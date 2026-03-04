from rest_framework import serializers

from baserow.core.jobs.registries import job_type_registry
from baserow_enterprise.data_scanner.job_types import DataScanResultExportJobType
from baserow_enterprise.data_scanner.models import DataScan, DataScanResult


class DataScanSerializer(serializers.ModelSerializer):
    workspace_ids = serializers.SerializerMethodField()
    list_items_count = serializers.SerializerMethodField()
    list_items = serializers.SerializerMethodField()
    source_table_id = serializers.SerializerMethodField()
    source_field_id = serializers.SerializerMethodField()
    source_workspace_id = serializers.SerializerMethodField()
    source_database_id = serializers.SerializerMethodField()
    created_by_email = serializers.SerializerMethodField()
    results_count = serializers.SerializerMethodField()

    class Meta:
        model = DataScan
        fields = [
            "id",
            "name",
            "scan_type",
            "pattern",
            "frequency",
            "scan_all_workspaces",
            "workspace_ids",
            "is_running",
            "last_run_started_at",
            "last_run_finished_at",
            "last_error",
            "created_by_email",
            "list_items_count",
            "list_items",
            "results_count",
            "source_table_id",
            "source_field_id",
            "source_workspace_id",
            "source_database_id",
            "created_on",
            "updated_on",
        ]

    def get_workspace_ids(self, obj):
        return list(obj.workspaces.values_list("id", flat=True))

    def get_list_items_count(self, obj):
        return obj.list_items.count()

    def get_list_items(self, obj):
        return list(obj.list_items.values_list("value", flat=True))

    def get_source_table_id(self, obj):
        try:
            return obj.table_source.source_table_id
        except DataScan.table_source.RelatedObjectDoesNotExist:
            return None

    def get_source_field_id(self, obj):
        try:
            return obj.table_source.source_field_id
        except DataScan.table_source.RelatedObjectDoesNotExist:
            return None

    def get_source_workspace_id(self, obj):
        try:
            return obj.table_source.source_table.database.workspace_id
        except (DataScan.table_source.RelatedObjectDoesNotExist, AttributeError):
            return None

    def get_source_database_id(self, obj):
        try:
            return obj.table_source.source_table.database_id
        except (DataScan.table_source.RelatedObjectDoesNotExist, AttributeError):
            return None

    def get_results_count(self, obj):
        return obj.results.count()

    def get_created_by_email(self, obj):
        if obj.created_by:
            return obj.created_by.email
        return None


class DataScanCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255)
    scan_type = serializers.ChoiceField(
        choices=DataScan.SCAN_TYPE_CHOICES,
    )
    pattern = serializers.CharField(required=False, allow_blank=True, default=None)
    frequency = serializers.ChoiceField(
        choices=DataScan.FREQUENCY_CHOICES,
        default="manual",
    )
    scan_all_workspaces = serializers.BooleanField(default=True)
    workspace_ids = serializers.ListField(
        child=serializers.IntegerField(),
        default=list,
    )
    list_items = serializers.ListField(
        child=serializers.CharField(),
        default=list,
    )
    source_table_id = serializers.IntegerField(required=False, allow_null=True)
    source_field_id = serializers.IntegerField(required=False, allow_null=True)

    def validate(self, data):
        scan_type = data.get("scan_type")
        if scan_type == "pattern" and not data.get("pattern"):
            raise serializers.ValidationError(
                {"pattern": "Pattern is required for pattern scan type."}
            )
        if scan_type == "list_upload" and not data.get("list_items"):
            raise serializers.ValidationError(
                {"list_items": "List items are required for list upload scan type."}
            )
        if scan_type == "list_table":
            if not data.get("source_table_id") or not data.get("source_field_id"):
                raise serializers.ValidationError(
                    {
                        "source_table_id": "Source table and field are required for list table scan type."
                    }
                )
        return data


class DataScanUpdateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255, required=False)
    scan_type = serializers.ChoiceField(
        choices=DataScan.SCAN_TYPE_CHOICES,
        required=False,
    )
    pattern = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    frequency = serializers.ChoiceField(
        choices=DataScan.FREQUENCY_CHOICES,
        required=False,
    )
    scan_all_workspaces = serializers.BooleanField(required=False)
    workspace_ids = serializers.ListField(
        child=serializers.IntegerField(),
        required=False,
    )
    list_items = serializers.ListField(
        child=serializers.CharField(),
        required=False,
    )
    source_table_id = serializers.IntegerField(required=False, allow_null=True)
    source_field_id = serializers.IntegerField(required=False, allow_null=True)


class DataScanResultSerializer(serializers.ModelSerializer):
    scan_name = serializers.SerializerMethodField()
    workspace_name = serializers.SerializerMethodField()
    database_name = serializers.SerializerMethodField()
    table_name = serializers.SerializerMethodField()
    field_name = serializers.SerializerMethodField()

    class Meta:
        model = DataScanResult
        fields = [
            "id",
            "scan_id",
            "scan_name",
            "workspace_name",
            "database_name",
            "table_name",
            "field_name",
            "row_id",
            "matched_value",
            "first_identified_on",
            "last_identified_on",
        ]

    def get_scan_name(self, obj):
        return obj.scan.name

    def get_workspace_name(self, obj):
        try:
            return obj.field.table.database.workspace.name
        except AttributeError:
            return None

    def get_database_name(self, obj):
        try:
            return obj.field.table.database.name
        except AttributeError:
            return None

    def get_table_name(self, obj):
        try:
            return obj.field.table.name
        except AttributeError:
            return None

    def get_field_name(self, obj):
        try:
            return obj.field.name
        except AttributeError:
            return None


class WorkspaceStructureFieldSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    type = serializers.CharField()


class WorkspaceStructureTableSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    fields = WorkspaceStructureFieldSerializer(many=True)


class WorkspaceStructureDatabaseSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    tables = WorkspaceStructureTableSerializer(many=True)


DataScanResultExportJobRequestSerializer = job_type_registry.get(
    DataScanResultExportJobType.type
).get_serializer_class(
    base_class=serializers.Serializer,
    request_serializer=True,
    meta_ref_name="SingleDataScanResultExportJobRequestSerializer",
)

DataScanResultExportJobResponseSerializer = job_type_registry.get(
    DataScanResultExportJobType.type
).get_serializer_class(
    base_class=serializers.Serializer,
    meta_ref_name="SingleDataScanResultExportJobResponseSerializer",
)
