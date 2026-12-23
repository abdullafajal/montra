"""Account deletion with a 30-day grace period.

Asking to delete signs the person out everywhere and starts the clock. Signing in again within
30 days cancels it. After 30 days the account and everything in it (entries, budgets, savings,
Split groups they created, their share in others' groups, notifications, photo) is deleted for good.
"""

from datetime import timedelta

from django.contrib.auth.models import User
from django.utils import timezone

GRACE = timedelta(days=30)


def sign_out_everywhere(user):
    """Ends the app login on every phone."""
    from accounts.models import DeviceToken
    from api.authentication import APIToken

    APIToken.objects.filter(user=user).delete()
    DeviceToken.objects.filter(user=user).delete()


def request_deletion(user):
    """Starts the 30 days and signs the person out on every device. Returns the deletion date."""
    from accounts.models import UserProfile

    profile, _ = UserProfile.objects.get_or_create(user=user)
    if profile.delete_requested_at is None:
        profile.delete_requested_at = timezone.now()
        profile.save(update_fields=["delete_requested_at"])
    sign_out_everywhere(user)
    return profile.delete_requested_at + GRACE


def deletes_on(user):
    """When the account will be deleted, or None when no deletion is asked for."""
    from accounts.models import UserProfile

    profile = UserProfile.objects.filter(user=user).first()
    if profile is None or profile.delete_requested_at is None:
        return None
    return profile.delete_requested_at + GRACE


def on_sign_in(user):
    """Called when someone signs in. Returns "cancelled" when a pending deletion was cancelled,
    "deleted" when the 30 days had already passed (the account is deleted now), else None."""
    from accounts.models import UserProfile

    profile = UserProfile.objects.filter(user=user).first()
    if profile is None or profile.delete_requested_at is None:
        return None
    if timezone.now() >= profile.delete_requested_at + GRACE:
        delete_now(user)
        return "deleted"
    profile.delete_requested_at = None
    profile.save(update_fields=["delete_requested_at"])
    return "cancelled"


def delete_now(user):
    from accounts.models import UserProfile

    profile = UserProfile.objects.filter(user=user).first()
    if profile is not None and profile.avatar:
        try:
            profile.avatar.delete(save=False)
        except Exception:
            pass
    user.delete()


def purge_due(now=None):
    """Deletes every account whose 30 days have passed. Returns how many."""
    now = now or timezone.now()
    due = User.objects.filter(userprofile__delete_requested_at__lte=now - GRACE)
    count = 0
    for user in due:
        delete_now(user)
        count += 1
    return count
