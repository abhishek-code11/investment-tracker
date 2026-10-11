from django.contrib.auth import login, logout, update_session_auth_hash
from django.middleware.csrf import get_token
from django.views.decorators.csrf import ensure_csrf_cookie
from django.utils.decorators import method_decorator
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from django.db.models import Count, Q

from config.params import int_param

from .models import Family, User
from .permissions import IsAdminRole, IsSuperAdmin
from .scoping import visible_families, visible_users
from .serializers import (
    FamilySerializer,
    LoginSerializer,
    PasswordChangeSerializer,
    PasswordResetSerializer,
    UserCreateSerializer,
    UserSerializer,
    UserUpdateSerializer,
)


@method_decorator(ensure_csrf_cookie, name="get")
class CsrfView(APIView):
    """The SPA calls this once on boot to obtain the CSRF cookie/token."""

    permission_classes = [AllowAny]

    def get(self, request):
        return Response({"csrf_token": get_token(request)})


class LoginView(APIView):
    permission_classes = [AllowAny]
    throttle_scope = "login"

    def post(self, request):
        serializer = LoginSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data["user"]
        login(request, user)  # rotates the session key, defeating session fixation
        return Response(UserSerializer(user).data)


class LogoutView(APIView):
    def post(self, request):
        logout(request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    def get(self, request):
        return Response(UserSerializer(request.user).data)


class PasswordChangeView(APIView):
    throttle_scope = "login"

    def post(self, request):
        serializer = PasswordChangeSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        request.user.set_password(serializer.validated_data["new_password"])
        request.user.save(update_fields=["password"])
        update_session_auth_hash(request, request.user)  # keep the caller signed in
        return Response(status=status.HTTP_204_NO_CONTENT)


class UserViewSet(viewsets.ModelViewSet):
    """Admin user management, scoped to what the caller administers.

    A family admin sees and edits only their own family; a super admin sees
    every account and may filter by `?family=`. Because that scope is the
    queryset, a family admin reaching for an id outside their family gets a
    404 - the same no-existence-leak rule the investment routes follow.

    An account that owns investments is never deleted - financial history must
    survive, so deactivation is the off switch there. An account with no
    holdings (a typo, a duplicate, someone who never used it) can be removed.
    """

    permission_classes = [IsAdminRole]
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    throttle_scope = "write"

    def get_queryset(self):
        params = self.request.query_params
        queryset = visible_users(self.request.user, int_param(params, "family"))

        # Applied after the scoping helper, so searching can only ever narrow
        # what the caller was already allowed to see - never reach past it.
        search = (params.get("search") or "").strip()
        if search:
            queryset = queryset.filter(
                Q(username__icontains=search)
                | Q(display_name__icontains=search)
                | Q(email__icontains=search)
                | Q(first_name__icontains=search)
                | Q(last_name__icontains=search)
                | Q(family__name__icontains=search)
            )
        return queryset

    def get_serializer_class(self):
        if self.action == "create":
            return UserCreateSerializer
        if self.action == "partial_update":
            return UserUpdateSerializer
        return UserSerializer

    @action(detail=True, methods=["post"], url_path="reset-password")
    def reset_password(self, request, pk=None):
        user = self.get_object()
        # A super admin who happens to live inside a family is still inside a
        # family admin's queryset, and setting their password would be a way to
        # sign in as them. Editing their role is already refused in
        # `check_assignment`; this is the same rule for the credential itself.
        if user.is_super_admin and not request.user.is_super_admin:
            raise ValidationError(
                {"detail": "Only a super admin can reset a super administrator's password."}
            )
        serializer = PasswordResetSerializer(data=request.data, context={"target_user": user})
        serializer.is_valid(raise_exception=True)
        user.set_password(serializer.validated_data["new_password"])
        user.save(update_fields=["password"])
        return Response(status=status.HTTP_204_NO_CONTENT)

    def destroy(self, request, *args, **kwargs):
        """Only an account with no holdings can be removed.

        Scope is the queryset, so an id in another family is a 404. The other
        refusals mirror `check_assignment` and `reset_password`.
        """
        user = self.get_object()
        if user.pk == request.user.pk:
            raise ValidationError({"detail": "You cannot delete your own account."})
        if user.is_super_admin and not request.user.is_super_admin:
            raise ValidationError(
                {"detail": "Only a super admin can delete a super administrator."}
            )
        holdings = user.investments.count()
        if holdings:
            raise ValidationError(
                {
                    "detail": (
                        "This account still owns %d investment%s. Remove them from Delete "
                        "data first, or disable the account instead."
                    )
                    % (holdings, "" if holdings == 1 else "s")
                }
            )
        user.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class FamilyViewSet(viewsets.ModelViewSet):
    """Households.

    Creating, renaming and retiring a family crosses tenancy, so it is super
    admin only. A family admin may read their own family so the UI can name it,
    which is why the read scope is a queryset rather than a blanket gate.
    """

    permission_classes = [IsAdminRole]
    serializer_class = FamilySerializer
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    throttle_scope = "write"

    def get_queryset(self):
        # Ordered explicitly: the Count() annotation groups, which is enough to
        # make DRF treat the default Meta ordering as absent and warn on paging.
        return (
            visible_families(self.request.user)
            .annotate(member_count=Count("members"))
            .order_by("name")
        )

    def get_permissions(self):
        if self.action in {"list", "retrieve"}:
            return [IsAdminRole()]
        return [IsSuperAdmin()]

    def destroy(self, request, *args, **kwargs):
        """Only an empty family can be removed.

        Members carry investments, so deleting a populated family would either
        orphan financial history or cascade it away. Move the members out first
        - or deactivate the family, which is the reversible option.
        """
        family = self.get_object()
        members = family.members.count()
        if members:
            raise ValidationError(
                {
                    "detail": (
                        "This family still has %d member%s. Move them to another family "
                        "first, or deactivate the family instead."
                    )
                    % (members, "" if members == 1 else "s")
                }
            )
        family.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
