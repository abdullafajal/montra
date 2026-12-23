"""Keeps private text and amounts locked in the database.

A locked column holds ``e1:<key name>:<account>:<text>`` (AES-256-GCM) instead of the value, so
someone with the database file or a backup of it can't read it. Every account has its own key,
made from the main key and the account's number. Code sees normal values: they are locked
when saved and opened when read. The main key is ``ENTRIES_KEY`` in the environment (or .env), never
in the database or in git. Values from before are readable text and keep working; run
``python manage.py lock_entries`` to lock those too. See core/LOCKED.md.

The database can't add up or search a locked column: use [add_up], [totals_by] and [search].
"""
import base64
import hashlib
import hmac
import os
import re
from decimal import Decimal
from functools import lru_cache
from typing import NamedTuple

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.core.exceptions import FieldError, ImproperlyConfigured
from django.db import models

_LOCKED = re.compile(r"e1:[0-9a-f]{8}:[0-9]+:[A-Za-z0-9+/]{40,}={0,2}")


class CannotOpen(Exception):
    """The right key is missing, or the value was changed."""


def new_key():
    return base64.urlsafe_b64encode(os.urandom(32)).decode()


@lru_cache(maxsize=8)
def _ring(text):
    """``ENTRIES_KEY`` may hold several keys with commas: the first locks, all of them open."""
    ring = {}
    for part in filter(None, (p.strip() for p in text.split(","))):
        try:
            key = base64.urlsafe_b64decode(part)
        except ValueError:
            key = b""
        if len(key) != 32:
            raise ImproperlyConfigured("ENTRIES_KEY is not a key made by: python manage.py lock_entries --make-key")
        ring[hashlib.sha256(key).hexdigest()[:8]] = key
    return ring


def _keys():
    return _ring(os.environ.get("ENTRIES_KEY", ""))


@lru_cache(maxsize=4096)
def _for_account(key, account):
    return AESGCM(hmac.new(key, f"espere-account|{account}".encode(), hashlib.sha256).digest())


def has_key():
    return bool(_keys())


def is_locked(raw):
    return isinstance(raw, str) and _LOCKED.fullmatch(raw) is not None


def lock(text, where, account):
    """Without a key the text stays as it is, so a server that has none works as before.

    [where] ("table.column") is checked when opening. Filled up to 16 characters, so the length
    doesn't give an amount away.
    """
    ring = _keys()
    if text == "" or not ring:
        return text
    name, key = next(iter(ring.items()))
    data = text.encode()
    data += b"\0" * (-len(data) % 16)
    nonce = os.urandom(12)
    sealed = _for_account(key, int(account)).encrypt(nonce, data, where.encode())
    return f"e1:{name}:{int(account)}:{base64.b64encode(nonce + sealed).decode()}"


def unlock(raw, where):
    if not is_locked(raw):
        return raw
    _, name, account, text = raw.split(":", 3)
    key = _keys().get(name)
    if key is None:
        from dotenv import load_dotenv
        load_dotenv()  # the key may have been made after this process started
        key = _keys().get(name)
    if key is None:
        raise CannotOpen(f"ENTRIES_KEY is missing or not the one ({name}) these entries were locked with.")
    data = base64.b64decode(text)
    try:
        return _for_account(key, int(account)).decrypt(data[:12], data[12:], where.encode()).rstrip(b"\0").decode()
    except InvalidTag:
        raise CannotOpen(f"A value in {where} was changed or damaged.") from None


def owner_path(model):
    """Whose it is: ``user_id``, or the model's ``LOCKED_OWNER``."""
    return getattr(model, "LOCKED_OWNER", "user_id")


class _Owned(NamedTuple):
    value: object
    account: int


class LockedField:
    """For a model field class: its value is kept locked, in a text column."""

    def pre_save(self, instance, add):
        account = instance
        for part in owner_path(type(instance)).split("__"):
            account = getattr(account, part)
        return _Owned(super().pre_save(instance, add), account)

    def get_internal_type(self):
        return "TextField"

    @property
    def where(self):
        return f"{self.model._meta.db_table}.{self.column}"

    def get_db_prep_save(self, value, connection):
        if not isinstance(value, _Owned):  # update() doesn't know whose row it is
            raise FieldError(f"{self.name} is locked: change it with save(), not update().")
        value, account = value
        if value is None:
            return None
        if hasattr(value, "resolve_expression"):
            raise FieldError(f"{self.name} is locked: the database can't calculate with it.")
        return lock(self.to_text(self.to_python(value)), self.where, account)

    def from_db_value(self, value, expression, connection):
        if value is None:
            return None
        if not isinstance(value, str):  # Sum() and the like: a wrong number, never the real one
            raise FieldError(f"{self.name} is locked: the database can't calculate with it.")
        return self.from_text(unlock(value, self.where))

    def get_lookup(self, name):
        if name != "isnull":
            raise FieldError(f"{self.name} is locked: the database can't search it.")
        return super().get_lookup(name)

    def to_text(self, value):
        return str(value)

    def from_text(self, text):
        return text


class LockedTextField(LockedField, models.TextField):
    pass


class LockedCharField(LockedField, models.CharField):
    pass


class LockedFloatField(LockedField, models.FloatField):
    def to_text(self, value):
        return repr(value)

    def from_text(self, text):
        return float(text)


class LockedDecimalField(LockedField, models.DecimalField):
    def _round(self, value):
        return value.quantize(Decimal(1).scaleb(-self.decimal_places))

    def to_text(self, value):
        return str(self._round(value))

    def from_text(self, text):
        return self._round(Decimal(text))


# ─── What the database did before ─────────────────────────────────────

def add_up(qs, field="amount"):
    return sum(qs.order_by().values_list(field, flat=True), Decimal("0"))


def totals_by(qs, *keys, field="amount"):
    """[(key values, total)], the biggest first."""
    sums = {}
    for *key, amount in qs.order_by().values_list(*keys, field):
        sums[tuple(key)] = sums.get(tuple(key), Decimal("0")) + amount
    return sorted(sums.items(), key=lambda kv: -kv[1])


def search(qs, text, *fields):
    """The rows with [text] in one of [fields], in any letter case."""
    text = text.lower()
    found = [pk for pk, *values in qs.order_by().values_list("pk", *fields)
             if any(text in (v or "").lower() for v in values)]
    return qs.filter(pk__in=found)
