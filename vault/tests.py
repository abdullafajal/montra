import json
from decimal import Decimal

from django.contrib import admin
from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from accounts.models import Notification, UserProfile
from api.authentication import APIToken
from transactions.models import Budget, Category, SavingsGoal, Transaction

from .guard import Locked
from .models import Vault, VaultItem

KEY = "key-aaaaaaaaaaaaaaaa"
BLOB = "bG9ja2VkLXRleHQtb25seQ"
PROOF = "proof-aaaaaaaaaaaaaaaa"


def uid(n):
    return f"item-{n:016d}"


class VaultCase(TestCase):
    def setUp(self):
        self.ana, self.eve = (User.objects.create_user(n, f"{n}@example.com", "pw") for n in ("ana", "eve"))
        self.tokens = {u.pk: APIToken.generate_token(u).key for u in (self.ana, self.eve)}
        self.food = Category.objects.create(name="Food", is_system=True)
        self.own = Category.objects.create(name="Secret hobby", user=self.ana)
        now = timezone.now()
        self.txn = Transaction.objects.create(user=self.ana, amount=5, type="expense", category=self.own,
                                              date=now, notes="Secret note", place="Secret place")
        Budget.objects.create(user=self.ana, category=self.food, amount=100, month=now.date().replace(day=1))
        SavingsGoal.objects.create(user=self.ana, name="Secret goal", target_amount=50).add_money(Decimal(5), "x")
        UserProfile.objects.update_or_create(user=self.ana, defaults={"monthly_budget": 900})
        Notification.objects.create(user=self.ana, title="Food: ₹5 left", message="", client_ref="local:1")
        Notification.objects.create(user=self.ana, title="Friend request", message="")

    def call(self, method, path, data=None, user=None):
        head = {"HTTP_AUTHORIZATION": f"Bearer {self.tokens[(user or self.ana).pk]}"}
        url = path if path.startswith("/") else f"/api/vault/{path}"
        body = None if method == "get" else json.dumps(data or {})
        r = getattr(self.client, method)(url, body, content_type="application/json", **head)
        return r.status_code, r.json()

    def setup_key(self, key=KEY, user=None):
        return self.call("post", "setup/", {"key_id": key, "wrapped_key": BLOB, "proof": PROOF}, user)

    def add(self, *numbers, key=KEY, blob=BLOB, user=None):
        return self.call("post", "items/", {"key_id": key, "items": [{"uid": uid(n), "blob": blob} for n in numbers]},
                         user)

    def turn_on(self):
        _, plain = self.call("get", "plain/")
        self.setup_key()
        self.add(1, 2, 3, 4)
        code, out = self.call("post", "activate/", {"key_id": KEY, "stamp": plain["stamp"], "count": 4})
        self.assertEqual(code, 200, out)
        return out


class TurnOnTests(VaultCase):
    def test_every_readable_entry_is_gone_and_other_peoples_stay(self):
        Transaction.objects.create(user=self.eve, amount=1, type="expense", category=self.food)
        out = self.turn_on()
        self.assertTrue(out["active"])
        self.assertEqual(out["wrapped_key"], BLOB)
        for model in (Transaction, Budget, SavingsGoal):
            self.assertFalse(model.objects.filter(user=self.ana).exists(), model)
        self.assertFalse(Category.objects.filter(user=self.ana).exists())
        self.assertTrue(Category.objects.filter(pk=self.food.pk).exists())
        self.assertEqual(UserProfile.objects.get(user=self.ana).monthly_budget, 0)
        self.assertEqual([n.title for n in Notification.objects.filter(user=self.ana)], ["Friend request"])
        self.assertEqual(Transaction.objects.filter(user=self.eve).count(), 1)

    def test_nothing_readable_is_left_in_any_table(self):
        self.turn_on()
        from django.apps import apps
        for model in apps.get_models():
            for row in model.objects.all().values():
                self.assertNotIn("Secret", str(row), model)

    def test_export_has_everything(self):
        _, p = self.call("get", "plain/")
        self.assertEqual(p["transactions"][0]["notes"], "Secret note")
        self.assertEqual(p["categories"][0]["name"], "Secret hobby")
        self.assertEqual(p["savings"][0]["history"][0]["amount"], "5.00")
        self.assertEqual((len(p["budgets"]), Decimal(p["overall"])), (1, 900))

    def test_a_change_meanwhile_deletes_nothing(self):
        _, plain = self.call("get", "plain/")
        self.setup_key()
        self.add(1, 2, 3, 4)
        Transaction.objects.create(user=self.ana, amount=9, type="expense", category=self.food)
        code, out = self.call("post", "activate/", {"key_id": KEY, "stamp": plain["stamp"], "count": 4})
        self.assertEqual((code, out["code"]), (409, "changed"))
        self.assertEqual(Transaction.objects.filter(user=self.ana).count(), 2)
        self.assertFalse(self.call("get", "")[1]["active"])

    def test_a_missing_item_deletes_nothing(self):
        _, plain = self.call("get", "plain/")
        self.setup_key()
        self.add(1, 2, 3)
        code, out = self.call("post", "activate/", {"key_id": KEY, "stamp": plain["stamp"], "count": 4})
        self.assertEqual((code, out["code"]), (409, "incomplete"))
        self.assertTrue(Transaction.objects.filter(user=self.ana).exists())

    def test_a_second_phone_starting_makes_the_first_stop(self):
        self.setup_key()
        self.add(1)
        self.setup_key("key-bbbbbbbbbbbbbbbb")
        self.assertEqual(self.add(2)[1]["code"], "other_key")
        self.assertFalse(VaultItem.objects.exists())

    def test_cannot_be_started_over_once_on(self):
        self.turn_on()
        self.assertEqual(self.setup_key("key-bbbbbbbbbbbbbbbb")[0], 409)
        self.assertEqual(self.call("get", "plain/")[0], 409)
        self.assertEqual(VaultItem.objects.count(), 4)


class LockedTests(VaultCase):
    def setUp(self):
        super().setUp()
        self.turn_on()

    def test_old_app_versions_are_refused_but_keep_their_entries(self):
        for method, url in [
            ("get", "/api/dashboard/"), ("get", "/api/reports/"), ("get", "/api/transactions/"),
            ("post", "/api/transactions/"), ("put", "/api/transactions/1/"), ("delete", "/api/transactions/1/"),
            ("post", "/api/categories/"), ("put", "/api/categories/1/"), ("get", "/api/budgets/"),
            ("post", "/api/budgets/"), ("put", "/api/budgets/overall/"), ("delete", "/api/budgets/1/"),
            ("get", "/api/savings/"), ("post", "/api/savings/"), ("put", "/api/savings/1/"),
            ("post", "/api/savings/1/add-money/"), ("post", "/api/notifications/"),
        ]:
            code, out = self.call(method, url, {"amount": "5", "type": "expense"})
            self.assertEqual((url, code, out.get("code")), (url, 403, "encrypted"))
        self.assertEqual(self.call("get", "/api/categories/")[0], 200)
        self.assertEqual(self.call("get", "/api/notifications/")[0], 200)
        self.assertEqual(self.call("get", "/api/transactions/", user=self.eve)[0], 200)

    def test_readable_entries_cannot_be_saved_by_any_code(self):
        with self.assertRaises(Locked):
            Transaction.objects.create(user=self.ana, amount=1, type="expense", category=self.food)
        with self.assertRaises(Locked):
            Category.objects.create(user=self.ana, name="x")

    def test_web_pages_say_it_is_locked(self):
        self.client.force_login(self.ana)
        for url in ("/", "/reports/", "/transactions/", "/budgets/", "/savings/", "/categories/"):
            r = self.client.get(url)
            self.assertContains(r, "Open the Espere app", msg_prefix=url)
        self.assertEqual(self.client.get("/groups/").status_code, 200)
        self.client.force_login(self.eve)
        self.assertNotContains(self.client.get("/"), "Open the Espere app")

    def test_changes_reach_another_phone(self):
        _, a = self.call("get", "items/?since=0")
        self.assertEqual((len(a["items"]), a["more"]), (4, False))
        pk = a["items"][0]["id"]
        code, out = self.call("put", f"items/{pk}/", {"key_id": KEY, "rev": 1, "blob": BLOB + "2"})
        self.assertEqual((code, out["item"]["rev"]), (200, 2))
        self.assertEqual(self.call("delete", f"items/{a['items'][1]['id']}/?key_id={KEY}")[0], 200)
        _, b = self.call("get", f"items/?since={a['seq']}")
        self.assertEqual([(i["id"], i["deleted"], i["blob"]) for i in b["items"]],
                         [(pk, False, BLOB + "2"), (a["items"][1]["id"], True, "")])
        self.assertEqual(self.call("get", f"items/?since={b['seq']}")[1]["items"], [])

    def test_an_older_copy_never_overwrites(self):
        pk = VaultItem.objects.first().pk
        self.call("put", f"items/{pk}/", {"key_id": KEY, "rev": 1, "blob": BLOB + "2"})
        code, out = self.call("put", f"items/{pk}/", {"key_id": KEY, "rev": 1, "blob": BLOB + "3"})
        self.assertEqual((code, out["code"], out["item"]["blob"]), (409, "stale", BLOB + "2"))

    def test_sending_twice_keeps_one(self):
        first = self.add(9)[1]["items"][0]
        self.assertEqual(self.add(9, blob=BLOB + "x")[1]["items"][0], first)
        self.assertEqual(VaultItem.objects.count(), 5)

    def test_long_lists_come_in_pages(self):
        for start in range(100, 900, 200):
            self.assertEqual(self.add(*range(start, start + 200))[0], 201)
        got, since, more = set(), 0, True
        while more:
            _, p = self.call("get", f"items/?since={since}")
            got |= {i["id"] for i in p["items"]}
            since, more = p["seq"], p["more"]
        self.assertEqual(len(got), 804)

    def test_other_people_cannot_reach_it(self):
        self.setup_key(user=self.eve)
        pk = VaultItem.objects.filter(user=self.ana).first().pk
        Vault.objects.filter(user=self.eve).update(active=True)
        self.assertEqual(self.call("put", f"items/{pk}/", {"key_id": KEY, "rev": 1, "blob": BLOB}, self.eve)[0], 404)
        self.assertEqual(self.call("delete", f"items/{pk}/?key_id={KEY}", user=self.eve)[0], 404)
        self.assertEqual(self.call("get", "items/", user=self.eve)[1]["items"], [])
        self.assertEqual(self.client.get("/api/vault/items/").status_code, 401)

    def test_new_recovery_code_needs_the_key(self):
        body = {"key_id": KEY, "wrapped_key": BLOB + "new"}
        self.assertEqual(self.call("put", "key/", body | {"proof": "wrong-aaaaaaaaaaaaaaaa"})[0], 403)
        self.assertEqual(self.call("get", "")[1]["wrapped_key"], BLOB)
        self.assertEqual(self.call("put", "key/", body | {"proof": PROOF})[0], 200)
        self.assertEqual(self.call("get", "")[1]["wrapped_key"], BLOB + "new")

    def test_erase_starts_over(self):
        self.assertEqual(self.call("post", "erase/", {})[0], 400)
        self.assertEqual(self.call("post", "erase/", {"confirm": "ERASE"})[0], 200)
        self.assertFalse(VaultItem.objects.exists() or Vault.objects.exists())
        self.assertEqual(self.call("get", "/api/transactions/")[0], 200)

    def test_readable_text_is_not_accepted_as_an_item(self):
        self.assertEqual(self.add(50, blob='{"amount": "5.00"}')[0], 400)

    def test_deleting_the_account_deletes_it(self):
        self.ana.delete()
        self.assertFalse(VaultItem.objects.exists() or Vault.objects.exists())

    def test_not_in_the_admin(self):
        self.assertFalse(admin.site.is_registered(VaultItem) or admin.site.is_registered(Vault))
