"""Blocking and reporting people.

While one of two people has blocked the other, neither can send the other a friend request, a
group invite or a reminder, and they don't find each other in search. Money is never touched:
groups they already share stay as they are, with the same balances, expenses and payments.
The blocked person is never told; they get [UNREACHABLE].
"""
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import (
    Block, Expense, ExpenseSplit, FriendRequest, Friendship, GroupMember, Report,
)

UNREACHABLE = "This person can't be reached right now."
REPORTS_PER_DAY = 20


def is_blocked_between(a, b):
    """Whether either of them has blocked the other."""
    if a is None or b is None:
        return False
    return Block.objects.filter(Q(blocker=a, blocked=b) | Q(blocker=b, blocked=a)).exists()


def blocked_ids(user):
    """Ids of everyone [user] blocked or was blocked by."""
    pairs = Block.objects.filter(Q(blocker=user) | Q(blocked=user)).values_list("blocker_id", "blocked_id")
    return {i for pair in pairs for i in pair} - {user.id}


def contact_error(sender, receiver):
    """Why [sender] can't contact [receiver], or None when they can."""
    if Block.objects.filter(blocker=sender, blocked=receiver).exists():
        return f"You blocked {receiver.username}. Unblock them first."
    if Block.objects.filter(blocker=receiver, blocked=sender).exists():
        return UNREACHABLE
    return None


def befriend(a, b):
    """Makes them friends, unless one has blocked the other."""
    if is_blocked_between(a, b):
        return
    Friendship.objects.get_or_create(user=a, friend=b)
    Friendship.objects.get_or_create(user=b, friend=a)


def inviter_id(membership):
    """Who invited this member (older invites don't say: then the group's creator)."""
    return membership.invited_by_id or membership.group.created_by_id


def visible_invites(user):
    """Group invites waiting for [user], without the ones from people behind a block."""
    hidden = blocked_ids(user)
    waiting = GroupMember.objects.filter(user=user, is_accepted=False).select_related(
        "group", "group__created_by", "invited_by")
    return [m for m in waiting if inviter_id(m) not in hidden]


def _drop_invites(inviter, invited):
    for m in GroupMember.objects.filter(user=invited, is_accepted=False).select_related("group"):
        if inviter_id(m) != inviter.id:
            continue
        # Expenses are split with invited people too. Someone already in the group's sums stays
        # in them (the invite is only hidden), so nobody's balance changes.
        counted = (
            m.total_paid or m.total_owed or m.net_balance
            or ExpenseSplit.objects.filter(expense__group=m.group, user=invited).exists()
            or Expense.objects.filter(group=m.group, paid_by=invited).exists()
        )
        if not counted:
            m.delete()


@transaction.atomic
def block_user(blocker, other):
    if blocker == other:
        raise ValidationError("You cannot block yourself.")
    block, _ = Block.objects.get_or_create(blocker=blocker, blocked=other)
    Friendship.objects.filter(Q(user=blocker, friend=other) | Q(user=other, friend=blocker)).delete()
    FriendRequest.objects.filter(Q(sender=blocker, receiver=other) | Q(sender=other, receiver=blocker)).delete()
    _drop_invites(other, blocker)
    _drop_invites(blocker, other)
    return block


def unblock_user(blocker, other_id):
    """Lifts the block. They are not friends again until someone asks."""
    return Block.objects.filter(blocker=blocker, blocked_id=other_id).delete()[0] > 0


def report_user(reporter, other, reason, note="", group=None):
    if reporter == other:
        raise ValidationError("You cannot report yourself.")
    if str(reason) not in dict(Report.REASONS):
        raise ValidationError("Choose a reason.")
    note = str(note or "").strip()
    if len(note) > Report.NOTE_LIMIT:
        raise ValidationError(f"Keep the note under {Report.NOTE_LIMIT} characters.")
    since = timezone.now() - timedelta(days=1)
    if Report.objects.filter(reporter=reporter, created_at__gte=since).count() >= REPORTS_PER_DAY:
        raise ValidationError("You have sent many reports today. Please try again tomorrow.")
    return Report.objects.create(reporter=reporter, reported=other, reason=reason, note=note, group=group)
