from rest_framework.permissions import BasePermission


class IsAdminRole(BasePermission):
    """Server-side gate for endpoints that administer *someone*.

    Passes a super admin and a family admin who has a family. What each of them
    may then see is decided by the queryset, not here - this only keeps ordinary
    members out.

    Frontend route guards are UX; this is the security boundary.
    """

    message = "Administrator access is required."

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.is_admin)


class IsSuperAdmin(BasePermission):
    """For things that cross families: creating them, listing them all."""

    message = "Super administrator access is required."

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.is_super_admin)
