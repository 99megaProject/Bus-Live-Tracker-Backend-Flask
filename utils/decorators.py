"""
Auth decorators — one generic factory reused by admin, student, teacher
and driver routes alike, instead of a copy-pasted `xxx_token_required`
per role.
"""

from functools import wraps
from flask import request
from typing import Iterable

from config import Config
from services.auth_service import AuthService
from utils.responses import error


def _extract_token() -> str | None:
    """Cookie first (browser/web admin+student portals), Bearer header as
    fallback (mobile apps, Postman, server-to-server calls)."""
    token = request.cookies.get(Config.ACCESS_TOKEN_COOKIE_NAME)
    if token:
        return token

    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        return auth_header.split(" ", 1)[1].strip()

    return None



def token_required(role: str | Iterable[str] | None = None):
    """
    Generic auth guard.

    Usage:
        @token_required()                              # any authenticated role
        @token_required(role="admin")                  # admin only
        @token_required(role=("student", "teacher"))   # any of these roles
    """
    # Normalise to a set of allowed roles (or None = any role)
    if role is None:
        allowed_roles = None
    elif isinstance(role, str):
        allowed_roles = {role}
    else:
        allowed_roles = set(role)

    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            token = _extract_token()
            if not token:
                return error("Authentication required", 401)

            payload, err = AuthService.decode_token(token)
            if err:
                return error(err, 401)

            token_role = payload.get("role")

            if allowed_roles is not None and token_role not in allowed_roles:
                return error("You are not authorized to access this resource", 403)

            user_id = payload.get("id")

            if not AuthService.is_session_valid(token_role, user_id, payload.get("jti")):
                return error("Session expired or you've logged in from another device", 401)

            request.user = payload
            return f(*args, **kwargs)

        return wrapper

    return decorator


# Convenience aliases so route files read naturally without repeating
# token_required(role="...") everywhere.
admin_required = token_required(role="admin")
student_required = token_required(role="student")
teacher_required = token_required(role="teacher")
driver_required = token_required(role="driver")
# Any logged-in non-admin user
member_required = token_required(role=("student", "teacher", "driver"))

def root_admin_required(f):
    """Stricter variant: must be an admin AND the root admin."""

    @wraps(f)
    def check_role(*args, **kwargs):
        if request.user.get("admin_role") != "root":
            return error("Only the root admin can perform this action", 403)
        return f(*args, **kwargs)

    return admin_required(check_role)