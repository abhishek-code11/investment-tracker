"""Who can see which accounts and families.

The companion to `investments.reports.visible_investments`: same shape, same
rule. Scope comes from who the caller is, and any id in the request can only
narrow it. Keeping these as querysets rather than per-view checks is what makes
a missed check impossible - there is no route that does not go through one.
"""

from .models import Family, User


def visible_users(user, family_id=None):
    """Accounts the caller may read or administer."""
    queryset = User.objects.select_related("family")

    if user.is_super_admin:
        if family_id:
            queryset = queryset.filter(family_id=family_id)
        return queryset
    if user.administers_family_id:
        # Their own family only, whatever family_id says.
        return queryset.filter(family_id=user.administers_family_id)
    # An ordinary member administers nobody but can still read themselves.
    return queryset.filter(pk=user.pk)


def visible_families(user):
    """Families the caller may see."""
    queryset = Family.objects.all()

    if user.is_super_admin:
        return queryset
    if user.family_id:
        return queryset.filter(pk=user.family_id)
    return queryset.none()
