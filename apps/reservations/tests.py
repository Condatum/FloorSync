from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.staff.models import StaffAccount
from apps.venue.models import Table
from apps.venue.seed import seed_nocturnal_cebu

from .models import Reservation, TableStatusLog


class ReservationsAndAuditTests(TestCase):
    def setUp(self):
        self.floor_plan = seed_nocturnal_cebu()
        self.table = Table.objects.filter(zone__floor_plan=self.floor_plan, code="VIP-01").first()

        self.approved_staff = User.objects.create_user(
            username="floor_host",
            email="host@floorsync.club",
            password="StrongPassword123!",
        )
        StaffAccount.objects.create(
            user=self.approved_staff,
            role="STAFF",
            verification_status="APPROVED",
        )

        self.pending_staff = User.objects.create_user(
            username="pending_host",
            email="pending@floorsync.club",
            password="StrongPassword123!",
        )
        StaffAccount.objects.create(
            user=self.pending_staff,
            role="STAFF",
            verification_status="PENDING",
        )

    def test_gatekeeper_blocks_unapproved_staff_from_creating_reservations(self):
        anon_resp = self.client.get(reverse("reservations:list"))
        self.assertEqual(anon_resp.status_code, 302)

        self.client.login(username="pending_host", password="StrongPassword123!")
        get_resp = self.client.get(reverse("reservations:list"))
        self.assertEqual(get_resp.status_code, 200)
        self.assertContains(get_resp, "Gatekeeper Lock")

        post_resp = self.client.post(
            reverse("reservations:list"),
            {
                "action": "create",
                "table": self.table.id,
                "guest_name": "Unauthorized Guest",
                "guest_contact": "+639170001111",
                "party_size": 4,
                "reserved_for": "2026-11-20T22:00",
                "deposit_amount": "5000.00",
                "payment_verified": "on",
                "status": "CONFIRMED",
                "remarks": "Should be blocked",
            },
        )
        self.assertEqual(post_resp.status_code, 302)
        self.assertEqual(Reservation.objects.count(), 0)
        self.assertEqual(TableStatusLog.objects.count(), 0)
        self.table.refresh_from_db()
        self.assertEqual(self.table.status, "AVAILABLE")

    def test_approved_staff_creates_verified_reservation_syncs_table_and_writes_log(self):
        self.client.login(username="floor_host", password="StrongPassword123!")
        today_str = timezone.localdate().isoformat()

        post_resp = self.client.post(
            reverse("reservations:list"),
            {
                "action": "create",
                "table": self.table.id,
                "guest_name": "Marco Reyes",
                "guest_contact": "+639171234567",
                "party_size": 6,
                "reserved_for": f"{today_str}T22:30",
                "deposit_amount": "10000.00",
                "payment_verified": "on",
                "status": "CONFIRMED",
                "remarks": "Dom Perignon bottle ready",
            },
        )
        self.assertEqual(post_resp.status_code, 302)
        self.assertEqual(Reservation.objects.count(), 1)

        res = Reservation.objects.first()
        self.assertTrue(res.reference_code.startswith("FS-"))
        self.assertEqual(len(res.reference_code), 9)
        self.assertEqual(res.guest_name, "Marco Reyes")
        self.assertEqual(res.deposit_amount, Decimal("10000.00"))
        self.assertTrue(res.payment_verified)
        self.assertEqual(res.status, "CONFIRMED")
        self.assertEqual(res.created_by, self.approved_staff)

        self.table.refresh_from_db()
        self.assertEqual(self.table.status, "RESERVED")
        self.assertEqual(self.table.status_updated_by, self.approved_staff)

        log = TableStatusLog.objects.get(reservation=res)
        self.assertEqual(log.table, self.table)
        self.assertEqual(log.source, "ADMIN_HUB")
        self.assertEqual(log.previous_status, "AVAILABLE")
        self.assertEqual(log.new_status, "RESERVED")
        self.assertEqual(log.changed_by, self.approved_staff)

        # Updating reservation to SEATED syncs table to OCCUPIED and logs again
        update_resp = self.client.post(
            reverse("reservations:list"),
            {
                "action": "update",
                "reservation_id": res.id,
                "status": "SEATED",
                "payment_verified": "on",
            },
        )
        self.assertEqual(update_resp.status_code, 302)
        self.table.refresh_from_db()
        self.assertEqual(self.table.status, "OCCUPIED")
        self.assertEqual(TableStatusLog.objects.filter(reservation=res).count(), 2)

    def test_audit_log_view_renders_table_status_logs(self):
        self.client.login(username="floor_host", password="StrongPassword123!")
        today_str = timezone.localdate().isoformat()
        self.client.post(
            reverse("reservations:list"),
            {
                "action": "create",
                "table": self.table.id,
                "guest_name": "Elena Cruz",
                "guest_contact": "@elenacruz",
                "party_size": 4,
                "reserved_for": f"{today_str}T23:00",
                "deposit_amount": "8000.00",
                "payment_verified": "on",
                "status": "HELD",
                "remarks": "",
            },
        )
        res = Reservation.objects.get(guest_name="Elena Cruz")

        audit_resp = self.client.get(reverse("reservations:audit"))
        self.assertEqual(audit_resp.status_code, 200)
        self.assertContains(audit_resp, "VIP-01")
        self.assertContains(audit_resp, "AVAILABLE")
        self.assertContains(audit_resp, "RESERVED")
        self.assertContains(audit_resp, res.reference_code)
        self.assertContains(audit_resp, "Admin Hub")
        self.assertContains(audit_resp, "floor_host")

    def test_reservation_filters_and_deposit_kpis(self):
        self.client.login(username="floor_host", password="StrongPassword123!")
        table2 = Table.objects.filter(zone__floor_plan=self.floor_plan, code="VIP-02").first()

        self.client.post(
            reverse("reservations:list"),
            {
                "action": "create",
                "table": self.table.id,
                "guest_name": "Marco Reyes",
                "guest_contact": "+639171234567",
                "party_size": 6,
                "reserved_for": "2026-11-23T22:00",
                "deposit_amount": "12000.00",
                "payment_verified": "on",
                "status": "SEATED",
                "remarks": "",
            },
            follow=True,
        )
        self.client.post(
            reverse("reservations:list"),
            {
                "action": "create",
                "table": table2.id,
                "guest_name": "Bea Santos",
                "guest_contact": "@beasantos",
                "party_size": 4,
                "reserved_for": "2026-11-23T23:00",
                "deposit_amount": "5000.00",
                "status": "HELD",
                "remarks": "",
            },
            follow=True,
        )

        # Verify KPIs and verified-only filter
        filtered = self.client.get(
            reverse("reservations:list"),
            {"payment": "verified", "q": "Marco"},
        )
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(len(filtered.context["reservations"]), 1)
        self.assertContains(filtered, "₱12000.00")
        self.assertContains(filtered, "6 pax")
        self.assertContains(filtered, "Marco Reyes")
        self.assertNotContains(filtered, "Bea Santos")

    def test_audit_log_filters_and_csv_export(self):
        self.client.login(username="floor_host", password="StrongPassword123!")
        TableStatusLog.objects.create(
            table=self.table,
            previous_status="AVAILABLE",
            new_status="BLOCKED",
            changed_by=self.approved_staff,
            source="LAYOUT_EDIT",
            note="VIP deck setup",
        )
        TableStatusLog.objects.create(
            table=self.table,
            previous_status="BLOCKED",
            new_status="AVAILABLE",
            changed_by=self.approved_staff,
            source="ADMIN_HUB",
            note="Reopened for guests",
        )

        filtered = self.client.get(
            reverse("reservations:audit"),
            {"source": "LAYOUT_EDIT", "status": "BLOCKED"},
        )
        self.assertEqual(filtered.status_code, 200)
        self.assertContains(filtered, "VIP deck setup")
        self.assertNotContains(filtered, "Reopened for guests")

        csv_resp = self.client.get(
            reverse("reservations:audit"),
            {"source": "LAYOUT_EDIT", "export": "csv"},
        )
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn("text/csv", csv_resp["Content-Type"])
        body = csv_resp.content.decode("utf-8")
        self.assertIn("Table,Zone,Previous Status,New Status", body)
        self.assertIn("VIP-01", body)
        self.assertIn("VIP deck setup", body)
        self.assertNotIn("Reopened for guests", body)

    def test_advance_booking_does_not_overwrite_tonights_live_table_and_blocks_same_night_conflict(self):
        self.client.login(username="floor_host", password="StrongPassword123!")
        today = timezone.localdate()
        future_date = today + timedelta(days=2)

        # Book VIP-01 for 2 days in advance -> live table must stay AVAILABLE
        resp_future = self.client.post(
            reverse("reservations:list"),
            {
                "action": "create",
                "table": self.table.id,
                "guest_name": "Future VIP",
                "guest_contact": "+639179990001",
                "party_size": 6,
                "reserved_for": f"{future_date.isoformat()}T22:00",
                "deposit_amount": "10000.00",
                "payment_verified": "on",
                "status": "CONFIRMED",
                "remarks": "Saturday celebration",
            },
        )
        self.assertEqual(resp_future.status_code, 302)
        self.table.refresh_from_db()
        self.assertEqual(self.table.status, "AVAILABLE")
        self.assertEqual(TableStatusLog.objects.count(), 0)

        # Attempting a second active booking for VIP-01 on the SAME future night is rejected
        resp_conflict = self.client.post(
            reverse("reservations:list"),
            {
                "action": "create",
                "table": self.table.id,
                "guest_name": "Double Booked Guest",
                "guest_contact": "+639179990002",
                "party_size": 4,
                "reserved_for": f"{future_date.isoformat()}T23:00",
                "deposit_amount": "5000.00",
                "status": "HELD",
                "remarks": "",
            },
        )
        self.assertEqual(resp_conflict.status_code, 200)
        self.assertContains(resp_conflict, "already has an active reservation")
        self.assertEqual(Reservation.objects.count(), 1)

        # Booking the SAME table for TONIGHT is allowed and syncs Table.status -> OCCUPIED
        resp_today = self.client.post(
            reverse("reservations:list"),
            {
                "action": "create",
                "table": self.table.id,
                "guest_name": "Tonight VIP",
                "guest_contact": "+639179990003",
                "party_size": 5,
                "reserved_for": f"{today.isoformat()}T21:00",
                "deposit_amount": "8000.00",
                "payment_verified": "on",
                "status": "SEATED",
                "remarks": "",
            },
        )
        self.assertEqual(resp_today.status_code, 302)
        self.assertEqual(Reservation.objects.count(), 2)
        self.table.refresh_from_db()
        self.assertEqual(self.table.status, "OCCUPIED")

        # Cancelling the future booking must NOT clobber tonight's OCCUPIED table
        future_res = Reservation.objects.get(guest_name="Future VIP")
        self.client.post(
            reverse("reservations:list"),
            {
                "action": "update",
                "reservation_id": future_res.id,
                "status": "CANCELLED",
            },
            follow=True,
        )
        self.table.refresh_from_db()
        self.assertEqual(self.table.status, "OCCUPIED")

        # Date filter returns only bookings for the requested date
        date_filtered = self.client.get(
            reverse("reservations:list"), {"date": future_date.isoformat()}
        )
        self.assertEqual(date_filtered.status_code, 200)
        self.assertEqual(len(date_filtered.context["reservations"]), 1)
        self.assertContains(date_filtered, "Future VIP")
        self.assertNotContains(date_filtered, "Tonight VIP")

    def test_instant_reference_code_handoff_banner_after_creation(self):
        self.client.force_login(self.approved_staff)
        today = timezone.localdate()

        resp = self.client.post(
            reverse("reservations:list"),
            {
                "action": "create",
                "table": self.table.id,
                "guest_name": "Handoff Guest",
                "guest_contact": "+639171112233",
                "party_size": 4,
                "reserved_for": f"{today.isoformat()}T21:00",
                "deposit_amount": "5000.00",
                "payment_verified": "on",
                "status": "CONFIRMED",
                "remarks": "",
            },
            follow=True,
        )
        res = Reservation.objects.get(guest_name="Handoff Guest")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Reference Code Ready to Send to Guest")
        self.assertContains(resp, res.reference_code)
        self.assertContains(resp, "Copy Guest Message")

        # Banner is one-shot from session and disappears on subsequent reload
        reload_resp = self.client.get(reverse("reservations:list"))
        self.assertNotContains(reload_resp, "Reference Code Ready to Send to Guest")

    def test_cancellation_dashboard_workflow_finality_and_kpi_exclusion(self):
        today = timezone.localdate()
        now_dt = timezone.now()

        # Create a confirmed reservation with verified deposit for today
        self.client.force_login(self.approved_staff)
        self.client.post(
            reverse("reservations:list"),
            {
                "action": "create",
                "table": self.table.id,
                "guest_name": "Cancel Me VIP",
                "guest_contact": "+639170001111",
                "party_size": 5,
                "reserved_for": f"{today.isoformat()}T22:00",
                "deposit_amount": "7500.00",
                "payment_verified": "on",
                "status": "CONFIRMED",
                "remarks": "",
            },
        )
        res = Reservation.objects.get(guest_name="Cancel Me VIP")
        self.table.refresh_from_db()
        self.assertEqual(self.table.status, "RESERVED")

        # Pending staff is blocked from cancelling
        self.client.force_login(self.pending_staff)
        blocked_resp = self.client.post(
            reverse("reservations:cancellations"),
            {
                "reference_code": res.reference_code,
                "cancellation_reason": "GUEST_REQUEST",
                "cancellation_notes": "Guest messaged on FB",
            },
            follow=True,
        )
        self.assertContains(blocked_resp, "must be APPROVED")
        res.refresh_from_db()
        self.assertEqual(res.status, "CONFIRMED")

        # Approved staff looks up by lowercase ref code and cancels
        self.client.force_login(self.approved_staff)
        lookup_resp = self.client.get(
            reverse("reservations:cancellations"),
            {"ref": res.reference_code.lower()},
        )
        self.assertEqual(lookup_resp.status_code, 200)
        self.assertEqual(lookup_resp.context["lookup_reservation"].pk, res.pk)

        cancel_resp = self.client.post(
            reverse("reservations:cancellations"),
            {
                "reference_code": res.reference_code.lower(),
                "cancellation_reason": "GUEST_REQUEST",
                "cancellation_notes": "Cancelled via Facebook message",
            },
            follow=True,
        )
        self.assertEqual(cancel_resp.status_code, 200)
        res.refresh_from_db()
        self.assertEqual(res.status, "CANCELLED")
        self.assertEqual(res.cancelled_by, self.approved_staff)
        self.assertIsNotNone(res.cancelled_at)
        self.assertEqual(res.cancellation_reason, "GUEST_REQUEST")
        self.assertEqual(res.cancellation_notes, "Cancelled via Facebook message")

        # Table is released back to AVAILABLE and audit log records reason
        self.table.refresh_from_db()
        self.assertEqual(self.table.status, "AVAILABLE")
        latest_log = TableStatusLog.objects.order_by("-changed_at", "-id").first()
        self.assertEqual(latest_log.new_status, "AVAILABLE")
        self.assertIn("Guest Request", latest_log.note)

        # Finality: cannot un-cancel from Reservations list or re-cancel on Cancellation Dashboard
        uncancel_resp = self.client.post(
            reverse("reservations:list"),
            {
                "action": "update",
                "reservation_id": res.id,
                "status": "CONFIRMED",
                "payment_verified": "on",
            },
            follow=True,
        )
        self.assertContains(uncancel_resp, "Cancellation is final")
        res.refresh_from_db()
        self.assertEqual(res.status, "CANCELLED")

        recancel_resp = self.client.post(
            reverse("reservations:cancellations"),
            {
                "reference_code": res.reference_code,
                "cancellation_reason": "OTHER",
            },
            follow=True,
        )
        self.assertContains(recancel_resp, "already cancelled")

        # Deposit KPI exclusion: cancelled booking's verified deposit must NOT count
        list_resp = self.client.get(reverse("reservations:list"))
        self.assertEqual(list_resp.context["kpis"]["verified_count"], 0)
        self.assertEqual(list_resp.context["kpis"]["verified_deposit_total"], 0)

        # All statuses can be cancelled (e.g., COMPLETED and NO_SHOW)
        completed_res = Reservation.objects.create(
            table=self.table,
            reference_code="FS-COMP01",
            guest_name="Completed Guest",
            guest_contact="+639170002222",
            party_size=2,
            reserved_for=now_dt - timedelta(days=1),
            deposit_amount=2000,
            payment_verified=True,
            status="COMPLETED",
            created_by=self.approved_staff,
        )
        self.client.post(
            reverse("reservations:cancellations"),
            {
                "reference_code": "FS-COMP01",
                "cancellation_reason": "DUPLICATE_BOOKING",
                "cancellation_notes": "Logged twice",
            },
        )
        completed_res.refresh_from_db()
        self.assertEqual(completed_res.status, "CANCELLED")
        self.assertEqual(completed_res.cancellation_reason, "DUPLICATE_BOOKING")

        # Dashboard KPIs, reason filter, and CSV export
        dash_resp = self.client.get(
            reverse("reservations:cancellations"),
            {"reason": "DUPLICATE_BOOKING"},
        )
        self.assertEqual(dash_resp.status_code, 200)
        self.assertEqual(len(dash_resp.context["cancellations"]), 1)
        self.assertEqual(dash_resp.context["kpis"]["total_cancelled"], 2)
        self.assertEqual(dash_resp.context["kpis"]["cancelled_today"], 2)
        self.assertEqual(dash_resp.context["kpis"]["tables_released_today"], 1)

        csv_resp = self.client.get(
            reverse("reservations:cancellations"),
            {"export": "csv"},
        )
        self.assertEqual(csv_resp.status_code, 200)
        self.assertEqual(csv_resp["Content-Type"], "text/csv")
        csv_body = csv_resp.content.decode("utf-8")
        self.assertIn(res.reference_code, csv_body)
        self.assertIn("Guest Request", csv_body)
