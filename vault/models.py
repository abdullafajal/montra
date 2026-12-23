"""End-to-end encrypted entries.

The app encrypts entries, budgets, savings and the person's own categories on the phone. The
server keeps only the locked text and never gets the key or the recovery code, so nobody with
this database can read them. See README.md in this folder for the format.
"""
from django.contrib.auth.models import User
from django.db import models


class Vault(models.Model):
    """One person's lock. Until [active], the app is still copying the old entries over."""
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="vault")
    key_id = models.CharField(max_length=64)
    # The data key, itself locked with the recovery code that only the person has.
    wrapped_key = models.TextField()
    # SHA-256 of a value only someone with the data key can make: asked for before the lock changes.
    proof_hash = models.CharField(max_length=64)
    active = models.BooleanField(default=False)
    # Goes up with every change; a phone asks for what came after the number it has.
    seq = models.BigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Vault of user {self.user_id}"


class VaultItem(models.Model):
    """One locked thing. What kind it is, is inside the locked text."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="vault_items")
    # Made by the phone, so sending the same thing twice keeps one.
    uid = models.CharField(max_length=64)
    blob = models.TextField(blank=True)
    rev = models.PositiveIntegerField(default=1)
    seq = models.BigIntegerField()
    # Kept empty, so other phones learn that it is gone.
    deleted = models.BooleanField(default=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "uid"], name="unique_vault_item_uid")]
        indexes = [models.Index(fields=["user", "seq"])]

    def __str__(self):
        return f"Item {self.pk}"


def is_locked(user):
    """Whether this person's entries are end-to-end encrypted."""
    return Vault.objects.filter(user=user, active=True).exists()
