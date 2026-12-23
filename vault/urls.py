from django.urls import path

from . import views

urlpatterns = [
    path("", views.StatusView.as_view(), name="vault_status"),
    path("plain/", views.PlainView.as_view(), name="vault_plain"),
    path("setup/", views.SetupView.as_view(), name="vault_setup"),
    path("activate/", views.ActivateView.as_view(), name="vault_activate"),
    path("items/", views.ItemsView.as_view(), name="vault_items"),
    path("items/<int:pk>/", views.ItemView.as_view(), name="vault_item"),
    path("key/", views.KeyView.as_view(), name="vault_key"),
    path("erase/", views.EraseView.as_view(), name="vault_erase"),
]
