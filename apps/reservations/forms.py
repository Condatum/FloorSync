from django import forms

from apps.venue.models import Table

from .models import Reservation
from .utils import (
    ACTIVE_RESERVATION_STATUSES,
    find_conflicting_reservation,
    get_reservation_date,
)


class ReservationForm(forms.ModelForm):
    reserved_for = forms.DateTimeField(
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"],
        widget=forms.DateTimeInput(
            attrs={
                "type": "datetime-local",
                "class": "form-input",
                "autocomplete": "off",
                "enterkeyhint": "next",
            },
            format="%Y-%m-%dT%H:%M",
        ),
    )

    class Meta:
        model = Reservation
        fields = (
            "table",
            "guest_name",
            "guest_contact",
            "party_size",
            "reserved_for",
            "deposit_amount",
            "payment_verified",
            "status",
            "remarks",
        )
        widgets = {
            "table": forms.Select(
                attrs={
                    "class": "form-input",
                    "autocomplete": "off",
                }
            ),
            "guest_name": forms.TextInput(
                attrs={
                    "class": "form-input",
                    "placeholder": "e.g. Marco Reyes",
                    "autocomplete": "name",
                    "enterkeyhint": "next",
                }
            ),
            "guest_contact": forms.TextInput(
                attrs={
                    "class": "form-input",
                    "placeholder": "e.g. +639171234567 or @marco",
                    "autocomplete": "tel",
                    "enterkeyhint": "next",
                }
            ),
            "party_size": forms.NumberInput(
                attrs={
                    "class": "form-input",
                    "min": "1",
                    "max": "50",
                    "autocomplete": "off",
                    "enterkeyhint": "next",
                }
            ),
            "deposit_amount": forms.NumberInput(
                attrs={
                    "class": "form-input",
                    "min": "0",
                    "step": "0.01",
                    "autocomplete": "off",
                    "enterkeyhint": "next",
                }
            ),
            "payment_verified": forms.CheckboxInput(),
            "status": forms.Select(
                attrs={
                    "class": "form-input",
                    "autocomplete": "off",
                }
            ),
            "remarks": forms.Textarea(
                attrs={
                    "class": "form-input",
                    "rows": 2,
                    "placeholder": "Bottle requests, arrival notes, or special instructions",
                    "autocomplete": "off",
                    "enterkeyhint": "done",
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["table"].queryset = Table.objects.select_related("zone").order_by(
            "zone__sort_order", "code"
        )
        self.fields["status"].choices = [
            (key, label) for key, label in Reservation.STATUSES if key != "CANCELLED"
        ]

    def clean(self):
        cleaned_data = super().clean()
        table = cleaned_data.get("table")
        reserved_for = cleaned_data.get("reserved_for")
        status = cleaned_data.get("status")

        if table and reserved_for and status in ACTIVE_RESERVATION_STATUSES:
            conflict = find_conflicting_reservation(
                table,
                reserved_for,
                exclude_id=self.instance.pk if self.instance else None,
            )
            if conflict:
                res_date = get_reservation_date(reserved_for)
                raise forms.ValidationError(
                    f"Table {table.code} already has an active reservation on {res_date.isoformat()} "
                    f"({conflict.reference_code} — {conflict.guest_name}, {conflict.get_status_display()}). "
                    "Only 1 active booking per table per night is allowed."
                )

        return cleaned_data


class CancellationForm(forms.Form):
    reference_code = forms.CharField(
        max_length=12,
        widget=forms.TextInput(
            attrs={
                "class": "form-input",
                "placeholder": "e.g. FS-A1B2C3",
                "autocomplete": "off",
                "autocapitalize": "characters",
                "spellcheck": "false",
            }
        ),
    )
    cancellation_reason = forms.ChoiceField(
        choices=Reservation.CANCELLATION_REASONS,
        widget=forms.Select(
            attrs={
                "class": "form-input",
                "autocomplete": "off",
            }
        ),
    )
    cancellation_notes = forms.CharField(
        required=False,
        widget=forms.Textarea(
            attrs={
                "class": "form-input",
                "rows": 2,
                "placeholder": "Optional context from guest message or staff handoff",
                "autocomplete": "off",
            }
        ),
    )

    def clean_reference_code(self):
        return self.cleaned_data["reference_code"].strip().upper()
