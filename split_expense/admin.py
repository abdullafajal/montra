from django.contrib import admin
from .models import Group, GroupMember, Expense, ExpenseSplit, Settlement, GroupInvitation, Block, Report

@admin.register(Group)
class GroupAdmin(admin.ModelAdmin):
    list_display = ("name", "created_by", "created_at")
    search_fields = ("name",)
    list_filter = ("created_at",)
    readonly_fields = ("created_at",)

@admin.register(GroupMember)
class GroupMemberAdmin(admin.ModelAdmin):
    list_display = ("group", "user", "net_balance", 'reminders_sent_today', 'last_reminded_at')
    search_fields = ("group__name", "user__username")
    list_filter = ("net_balance",)
    readonly_fields = ("joined_at",)

@admin.register(Expense)
class ExpenseAdmin(admin.ModelAdmin):
    list_display = ("description", "amount", "paid_by", "date")
    search_fields = ("description",)
    list_filter = ("date",)
    readonly_fields = ("created_at",)

@admin.register(ExpenseSplit)
class ExpenseSplitAdmin(admin.ModelAdmin):
    list_display = ("expense", "user", "amount_owed")
    search_fields = ("expense__description", "user__username")
    list_filter = ("expense__date",)

@admin.register(Settlement)
class SettlementAdmin(admin.ModelAdmin):
    list_display = ("group", "paid_by", "paid_to", "amount", "date")
    search_fields = ("group__name", "paid_by__username", "paid_to__username")
    list_filter = ("date",)
    readonly_fields = ("created_at",)

@admin.register(GroupInvitation)
class GroupInvitationAdmin(admin.ModelAdmin):
    list_display = ("group", "email", "invited_by", "created_at")
    search_fields = ("group__name", "email", "invited_by__username")
    list_filter = ("created_at",)
    readonly_fields = ("token", "created_at")

@admin.register(Report)
class ReportAdmin(admin.ModelAdmin):
    """People reported from the app. Set the status once you have dealt with one."""
    list_display = ("created_at", "reported", "reason", "short_note", "reporter", "group", "status")
    list_display_links = ("created_at", "reported")
    list_editable = ("status",)
    list_filter = ("status", "reason", "created_at")
    search_fields = ("reported__username", "reported__email", "reporter__username", "reporter__email", "note")
    list_select_related = ("reported", "reporter", "group")
    # What was reported stays as it was sent; only the status changes.
    readonly_fields = ("reporter", "reported", "group", "reason", "note", "created_at")

    @admin.display(description="Note")
    def short_note(self, obj):
        return obj.note[:80] + ("…" if len(obj.note) > 80 else "")

    def has_add_permission(self, request):
        return False

@admin.register(Block)
class BlockAdmin(admin.ModelAdmin):
    list_display = ("blocker", "blocked", "created_at")
    search_fields = ("blocker__username", "blocked__username")
    list_select_related = ("blocker", "blocked")
    raw_id_fields = ("blocker", "blocked")
    readonly_fields = ("created_at",)

# admin.site.register(Group, GroupAdmin)
# admin.site.register(GroupMember, GroupMemberAdmin)
# admin.site.register(Expense, ExpenseAdmin)
# admin.site.register(ExpenseSplit, ExpenseSplitAdmin)
# admin.site.register(Settlement, SettlementAdmin)
# admin.site.register(GroupInvitation, GroupInvitationAdmin)