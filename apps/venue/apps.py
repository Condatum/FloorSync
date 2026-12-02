from django.apps import AppConfig
from django.db.models.signals import post_delete, post_save


class VenueConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.venue"
    label = "venue"

    def ready(self):
        from apps.reservations.models import Reservation

        from .cache import bump_floor_cache_version
        from .models import FloorPlan, Perk, Table, TablePerk, Venue, Zone

        for model in (Venue, FloorPlan, Zone, Perk, Table, TablePerk, Reservation):
            post_save.connect(
                bump_floor_cache_version,
                sender=model,
                dispatch_uid=f"floorsync_bump_save_{model._meta.label_lower}",
            )
            post_delete.connect(
                bump_floor_cache_version,
                sender=model,
                dispatch_uid=f"floorsync_bump_delete_{model._meta.label_lower}",
            )
