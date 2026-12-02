from .models import UserSettings

THEME_SESSION_KEY = "floorsync_theme_pref"


def set_session_theme_preference(request, user_id, dark_mode):
    """Cache the user's theme preference in the session to avoid per-request DB hits."""
    scheme = "dark" if dark_mode else "light"
    if hasattr(request, "session"):
        request.session[THEME_SESSION_KEY] = {"uid": user_id, "scheme": scheme}
    return scheme


def theme_preference(request):
    """Expose the authenticated user's persisted color scheme across all templates."""
    user = getattr(request, "user", None)
    if user and user.is_authenticated:
        cached = getattr(request, "_user_settings", None)
        if cached is not None:
            scheme = set_session_theme_preference(request, user.pk, cached.dark_mode)
            return {
                "active_color_scheme": scheme,
                "active_theme_attr": scheme,
            }

        session = getattr(request, "session", None)
        if session is not None:
            stored = session.get(THEME_SESSION_KEY)
            if isinstance(stored, dict) and stored.get("uid") == user.pk:
                scheme = stored.get("scheme")
                if scheme in ("dark", "light"):
                    return {
                        "active_color_scheme": scheme,
                        "active_theme_attr": scheme,
                    }
                return {
                    "active_color_scheme": "light dark",
                    "active_theme_attr": "",
                }

        settings_obj = UserSettings.objects.filter(user=user).only("dark_mode").first()
        if settings_obj is not None:
            scheme = set_session_theme_preference(request, user.pk, settings_obj.dark_mode)
            return {
                "active_color_scheme": scheme,
                "active_theme_attr": scheme,
            }

        if session is not None:
            session[THEME_SESSION_KEY] = {"uid": user.pk, "scheme": None}

    return {
        "active_color_scheme": "light dark",
        "active_theme_attr": "",
    }
