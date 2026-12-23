"""Everything of a person that is still readable here, once, so their phone can lock it."""
import hashlib
import json

from accounts.models import UserProfile
from transactions.models import Budget, Category, SavingsGoal, Transaction


def _own_category(c):
    return {"id": c.id, "name": c.name, "icon": c.icon, "color": c.color, "type": c.type}


def _transaction(t):
    return {
        "id": t.id, "amount": str(t.amount), "type": t.type, "category_id": t.category_id,
        "date": t.date.isoformat(), "payment_method": t.payment_method, "notes": t.notes,
        "latitude": t.latitude, "longitude": t.longitude, "place": t.place,
    }


def _budget(b):
    return {
        "id": b.id, "category_id": b.category_id, "amount": str(b.amount), "month": b.month.isoformat(),
        "repeat": b.repeat, "carry_over": b.carry_over, "carried": str(b.carried),
    }


def _saving(g):
    return {
        "id": g.id, "name": g.name, "target_amount": str(g.target_amount),
        "current_amount": str(g.current_amount), "icon": g.icon, "color": g.color,
        "deadline": g.deadline.isoformat() if g.deadline else None, "is_completed": g.is_completed,
        "history": [
            {"id": h.id, "amount": str(h.amount), "notes": h.notes, "date": h.date.isoformat()}
            for h in g.history.all()
        ],
    }


def plain_export(user):
    """``stamp`` changes with any change to the rest."""
    profile = UserProfile.objects.filter(user=user).first()
    out = {
        "categories": [_own_category(c) for c in Category.objects.filter(user=user, is_system=False).order_by("pk")],
        "transactions": [_transaction(t) for t in Transaction.objects.filter(user=user).order_by("pk")],
        "budgets": [_budget(b) for b in Budget.objects.filter(user=user).order_by("pk")],
        "savings": [_saving(g) for g in
                    SavingsGoal.objects.filter(user=user).prefetch_related("history").order_by("pk")],
        "overall": str(profile.monthly_budget if profile else 0),
    }
    text = json.dumps(out, sort_keys=True)
    return out | {"stamp": hashlib.sha256(text.encode()).hexdigest()}
