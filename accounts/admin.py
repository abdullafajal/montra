from django.contrib import admin
from .models import UserProfile, EmailVerificationToken, PasswordResetToken

@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "currency", "theme", "email_reminders", "created_at")
    search_fields = ("user__username", "user__email")
    list_filter = ("currency", "theme", "email_reminders")
    exclude = ("monthly_budget", "home_layout")  # private

@admin.register(EmailVerificationToken)
class EmailVerificationTokenAdmin(admin.ModelAdmin):
    list_display = ("user", "attempt_count", "wrong_tries", "last_sent_at", "created_at")
    search_fields = ("user__username", "user__email")
    list_filter = ("attempt_count",)
    exclude = ("token",)  # whoever sees the code can open the account

@admin.register(PasswordResetToken)
class PasswordResetTokenAdmin(admin.ModelAdmin):
    list_display = ("user", "attempt_count", "wrong_tries", "last_sent_at", "created_at")
    search_fields = ("user__username", "user__email")
    list_filter = ("attempt_count",)
    exclude = ("token",)  # whoever sees the code can open the account

from .models import DeviceToken

@admin.register(DeviceToken)
class DeviceTokenAdmin(admin.ModelAdmin):
    list_display = ("user", "token", "created_at")
    search_fields = ("user__username", "user__email", "token")
