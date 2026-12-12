import json

from django.contrib.auth.models import User
from django.test import TestCase

from api.authentication import APIToken


class HomeLayoutTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("u", "u@example.com", "pw")
        token = APIToken.generate_token(self.user)
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {getattr(token, 'key', token)}"}

    def put(self, body):
        return self.client.put("/api/home-layout/", data=json.dumps(body), content_type="application/json", **self.auth)

    def test_nothing_saved_yet(self):
        r = self.client.get("/api/home-layout/", **self.auth)
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(r.json()["layout"])

    def test_saved_layout_comes_back(self):
        layout = {"v": 3, "t": 1765555555000, "locked": True, "items": [{"t": "tile", "id": "year", "big": True}]}
        r = self.put({"layout": layout})
        self.assertEqual(r.status_code, 200)
        r = self.client.get("/api/home-layout/", **self.auth)
        self.assertEqual(r.json()["layout"], layout)
        self.assertIsNotNone(r.json()["updated_at"])

    def test_bad_or_huge_layout_is_refused(self):
        self.assertEqual(self.put({"layout": [1, 2]}).status_code, 400)
        self.assertEqual(self.put({"layout": {"x": "a" * 70000}}).status_code, 400)

    def test_needs_login(self):
        self.assertIn(self.client.get("/api/home-layout/").status_code, (401, 403))

    def test_each_person_has_their_own(self):
        self.put({"layout": {"v": 3, "items": []}})
        other = User.objects.create_user("o", "o@example.com", "pw")
        token = APIToken.generate_token(other)
        r = self.client.get("/api/home-layout/", HTTP_AUTHORIZATION=f"Bearer {getattr(token, 'key', token)}")
        self.assertIsNone(r.json()["layout"])
