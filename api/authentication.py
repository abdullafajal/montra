"""
Custom token-based authentication for the Espere API.
Uses Django's built-in Token model pattern without DRF dependency.
"""
import hashlib
import hashlib
import secrets
from datetime import timedelta

from django.contrib.auth.models import User
from django.db import models
from django.utils import timezone


class APIToken(models.Model):
    """Simple token model for API authentication."""
    # SHA-256 of the token: someone with the database can't sign in with it.
    key = models.CharField(max_length=64, unique=True, db_index=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="api_tokens")
    created_at = models.DateTimeField(auto_now_add=True)
    last_used = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "api"

    def __str__(self):
        return f"Token for {self.user.username}"

    @staticmethod
    def digest(key):
        return hashlib.sha256(key.encode()).hexdigest()

    @classmethod
    def generate_token(cls, user):
        """Create a new token for the given user. Only this once, ``key`` is the token itself."""
        key = secrets.token_hex(32)
        token = cls.objects.create(user=user, key=cls.digest(key))
        token.key = key
        return token

    @classmethod
    def get_user_from_token(cls, key):
        """Return the user for a valid token, or None."""
        try:
            token = cls.objects.select_related("user").get(key=cls.digest(key))
            token.last_used = timezone.now()
            token.save(update_fields=["last_used"])
            return token.user
        except cls.DoesNotExist:
            return None
