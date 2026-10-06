"""
Everything related to "proving who you are" — password hashing, JWT
issue/verify, and single-device session enforcement.

This file is intentionally role-agnostic. Admin, student, teacher and
driver auth all reuse the SAME class — only the `role` string and
whichever table a route reads from differ. Don't fork this file per
role; that's how you end up maintaining four copies of the same JWT
bug later. If a future role genuinely needs different session rules
(e.g. students allowed on multiple devices), that's a one-line call-site
decision (call create_session() or don't) — not a reason for a new file.

Single-device login design
---------------------------
Each JWT carries a unique `jti`. On login, `session:{role}:{user_id}`
in Redis is overwritten with the NEW jti (TTL = token lifetime). Every
protected request decodes the JWT (no I/O) then does ONE Redis GET to
confirm the token's jti still matches. Logging in elsewhere overwrites
that Redis value, so the older token fails the check on its very next
request — no Postgres call needed to enforce it.
"""

import bcrypt
import jwt
import uuid
import datetime

from config import Config
from services.cache import Cache


class AuthService:
    # ------------------------------------------------------------------ #
    # Password hashing
    # ------------------------------------------------------------------ #
    @staticmethod
    def hash_password(password: str) -> str:
        return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")

    @staticmethod
    def verify_password(password: str, password_hash: str) -> bool:
        try:
            return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
        except (ValueError, TypeError):
            return False

    # ------------------------------------------------------------------ #
    # JWT
    # ------------------------------------------------------------------ #
    @staticmethod
    def generate_token(user_id: str, email: str, role: str, extra_claims: dict | None = None):
        """
        role: the actor type — "admin" | "student" | "teacher" | "driver".
        extra_claims: anything role-specific that doesn't deserve its own
          param, e.g. admin uses {"admin_role": "root"} to mark the root
          admin without inventing a new field on every other role.
        """
        jti = str(uuid.uuid4())
        now = datetime.datetime.utcnow()
        payload = {
            "id": user_id,
            "email": email,
            "role": role,
            "jti": jti,
            "iat": now,
            "exp": now + datetime.timedelta(hours=Config.JWT_EXPIRY_HOURS),
        }
        if extra_claims:
            payload.update(extra_claims)

        token = jwt.encode(payload, Config.JWT_SECRET, algorithm=Config.JWT_ALGORITHM)
        return token, jti

    @staticmethod
    def decode_token(token: str):
        """Returns (payload, error_message). One of them is always None."""
        try:
            payload = jwt.decode(token, Config.JWT_SECRET, algorithms=[Config.JWT_ALGORITHM])
            return payload, None
        except jwt.ExpiredSignatureError:
            return None, "Token expired, please log in again"
        except jwt.InvalidTokenError:
            return None, "Invalid token"

    # ------------------------------------------------------------------ #
    # Single-device session (Redis-backed), keyed by role + user id so
    # an admin session and a student session never collide even if IDs
    # were ever equal.
    # ------------------------------------------------------------------ #
    @staticmethod
    def _session_key(role: str, user_id: str) -> str:
        return f"session:{role}:{user_id}"

    @classmethod
    def create_session(cls, role: str, user_id: str, jti: str):
        """Marks `jti` as the ONLY valid token for this role+user (kicks out other devices)."""
        Cache.set(cls._session_key(role, user_id), jti, ex=Config.JWT_EXPIRY_HOURS * 3600)

    @classmethod
    def is_session_valid(cls, role: str, user_id: str, jti: str) -> bool:
        active_jti = Cache.get(cls._session_key(role, user_id))
        return active_jti is not None and active_jti == jti

    @classmethod
    def destroy_session(cls, role: str, user_id: str):
        Cache.delete(cls._session_key(role, user_id))