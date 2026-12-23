from django.contrib import admin
from .models import Category

# People's entries, budgets and savings are private: they are not in the admin on purpose.


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    """Only the built-in ones; the ones people make are theirs."""
    list_display = ["name", "icon", "color", "is_system"]
    exclude = ["user"]

    def get_queryset(self, request):
        return super().get_queryset(request).filter(is_system=True)
