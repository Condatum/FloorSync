import csv
from datetime import timedelta
from decimal import Decimal
import secrets
import string
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from apps.staff.utils import get_staff_permissions
from apps.venue.models import Table

from .forms import CancellationForm, ReservationForm
from .models import Reservation, TableStatusLog
from .utils import (
    ACTIVE_RESERVATION_STATUSES,
    RESERVATION_TO_TABLE_STATUS,
    cancel_reservation,
    find_conflicting_reservation,
    get_day_bounds,
    get_reservation_date,
    get_today_date,
    parse_service_date,
    sync_table_for_reservation,
)


def _generate_reference_code():
    alphabet = string.ascii_uppercase + string.digits
    while True:
        code = "FS-" + "".join(secrets.choice(alphabet) for _ in range(6))
        if not Reservation.objects.filter(reference_code=code).exists():
            return code


def _sync_table_for_reservation(reservation, user, ip_address=None):
    """Sync linked Table.status with reservation status for today's service date."""
    return sync_table_for_reservation(reservation, user, ip_address=ip_address)


def _safe_csv_cell(value):
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@"):
        return f"'{text}"
    return text


@login_required(login_url="login:login")
def reservation_list_view(request):
    """Staff-authored reservation log, creation, filtering, KPIs, and status/deposit updates."""
    _, approved, super_admin = get_staff_permissions(request.user)
    today = get_today_date()
    tomorrow = today + timedelta(days=1)
    form = ReservationForm()

    if request.method == "POST":
        next_params = {}
        for key in ("q", "status_filter", "payment", "date", "date_scope"):
            val = request.POST.get(key, "").strip()
            if val:
                next_params["status" if key == "status_filter" else key] = val

        def _redirect_list():
            base_url = redirect("reservations:list").url
            if next_params:
                return redirect(f"{base_url}?{urlencode(next_params)}")
            return redirect("reservations:list")

        if not approved:
            messages.error(
                request,
                "Your staff account must be APPROVED by a Super Admin before creating or updating reservations.",
            )
            return _redirect_list()

        action = request.POST.get("action", "create")
        ip_address = request.META.get("REMOTE_ADDR")

        if action == "update":
            reservation_id = request.POST.get("reservation_id")
            res = get_object_or_404(Reservation, pk=reservation_id)
            if res.status == "CANCELLED":
                messages.error(
                    request,
                    f"Reservation {res.reference_code} is already cancelled. Cancellation is final and cannot be modified.",
                )
                return _redirect_list()

            new_status = request.POST.get("status", res.status)
            if new_status not in dict(Reservation.STATUSES):
                messages.error(request, "Invalid reservation status selected.")
                return _redirect_list()

            if new_status == "CANCELLED":
                reason = request.POST.get("cancellation_reason", "").strip() or "GUEST_REQUEST"
                notes = request.POST.get("cancellation_notes", "")
                try:
                    synced, _ = cancel_reservation(
                        res,
                        request.user,
                        reason=reason,
                        notes=notes,
                        ip_address=ip_address,
                    )
                except ValueError as exc:
                    messages.error(request, str(exc))
                    return _redirect_list()

                res_date = get_reservation_date(res.reserved_for)
                if synced:
                    messages.success(
                        request,
                        f"Cancelled {res.reference_code} (final) and synced Table {res.table.code} -> {res.table.status}.",
                    )
                elif res_date and res_date > today:
                    messages.success(
                        request,
                        f"Cancelled advance reservation {res.reference_code} for {res_date.isoformat()} (tonight's live floor unchanged).",
                    )
                else:
                    messages.success(request, f"Cancelled reservation {res.reference_code} (final).")
                return _redirect_list()

            if new_status in ACTIVE_RESERVATION_STATUSES:
                conflict = find_conflicting_reservation(
                    res.table, res.reserved_for, exclude_id=res.pk
                )
                if conflict:
                    res_date = get_reservation_date(res.reserved_for)
                    messages.error(
                        request,
                        f"Cannot set {res.reference_code} to {new_status}: Table {res.table.code} "
                        f"already has active booking {conflict.reference_code} ({conflict.guest_name}) on {res_date.isoformat()}.",
                    )
                    return _redirect_list()

            res.status = new_status
            res.payment_verified = request.POST.get("payment_verified") in ("on", "true", "1", "True")
            res.save(update_fields=["status", "payment_verified", "updated_at"])

            res_date = get_reservation_date(res.reserved_for)
            synced = _sync_table_for_reservation(res, request.user, ip_address=ip_address)
            if synced:
                messages.success(
                    request,
                    f"Updated {res.reference_code} ({res.status}) and synced Table {res.table.code} -> {res.table.status}.",
                )
            elif res_date and res_date > today:
                messages.success(
                    request,
                    f"Updated advance reservation {res.reference_code} for {res_date.isoformat()} (tonight's live floor unchanged).",
                )
            else:
                messages.success(request, f"Updated reservation {res.reference_code}.")
            return _redirect_list()

        form = ReservationForm(request.POST)
        if form.is_valid():
            res = form.save(commit=False)
            res.reference_code = _generate_reference_code()
            res.created_by = request.user
            res.save()
            request.session["last_created_reservation_id"] = res.id

            res_date = get_reservation_date(res.reserved_for)
            synced = _sync_table_for_reservation(res, request.user, ip_address=ip_address)
            if synced:
                messages.success(
                    request,
                    f"Created reservation {res.reference_code} for {res.guest_name} and set Table {res.table.code} -> {res.table.status}.",
                )
            elif res_date and res_date > today:
                messages.success(
                    request,
                    f"Created advance reservation {res.reference_code} for {res.guest_name} on {res_date.isoformat()} "
                    "(tonight's live floor unchanged).",
                )
            else:
                messages.success(
                    request,
                    f"Created reservation {res.reference_code} for {res.guest_name}.",
                )
            return _redirect_list()

    search_query = request.GET.get("q", "").strip()
    selected_status = request.GET.get("status", "").strip()
    selected_payment = request.GET.get("payment", "").strip()
    raw_date = request.GET.get("date", "").strip()
    selected_date_obj = parse_service_date(raw_date, default=None)
    selected_date = selected_date_obj.isoformat() if selected_date_obj else ""
    selected_date_scope = request.GET.get("date_scope", "").strip()
    if selected_date_obj:
        selected_date_scope = ""

    date_filtered_qs = Reservation.objects.all()
    if selected_date_obj:
        start, end = get_day_bounds(selected_date_obj)
        date_filtered_qs = date_filtered_qs.filter(reserved_for__gte=start, reserved_for__lt=end)
    elif selected_date_scope == "today":
        start, end = get_day_bounds(today)
        date_filtered_qs = date_filtered_qs.filter(reserved_for__gte=start, reserved_for__lt=end)
    elif selected_date_scope == "tomorrow":
        start, end = get_day_bounds(tomorrow)
        date_filtered_qs = date_filtered_qs.filter(reserved_for__gte=start, reserved_for__lt=end)
    elif selected_date_scope == "upcoming":
        start, _ = get_day_bounds(today)
        date_filtered_qs = date_filtered_qs.filter(reserved_for__gte=start)
    elif selected_date_scope == "past":
        start, _ = get_day_bounds(today)
        date_filtered_qs = date_filtered_qs.filter(reserved_for__lt=start)

    kpi_agg = date_filtered_qs.aggregate(
        total_count=Count("id"),
        active_count=Count("id", filter=Q(status__in=["HELD", "CONFIRMED", "SEATED"])),
        verified_count=Count("id", filter=Q(payment_verified=True) & ~Q(status="CANCELLED")),
        verified_deposit_total=Sum("deposit_amount", filter=Q(payment_verified=True) & ~Q(status="CANCELLED")),
        seated_guests=Sum("party_size", filter=Q(status="SEATED")),
    )
    kpis = {
        "total_count": kpi_agg["total_count"] or 0,
        "active_count": kpi_agg["active_count"] or 0,
        "verified_count": kpi_agg["verified_count"] or 0,
        "verified_deposit_total": kpi_agg["verified_deposit_total"] or Decimal("0.00"),
        "seated_guests": kpi_agg["seated_guests"] or 0,
    }

    last_created_reservation = None
    last_created_id = request.session.pop("last_created_reservation_id", None)
    if last_created_id:
        last_created_reservation = (
            Reservation.objects.select_related("table", "table__zone")
            .filter(pk=last_created_id)
            .first()
        )

    qs = date_filtered_qs.select_related("table", "table__zone", "created_by")
    if search_query:
        qs = qs.filter(
            Q(reference_code__icontains=search_query)
            | Q(guest_name__icontains=search_query)
            | Q(guest_contact__icontains=search_query)
            | Q(table__code__icontains=search_query)
        )
    if selected_status in dict(Reservation.STATUSES):
        qs = qs.filter(status=selected_status)
    if selected_payment == "verified":
        qs = qs.filter(payment_verified=True)
    elif selected_payment == "pending":
        qs = qs.filter(payment_verified=False)

    if selected_date_obj or selected_date_scope in ("today", "tomorrow", "upcoming"):
        qs = qs.order_by("reserved_for", "id")
    else:
        qs = qs.order_by("-created_at")

    reservations = list(qs[:50])
    for res in reservations:
        res_date = get_reservation_date(res.reserved_for)
        if res_date == today:
            res.schedule_tag = "Tonight"
            res.schedule_tag_kind = "today"
        elif res_date == tomorrow:
            res.schedule_tag = "Tomorrow"
            res.schedule_tag_kind = "upcoming"
        elif res_date and res_date > tomorrow:
            days_ahead = (res_date - today).days
            res.schedule_tag = f"In {days_ahead} days"
            res.schedule_tag_kind = "upcoming"
        else:
            res.schedule_tag = "Past"
            res.schedule_tag_kind = "past"

    inline_status_choices = [
        (key, label) for key, label in Reservation.STATUSES if key != "CANCELLED"
    ]

    return render(
        request,
        "reservations/list.html",
        {
            "form": form,
            "reservations": reservations,
            "last_created_reservation": last_created_reservation,
            "status_choices": Reservation.STATUSES,
            "inline_status_choices": inline_status_choices,
            "kpis": kpis,
            "search_query": search_query,
            "selected_status": selected_status,
            "selected_payment": selected_payment,
            "selected_date": selected_date,
            "selected_date_scope": selected_date_scope,
            "today": today,
            "tomorrow": tomorrow,
            "is_approved_staff": approved,
            "is_super_admin": super_admin,
        },
    )


@login_required(login_url="login:login")
def cancellation_dashboard_view(request):
    """Dedicated admin dashboard for reference-code cancellations, KPIs, and cancellation history."""
    _, approved, super_admin = get_staff_permissions(request.user)
    today = get_today_date()
    tomorrow = today + timedelta(days=1)
    today_start, today_end = get_day_bounds(today)

    if request.method == "POST":
        next_params = {}
        for key in ("q", "reason", "date", "date_scope"):
            val = request.POST.get(key, "").strip()
            if val:
                next_params[key] = val

        def _redirect_dashboard(extra_params=None):
            params = dict(next_params)
            if extra_params:
                params.update(extra_params)
            base_url = redirect("reservations:cancellations").url
            if params:
                return redirect(f"{base_url}?{urlencode(params)}")
            return redirect("reservations:cancellations")

        if not approved:
            messages.error(
                request,
                "Your staff account must be APPROVED by a Super Admin before cancelling reservations.",
            )
            return _redirect_dashboard()

        cancel_form = CancellationForm(request.POST)
        if not cancel_form.is_valid():
            messages.error(request, "Please provide a valid reference code and cancellation reason.")
            return _redirect_dashboard()

        ref_code = cancel_form.cleaned_data["reference_code"]
        reason = cancel_form.cleaned_data["cancellation_reason"]
        notes = cancel_form.cleaned_data["cancellation_notes"]
        ip_address = request.META.get("REMOTE_ADDR")

        res = (
            Reservation.objects.select_related("table", "table__zone")
            .filter(reference_code__iexact=ref_code)
            .first()
        )
        if not res:
            messages.error(request, f"No reservation found with reference code {ref_code}.")
            return _redirect_dashboard({"ref": ref_code})

        try:
            synced, previous_status = cancel_reservation(
                res,
                request.user,
                reason=reason,
                notes=notes,
                ip_address=ip_address,
            )
        except ValueError as exc:
            messages.error(request, str(exc))
            return _redirect_dashboard({"ref": res.reference_code})

        res_date = get_reservation_date(res.reserved_for)
        if synced:
            messages.success(
                request,
                f"Cancelled {res.reference_code} (was {previous_status}; cancellation is final) "
                f"and synced Table {res.table.code} -> {res.table.status}.",
            )
        elif res_date and res_date > today:
            messages.success(
                request,
                f"Cancelled advance reservation {res.reference_code} for {res_date.isoformat()} "
                "(final; tonight's live floor unchanged).",
            )
        else:
            messages.success(
                request,
                f"Cancelled reservation {res.reference_code} (was {previous_status}; cancellation is final).",
            )
        return _redirect_dashboard()

    lookup_ref = request.GET.get("ref", "").strip().upper()
    lookup_reservation = None
    lookup_error = ""
    if lookup_ref:
        lookup_reservation = (
            Reservation.objects.select_related("table", "table__zone", "created_by", "cancelled_by")
            .filter(reference_code__iexact=lookup_ref)
            .first()
        )
        if not lookup_reservation:
            lookup_error = f"No reservation found matching reference code {lookup_ref}."

    cancel_form = CancellationForm(
        initial={"reference_code": lookup_reservation.reference_code if lookup_reservation else lookup_ref}
    )

    search_query = request.GET.get("q", "").strip()
    selected_reason = request.GET.get("reason", "").strip()
    raw_date = request.GET.get("date", "").strip()
    selected_date_obj = parse_service_date(raw_date, default=None)
    selected_date = selected_date_obj.isoformat() if selected_date_obj else ""
    selected_date_scope = request.GET.get("date_scope", "").strip()
    if selected_date_obj:
        selected_date_scope = ""

    all_window_qs = Reservation.objects.all()
    if selected_date_obj:
        start, end = get_day_bounds(selected_date_obj)
        all_window_qs = all_window_qs.filter(reserved_for__gte=start, reserved_for__lt=end)
    elif selected_date_scope == "today":
        all_window_qs = all_window_qs.filter(reserved_for__gte=today_start, reserved_for__lt=today_end)
    elif selected_date_scope == "tomorrow":
        start, end = get_day_bounds(tomorrow)
        all_window_qs = all_window_qs.filter(reserved_for__gte=start, reserved_for__lt=end)
    elif selected_date_scope == "upcoming":
        all_window_qs = all_window_qs.filter(reserved_for__gte=today_start)
    elif selected_date_scope == "past":
        all_window_qs = all_window_qs.filter(reserved_for__lt=today_start)

    cancelled_window_qs = all_window_qs.filter(status="CANCELLED")
    has_date_filter = bool(selected_date_obj or selected_date_scope)
    if has_date_filter:
        window_counts = all_window_qs.aggregate(
            total_bookings=Count("id"),
            total_cancelled=Count("id", filter=Q(status="CANCELLED")),
        )
        cancelled_today_count = Reservation.objects.filter(
            status="CANCELLED",
            cancelled_at__gte=today_start,
            cancelled_at__lt=today_end,
        ).count()
    else:
        window_counts = all_window_qs.aggregate(
            total_bookings=Count("id"),
            total_cancelled=Count("id", filter=Q(status="CANCELLED")),
            cancelled_today=Count(
                "id",
                filter=Q(
                    status="CANCELLED",
                    cancelled_at__gte=today_start,
                    cancelled_at__lt=today_end,
                ),
            ),
        )
        cancelled_today_count = window_counts["cancelled_today"] or 0

    total_bookings_window = window_counts["total_bookings"] or 0
    total_cancelled_window = window_counts["total_cancelled"] or 0
    cancellation_rate = (
        round((total_cancelled_window / total_bookings_window) * 100, 1)
        if total_bookings_window
        else 0.0
    )

    tables_released_today = TableStatusLog.objects.filter(
        changed_at__gte=today_start,
        changed_at__lt=today_end,
        new_status="AVAILABLE",
        reservation__status="CANCELLED",
    ).count()

    reason_labels = dict(Reservation.CANCELLATION_REASONS)
    top_reason_row = (
        cancelled_window_qs.exclude(cancellation_reason="")
        .values("cancellation_reason")
        .annotate(reason_count=Count("id"))
        .order_by("-reason_count", "cancellation_reason")
        .first()
    )
    top_reason_label = (
        reason_labels.get(top_reason_row["cancellation_reason"], top_reason_row["cancellation_reason"])
        if top_reason_row
        else "None yet"
    )

    kpis = {
        "cancelled_today": cancelled_today_count,
        "total_cancelled": total_cancelled_window,
        "cancellation_rate": cancellation_rate,
        "tables_released_today": tables_released_today,
        "top_reason_label": top_reason_label,
    }

    qs = cancelled_window_qs.select_related(
        "table", "table__zone", "created_by", "cancelled_by"
    )
    if search_query:
        qs = qs.filter(
            Q(reference_code__icontains=search_query)
            | Q(guest_name__icontains=search_query)
            | Q(guest_contact__icontains=search_query)
            | Q(table__code__icontains=search_query)
            | Q(cancelled_by__username__icontains=search_query)
            | Q(cancellation_notes__icontains=search_query)
        )
    if selected_reason in reason_labels:
        qs = qs.filter(cancellation_reason=selected_reason)

    qs = qs.order_by("-cancelled_at", "-updated_at")

    if request.GET.get("export") == "csv":
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = 'attachment; filename="floorsync_cancellations.csv"'
        writer = csv.writer(response)
        writer.writerow(
            [
                "Reference Code",
                "Guest Name",
                "Guest Contact",
                "Table",
                "Zone",
                "Reserved For",
                "Cancelled At",
                "Cancelled By",
                "Reason",
                "Notes",
            ]
        )
        for res in qs[:500]:
            writer.writerow(
                [
                    _safe_csv_cell(res.reference_code),
                    _safe_csv_cell(res.guest_name),
                    _safe_csv_cell(res.guest_contact),
                    _safe_csv_cell(res.table.code),
                    _safe_csv_cell(res.table.zone.name),
                    res.reserved_for.strftime("%Y-%m-%d %H:%M"),
                    res.cancelled_at.strftime("%Y-%m-%d %H:%M:%S") if res.cancelled_at else "",
                    _safe_csv_cell(res.cancelled_by.username if res.cancelled_by else ""),
                    _safe_csv_cell(res.get_cancellation_reason_display() if res.cancellation_reason else ""),
                    _safe_csv_cell(res.cancellation_notes),
                ]
            )
        return response

    export_params = {"export": "csv"}
    if search_query:
        export_params["q"] = search_query
    if selected_reason:
        export_params["reason"] = selected_reason
    if selected_date:
        export_params["date"] = selected_date
    if selected_date_scope:
        export_params["date_scope"] = selected_date_scope

    cancellations = list(qs[:50])

    return render(
        request,
        "reservations/cancellations.html",
        {
            "cancel_form": cancel_form,
            "lookup_ref": lookup_ref,
            "lookup_reservation": lookup_reservation,
            "lookup_error": lookup_error,
            "cancellations": cancellations,
            "reason_choices": Reservation.CANCELLATION_REASONS,
            "kpis": kpis,
            "search_query": search_query,
            "selected_reason": selected_reason,
            "selected_date": selected_date,
            "selected_date_scope": selected_date_scope,
            "export_query": urlencode(export_params),
            "today": today,
            "tomorrow": tomorrow,
            "is_approved_staff": approved,
            "is_super_admin": super_admin,
        },
    )


@login_required(login_url="login:login")
def audit_log_view(request):
    """Display and optionally export the TableStatusLog audit ledger."""
    search_query = request.GET.get("q", "").strip()
    selected_source = request.GET.get("source", "").strip()
    selected_status = request.GET.get("status", "").strip()

    qs = TableStatusLog.objects.select_related(
        "table", "table__zone", "reservation", "changed_by"
    ).order_by("-changed_at")

    if search_query:
        qs = qs.filter(
            Q(table__code__icontains=search_query)
            | Q(note__icontains=search_query)
            | Q(changed_by__username__icontains=search_query)
            | Q(reservation__reference_code__icontains=search_query)
        )
    if selected_source in dict(TableStatusLog.SOURCES):
        qs = qs.filter(source=selected_source)
    if selected_status in dict(Table.STATUSES):
        qs = qs.filter(new_status=selected_status)

    if request.GET.get("export") == "csv":
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = 'attachment; filename="floorsync_audit_ledger.csv"'
        writer = csv.writer(response)
        writer.writerow(
            [
                "Timestamp",
                "Table",
                "Zone",
                "Previous Status",
                "New Status",
                "Source",
                "Changed By",
                "Reservation Ref",
                "IP Address",
                "Note",
            ]
        )
        for log in qs[:500]:
            writer.writerow(
                [
                    log.changed_at.strftime("%Y-%m-%d %H:%M:%S"),
                    _safe_csv_cell(log.table.code),
                    _safe_csv_cell(log.table.zone.name),
                    log.previous_status,
                    log.new_status,
                    log.get_source_display(),
                    _safe_csv_cell(log.changed_by.username if log.changed_by else "System"),
                    _safe_csv_cell(log.reservation.reference_code if log.reservation else ""),
                    log.ip_address or "",
                    _safe_csv_cell(log.note),
                ]
            )
        return response

    export_params = {"export": "csv"}
    if search_query:
        export_params["q"] = search_query
    if selected_source:
        export_params["source"] = selected_source
    if selected_status:
        export_params["status"] = selected_status

    logs = qs[:100]

    _, approved, super_admin = get_staff_permissions(request.user)
    return render(
        request,
        "reservations/audit.html",
        {
            "logs": logs,
            "source_choices": TableStatusLog.SOURCES,
            "table_status_choices": Table.STATUSES,
            "search_query": search_query,
            "selected_source": selected_source,
            "selected_status": selected_status,
            "export_query": urlencode(export_params),
            "is_approved_staff": approved,
            "is_super_admin": super_admin,
        },
    )
