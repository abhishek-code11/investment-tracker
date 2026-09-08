from django.contrib.auth.models import AbstractUser, UserManager as DjangoUserManager
from django.db import models


class Family(models.Model):
    """A household. Every member belongs to exactly one.

    Families are the tenancy boundary: a family admin sees everything inside
    their own family and nothing outside it. Deliberately thin - the interesting
    rules live in the queryset filters that reference it.
    """

    name = models.CharField(max_length=120, unique=True)
    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "families"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Role(models.TextChoices):
    SUPER_ADMIN = "SUPER_ADMIN", "Super admin"
    FAMILY_ADMIN = "FAMILY_ADMIN", "Family admin"
    MEMBER = "MEMBER", "Family member"


class UserManager(DjangoUserManager):
    def create_superuser(self, username, email=None, password=None, **extra_fields):
        extra_fields.setdefault("role", Role.SUPER_ADMIN)
        return super().create_superuser(username, email, password, **extra_fields)


class User(AbstractUser):
    """Family member account.

    Role is deliberately a column rather than a Django Group: authorisation
    here is a three-state member/family-admin/super-admin split, and a column
    keeps the queryset filters that enforce ownership trivial to read.

    `family` is nullable so a super admin can exist without belonging to a
    household, and so an account can be created before its family is decided.
    A member without a family simply sees only their own holdings.
    """

    email = models.EmailField("email address", unique=True)
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.MEMBER)
    display_name = models.CharField(max_length=120, blank=True)
    family = models.ForeignKey(
        Family,
        null=True,
        blank=True,
        on_delete=models.PROTECT,  # a family with members must not vanish under them
        related_name="members",
    )

    objects = UserManager()

    REQUIRED_FIELDS = ["email"]

    class Meta:
        ordering = ["username"]
        indexes = [
            models.Index(fields=["role"]),
            models.Index(fields=["family", "role"]),
        ]

    def __str__(self):
        return self.display_name or self.get_full_name() or self.username

    @property
    def is_super_admin(self):
        # Django superusers rank highest, so `createsuperuser` yields a working account.
        return self.role == Role.SUPER_ADMIN or self.is_superuser

    @property
    def is_family_admin(self):
        """Administers one family. A super admin is not one of these."""
        return self.role == Role.FAMILY_ADMIN and not self.is_super_admin

    @property
    def is_admin(self):
        """Has administrative powers over *someone*. The gate on admin endpoints.

        A family admin with no family administers nobody, so they are treated as
        an ordinary member until they are assigned one.
        """
        return self.is_super_admin or (self.is_family_admin and self.family_id is not None)

    @property
    def administers_family_id(self):
        """The family this user administers, or None if they administer none."""
        return self.family_id if self.is_family_admin and self.family_id else None

    def save(self, *args, **kwargs):
        self.email = self.email.strip().lower()
        if not self.display_name:
            self.display_name = self.get_full_name() or self.username
        super().save(*args, **kwargs)
