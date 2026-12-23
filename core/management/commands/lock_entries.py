"""Locks the entries from before (see core/locked.py). Safe to stop and to run again."""
import os
import sqlite3
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from core.locked import LockedField, has_key, is_locked, lock, new_key, owner_path, unlock

BATCH = 500


def locked_columns():
    return [f for m in apps.get_models() for f in m._meta.local_fields if isinstance(f, LockedField)]


class Command(BaseCommand):
    help = "Locks amounts, notes, places, budgets, savings and notifications that are still readable."

    def add_arguments(self, parser):
        parser.add_argument("--make-key", action="store_true", help="Only make the key and put it in .env.")
        parser.add_argument("--status", action="store_true", help="Only count what is locked and what is not.")
        parser.add_argument("--undo", action="store_true", help="Make everything readable again.")

    def handle(self, *args, make_key, status, undo, **options):
        if make_key:
            return self.make_key()
        if status:
            return self.status()
        if not has_key():
            raise CommandError("There is no key yet. First: python manage.py lock_entries --make-key")
        self.backup()
        for f in locked_columns():
            n = self.column(f, undo)
            if n:
                self.stdout.write(f"  {f.where}: {n}")
        if connection.vendor == "sqlite" and not connection.in_atomic_block:
            with connection.cursor() as c:
                c.execute("VACUUM")  # the old readable text goes from the file's empty places too
        self.status()

    def make_key(self):
        path = Path(settings.BASE_DIR) / ".env"
        old = path.read_text() if path.exists() else ""
        if has_key() or "ENTRIES_KEY" in old:
            raise CommandError("There is a key already. Nothing was changed.")
        key = new_key()
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a") as f:
            f.write(("\n" if old and not old.endswith("\n") else "") + f"ENTRIES_KEY={key}\n")
        self.stdout.write(
            f"The key is now in {path}:\n\n  {key}\n\n"
            "Keep a copy of it somewhere else, for example in a password manager.\n"
            "WITHOUT THIS KEY NOBODY CAN READ THE ENTRIES AGAIN. Never put it on GitHub.\n\n"
            "Next: Reload the web app, then run: python manage.py lock_entries")

    def backup(self):
        """A copy from before, once, in case something goes wrong. It is readable: delete it later."""
        if connection.vendor != "sqlite" or connection.is_in_memory_db():
            return
        source = Path(settings.DATABASES["default"]["NAME"])
        copy = source.with_name("before-lock.sqlite3")
        if copy.exists():
            return
        part = copy.with_suffix(".part")
        part.unlink(missing_ok=True)
        os.close(os.open(part, os.O_CREAT | os.O_WRONLY, 0o600))
        a, b = sqlite3.connect(source), sqlite3.connect(part)
        try:
            a.backup(b)
        finally:
            a.close()
            b.close()
        part.rename(copy)
        self.stdout.write(f"Copy from before: {copy}\n"
                          "It is not locked. Delete it once you have seen that the app shows everything.")

    def column(self, f, undo):
        q = connection.ops.quote_name
        table, column, pk = q(f.model._meta.db_table), q(f.column), q(f.model._meta.pk.column)
        last, changed = 0, 0
        while True:
            with transaction.atomic(), connection.cursor() as c:
                c.execute(f"SELECT {pk}, {column} FROM {table} WHERE {pk} > %s AND {column} IS NOT NULL "
                          f"ORDER BY {pk} LIMIT {BATCH}", [last])
                rows = c.fetchall()
                if not rows:
                    return changed
                owners = dict(f.model._base_manager.order_by().filter(pk__in=[r[0] for r in rows])
                              .values_list("pk", owner_path(f.model)))
                for row, raw in rows:
                    if raw == "" or is_locked(raw) != undo:
                        continue
                    if undo:
                        new = unlock(raw, f.where)
                    else:
                        value = f.from_text(raw)
                        new = lock(f.to_text(value), f.where, owners[row])
                        if f.from_text(unlock(new, f.where)) != value:
                            raise CommandError(f"{f.where} {row} could not be checked. It was not changed.")
                    # Only if nobody changed it meanwhile; a change is saved locked anyway.
                    c.execute(f"UPDATE {table} SET {column} = %s WHERE {pk} = %s AND {column} = %s", [new, row, raw])
                    changed += c.rowcount
                last = rows[-1][0]

    def status(self):
        q = connection.ops.quote_name
        locked = plain = 0
        with connection.cursor() as c:
            for f in locked_columns():
                column = q(f.column)
                c.execute(f"SELECT COUNT(*), COALESCE(SUM(CASE WHEN {column} LIKE 'e1:%%' THEN 1 ELSE 0 END), 0) "
                          f"FROM {q(f.model._meta.db_table)} WHERE {column} IS NOT NULL AND {column} <> %s", [""])
                n, yes = c.fetchone()
                locked, plain = locked + int(yes), plain + n - int(yes)
        self.stdout.write(f"Locked: {locked}. Still readable: {plain}.")
