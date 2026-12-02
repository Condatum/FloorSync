from datetime import date, datetime, time, timedelta

from django.utils import timezone

from .models import Reservation, TableStatusLog

ACTIVE_RESERVATION_STATUSES = ("HELD", "CONFIRMED", "SEATED")

RESERVATION_TO_TABLE_STATUS = {
    "HELD": "RESERVED",
    "CONFIRMED": "RESERVED",
    "SEATED": "OCCUPIED",
    "COMPLETED": "AVAILABLE",
    "CANCELLED": "AVAILABLE",
    "NO_SHOW": "AVAILABLE",
}


def get_today_date():
    """Return today's date in the active Django timezone."""
    return timezone.localdate()


def get_reservation_date(dt):
    """Return the local calendar date for a reservation's reserved_for datetime."""
    if dt is None:
        return None
    if timezone.is_aware(dt):
        return timezone.localtime(dt).date()
    return dt.date()


def parse_service_date(raw_value, default=None):
    """Parse an ISO YYYY-MM-DD date string safely, falling back to default."""
    if not raw_value:
        return default
    try:
        return date.fromisoformat(str(raw_value).strip())
    except ValueError:
        return default


def get_day_bounds(target_date):
    """Return timezone-aware [start, end) datetime bounds for target_date."""
    tz = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.combine(target_date, time.min), tz)
    end = start + timedelta(days=1)
    return start, end


def find_conflicting_reservation(table, reserved_for, exclude_id=None):
    """Return an existing active reservation for the same table and service date, if any."""
    target_date = get_reservation_date(reserved_for)
    if not table or not target_date:
        return None
    start, end = get_day_bounds(target_date)
    qs = Reservation.objects.filter(
        table=table,
        status__in=ACTIVE_RESERVATION_STATUSES,
        reserved_for__gte=start,
        reserved_for__lt=end,
    )
    if exclude_id is not None:
        qs = qs.exclude(pk=exclude_id)
    return qs.order_by("reserved_for", "id").first()


def get_active_reservations_for_date(floor_plan, target_date):
    """Map table_id -> active Reservation for a floor plan on target_date."""
    start, end = get_day_bounds(target_date)
    qs = (
        Reservation.objects.filter(
            table__zone__floor_plan=floor_plan,
            status__in=ACTIVE_RESERVATION_STATUSES,
            reserved_for__gte=start,
            reserved_for__lt=end,
        )
        .select_related("table")
        .order_by("reserved_for", "id")
    )
    by_table = {}
    for res in qs:
        by_table.setdefault(res.table_id, res)
    return by_table


def sync_table_for_reservation(reservation, user, ip_address=None, note=None):
    """Sync linked Table.status ONLY when the reservation is for today's service date."""
    res_date = get_reservation_date(reservation.reserved_for)
    if res_date != get_today_date():
        return False

    target_status = RESERVATION_TO_TABLE_STATUS.get(reservation.status)
    if not target_status:
        return False

    table = reservation.table
    # If releasing a table (COMPLETED/CANCELLED/NO_SHOW), don't clear it if another active
    # booking exists for this same table today.
    if target_status == "AVAILABLE":
        other_active = find_conflicting_reservation(
            table, reservation.reserved_for, exclude_id=reservation.pk
        )
        if other_active:
            target_status = RESERVATION_TO_TABLE_STATUS.get(other_active.status, "RESERVED")

    previous_status = table.status
    if previous_status == target_status:
        return False

    table.status = target_status
    table.status_updated_at = timezone.now()
    table.status_updated_by = user
    table.save(update_fields=["status", "status_updated_at", "status_updated_by"])

    log_note = note or f"Reservation {reservation.reference_code} ({reservation.status})"
    TableStatusLog.objects.create(
        table=table,
        reservation=reservation,
        previous_status=previous_status,
        new_status=target_status,
        changed_by=user,
        source="ADMIN_HUB",
        note=log_note[:255],
        ip_address=ip_address,
    )
    return True


def cancel_reservation(reservation, user, reason, notes="", ip_address=None):
    """Permanently cancel a reservation from any non-cancelled status and sync table state."""
    if reservation.status == "CANCELLED":
        raise ValueError(f"Reservation {reservation.reference_code} is already cancelled. Cancellation is final.")

    valid_reasons = dict(Reservation.CANCELLATION_REASONS)
    if reason not in valid_reasons:
        raise ValueError("Invalid cancellation reason selected.")

    previous_status = reservation.status
    clean_notes = (notes or "").strip()

    reservation.status = "CANCELLED"
    reservation.cancelled_at = timezone.now()
    reservation.cancelled_by = user
    reservation.cancellation_reason = reason
    reservation.cancellation_notes = clean_notes
    reservation.save(
        update_fields=[
            "status",
            "cancelled_at",
            "cancelled_by",
            "cancellation_reason",
            "cancellation_notes",
            "updated_at",
        ]
    )

    reason_label = valid_reasons[reason]
    audit_note = f"Cancelled {reservation.reference_code} ({reason_label})"
    if clean_notes:
        audit_note = f"{audit_note}: {clean_notes}"

    synced = sync_table_for_reservation(
        reservation,
        user,
        ip_address=ip_address,
        note=audit_note,
    )
    return synced, previous_status


def sync_todays_reservations_to_floor(floor_plan, active_today=None):
    """Promote AVAILABLE tables to RESERVED when they have an active HELD/CONFIRMED booking today."""
    today = get_today_date()
    if active_today is None:
        active_today = get_active_reservations_for_date(floor_plan, today)
    now = timezone.now()
    tables_to_update = []
    logs_to_create = []

    for res in active_today.values():
        table = res.table
        if res.status in ("HELD", "CONFIRMED") and table.status == "AVAILABLE":
            previous_status = table.status
            table.status = "RESERVED"
            table.status_updated_at = now
            tables_to_update.append(table)
            logs_to_create.append(
                TableStatusLog(
                    table=table,
                    reservation=res,
                    previous_status=previous_status,
                    new_status="RESERVED",
                    changed_by=None,
                    source="SYSTEM",
                    note=f"Auto-synced reservation {res.reference_code} for {today.isoformat()}",
                )
            )

    if tables_to_update:
        from apps.venue.models import Table

        Table.objects.bulk_update(tables_to_update, ["status", "status_updated_at"])
        TableStatusLog.objects.bulk_create(logs_to_create)

    return len(tables_to_update)
