from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin

from .models import Family, User


@admin.register(Family)
class FamilyAdmin(admin.ModelAdmin):
    list_display = ["name", "member_count", "is_active", "created_at"]
    list_filter = ["is_active"]
    search_fields = ["name"]

    @admin.display(description="members")
    def member_count(self, family):
        return family.members.count()


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    list_display = ["username", "email", "display_name", "role", "family", "is_active"]
    list_filter = ["role", "family", "is_active", "is_superuser"]
    list_select_related = ["family"]
    fieldsets = DjangoUserAdmin.fieldsets + (
        ("Investment tracker", {"fields": ("role", "display_name", "family")}),
    )
    add_fieldsets = DjangoUserAdmin.add_fieldsets + (
        ("Investment tracker", {"fields": ("email", "role", "display_name", "family")}),
    )
