from django.test import TestCase


class AssetLinksTests(TestCase):
    def test_both_apps_listed_as_json_without_redirect(self):
        r = self.client.get("/.well-known/assetlinks.json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/json")
        names = {e["target"]["package_name"] for e in r.json()}
        self.assertEqual(names, {"com.example.espere_app", "in.espere.app"})
        play = next(e for e in r.json() if e["target"]["package_name"] == "in.espere.app")
        self.assertEqual(len(play["target"]["sha256_cert_fingerprints"]), 3)
