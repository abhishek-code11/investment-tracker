from django.contrib.auth import authenticate, password_validation
from rest_framework import serializers

from .models import Role, User


class UserSerializer(serializers.ModelSerializer):
    """Read shape for a user. Never exposes password material or internals."""

    is_admin = serializers.BooleanField(read_only=True)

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
            "is_admin",
            "is_active",
            "date_joined",
            "last_login",
        ]
        read_only_fields = ["id", "date_joined", "last_login", "is_admin"]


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

    def create(self, validated_data):
        password = validated_data.pop("password")
        user = User(**validated_data)
        user.set_password(password)  # Django PBKDF2 hashing - never store plaintext
        user.save()
        return user


class UserUpdateSerializer(serializers.ModelSerializer):
    """Admin-side edits. Role/active flags are the only privileged toggles."""

    class Meta:
        model = User
        fields = ["first_name", "last_name", "display_name", "email", "role", "is_active"]

    def validate_email(self, value):
        value = value.strip().lower()
        if User.objects.filter(email=value).exclude(pk=self.instance.pk).exists():
            raise serializers.ValidationError("An account with this email already exists.")
        return value

    def validate(self, attrs):
        request = self.context.get("request")
        if request and self.instance and request.user.pk == self.instance.pk:
            # Guard against an admin locking themselves out of the only admin account.
            if attrs.get("is_active") is False:
                raise serializers.ValidationError(
                    {"is_active": "You cannot deactivate your own account."}
                )
            if attrs.get("role") and attrs["role"] != Role.ADMIN:
                raise serializers.ValidationError(
                    {"role": "You cannot remove your own administrator role."}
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
