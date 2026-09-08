from decimal import Decimal

from rest_framework.renderers import JSONRenderer
from rest_framework.utils import encoders


class MoneyJSONEncoder(encoders.JSONEncoder):
    """Emit every Decimal as a JSON string.

    DRF's default turns Decimals into floats, and a float is the wrong shape
    for money: 0.1 + 0.2 on the client would quietly stop equalling 0.3. The
    frontend parses these strings for display only - it never does arithmetic.
    """

    def default(self, obj):
        if isinstance(obj, Decimal):
            return str(obj)
        return super().default(obj)


class ApiJSONRenderer(JSONRenderer):
    encoder_class = MoneyJSONEncoder
