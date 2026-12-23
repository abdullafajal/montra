"""
Decorators and middleware helpers for API authentication.
"""
import json
from functools import wraps

from django.http import JsonResponse

from .authentication import APIToken


def api_login_required(view_func):
    """Decorator that checks for Bearer token in Authorization header."""
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        auth_header = request.META.get("HTTP_AUTHORIZATION", "")
        if not auth_header.startswith("Bearer "):
            return JsonResponse(
                {"error": "Authentication required."},
                status=401,
            )
        token_key = auth_header[7:].strip()
        user = APIToken.get_user_from_token(token_key)
        if user is None:
            return JsonResponse(
                {"error": "Invalid or expired token."},
                status=401,
            )
        request.api_user = user
        return view_func(request, *args, **kwargs)
    return wrapper


def api_readable_only(view_func):
    """api_login_required, and refuses when this person's entries are end-to-end encrypted:
    those go through /api/vault/ and are never readable here."""
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        from vault.guard import locked_response
        from vault.models import is_locked

        if is_locked(request.api_user):
            return locked_response()
        return view_func(request, *args, **kwargs)
    return api_login_required(wrapper)


def parse_json_body(request):
    """Parse JSON from request body, return dict or empty dict."""
    try:
        return json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return {}
