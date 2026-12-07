"""
Illustrative dealer-system (DMS) adapter: repair orders in, dispatch plan out.

The field names follow what a typical dealer management system's service module holds (RO number, customer,
vehicle, promised time, waiter/drop-off flag, RO lines with op codes, labour hours and parts). This is NOT
Tekion's real API, which we don't have: it shows the shape of the integration.
"""
from .adapter import export_schedule, import_day, status_changes
from .models import RepairOrder

__all__ = ["RepairOrder", "import_day", "export_schedule", "status_changes"]
