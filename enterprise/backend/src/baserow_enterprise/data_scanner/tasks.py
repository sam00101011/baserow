from datetime import timedelta

from baserow.config.celery import app


@app.task(bind=True, queue="export")
def run_data_scan(self, scan_id: int) -> None:
    """
    Celery task that executes a single data scan.

    :param scan_id: Primary key of the DataScan to run.
    """

    from baserow_enterprise.data_scanner.handler import DataScannerHandler

    DataScannerHandler.run_scan(scan_id)


@app.task(bind=True, queue="export")
def check_data_scans_due(self) -> None:
    """
    Periodic Celery task that checks for scheduled scans whose interval has
    elapsed and dispatches them. Also resets stale running scans.
    """

    from baserow_enterprise.data_scanner.handler import DataScannerHandler

    DataScannerHandler.check_scans_due()


@app.on_after_finalize.connect
def setup_periodic_data_scanner_tasks(sender, **kwargs) -> None:
    sender.add_periodic_task(timedelta(minutes=15), check_data_scans_due.s())
