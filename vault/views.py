"""The app's side of end-to-end encryption: keeps locked text, never reads it."""
import hashlib
import hmac
import re

from django.db import connection, transaction
from django.db.models import F
from django.http import JsonResponse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt

from accounts.models import Notification, UserProfile
from api.decorators import api_login_required, parse_json_body
from transactions.models import Budget, Category, SavingsGoal, Transaction

from .export import plain_export
from .models import Vault, VaultItem

UID = re.compile(r"[A-Za-z0-9_-]{16,64}")
LOCKED_TEXT = re.compile(r"[A-Za-z0-9_=.-]{16,65536}")
MAX_BATCH = 200
MAX_ITEMS = 200_000
PAGE = 500


class Refused(Exception):
    def __init__(self, error, status=400, **more):
        self.response = JsonResponse({"error": error, **more}, status=status)


@method_decorator(csrf_exempt, name="dispatch")
class VaultView(View):
    """Signs in, runs the change as one step, and turns [Refused] into the answer."""

    def dispatch(self, request, *args, **kwargs):
        run = super().dispatch

        @api_login_required
        def signed_in(request, *a, **k):
            try:
                with transaction.atomic():
                    return run(request, *a, **k)
            except Refused as e:
                return e.response

        return signed_in(request, *args, **kwargs)


def _text(data, name, pattern):
    value = data.get(name)
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise Refused(f"{name} is missing or not valid.")
    return value


def _next(user, key_id, active=None):
    """Takes the next number for a change. Writing first also makes changes wait for each other."""
    changed = Vault.objects.filter(user=user, key_id=str(key_id or "")).update(seq=F("seq") + 1)
    vault = Vault.objects.filter(user=user).first()
    if vault is None:
        raise Refused("Encryption is not on.", 409, code="no_vault")
    if not changed:
        raise Refused("These entries are locked with another key.", 409, code="other_key")
    if active is not None and vault.active != active:
        raise Refused("Encryption is already on." if vault.active else "Encryption is not on.", 409,
                      code="active" if vault.active else "no_vault")
    return vault


def _item(i):
    return {"id": i.pk, "uid": i.uid, "blob": i.blob, "rev": i.rev, "deleted": i.deleted}


def _status(user):
    from split_expense.models import Friendship

    vault = Vault.objects.filter(user=user, active=True).first()
    out = {"active": vault is not None}
    if vault:
        out |= {"key_id": vault.key_id, "wrapped_key": vault.wrapped_key, "seq": vault.seq}
    return JsonResponse(out | {
        "unread_notifications": Notification.objects.filter(user=user, is_read=False).count(),
        "total_friends": Friendship.objects.filter(user=user).count(),
    })


class StatusView(VaultView):
    """GET /api/vault/ — whether encryption is on, and the locked key for a new phone."""

    def get(self, request):
        return _status(request.api_user)


class PlainView(VaultView):
    """GET /api/vault/plain/ — everything still readable here, for the phone to lock."""

    def get(self, request):
        if Vault.objects.filter(user=request.api_user, active=True).exists():
            raise Refused("Encryption is already on.", 409, code="active")
        return JsonResponse(plain_export(request.api_user))


class SetupView(VaultView):
    """POST /api/vault/setup/ — starts turning it on. Starting again drops an unfinished try."""

    def post(self, request):
        user, data = request.api_user, parse_json_body(request)
        key = {
            "key_id": _text(data, "key_id", UID),
            "wrapped_key": _text(data, "wrapped_key", LOCKED_TEXT),
            "proof_hash": hashlib.sha256(_text(data, "proof", LOCKED_TEXT).encode()).hexdigest(),
        }
        if Vault.objects.filter(user=user, active=True).exists():
            raise Refused("Encryption is already on.", 409, code="active")
        Vault.objects.filter(user=user).delete()
        VaultItem.objects.filter(user=user).delete()
        Vault.objects.create(user=user, **key)
        return JsonResponse({"ok": True}, status=201)


class ActivateView(VaultView):
    """POST /api/vault/activate/ — the locked copy is complete: deletes every readable entry.

    ``stamp`` is the one from /plain/. If anything changed since (another phone, the website),
    nothing is deleted and the phone starts again.
    """

    def post(self, request):
        user, data = request.api_user, parse_json_body(request)
        vault = _next(user, data.get("key_id"), active=False)
        if data.get("stamp") != plain_export(user)["stamp"]:
            raise Refused("Something changed meanwhile. Please try again.", 409, code="changed")
        if data.get("count") != VaultItem.objects.filter(user=user, deleted=False).count():
            raise Refused("Not everything arrived. Please try again.", 409, code="incomplete")

        if connection.vendor == "sqlite":
            with connection.cursor() as c:
                c.execute("PRAGMA secure_delete = ON")  # overwrites the old text in the file too
        for model in (Transaction, Budget, SavingsGoal):
            model.objects.filter(user=user).delete()
        Category.objects.filter(user=user, is_system=False).delete()
        # Made on the phone from entries ("Food: ₹200 left"); the phone keeps its own copy.
        Notification.objects.filter(user=user, client_ref__isnull=False).delete()
        for profile in UserProfile.objects.filter(user=user):
            profile.monthly_budget = 0
            profile.save(update_fields=["monthly_budget"])
        vault.active = True
        vault.save(update_fields=["active"])
        return _status(user)


class ItemsView(VaultView):
    """GET ?since=<seq> — what changed after it. POST — new items; an item sent before is kept."""

    def get(self, request):
        user = request.api_user
        vault = Vault.objects.filter(user=user, active=True).first()
        if vault is None:
            raise Refused("Encryption is not on.", 409, code="no_vault")
        try:
            since = int(request.GET.get("since", 0))
        except ValueError:
            raise Refused("since must be a number.")
        rows = list(VaultItem.objects.filter(user=user, seq__gt=since).order_by("seq", "pk")[:PAGE + 1])
        more = len(rows) > PAGE
        if more:
            # Items of one batch share a number: stop at a full batch.
            last = rows[PAGE].seq
            rows = [r for r in rows if r.seq < last]
        return JsonResponse({
            "key_id": vault.key_id,
            "items": [_item(r) for r in rows],
            "seq": rows[-1].seq if more else vault.seq,
            "more": more,
        })

    def post(self, request):
        user, data = request.api_user, parse_json_body(request)
        items = data.get("items")
        if not isinstance(items, list) or not 0 < len(items) <= MAX_BATCH:
            raise Refused(f"Send 1 to {MAX_BATCH} items.")
        vault = _next(user, data.get("key_id"))
        if VaultItem.objects.filter(user=user).count() + len(items) > MAX_ITEMS:
            raise Refused("Too many items.")
        out = []
        for i in items:
            if not isinstance(i, dict):
                raise Refused("Each item must be an object.")
            row, _ = VaultItem.objects.get_or_create(
                user=user, uid=_text(i, "uid", UID),
                defaults={"blob": _text(i, "blob", LOCKED_TEXT), "seq": vault.seq})
            out.append(_item(row))
        return JsonResponse({"items": out}, status=201)


class ItemView(VaultView):
    """PUT / DELETE /api/vault/items/<id>/"""

    def _get(self, user, pk):
        row = VaultItem.objects.filter(user=user, pk=pk, deleted=False).first()
        if row is None:
            raise Refused("Not found.", 404)
        return row

    def put(self, request, pk):
        """Needs the ``rev`` the phone changed, so two phones never overwrite each other."""
        user, data = request.api_user, parse_json_body(request)
        vault = _next(user, data.get("key_id"), active=True)
        row = self._get(user, pk)
        if data.get("rev") != row.rev:
            raise Refused("Changed on another phone.", 409, code="stale", item=_item(row))
        row.blob, row.rev, row.seq = _text(data, "blob", LOCKED_TEXT), row.rev + 1, vault.seq
        row.save()
        return JsonResponse({"item": _item(row)})

    def delete(self, request, pk):
        user = request.api_user
        vault = _next(user, request.GET.get("key_id"), active=True)
        row = self._get(user, pk)
        row.blob, row.deleted, row.rev, row.seq = "", True, row.rev + 1, vault.seq
        row.save()
        return JsonResponse({"success": True})


class KeyView(VaultView):
    """PUT /api/vault/key/ — the same key locked with a new recovery code."""

    def put(self, request):
        user, data = request.api_user, parse_json_body(request)
        vault = _next(user, data.get("key_id"), active=True)
        proof = hashlib.sha256(_text(data, "proof", LOCKED_TEXT).encode()).hexdigest()
        if not hmac.compare_digest(proof, vault.proof_hash):
            raise Refused("This phone can't change the recovery code.", 403)
        vault.wrapped_key = _text(data, "wrapped_key", LOCKED_TEXT)
        vault.save(update_fields=["wrapped_key"])
        return JsonResponse({"ok": True})


class EraseView(VaultView):
    """POST /api/vault/erase/ — the recovery code is lost: deletes the locked entries to start over."""

    def post(self, request):
        if (parse_json_body(request).get("confirm") or "") != "ERASE":
            raise Refused("Type ERASE to confirm.")
        VaultItem.objects.filter(user=request.api_user).delete()
        Vault.objects.filter(user=request.api_user).delete()
        return JsonResponse({"ok": True, "at": timezone.now().isoformat()})
