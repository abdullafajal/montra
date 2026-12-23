"""Keeps readable entries out of the database once someone turned encryption on."""
from django.db.models.signals import pre_save
from django.dispatch import receiver
from django.http import JsonResponse
from django.shortcuts import render

from transactions.models import Budget, Category, SavingsGoal, Transaction

from .models import is_locked

LOCKED = {
    "error": "Your entries are end-to-end encrypted. Update the Espere app to see and add them.",
    "code": "encrypted",
}


class Locked(Exception):
    """Something tried to save a readable entry for a person whose entries are encrypted."""


@receiver([pre_save], sender=Transaction)
@receiver([pre_save], sender=Budget)
@receiver([pre_save], sender=SavingsGoal)
@receiver([pre_save], sender=Category)
def refuse_readable(sender, instance, raw=False, **kwargs):
    if not raw and instance.user_id and is_locked(instance.user_id):
        raise Locked("This person's entries are encrypted.")


def locked_response():
    # 403: older app versions keep the entry on the phone and send it again after an update.
    return JsonResponse(LOCKED, status=403)


class ReadableOnly:
    """For web pages with entries: the server can't read encrypted ones, so it says so."""

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and is_locked(request.user):
            return render(request, "vault/locked.html")
        return super().dispatch(request, *args, **kwargs)
