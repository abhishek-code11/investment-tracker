from django.contrib.auth import authenticate, password_validation
from rest_framework import serializers

from .models import Family, Role, User


ADMIN_ROLES = {Role.SUPER_ADMIN, Role.FAMILY_ADMIN}


class FamilySerializer(serializers.ModelSerializer):
    """A household, with a count so the list is useful on its own."""

    member_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Family
        fields = ["id", "name", "notes", "is_active", "created_at", "member_count"]
        read_only_fields = ["id", "created_at", "member_count"]

    def validate_name(self, value):
        value = " ".join(value.split())
        if not value:
            raise serializers.ValidationError("Give the family a name.")
        clash = Family.objects.filter(name__iexact=value)
        if self.instance:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError("A family with this name already exists.")
        return value


def check_assignment(actor, role, family, instance=None):
    """Whether `actor` may put a user in `family` with `role`.

    A family admin administers one household and must not be able to promote
    anyone (including themselves) out of it, so every widening move is refused
    here rather than in the view. Returns nothing; raises ValidationError.
    """
    if actor.is_super_admin:
        if role in ADMIN_ROLES and role == Role.FAMILY_ADMIN and family is None:
            raise serializers.ValidationError(
                {"family": "A family admin needs a family to administer."}
            )
        return

    own_family_id = actor.administers_family_id

    if role == Role.SUPER_ADMIN:
        raise serializers.ValidationError(
            {"role": "Only a super admin can grant super administrator access."}
        )
    if family is not None and family.pk != own_family_id:
        raise serializers.ValidationError(
            {"family": "You can only manage members of your own family."}
        )
    if family is None and instance is None:
        # Creating: default to the actor's family rather than refusing.
        return
    if instance is not None and instance.family_id != own_family_id:
        raise serializers.ValidationError(
            {"family": "You can only manage members of your own family."}
        )


class UserSerializer(serializers.ModelSerializer):
    """Read shape for a user. Never exposes password material or internals."""

    is_admin = serializers.BooleanField(read_only=True)
    is_super_admin = serializers.BooleanField(read_only=True)
    is_family_admin = serializers.BooleanField(read_only=True)
    family_name = serializers.CharField(source="family.name", read_only=True, default=None)

    class Meta:
        model = User
        fields = [
            "id",
            "username",
            "email",
            "first_name",
            "last_name",
            "display_name",
            "role",
            "family",
            "family_name",
            "is_admin",
            "is_super_admin",
            "is_family_admin",
            "is_active",
            "date_joined",
            "last_login",
        ]
        read_only_fields = [
            "id",
            "date_joined",
            "last_login",
            "is_admin",
            "is_super_admin",
            "is_family_admin",
            "family_name",
        ]


class UserCreateSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, style={"input_type": "password"})

    class Meta:
        model = User
        fields = [
            "id",
            "username",
            "email",
            "first_name",
            "last_name",
            "display_name",
            "role",
            "family",
            "is_active",
            "password",
        ]

    def validate_password(self, value):
        password_validation.validate_password(value)
        return value

    def validate_email(self, value):
        value = value.strip().lower()
        if User.objects.filter(email=value).exists():
            raise serializers.ValidationError("An account with this email already exists.")
        return value

    def validate(self, attrs):
        actor = self.context["request"].user
        role = attrs.get("role", Role.MEMBER)
        family = attrs.get("family")

        # A family admin creating an account may only ever fill their own
        # household, so an omitted family means theirs rather than "none".
        if family is None and actor.administers_family_id:
            family = actor.family
            attrs["family"] = family

        check_assignment(actor, role, family)
        return attrs

    def create(self, validated_data):
        password = validated_data.pop("password")
        user = User(**validated_data)
        user.set_password(password)  # Django PBKDF2 hashing - never store plaintext
        user.save()
        return user


class UserUpdateSerializer(serializers.ModelSerializer):
    """Admin-side edits. Role, family and active flag are the privileged toggles."""

    class Meta:
        model = User
        fields = [
            "first_name",
            "last_name",
            "display_name",
            "email",
            "role",
            "family",
            "is_active",
        ]

    def validate_email(self, value):
        value = value.strip().lower()
        if User.objects.filter(email=value).exclude(pk=self.instance.pk).exists():
            raise serializers.ValidationError("An account with this email already exists.")
        return value

    def validate(self, attrs):
        request = self.context.get("request")
        actor = request.user if request else None
        role = attrs.get("role", self.instance.role)
        family = attrs.get("family", self.instance.family)

        if actor is not None:
            check_assignment(actor, role, family, instance=self.instance)

        if actor is not None and self.instance and actor.pk == self.instance.pk:
            # Guard against an admin locking themselves out of their own account.
            if attrs.get("is_active") is False:
                raise serializers.ValidationError(
                    {"is_active": "You cannot deactivate your own account."}
                )
            if role not in ADMIN_ROLES:
                raise serializers.ValidationError(
                    {"role": "You cannot remove your own administrator role."}
                )
            if "family" in attrs and actor.is_family_admin and attrs["family"] != self.instance.family:
                raise serializers.ValidationError(
                    {"family": "You cannot move your own account to another family."}
                )
        return attrs


class LoginSerializer(serializers.Serializer):
    identifier = serializers.CharField(help_text="Username or email address.")
    password = serializers.CharField(write_only=True, style={"input_type": "password"})

    def validate(self, attrs):
        identifier = attrs["identifier"].strip()
        request = self.context.get("request")

        username = identifier
        if "@" in identifier:
            match = User.objects.filter(email=identifier.lower()).values_list("username", flat=True)
            username = match[0] if match else identifier

        user = authenticate(request=request, username=username, password=attrs["password"])
        if user is None:
            # One message for both wrong-user and wrong-password: no account enumeration.
            raise serializers.ValidationError({"detail": "Invalid credentials."})
        if not user.is_active:
            raise serializers.ValidationError({"detail": "This account has been disabled."})
        attrs["user"] = user
        return attrs


class PasswordChangeSerializer(serializers.Serializer):
    current_password = serializers.CharField(write_only=True)
    new_password = serializers.CharField(write_only=True)

    def validate_current_password(self, value):
        if not self.context["request"].user.check_password(value):
            raise serializers.ValidationError("Current password is incorrect.")
        return value

    def validate_new_password(self, value):
        password_validation.validate_password(value, self.context["request"].user)
        return value


class PasswordResetSerializer(serializers.Serializer):
    """Admin-initiated reset for a family member who forgot their password."""

    new_password = serializers.CharField(write_only=True)

    def validate_new_password(self, value):
        password_validation.validate_password(value, self.context.get("target_user"))
        return value
