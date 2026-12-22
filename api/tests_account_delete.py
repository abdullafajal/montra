from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from accounts.deletion import purge_due
from accounts.models import UserProfile
from api.authentication import APIToken
from transactions.models import Transaction


class AccountDeleteTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("u", "u@example.com", "pw")
        self.token = APIToken.generate_token(self.user).key
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {self.token}"}

    def ask(self, confirm="DELETE"):
        return self.client.post(
            "/api/account/delete/", data={"confirm": confirm}, content_type="application/json", **self.auth
        )

    def login(self):
        return self.client.post(
            "/api/auth/login/", data={"username": "u", "password": "pw"}, content_type="application/json"
        )

    def test_needs_the_word_delete(self):
        self.assertEqual(self.ask("yes").status_code, 400)
        self.assertIsNone(UserProfile.objects.get(user=self.user).delete_requested_at)

    def test_asking_signs_out_everywhere_and_sets_the_date(self):
        r = self.ask()
        self.assertEqual(r.status_code, 200)
        self.assertIn("delete_on", r.json())
        self.assertFalse(APIToken.objects.filter(user=self.user).exists())
        self.assertIsNotNone(UserProfile.objects.get(user=self.user).delete_requested_at)

    def test_signing_in_within_30_days_cancels(self):
        self.ask()
        r = self.login()
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["deletion_cancelled"])
        self.assertIsNone(UserProfile.objects.get(user=self.user).delete_requested_at)

    def test_after_30_days_the_account_and_its_data_are_gone(self):
        self.ask()
        p = UserProfile.objects.get(user=self.user)
        p.delete_requested_at = timezone.now() - timedelta(days=31)
        p.save()
        self.assertEqual(purge_due(), 1)
        self.assertFalse(User.objects.filter(username="u").exists())
        self.assertFalse(Transaction.objects.exists())

    def test_purge_leaves_accounts_still_in_their_30_days(self):
        self.ask()
        self.assertEqual(purge_due(), 0)
        self.assertTrue(User.objects.filter(username="u").exists())

    def test_signing_in_after_30_days_before_the_purge_finds_it_deleted(self):
        self.ask()
        p = UserProfile.objects.get(user=self.user)
        p.delete_requested_at = timezone.now() - timedelta(days=31)
        p.save()
        self.assertEqual(self.login().status_code, 401)
        self.assertFalse(User.objects.filter(username="u").exists())
