"""Query-parameter coercion.

A query string is client input, and feeding it straight into a queryset filter
turns a typo into a 500: `?owner=abc` reaches the database as
`filter(owner_id="abc")`, which Django raises `ValueError` for and the error
handler can only report as "something went wrong".

These return `None` for an absent or empty value and raise the ordinary DRF
validation error - a 400 in the usual envelope - for a malformed one. Ignoring
malformed input is deliberately *not* an option: for `owner` and `family` that
would silently widen the scope the caller asked to narrow.
"""

from datetime import date

from rest_framework.exceptions import ValidationError


def int_param(params, name):
    """A whole-number parameter, or None.

    `str()` because these read request *bodies* as well as query strings, and
    JSON hands back a real int where a query string always hands back text.
    """
    raw = str(params.get(name) or "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        raise ValidationError({name: "Must be a whole number."})


def date_param(params, name):
    """An ISO `YYYY-MM-DD` parameter, or None."""
    raw = str(params.get(name) or "").strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise ValidationError({name: "Must be a date in YYYY-MM-DD form."})
