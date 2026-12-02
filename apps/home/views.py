from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.shortcuts import redirect, render

from apps.staff.models import StaffAccount
from apps.staff.utils import (
    get_active_concierge,
    get_staff_permissions,
)
from apps.venue.models import Table, Venue


def root_view(request):
    """Redirect root path to home if logged in, or login if anonymous."""
    if request.user.is_authenticated:
        return redirect('home:home')
    return redirect('login:login')


@login_required(login_url='login:login')
def home_view(request):
    """Protected home screen accessible only to authenticated staff."""
    profile = getattr(request.user, 'profile', None)
    staff_account, approved_staff, super_admin = get_staff_permissions(
        request.user, include_account=True
    )
    primary_venue = Venue.objects.filter(is_active=True).first()
    active_shift, _ = get_active_concierge(primary_venue)

    table_counts = Table.objects.filter(is_visible=True).aggregate(
        available=Count('id', filter=Q(status='AVAILABLE')),
        reserved=Count('id', filter=Q(status='RESERVED')),
        occupied=Count('id', filter=Q(status='OCCUPIED')),
    )
    available_count = table_counts['available'] or 0
    reserved_count = table_counts['reserved'] or 0
    occupied_count = table_counts['occupied'] or 0
    pending_staff_count = StaffAccount.objects.filter(verification_status='PENDING').count()

    return render(request, 'home/home.html', {
        'user': request.user,
        'profile': profile,
        'staff_account': staff_account,
        'is_approved_staff': approved_staff,
        'is_super_admin': super_admin,
        'available_count': available_count,
        'reserved_count': reserved_count,
        'occupied_count': occupied_count,
        'pending_staff_count': pending_staff_count,
        'active_shift': active_shift,
    })
