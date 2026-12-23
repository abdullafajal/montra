"""An expense the app sends twice (it never got our first answer) is saved once."""
import json
from unittest import mock

from django.contrib.auth.models import User
from django.db.models.query import QuerySet
from django.test import TestCase

from api.authentication import APIToken
from transactions.models import Transaction


class NoDoubleExpenseTests(TestCase):
    def setUp(self):
        self.user, self.auth = self.person("u")

    def person(self, name):
        user = User.objects.create_user(name, f"{name}@example.com", "pw")
        token = APIToken.generate_token(user)
        return user, {"HTTP_AUTHORIZATION": f"Bearer {getattr(token, 'key', token)}"}

    def send(self, method, url, body, auth=None):
        return getattr(self.client, method)(
            url, data=json.dumps(body), content_type="application/json", **(auth or self.auth)
        )

    def create(self, auth=None, **extra):
        r = self.send("post", "/api/transactions/", {"amount": "891.63", "type": "expense", **extra}, auth)
        self.assertEqual(r.status_code, 201)
        return r.json()["transaction"]

    def test_sent_twice_is_saved_once(self):
        a = self.create(local_id="auto-1")
        b = self.create(local_id="auto-1")
        self.assertEqual(a["id"], b["id"])
        self.assertEqual(Transaction.objects.count(), 1)

    def test_sent_again_never_undoes_an_edit(self):
        a = self.create(local_id="auto-1")
        self.send("put", f"/api/transactions/{a['id']}/", {"notes": "Petrol", "amount": "900"})
        b = self.create(local_id="auto-1")
        self.assertEqual((b["id"], b["notes"], b["amount"]), (a["id"], "Petrol", "900.00"))

    def test_same_amount_with_another_id_is_another_payment(self):
        self.create(local_id="a")
        self.create(local_id="b")
        self.assertEqual(Transaction.objects.count(), 2)

    def test_older_apps_without_an_id_still_work(self):
        self.create()
        self.create()
        self.create(local_id="")
        self.create(local_id=None)
        self.assertEqual(Transaction.objects.filter(local_id=None).count(), 4)

    def test_ids_belong_to_one_person(self):
        _, other = self.person("v")
        a = self.create(local_id="same")
        b = self.create(auth=other, local_id="same")
        self.assertNotEqual(a["id"], b["id"])

    def test_both_copies_at_the_same_moment(self):
        a = self.create(local_id="auto-1")
        real, calls = QuerySet.first, []

        def first(qs):
            # The first look finds nothing: the other copy is saved right after it.
            if qs.model is Transaction and not calls:
                calls.append(1)
                return None
            return real(qs)

        with mock.patch.object(QuerySet, "first", first):
            b = self.create(local_id="auto-1")
        self.assertEqual(a["id"], b["id"])
        self.assertEqual(Transaction.objects.count(), 1)
