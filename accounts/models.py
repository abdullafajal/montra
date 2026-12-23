"""Accounts models — UserProfile for preferences."""
import secrets
import uuid
from datetime import timedelta

from django.db import models
from django.contrib.auth.models import User
from core.locked import LockedCharField, LockedDecimalField, LockedTextField
from django.utils import timezone


class UserProfile(models.Model):
    CURRENCY_CHOICES = [
        ("USD", "US Dollar ($)"),
        ("EUR", "Euro (€)"),
        ("GBP", "British Pound (£)"),
        ("INR", "Indian Rupee (₹)"),
        ("JPY", "Japanese Yen (¥)"),
        ("CAD", "Canadian Dollar (C$)"),
        ("AUD", "Australian Dollar (A$)"),
        ("PKR", "Pakistani Rupee (Rs)"),
    ]

    THEME_CHOICES = [
        ("light", "Light"),
        ("dark", "Dark"),
    ]

    CURRENCY_SYMBOLS = {
        "USD": "$",
        "EUR": "€",
        "GBP": "£",
        "INR": "₹",
        "JPY": "¥",
        "CAD": "C$",
        "AUD": "A$",
        "PKR": "Rs",
    }

    user = models.OneToOneField(User, on_delete=models.CASCADE)
    avatar = models.ImageField(upload_to="avatars/", null=True, blank=True)
    currency = models.CharField(max_length=3, choices=CURRENCY_CHOICES, default="INR")
    theme = models.CharField(max_length=5, choices=THEME_CHOICES, default="light")
    email_reminders = models.BooleanField(default=True, help_text="Receive daily reminders to log expenses.")
    # One spending limit for the whole month (0 = none; then the category budgets add up).
    monthly_budget = LockedDecimalField(max_digits=12, decimal_places=2, default=0)
    # The app's Home layout (tiles, cards, top card, lock), as the app saves it. Kept so a
    # reinstall or a new phone shows the same Home. The app owns the format. Stored as JSON text
    # (not JSONField) so it works on SQLite builds without the JSON1 extension.
    home_layout = models.TextField(blank=True, default="")
    home_layout_updated = models.DateTimeField(null=True, blank=True)
    # Set when the person asks to delete their account. Everything is deleted 30 days later
    # (accounts.deletion.purge_due); signing in before then cancels it.
    delete_requested_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def get_currency_symbol(self):
        return self.CURRENCY_SYMBOLS.get(self.currency, "₹")

    def __str__(self):
        return f"{self.user.username}'s Profile"


def generate_otp():
    return str(secrets.randbelow(900000) + 100000)


class OneTimeCode(models.Model):
    """A code emailed to someone. It stops working after [MAX_WRONG_TRIES] wrong tries or
    [LIFETIME], and only a few can be asked for in a day, so it can't be guessed."""
    MAX_ATTEMPTS = 5  # codes sent before the wait below
    COOLDOWN_HOURS = 24
    MAX_WRONG_TRIES = 5
    LIFETIME = timedelta(minutes=30)

    # A web link carries a uuid here instead of the 6 digits.
    token = models.CharField(max_length=36, default=generate_otp)
    attempt_count = models.PositiveIntegerField(default=1)
    wrong_tries = models.PositiveSmallIntegerField(default=0)
    last_sent_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True

    @classmethod
    def issue(cls, user):
        """A fresh code for [user]; the old one stops working. None when too many were sent."""
        code = cls.objects.filter(user=user).first()
        if code is None:
            return cls.objects.create(user=user)
        if not code.can_resend():
            return None
        code.renew(generate_otp())
        return code

    def renew(self, token):
        """Puts a new token in place and counts it. Check [can_resend] first."""
        if self.attempt_count >= self.MAX_ATTEMPTS:
            self.attempt_count = 0
        self.token = str(token)
        self.attempt_count += 1
        self.wrong_tries = 0
        self.save()

    @classmethod
    def check_code(cls, email, token):
        """The code when [token] is right and still works, else None. Wrong tries are counted."""
        code = cls.objects.filter(user__email__iexact=email).select_related("user").first()
        if code is None or not code.usable:
            return None
        # Counted before comparing, in the database, so many tries at once don't slip through.
        counted = cls.objects.filter(pk=code.pk, token=code.token, wrong_tries__lt=cls.MAX_WRONG_TRIES).update(
            wrong_tries=models.F("wrong_tries") + 1)
        if not counted or not secrets.compare_digest(code.token.encode(), str(token).encode()):
            return None
        cls.objects.filter(pk=code.pk).update(wrong_tries=models.F("wrong_tries") - 1)
        return code

    @property
    def usable(self):
        return self.wrong_tries < self.MAX_WRONG_TRIES and timezone.now() < self.last_sent_at + self.LIFETIME

    def can_resend(self):
        """Check if resend is allowed (few sent so far, or the 24h wait has passed)."""
        if self.attempt_count < self.MAX_ATTEMPTS:
            return True
        return timezone.now() >= self.last_sent_at + timedelta(hours=self.COOLDOWN_HOURS)

    def get_cooldown_remaining(self):
        """Return human-readable time remaining for cooldown."""
        if self.attempt_count < self.MAX_ATTEMPTS:
            return None
        remaining = self.last_sent_at + timedelta(hours=self.COOLDOWN_HOURS) - timezone.now()
        if remaining.total_seconds() <= 0:
            return None
        hours = int(remaining.total_seconds() // 3600)
        minutes = int((remaining.total_seconds() % 3600) // 60)
        if hours > 0:
            return f"{hours}h {minutes}m"
        return f"{minutes}m"


class EmailVerificationToken(OneTimeCode):
    """One-time token for verifying a user's email address."""
    LIFETIME = timedelta(hours=24)

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="verification_token")

    def __str__(self):
        return f"Verification token for {self.user.username}"


class PasswordResetToken(OneTimeCode):
    """One-time token for resetting a user's password."""
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="password_reset_token")

    def __str__(self):
        return f"Password reset token for {self.user.username}"


class DeviceToken(models.Model):
    """Stores Firebase Cloud Messaging (FCM) tokens for push notifications."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="device_tokens")
    token = models.CharField(max_length=255, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Device token for {self.user.username}"


class Notification(models.Model):
    # Notifications older than this are removed (see prune()).
    KEEP_DAYS = 90

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="notifications")
    title = LockedCharField(max_length=255)
    message = LockedTextField()
    data = models.JSONField(default=dict, blank=True)
    is_read = models.BooleanField(default=False)
    # Set by the app for notifications it made itself (daily reminders, budget alerts),
    # so saving the same one twice keeps one copy.
    client_ref = models.CharField(max_length=64, blank=True, null=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=["user", "client_ref"], name="unique_notification_client_ref"),
        ]

    @classmethod
    def prune(cls, user=None):
        """Deletes notifications older than KEEP_DAYS (for one user, or everyone)."""
        qs = cls.objects.filter(created_at__lt=timezone.now() - timedelta(days=cls.KEEP_DAYS))
        if user is not None:
            qs = qs.filter(user=user)
        return qs.delete()[0]

    def __str__(self):
        return f"Notification for {self.user.username}: {self.title}"
