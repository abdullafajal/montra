import json

from django.contrib.auth.models import User
from django.test import TestCase

from api.authentication import APIToken
from transactions.models import Transaction


class TransactionPlaceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("u", "u@example.com", "pw")
        token = APIToken.generate_token(self.user)
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {getattr(token, 'key', token)}"}

    def send(self, method, url, body):
        return getattr(self.client, method)(url, data=json.dumps(body), content_type="application/json", **self.auth)

    def create(self, **extra):
        r = self.send("post", "/api/transactions/", {"amount": "120.00", "type": "expense", **extra})
        self.assertEqual(r.status_code, 201)
        return r.json()["transaction"]

    def test_place_is_saved_and_returned(self):
        t = self.create(latitude=28.4950123456, longitude=77.0890987654, place="Cyber Hub, Gurugram")
        self.assertEqual(t["latitude"], 28.49501)
        self.assertEqual(t["longitude"], 77.0891)
        self.assertEqual(t["place"], "Cyber Hub, Gurugram")
        r = self.client.get(f"/api/transactions/{t['id']}/", **self.auth)
        self.assertEqual(r.json()["transaction"]["place"], "Cyber Hub, Gurugram")

    def test_without_a_place_nothing_changes(self):
        t = self.create()
        self.assertIsNone(t["latitude"])
        self.assertIsNone(t["longitude"])
        self.assertEqual(t["place"], "")

    def test_bad_numbers_are_dropped_not_refused(self):
        t = self.create(latitude=123, longitude=77, place="Nowhere")
        self.assertIsNone(t["latitude"])
        self.assertEqual(t["place"], "")
        t = self.create(latitude="abc", longitude=77)
        self.assertIsNone(t["longitude"])

    def test_edit_keeps_place_unless_sent(self):
        t = self.create(latitude=28.6, longitude=77.2, place="Connaught Place, Delhi")
        r = self.send("put", f"/api/transactions/{t['id']}/", {"amount": "150.00"})
        self.assertEqual(r.json()["transaction"]["place"], "Connaught Place, Delhi")

    def test_edit_can_remove_place(self):
        t = self.create(latitude=28.6, longitude=77.2, place="Connaught Place, Delhi")
        r = self.send("put", f"/api/transactions/{t['id']}/", {"latitude": None, "longitude": None, "place": ""})
        out = r.json()["transaction"]
        self.assertIsNone(out["latitude"])
        self.assertEqual(out["place"], "")
        self.assertIsNone(Transaction.objects.get(pk=t["id"]).longitude)

    def test_long_place_is_cut(self):
        t = self.create(latitude=28.6, longitude=77.2, place="x" * 300)
        self.assertEqual(len(t["place"]), 120)
