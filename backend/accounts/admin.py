from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin

from .models import User


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    list_display = ["username", "email", "display_name", "role", "is_active"]
    list_filter = ["role", "is_active", "is_superuser"]
    fieldsets = DjangoUserAdmin.fieldsets + (
        ("Investment tracker", {"fields": ("role", "display_name")}),
    )
    add_fieldsets = DjangoUserAdmin.add_fieldsets + (
        ("Investment tracker", {"fields": ("email", "role", "display_name")}),
    )
