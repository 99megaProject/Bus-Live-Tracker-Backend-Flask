"""
httpOnly cookie helpers, used by every role's login/logout route.

Kept separate from AuthService on purpose: AuthService knows nothing
about Flask/HTTP, it just makes and checks tokens. These two functions
are the only place that touches `response.set_cookie`.
"""

from config import Config


def set_auth_cookie(response, token: str):
    response.set_cookie(
        Config.ACCESS_TOKEN_COOKIE_NAME,
        token,
        httponly=True,               # not readable from JS -> XSS-safe
        secure=Config.COOKIE_SECURE,  # HTTPS only in prod
        samesite=Config.COOKIE_SAMESITE,
        max_age=Config.JWT_EXPIRY_HOURS * 3600,
        path="/",
    )
    return response


def clear_auth_cookie(response):
    response.delete_cookie(
        Config.ACCESS_TOKEN_COOKIE_NAME,
        path="/",
        samesite=Config.COOKIE_SAMESITE,
    )
    return response