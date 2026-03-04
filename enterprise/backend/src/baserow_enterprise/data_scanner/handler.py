import re
import traceback
from datetime import datetime, timedelta
from typing import Optional

from django.contrib.postgres.search import SearchQuery
from django.core.exceptions import PermissionDenied
from django.db.models import QuerySet, TextField
from django.db.models.functions import Cast
from django.utils import timezone

from baserow.contrib.database.fields.models import Field
from baserow.contrib.database.search.handler import SearchHandler
from baserow.core.models import Workspace
from baserow_enterprise.data_scanner.exceptions import (
    DataScanDoesNotExist,
    DataScanIsAlreadyRunning,
)
from baserow_enterprise.data_scanner.models import (
    DataScan,
    DataScanListItem,
    DataScanResult,
    DataScanTableSource,
)
from baserow_enterprise.features import DATA_SCANNER
from baserow_premium.license.handler import LicenseHandler

STALE_SCAN_THRESHOLD_HOURS = 6

FREQUENCY_INTERVALS = {
    "hourly": timedelta(hours=1),
    "daily": timedelta(days=1),
    "weekly": timedelta(weeks=1),
}


def convert_pattern_to_regex(pattern: str) -> str:
    """
    Converts a custom pattern syntax to a Python regex string.

    The pattern language uses ``A`` for any letter and ``9`` for any digit.
    Every other character is treated as an escaped literal.

    :param pattern: The custom pattern string (e.g. ``AA99``).
    :return: A regex string equivalent (e.g. ``[A-Za-z][A-Za-z][0-9][0-9]``).
    """

    parts: list[str] = []
    for char in pattern:
        if char == "A":
            parts.append("[A-Za-z]")
        elif char == "9":
            parts.append("[0-9]")
        else:
            parts.append(re.escape(char))
    return "".join(parts)


def _check_data_scanner_access(user) -> None:
    """
    Verifies that the given user holds the DATA_SCANNER enterprise feature
    and is a staff member. Raises if either check fails.

    :param user: The user to verify.
    :raises FeaturesNotAvailableError: When the enterprise license is missing.
    :raises PermissionDenied: When the user is not staff.
    """

    LicenseHandler.raise_if_user_doesnt_have_feature_instance_wide(DATA_SCANNER, user)
    if not user.is_staff:
        raise PermissionDenied()


class DataScannerHandler:
    @staticmethod
    def create_scan(
        user,
        name: str,
        scan_type: str,
        pattern: Optional[str] = None,
        frequency: str = "manual",
        scan_all_workspaces: bool = True,
        workspace_ids: Optional[list[int]] = None,
        list_items: Optional[list[str]] = None,
        source_table_id: Optional[int] = None,
        source_field_id: Optional[int] = None,
    ) -> DataScan:
        """
        Creates a new data scan configuration.

        :param user: The staff user performing the action.
        :param name: Human-readable name for the scan.
        :param scan_type: One of ``pattern``, ``list_upload``, or ``list_table``.
        :param pattern: Required when scan_type is ``pattern``.
        :param frequency: How often the scan runs automatically.
        :param scan_all_workspaces: When False, only the given workspace_ids are
            scanned.
        :param workspace_ids: Workspace IDs to restrict scanning to.
        :param list_items: Values to match when scan_type is ``list_upload``.
        :param source_table_id: Source table ID when scan_type is ``list_table``.
        :param source_field_id: Source field ID when scan_type is ``list_table``.
        :return: The newly created DataScan instance.
        """

        _check_data_scanner_access(user)

        scan = DataScan.objects.create(
            name=name,
            scan_type=scan_type,
            pattern=pattern,
            frequency=frequency,
            scan_all_workspaces=scan_all_workspaces,
            created_by=user,
        )

        if not scan_all_workspaces and workspace_ids:
            workspaces = Workspace.objects.filter(id__in=workspace_ids)
            scan.workspaces.set(workspaces)

        if scan_type == "list_upload" and list_items:
            DataScanListItem.objects.bulk_create(
                [DataScanListItem(scan=scan, value=v) for v in list_items]
            )

        if scan_type == "list_table" and source_table_id and source_field_id:
            DataScanTableSource.objects.create(
                scan=scan,
                source_table_id=source_table_id,
                source_field_id=source_field_id,
            )

        return scan

    @staticmethod
    def update_scan(user, scan_id: int, **kwargs) -> DataScan:
        """
        Updates an existing data scan and cleans up stale results when the
        configuration changes in a way that invalidates them.

        :param user: The staff user performing the action.
        :param scan_id: Primary key of the scan to update.
        :param kwargs: Fields to update (name, scan_type, pattern, frequency,
            scan_all_workspaces, workspace_ids, list_items, source_table_id,
            source_field_id).
        :return: The updated DataScan instance.
        :raises DataScanDoesNotExist: When the scan is not found.
        """

        _check_data_scanner_access(user)

        try:
            scan = DataScan.objects.get(id=scan_id)
        except DataScan.DoesNotExist:
            raise DataScanDoesNotExist()

        simple_fields = [
            "name",
            "scan_type",
            "pattern",
            "frequency",
            "scan_all_workspaces",
        ]
        for field_name in simple_fields:
            if field_name in kwargs:
                setattr(scan, field_name, kwargs[field_name])
        scan.save()

        if "workspace_ids" in kwargs:
            if scan.scan_all_workspaces:
                scan.workspaces.clear()
            else:
                workspaces = Workspace.objects.filter(id__in=kwargs["workspace_ids"])
                scan.workspaces.set(workspaces)

        if "list_items" in kwargs:
            scan.list_items.all().delete()
            items = kwargs["list_items"]
            if items:
                DataScanListItem.objects.bulk_create(
                    [DataScanListItem(scan=scan, value=v) for v in items]
                )

        if "source_table_id" in kwargs or "source_field_id" in kwargs:
            source_table_id = kwargs.get("source_table_id")
            source_field_id = kwargs.get("source_field_id")
            DataScanTableSource.objects.update_or_create(
                scan=scan,
                defaults={
                    "source_table_id": source_table_id,
                    "source_field_id": source_field_id,
                },
            )

        DataScannerHandler._cleanup_stale_results(scan, kwargs)

        return scan

    @staticmethod
    def _cleanup_stale_results(scan: DataScan, kwargs: dict) -> None:
        """
        Removes results that are no longer valid after a scan update. For
        example, if the pattern or scan type changed, all existing results are
        cleared. If list items changed, only results whose matched value is no
        longer in the list are removed.

        :param scan: The scan whose results may need pruning.
        :param kwargs: The update kwargs that were applied to the scan.
        """

        if "scan_type" in kwargs:
            scan.results.all().delete()
            return

        if "pattern" in kwargs and scan.scan_type == "pattern":
            scan.results.all().delete()
            return

        if "list_items" in kwargs and scan.scan_type == "list_upload":
            new_items = set(kwargs["list_items"] or [])
            if not new_items:
                scan.results.all().delete()
            else:
                scan.results.exclude(matched_value__in=new_items).delete()

    @staticmethod
    def delete_scan(user, scan_id: int) -> None:
        """
        Deletes a data scan and all of its related objects.

        :param user: The staff user performing the action.
        :param scan_id: Primary key of the scan to delete.
        :raises DataScanDoesNotExist: When the scan is not found.
        """

        _check_data_scanner_access(user)

        try:
            scan = DataScan.objects.get(id=scan_id)
        except DataScan.DoesNotExist:
            raise DataScanDoesNotExist()

        scan.delete()

    @staticmethod
    def list_scans(user) -> QuerySet[DataScan]:
        """
        Returns all data scans. Requires an enterprise license and staff
        access.

        :param user: The staff user performing the action.
        :return: A queryset of all DataScan instances.
        """

        _check_data_scanner_access(user)
        return DataScan.objects.all()

    @staticmethod
    def get_scan(scan_id: int) -> DataScan:
        """
        Returns a single data scan by its primary key.

        :param scan_id: Primary key of the scan.
        :return: The DataScan instance.
        :raises DataScanDoesNotExist: When the scan is not found.
        """

        try:
            return DataScan.objects.get(id=scan_id)
        except DataScan.DoesNotExist:
            raise DataScanDoesNotExist()

    @staticmethod
    def trigger_scan(user, scan_id: int) -> DataScan:
        """
        Queues an immediate asynchronous run of the given scan.

        :param user: The staff user triggering the scan.
        :param scan_id: Primary key of the scan to trigger.
        :return: The DataScan instance.
        :raises DataScanDoesNotExist: When the scan is not found.
        :raises DataScanIsAlreadyRunning: When the scan is already in progress.
        """

        _check_data_scanner_access(user)

        try:
            scan = DataScan.objects.get(id=scan_id)
        except DataScan.DoesNotExist:
            raise DataScanDoesNotExist()

        if scan.is_running:
            raise DataScanIsAlreadyRunning()

        from baserow_enterprise.data_scanner.tasks import run_data_scan

        run_data_scan.delay(scan_id)
        return scan

    @staticmethod
    def run_scan(scan_id: int) -> None:
        """
        Executes the scan logic synchronously. Typically called from a Celery
        task. Iterates over the relevant workspaces and searches for matches
        using the workspace search tables. Results that were not re-identified
        in this run are removed.

        :param scan_id: Primary key of the scan to execute.
        """

        try:
            scan = DataScan.objects.get(id=scan_id)
        except DataScan.DoesNotExist:
            return

        now = timezone.now()
        scan.is_running = True
        scan.last_run_started_at = now
        scan.last_error = None
        scan.save(update_fields=["is_running", "last_run_started_at", "last_error"])

        new_results_count = 0
        try:
            if not LicenseHandler.instance_has_feature(DATA_SCANNER):
                scan.last_error = "Enterprise license no longer active"
                return

            if scan.scan_all_workspaces:
                workspace_ids = list(
                    Workspace.objects.filter(trashed=False).values_list("id", flat=True)
                )
            else:
                workspace_ids = list(
                    scan.workspaces.filter(trashed=False).values_list("id", flat=True)
                )

            field_cache: dict[int, Field] = {}

            for workspace_id in workspace_ids:
                if not SearchHandler.workspace_search_table_exists(workspace_id):
                    continue

                search_model = SearchHandler.get_workspace_search_table_model(
                    workspace_id
                )

                if scan.scan_type == "pattern":
                    regex = convert_pattern_to_regex(scan.pattern)
                    matches = (
                        search_model.objects.annotate(
                            text_value=Cast("value", TextField())
                        )
                        .filter(text_value__regex=regex)
                        .values_list("field_id", "row_id", "text_value")
                    )
                    compiled = re.compile(regex, re.IGNORECASE)
                    new_results_count += DataScannerHandler._process_pattern_matches(
                        scan, matches, compiled, field_cache, now
                    )

                elif scan.scan_type == "list_upload":
                    values = list(
                        DataScanListItem.objects.filter(scan=scan).values_list(
                            "value", flat=True
                        )
                    )
                    new_results_count += DataScannerHandler._run_list_scan(
                        scan, search_model, values, field_cache, now
                    )

                elif scan.scan_type == "list_table":
                    try:
                        table_source = scan.table_source
                    except DataScanTableSource.DoesNotExist:
                        continue

                    if not table_source.source_table or not table_source.source_field:
                        continue

                    source_table = table_source.source_table
                    source_field = table_source.source_field
                    model = source_table.get_model()
                    field_name = source_field.db_column
                    values = list(
                        model.objects.values_list(field_name, flat=True).distinct()
                    )
                    values = [str(v) for v in values if v]
                    new_results_count += DataScannerHandler._run_list_scan(
                        scan,
                        search_model,
                        values,
                        field_cache,
                        now,
                        exclude_table_id=source_table.id,
                    )

            scan.results.filter(last_identified_on__lt=now).delete()

        except Exception:
            scan.last_error = traceback.format_exc()
        finally:
            scan.is_running = False
            scan.last_run_finished_at = timezone.now()
            scan.save(
                update_fields=[
                    "is_running",
                    "last_run_finished_at",
                    "last_error",
                ]
            )

        if new_results_count > 0 and not scan.last_error:
            from baserow_enterprise.data_scanner.notification_types import (
                DataScanNewResultsNotificationType,
            )

            DataScanNewResultsNotificationType.notify_instance_admins(
                scan, new_results_count
            )

    @staticmethod
    def _run_list_scan(
        scan: DataScan,
        search_model,
        values: list[str],
        field_cache: dict[int, Field],
        now: datetime,
        exclude_table_id: Optional[int] = None,
    ) -> int:
        """
        Searches the workspace search table for rows matching any of the given
        values using PostgreSQL full-text search. Processes values in batches.

        :param scan: The scan being executed.
        :param search_model: The Django model for the workspace search table.
        :param values: The list of string values to search for.
        :param field_cache: Shared cache mapping field IDs to Field objects.
        :param now: The current timestamp used for result bookkeeping.
        :param exclude_table_id: When set, fields belonging to this table are
            excluded from results (used for list_table scans to avoid matching
            the source table itself).
        :return: The number of newly created results.
        """

        excluded_field_ids: set[int] = set()
        if exclude_table_id is not None:
            excluded_field_ids = set(
                Field.objects.filter(table_id=exclude_table_id).values_list(
                    "id", flat=True
                )
            )

        new_count = 0
        batch_size = 100
        for i in range(0, len(values), batch_size):
            batch = values[i : i + batch_size]
            for search_value in batch:
                sanitized = SearchHandler.escape_postgres_query(search_value)
                if not sanitized:
                    continue
                search_query = SearchQuery(
                    sanitized,
                    search_type="raw",
                    config=SearchHandler.search_config(),
                )
                matches = search_model.objects.filter(value=search_query).values_list(
                    "field_id", "row_id"
                )
                for field_id, row_id in matches:
                    if field_id in excluded_field_ids:
                        continue
                    if DataScannerHandler._upsert_result(
                        scan, field_id, row_id, search_value, field_cache, now
                    ):
                        new_count += 1
        return new_count

    @staticmethod
    def _extract_matching_token(tsvector_text: str, compiled_regex: re.Pattern) -> str:
        """
        Extracts the first matching token from a tsvector text representation.

        A tsvector cast to text looks like ``'nl23ingb0001234321':2 'test':1,3``.
        Each token is a single-quoted string followed by ``:`` and position info.
        We test each token against the compiled pattern regex and return the
        first match. The token is already lowercased by PostgreSQL.

        :param tsvector_text: The text representation of a tsvector value.
        :param compiled_regex: A compiled regex to match tokens against.
        :return: The first matching token, or the raw tsvector_text as fallback.
        """

        for m in re.finditer(r"'([^']*)'", tsvector_text):
            token = m.group(1)
            if compiled_regex.search(token):
                return token
        return tsvector_text

    @staticmethod
    def _process_pattern_matches(
        scan: DataScan,
        matches,
        compiled_regex: re.Pattern,
        field_cache: dict[int, Field],
        now: datetime,
    ) -> int:
        """
        Processes raw pattern matches from the database and upserts results.

        :param scan: The scan being executed.
        :param matches: An iterable of (field_id, row_id, text_value) tuples.
        :param compiled_regex: The compiled pattern regex.
        :param field_cache: Shared cache mapping field IDs to Field objects.
        :param now: The current timestamp used for result bookkeeping.
        :return: The number of newly created results.
        """

        new_count = 0
        for field_id, row_id, text_value in matches:
            matched = DataScannerHandler._extract_matching_token(
                text_value, compiled_regex
            )
            if DataScannerHandler._upsert_result(
                scan, field_id, row_id, matched, field_cache, now
            ):
                new_count += 1
        return new_count

    @staticmethod
    def _upsert_result(
        scan: DataScan,
        field_id: int,
        row_id: int,
        matched_value: str,
        field_cache: dict[int, Field],
        now: datetime,
    ) -> bool:
        """
        Creates or updates a DataScanResult for the given match. Uses a field
        cache to avoid repeated lookups.

        :param scan: The scan the result belongs to.
        :param field_id: The ID of the matched field.
        :param row_id: The ID of the matched row.
        :param matched_value: The value that was matched.
        :param field_cache: Shared cache mapping field IDs to Field objects.
        :param now: The current timestamp.
        :return: True if a new result was created, False if it was updated or
            skipped.
        """

        if field_id not in field_cache:
            try:
                field_cache[field_id] = Field.objects.select_related(
                    "table__database__workspace"
                ).get(id=field_id)
            except Field.DoesNotExist:
                return False

        field_obj = field_cache[field_id]
        table = field_obj.table

        result, created = DataScanResult.objects.get_or_create(
            scan=scan,
            table=table,
            row_id=row_id,
            field=field_obj,
            defaults={
                "matched_value": str(matched_value),
                "first_identified_on": now,
                "last_identified_on": now,
            },
        )
        if not created:
            result.matched_value = str(matched_value)
            result.last_identified_on = now
            result.save(update_fields=["matched_value", "last_identified_on"])

        return created

    @staticmethod
    def check_scans_due() -> None:
        """
        Periodic check that resets stale running scans and dispatches any
        scheduled scans whose interval has elapsed. Called by the
        ``check_data_scans_due`` Celery beat task.
        """

        now = timezone.now()

        stale_threshold = now - timedelta(hours=STALE_SCAN_THRESHOLD_HOURS)
        DataScan.objects.filter(
            is_running=True,
            last_run_started_at__lt=stale_threshold,
        ).update(
            is_running=False,
            last_error="Scan timed out and was automatically reset",
        )

        if not LicenseHandler.instance_has_feature(DATA_SCANNER):
            return

        from baserow_enterprise.data_scanner.tasks import run_data_scan

        scans = DataScan.objects.filter(is_running=False).exclude(frequency="manual")
        for scan in scans:
            interval = FREQUENCY_INTERVALS.get(scan.frequency)
            if not interval:
                continue

            if scan.last_run_started_at is None or (
                now - scan.last_run_started_at >= interval
            ):
                run_data_scan.delay(scan.id)
