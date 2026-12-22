"""Blocking and reporting people in Friends and Split."""
import json
from decimal import Decimal

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase

from accounts.models import Notification
from api.authentication import APIToken
from split_expense.models import (
    Block, Expense, FriendRequest, Friendship, Group, GroupInvitation, GroupMember, Report,
)
from split_expense.safety import REPORTS_PER_DAY, UNREACHABLE
from split_expense.services import create_expense, delete_expense


class SafetyTestCase(TestCase):
    def setUp(self):
        self.ana, self.bob, self.cat = (
            User.objects.create_user(n, f"{n}@example.com", "pw") for n in ("ana", "bob", "cat"))

    def call(self, user, method, path, body=None):
        token = APIToken.generate_token(user)
        return getattr(self.client, method)(
            f"/api/split/{path}", data=json.dumps(body or {}) if method != "get" else None,
            content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {getattr(token, 'key', token)}")

    def block(self, who, other):
        r = self.call(who, "post", "blocks/", {"user_id": other.id})
        self.assertEqual(r.status_code, 200, r.content)

    def group(self, *members, owner=None, name="Trip"):
        g = Group.objects.create(name=name, created_by=owner or members[0])
        for u in members:
            GroupMember.objects.create(group=g, user=u, is_accepted=True)
        return g

    def balances(self, group):
        return {m.user.username: m.net_balance for m in GroupMember.objects.filter(group=group)}


class BlockTests(SafetyTestCase):
    def test_block_list_and_unblock(self):
        self.block(self.ana, self.bob)
        self.block(self.ana, self.bob)  # twice is fine
        r = self.call(self.ana, "get", "blocks/").json()["blocked"]
        self.assertEqual([p["username"] for p in r], ["bob"])
        self.assertEqual(self.call(self.bob, "get", "blocks/").json()["blocked"], [])
        # Bob can't lift Ana's block.
        self.call(self.bob, "delete", f"blocks/{self.ana.id}/")
        self.assertTrue(Block.objects.exists())
        self.assertEqual(self.call(self.ana, "delete", f"blocks/{self.bob.id}/").status_code, 200)
        self.assertFalse(Block.objects.exists())
        self.assertEqual(self.call(self.bob, "post", "friends/", {"email": "ana"}).status_code, 201)

    def test_bad_targets(self):
        self.assertEqual(self.call(self.ana, "post", "blocks/", {"user_id": self.ana.id}).status_code, 400)
        for bad in (9999, None, "x", [1]):
            self.assertEqual(self.call(self.ana, "post", "blocks/", {"user_id": bad}).status_code, 404)
        self.assertEqual(self.client.get("/api/split/blocks/").status_code, 401)

    def test_ends_friendship_and_requests(self):
        for a, b in ((self.ana, self.bob), (self.bob, self.ana), (self.ana, self.cat)):
            Friendship.objects.create(user=a, friend=b)
        FriendRequest.objects.create(sender=self.bob, receiver=self.ana)
        self.block(self.ana, self.bob)
        self.assertEqual(list(Friendship.objects.values_list("friend__username", flat=True)), ["cat"])
        self.assertFalse(FriendRequest.objects.exists())

    def test_no_friend_requests_either_way(self):
        self.block(self.ana, self.bob)
        r = self.call(self.bob, "post", "friends/", {"email": "ana@example.com"})
        self.assertEqual((r.status_code, r.json()["error"]), (400, UNREACHABLE))  # never says "blocked"
        r = self.call(self.ana, "post", "friends/", {"email": "bob"})
        self.assertIn("Unblock", r.json()["error"])
        self.assertFalse(FriendRequest.objects.exists())
        self.assertFalse(Notification.objects.exists())

    def test_not_in_search(self):
        self.block(self.ana, self.bob)
        self.assertEqual(self.call(self.bob, "get", "users/search/?q=ana").json()["users"], [])
        self.assertEqual(self.call(self.ana, "get", "users/search/?q=bob").json()["users"], [])
        self.assertEqual(len(self.call(self.cat, "get", "users/search/?q=ana").json()["users"]), 1)

    def test_no_group_invites(self):
        g = self.group(self.bob)
        self.block(self.ana, self.bob)
        for body in ({"identifier": "ana"}, {"identifier": "ana@example.com"}, {"user_ids": [self.ana.id]}):
            r = self.call(self.bob, "post", f"groups/{g.id}/members/", body)
            self.assertEqual((r.status_code, r.json()["error"]), (400, UNREACHABLE))
        r = self.call(self.bob, "post", "groups/", {"name": "New", "members": ["ana", self.ana.id, self.cat.id]})
        self.assertEqual(r.status_code, 201)
        self.assertFalse(GroupMember.objects.filter(user=self.ana).exists())
        self.assertTrue(GroupMember.objects.filter(user=self.cat).exists())
        self.assertFalse(Notification.objects.filter(user=self.ana).exists())

    def test_waiting_invites_go_away(self):
        mine, bobs, cats = self.group(self.ana), self.group(self.bob), self.group(self.cat, self.bob)
        GroupMember.objects.create(group=mine, user=self.bob, is_accepted=False)
        GroupMember.objects.create(group=bobs, user=self.ana, is_accepted=False)
        GroupMember.objects.create(group=cats, user=self.ana, is_accepted=False, invited_by=self.cat)
        self.block(self.ana, self.bob)
        self.assertFalse(GroupMember.objects.filter(group=mine, user=self.bob).exists())
        left = self.call(self.ana, "get", "invitations/").json()["invitations"]
        self.assertEqual([(i["group_id"], i["invited_by"]) for i in left], [(cats.id, "cat")])

    def test_invite_with_money_is_hidden_not_deleted(self):
        g = self.group(self.bob, self.cat)
        GroupMember.objects.create(group=g, user=self.ana, is_accepted=False, invited_by=self.bob)
        create_expense(g, self.bob, 300, "Taxi", "equal")
        before = self.balances(g)
        self.block(self.ana, self.bob)
        self.assertEqual(self.balances(g), before)
        self.assertEqual(self.call(self.ana, "get", "invitations/").json()["invitations"], [])
        self.assertEqual(self.call(self.ana, "get", "groups/").json()["groups"], [])
        r = self.call(self.bob, "post", f"groups/{g.id}/invites/resend/", {"user_id": self.ana.id})
        self.assertEqual(r.status_code, 403)
        # Someone else may still invite her to it.
        r = self.call(self.cat, "post", f"groups/{g.id}/invites/resend/", {"user_id": self.ana.id})
        self.assertEqual(r.status_code, 200)
        left = self.call(self.ana, "get", "invitations/").json()["invitations"]
        self.assertEqual(left[0]["invited_by"], "cat")

    def test_invite_links(self):
        g = self.group(self.bob)
        self.block(self.ana, self.bob)
        r = self.call(self.ana, "post", f"invite/{g.invite_token}/", {"ref": "bob"})
        self.assertEqual(r.status_code, 403)
        mail_invite = GroupInvitation.objects.create(group=g, email="ana@example.com", invited_by=self.bob)
        self.assertEqual(self.call(self.ana, "post", f"invite/{mail_invite.token}/").status_code, 403)
        r = self.call(self.bob, "post", f"groups/{g.id}/invites/resend/", {"email": "ana@example.com"})
        self.assertEqual((r.status_code, len(mail.outbox)), (403, 0))
        r = self.call(self.cat, "post", f"invite/{g.invite_token}/", {"ref": "bob"})
        self.assertEqual(r.status_code, 200)

    def test_no_reminders(self):
        g = self.group(self.ana, self.bob, self.cat)
        create_expense(g, self.bob, 300, "Taxi", "equal")
        Notification.objects.all().delete()
        self.block(self.ana, self.bob)
        for sender, to in ((self.bob, self.ana), (self.ana, self.bob)):
            r = self.call(sender, "post", f"groups/{g.id}/remind/", {"user_id": to.id, "amount": "100"})
            self.assertEqual(r.status_code, 403)
        self.client.force_login(self.bob)  # the web pages too
        self.client.post(f"/groups/{g.id}/remind/", {"user_id": self.ana.id, "amount_owed": "100"})
        self.assertFalse(Notification.objects.exists())
        self.assertEqual(len(mail.outbox), 0)
        r = self.call(self.bob, "post", f"groups/{g.id}/remind/", {"user_id": self.cat.id, "amount": "100"})
        self.assertEqual(r.status_code, 200)

    def test_web_pages_still_open(self):
        self.block(self.ana, self.bob)
        self.client.force_login(self.ana)
        for path in ("/groups/", "/groups/invitations/", "/groups/friends/"):
            self.assertEqual(self.client.get(path).status_code, 200, path)

    def test_balances_stay_correct(self):
        g = self.group(self.ana, self.bob, self.cat)
        hotel = create_expense(g, self.ana, 3000, "Hotel", "equal")
        create_expense(g, self.bob, 600, "Taxi", "equal")
        before = self.balances(g)
        self.assertEqual(before, {"ana": 1800, "bob": -600, "cat": -1200})
        self.block(self.ana, self.bob)
        self.assertEqual(self.balances(g), before)

        detail = self.call(self.ana, "get", f"groups/{g.id}/").json()["group"]
        self.assertEqual({m["username"]: m["is_blocked"] for m in detail["members"]},
                         {"ana": False, "bob": True, "cat": False})
        self.assertEqual({d["from_user"]: d["amount"] for d in detail["simplified_debts"]},
                         {"bob": "600.00", "cat": "1200.00"})
        theirs = self.call(self.bob, "get", f"groups/{g.id}/").json()["group"]
        self.assertFalse(any(m["is_blocked"] for m in theirs["members"]))  # not told

        # The group keeps working: new expense, payment, deleted expense.
        create_expense(g, self.cat, 300, "Lunch", "equal")
        r = self.call(self.bob, "post", f"groups/{g.id}/settle/", {"paid_to_id": self.ana.id, "amount": "700"})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(self.balances(g), {"ana": 1000, "bob": 0, "cat": -1000})
        delete_expense(Expense.objects.get(id=hotel.id))
        self.assertEqual(sum(self.balances(g).values()), Decimal("0"))
        self.call(self.ana, "delete", f"blocks/{self.bob.id}/")
        self.assertEqual(self.balances(g), {"ana": -1000, "bob": 1000, "cat": 0})


class ReportTests(SafetyTestCase):
    def report(self, **body):
        return self.call(self.ana, "post", "reports/", {"user_id": self.bob.id, "reason": "spam", **body})

    def test_saved_with_reason_note_and_group(self):
        g = self.group(self.ana, self.bob)
        r = self.report(reason="harassment", note="  Rude notes ", group_id=g.id)
        self.assertEqual(r.status_code, 201)
        saved = Report.objects.get()
        self.assertEqual((saved.reporter, saved.reported, saved.reason, saved.note, saved.group, saved.status),
                         (self.ana, self.bob, "harassment", "Rude notes", g, "open"))
        self.assertFalse(Block.objects.exists())
        self.assertFalse(Notification.objects.filter(user=self.bob).exists())  # not told

    def test_note_is_optional_and_a_foreign_group_is_left_out(self):
        r = self.report(group_id=self.group(self.cat, self.bob).id)
        self.assertEqual(r.status_code, 201)
        self.assertEqual((Report.objects.get().note, Report.objects.get().group), ("", None))

    def test_can_block_at_the_same_time(self):
        self.assertEqual(self.report(block=True).status_code, 201)
        self.assertTrue(Block.objects.filter(blocker=self.ana, blocked=self.bob).exists())

    def test_refused(self):
        for body in ({"reason": "nope"}, {"reason": None}, {"reason": ["spam"]}, {"note": "x" * 501},
                     {"user_id": self.ana.id}):
            self.assertEqual(self.report(**body).status_code, 400, body)
        self.assertEqual(self.report(user_id=9999).status_code, 404)
        self.assertFalse(Report.objects.exists())

    def test_daily_limit(self):
        Report.objects.bulk_create(
            Report(reporter=self.ana, reported=self.bob, reason="spam") for _ in range(REPORTS_PER_DAY))
        self.assertEqual(self.report().status_code, 400)

    def test_admin_shows_it_and_status_can_change(self):
        self.report(reason="scam", note="Asked for my UPI PIN")
        self.client.force_login(User.objects.create_superuser("boss", "boss@example.com", "pw"))
        url = "/backend/admin/split_expense/report/"
        page = self.client.get(url)
        self.assertContains(page, "Asked for my UPI PIN")
        self.assertContains(page, "Scam or fraud")
        r = Report.objects.get()
        self.assertEqual(self.client.get(f"{url}{r.id}/change/").status_code, 200)
        self.client.post(f"{url}{r.id}/change/", {"status": "actioned", "note": "changed"})
        r.refresh_from_db()
        self.assertEqual((r.status, r.note), ("actioned", "Asked for my UPI PIN"))
        self.assertEqual(self.client.get("/backend/admin/split_expense/block/").status_code, 200)
