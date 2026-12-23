"""What one person must never see or do with another's account and money."""
import json
import uuid
from datetime import timedelta
from unittest.mock import patch

from django.contrib import admin
from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from accounts.models import DeviceToken, EmailVerificationToken, PasswordResetToken
from api.authentication import APIToken
from split_expense.models import Expense, Group, GroupMember, Settlement
from split_expense.services import create_expense
from transactions.models import Budget, SavingsGoal, Transaction


class PrivacyCase(TestCase):
    def setUp(self):
        self.ana, self.bob, self.eve = (
            User.objects.create_user(n, f"{n}@example.com", "old-pass") for n in ("ana", "bob", "eve"))

    def call(self, method, url, data=None, user=None):
        head = {"HTTP_AUTHORIZATION": f"Bearer {APIToken.generate_token(user).key}"} if user else {}
        return getattr(self.client, method)(
            url, json.dumps(data or {}) if method != "get" else None, content_type="application/json", **head)


class CodeTests(PrivacyCase):
    verify = "/api/auth/verify-password-reset-otp/"
    reset = "/api/auth/reset-password/"

    def setUp(self):
        super().setUp()
        self.code = PasswordResetToken.issue(self.ana)

    def send(self, otp, url=None, **more):
        return self.call("post", url or self.verify, {"email": "ANA@example.com", "otp": otp, **more}).status_code

    def test_right_code_resets_once_and_signs_out_every_phone(self):
        old = APIToken.generate_token(self.ana)
        DeviceToken.objects.create(user=self.ana, token="phone")
        self.assertEqual(self.send(self.code.token), 200)
        self.assertEqual(self.send(self.code.token, self.reset, new_password="new-pass"), 200)
        self.assertFalse(APIToken.objects.filter(pk=old.pk).exists())
        self.assertFalse(DeviceToken.objects.filter(user=self.ana).exists())
        self.assertTrue(User.objects.get(pk=self.ana.pk).check_password("new-pass"))
        self.assertEqual(self.send(self.code.token, self.reset, new_password="again-1"), 400)

    def test_code_stops_after_five_wrong_tries(self):
        for _ in range(5):
            self.assertEqual(self.send("000000"), 400)
        self.assertEqual(self.send(self.code.token), 400)
        self.assertEqual(self.send(self.code.token, self.reset, new_password="new-pass"), 400)

    def test_right_code_is_not_counted_as_wrong(self):
        for _ in range(8):
            self.assertEqual(self.send(self.code.token), 200)

    def test_code_expires(self):
        PasswordResetToken.objects.update(last_sent_at=timezone.now() - timedelta(minutes=31))
        self.assertEqual(self.send(self.code.token), 400)

    @patch("django.core.mail.send_mail")
    def test_only_a_few_codes_a_day(self, _):
        ask = lambda: self.call("post", "/api/auth/forgot-password/", {"email": "ana@example.com"}).status_code
        self.assertEqual([ask() for _ in range(5)], [200] * 4 + [429])
        PasswordResetToken.objects.update(last_sent_at=timezone.now() - timedelta(hours=25))
        self.assertEqual(ask(), 200)

    def test_email_code_has_the_same_limit(self):
        code = EmailVerificationToken.issue(self.bob)
        url = "/api/auth/verify-otp/"
        for _ in range(5):
            self.call("post", url, {"email": "bob@example.com", "otp": "000000"})
        self.assertEqual(self.call("post", url, {"email": "bob@example.com", "otp": code.token}).status_code, 400)

    def test_web_link_works_then_expires(self):
        link = uuid.uuid4()
        self.code.renew(link)
        url = f"/accounts/reset-password/{link}/"
        self.assertEqual(self.client.get(url).status_code, 200)
        PasswordResetToken.objects.update(last_sent_at=timezone.now() - timedelta(minutes=31))
        self.assertEqual(self.client.get(url).status_code, 404)


class SignInTests(PrivacyCase):
    def test_email_cannot_be_changed_to_someone_elses(self):
        r = self.call("put", "/api/auth/profile/", {"email": "ana@example.com", "first_name": "Eve"}, self.eve)
        self.assertEqual(r.status_code, 200)
        self.eve.refresh_from_db()
        self.assertEqual((self.eve.email, self.eve.first_name), ("eve@example.com", "Eve"))

    @patch("api.views.google_id_token.verify_oauth2_token")
    def test_google_token_must_be_for_espere_and_verified(self, check):
        check.return_value = {"iss": "accounts.google.com", "email": "ana@example.com", "email_verified": True}
        self.assertEqual(self.call("post", "/api/auth/google/", {"id_token": "t"}).status_code, 200)
        self.assertTrue(check.call_args.kwargs["audience"])
        check.return_value["email_verified"] = False
        self.assertEqual(self.call("post", "/api/auth/google/", {"id_token": "t"}).status_code, 400)


class SplitTests(PrivacyCase):
    def setUp(self):
        super().setUp()
        self.group = Group.objects.create(name="Trip", created_by=self.ana)
        for u in (self.ana, self.bob):
            GroupMember.objects.create(group=self.group, user=u, is_accepted=True)
        self.expense = create_expense(self.group, self.ana, 100, "Secret dinner", "equal")
        self.api = f"/api/split/groups/{self.group.id}/"
        self.web = f"/groups/{self.group.id}/"

    def test_expense_is_only_for_members(self):
        url = f"{self.api}expenses/{self.expense.id}/"
        self.assertEqual(self.call("get", url, user=self.bob).status_code, 200)
        for method in ("get", "patch", "delete"):
            self.assertEqual(self.call(method, url, user=self.eve).status_code, 404)
        GroupMember.objects.create(group=self.group, user=self.eve, is_accepted=False)
        self.assertEqual(self.call("get", url, user=self.eve).status_code, 404)

    def test_member_can_still_add_and_settle(self):
        r = self.call("post", f"{self.api}expenses/", {"description": "Taxi", "amount": "50"}, self.bob)
        self.assertEqual(r.status_code, 201)
        r = self.call("post", f"{self.api}settle/", {"paid_to_id": self.ana.id, "amount": "10"}, self.bob)
        self.assertEqual(r.status_code, 201)

    def test_nobody_is_pulled_into_a_group(self):
        r = self.call("post", f"{self.api}expenses/",
                      {"description": "x", "amount": "5", "paid_by": self.eve.id}, self.ana)
        self.assertEqual(r.status_code, 400)
        r = self.call("post", f"{self.api}settle/", {"paid_to_id": self.eve.id, "amount": "5"}, self.ana)
        self.assertEqual(r.status_code, 400)
        r = self.call("post", f"{self.api}remind/", {"user_id": self.eve.id}, self.ana)
        self.assertEqual(r.status_code, 404)
        self.assertFalse(GroupMember.objects.filter(group=self.group, user=self.eve).exists())

    def test_web_pages_are_closed_to_outsiders(self):
        self.client.force_login(self.eve)
        e = f"expense/{self.expense.id}/"
        for path in ("", "expense/add/", e, f"{e}edit/"):
            r = self.client.get(self.web + path)
            self.assertEqual((path, r.status_code), (path, 302))
        self.client.post(f"{self.web}expense/add/", {"description": "x", "amount": "1", "split_type": "equal"})
        self.assertFalse(GroupMember.objects.filter(group=self.group, user=self.eve).exists())
        self.assertEqual(Expense.objects.count(), 1)

    def test_web_pages_open_for_members(self):
        self.client.force_login(self.bob)
        self.assertContains(self.client.get(self.web), "Secret dinner")
        self.client.post(f"{self.web}expense/add/", {"description": "Tea", "amount": "10", "split_type": "equal"})
        self.assertEqual(Expense.objects.count(), 2)


class AdminTests(PrivacyCase):
    def test_money_is_not_in_the_admin(self):
        for model in (Transaction, Budget, SavingsGoal, Expense, Settlement, GroupMember):
            self.assertFalse(admin.site.is_registered(model), model)

    def test_codes_are_not_shown_and_pages_open(self):
        code = PasswordResetToken.issue(self.ana)
        self.client.force_login(User.objects.create_superuser("boss", "boss@example.com", "x"))
        base = "/backend/admin/"
        for path in ("", "accounts/passwordresettoken/", f"accounts/passwordresettoken/{code.pk}/change/",
                     "accounts/emailverificationtoken/", "transactions/category/", "split_expense/group/"):
            r = self.client.get(base + path)
            self.assertEqual(r.status_code, 200, path)
            self.assertNotContains(r, code.token)
