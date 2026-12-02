from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render

from .context_processors import set_session_theme_preference
from .forms import UserSettingsForm
from .models import UserSettings


@login_required(login_url='login:login')
def settings_view(request):
    """User settings feature: view and update account preferences."""
    settings_obj, _ = UserSettings.objects.get_or_create(user=request.user)
    request._user_settings = settings_obj

    if request.method == 'POST':
        form = UserSettingsForm(request.POST, instance=settings_obj)
        if form.is_valid():
            settings_obj = form.save()
            request._user_settings = settings_obj
            set_session_theme_preference(request, request.user.pk, settings_obj.dark_mode)
            messages.success(request, "Settings updated successfully.")
            return redirect('user_settings:settings')
    else:
        form = UserSettingsForm(instance=settings_obj)

    return render(request, 'user_settings/settings.html', {
        'form': form,
        'settings_obj': settings_obj,
    })
