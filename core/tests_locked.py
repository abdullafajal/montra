import datetime
import io
import os
import tempfile
from decimal import Decimal
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.core.exceptions import FieldError
from django.core.management import CommandError, call_command
from django.db import connection
from django.db.models import Sum
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import Notification, UserProfile
from api.authentication import APIToken
from core.locked import CannotOpen, add_up, is_locked, lock, new_key, search, unlock
from core.management.commands.lock_entries import locked_columns
from transactions.models import Budget, Category, SavingsGoal, Transaction

KEY = new_key()


def with_key(key):
    return mock.patch.dict(os.environ, {"ENTRIES_KEY": key})


class LockedTests(TestCase):
    def setUp(self):
        self.ana = User.objects.create_user("ana", "ana@example.com", "x")
        self.bo = User.objects.create_user("bo", "bo@example.com", "x")
        self.food = Category.objects.create(name="Food", is_system=True)

    def fill(self, user):
        now = timezone.now()
        t = Transaction.objects.create(user=user, amount=Decimal("1234.50"), type="expense", category=self.food, date=now,
                                       notes="Secret chai चाय", latitude=28.61391, longitude=77.2, place="Secret place")
        Transaction.objects.create(user=user, amount=5000, type="income", date=now)
        Budget.objects.create(user=user, category=self.food, amount="4321", month=timezone.localdate().replace(day=1))
        SavingsGoal.objects.create(user=user, name="Secret bike", target_amount=8765).add_money(Decimal("77.70"), "Secret tip")
        profile, _ = UserProfile.objects.get_or_create(user=user)
        profile.monthly_budget = 9876
        profile.save()
        Notification.objects.create(user=user, title="Secret title", message="Food: ₹200 left")
        return t

    def raw(self):
        out = []
        with connection.cursor() as c:
            for f in locked_columns():
                c.execute(f'SELECT "{f.column}" FROM "{f.model._meta.db_table}"')
                out += [r[0] for r in c.fetchall() if r[0] not in (None, "")]
        return out

    def pages(self, user):
        h = {"HTTP_AUTHORIZATION": f"Bearer {APIToken.generate_token(user).key}"}
        return {p: self.client.get(f"/api/{p}", **h).json() for p in (
            "dashboard/", "transactions/?all=1", "transactions/?q=CHAI", "budgets/", "savings/", "reports/",
            "notifications/", "vault/plain/")}

    def run_command(self, **options):
        out = io.StringIO()
        call_command("lock_entries", stdout=out, **options)
        return out.getvalue()

    def test_nothing_readable_in_the_database(self):
        self.bo.delete()
        with with_key(KEY):
            t = self.fill(self.ana)
            raw = self.raw()
            self.assertGreater(len(raw), 12)
            self.assertTrue(all(is_locked(r) for r in raw), raw)
            t = Transaction.objects.get(pk=t.pk)
            self.assertEqual((t.amount, t.notes, t.latitude, t.place),
                             (Decimal("1234.50"), "Secret chai चाय", 28.61391, "Secret place"))
            self.assertEqual(add_up(Transaction.objects.filter(user=self.ana)), Decimal("6234.50"))
            self.assertEqual(search(Transaction.objects.all(), "CHAI", "notes").get(), t)

    def test_each_account_has_its_own_key(self):
        with with_key(KEY):
            mine = lock("5.00", "t.amount", self.ana.pk)
            self.assertIn(f":{self.ana.pk}:", mine)
            self.assertEqual(unlock(mine, "t.amount"), "5.00")
            with self.assertRaises(CannotOpen):  # said to be Bo's
                unlock(mine.replace(f":{self.ana.pk}:", f":{self.bo.pk}:"), "t.amount")
            with self.assertRaises(CannotOpen):
                unlock(mine, "t.notes")
        with with_key(new_key()), self.assertRaises(CannotOpen):
            unlock(mine, "t.amount")
        with with_key(f"{new_key()},{KEY}"):  # an older key still opens
            self.assertEqual(unlock(mine, "t.amount"), "5.00")

    def test_without_a_key_all_works_as_before(self):
        with with_key(""):
            t = self.fill(self.ana)
            self.assertFalse(any(is_locked(r) for r in self.raw()))
            self.assertEqual(Transaction.objects.get(pk=t.pk).amount, Decimal("1234.50"))
            with self.assertRaises(CommandError):
                self.run_command()

    def test_old_entries_are_locked_and_look_the_same(self):
        with with_key(""):
            self.fill(self.ana)
            self.fill(self.bo)
            before = self.pages(self.ana)
        with with_key(KEY):
            Transaction.objects.create(user=self.bo, amount=1, type="expense")  # old and new side by side
            self.assertEqual(self.pages(self.ana), before)
            self.assertIn("Still readable: 0.", self.run_command())
            self.assertTrue(all(is_locked(r) for r in self.raw()))
            self.assertEqual(self.pages(self.ana), before)
            first = self.raw()
            self.run_command()  # again: nothing to do
            self.assertEqual(self.raw(), first)
            self.assertIn("Locked: 0.", self.run_command(undo=True))
        with with_key(""):
            self.assertEqual(self.pages(self.ana), before)

    def test_the_database_never_calculates_with_it(self):
        with with_key(KEY):
            self.fill(self.ana)
            for bad in (lambda: Transaction.objects.aggregate(s=Sum("amount")),
                        lambda: Transaction.objects.filter(amount=5).exists(),
                        lambda: Transaction.objects.filter(notes__icontains="a").exists(),
                        lambda: Transaction.objects.update(amount=5)):
                with self.assertRaises(FieldError):
                    bad()

    def test_making_the_key(self):
        with tempfile.TemporaryDirectory() as d, override_settings(BASE_DIR=Path(d)), with_key(""):
            Path(d, ".env").write_text("A=1")
            self.run_command(make_key=True)
            text = Path(d, ".env").read_text()
            self.assertRegex(text, r"\AA=1\nENTRIES_KEY=[\w-]{43}=\n\Z")
            with self.assertRaises(CommandError):
                self.run_command(make_key=True)
            self.assertEqual(Path(d, ".env").read_text(), text)


class TokenTests(TestCase):
    def test_the_database_has_no_usable_token(self):
        user = User.objects.create_user("ana", "ana@example.com", "x")
        key = APIToken.generate_token(user).key
        stored = APIToken.objects.get().key
        self.assertNotEqual(stored, key)
        call = lambda k: self.client.get("/api/auth/profile/", HTTP_AUTHORIZATION=f"Bearer {k}").status_code
        self.assertEqual((call(key), call(stored)), (200, 401))
        self.client.post("/api/auth/logout/", HTTP_AUTHORIZATION=f"Bearer {key}")
        self.assertEqual(call(key), 401)
