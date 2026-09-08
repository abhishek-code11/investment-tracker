import logging

from django.db import IntegrityError
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler

logger = logging.getLogger(__name__)


def api_exception_handler(exc, context):
    """Consistent error envelope: {"detail": str, "errors": {field: [msg]}}.

    Anything DRF does not already recognise is logged server-side and returned
    as a generic 500, so internal details never reach an API client.
    """
    response = exception_handler(exc, context)

    if response is None:
        if isinstance(exc, IntegrityError):
            logger.warning("Integrity error on %s", context.get("request"), exc_info=exc)
            return Response(
                {"detail": "That operation conflicts with existing data."},
                status=status.HTTP_409_CONFLICT,
            )
        logger.exception("Unhandled API error on %s", context.get("request"))
        return Response(
            {"detail": "Something went wrong. Please try again."},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    data = response.data
    if isinstance(data, dict) and "detail" in data:
        detail = data["detail"]
        # A serializer raising ValidationError({"detail": "..."}) arrives as a list.
        if isinstance(detail, (list, tuple)):
            detail = " ".join(str(item) for item in detail)
        response.data = {"detail": str(detail)}
    elif isinstance(data, dict):
        response.data = {"detail": "Please correct the highlighted fields.", "errors": data}
    elif isinstance(data, list):
        response.data = {"detail": " ".join(str(item) for item in data)}
    return response
