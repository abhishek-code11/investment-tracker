from rest_framework.permissions import BasePermission


class IsAdminRole(BasePermission):
    """Server-side gate for every admin-only endpoint.

    Frontend route guards are UX; this is the security boundary.
    """

    message = "Administrator access is required."

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.is_admin)
