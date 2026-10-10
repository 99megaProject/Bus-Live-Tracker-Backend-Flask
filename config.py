import os
from dotenv import load_dotenv

load_dotenv()


class Config:
    # Supabase (Postgres + PostGIS)
    SUPABASE_URL = os.getenv("SUPABASE_URL")
    SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY")

    # Upstash Redis (single-device session store, later: live GPS cache)
    UPSTASH_REDIS_URL = os.getenv("UPSTASH_REDIS_URL")

    # JWT
    JWT_SECRET = os.getenv("JWT_SECRET")
    JWT_ALGORITHM = "HS256"
    JWT_EXPIRY_HOURS = int(os.getenv("JWT_EXPIRY_HOURS", 12))

    # One-time bootstrap secret to create the very first (root) admin
    ROOT_ADMIN_SETUP_KEY = os.getenv("ROOT_ADMIN_SETUP_KEY")

    FLASK_ENV = os.getenv("FLASK_ENV", "development")

    # Auth cookie (used by admin/student/teacher/driver login alike)
    ACCESS_TOKEN_COOKIE_NAME = "access_token"
    # COOKIE_SECURE = FLASK_ENV != "development"  # must be True in prod (HTTPS only)
    COOKIE_SAMESITE = "Lax"  # use "None" (+ COOKIE_SECURE=True) if frontend is on a different domain

    COOKIE_SECURE = False      # True only when you serve over HTTPS
    # COOKIE_SAMESITE = "Lax"

    @staticmethod
    def validate():
        """Fail fast on boot if critical secrets are missing."""
        required = [
            "SUPABASE_URL",
            "SUPABASE_SERVICE_ROLE_KEY",
            "UPSTASH_REDIS_URL",
            "JWT_SECRET",
            "ROOT_ADMIN_SETUP_KEY",
        ]
        missing = [name for name in required if not getattr(Config, name)]
        if missing:
            raise RuntimeError(f"Missing required env vars: {', '.join(missing)}")
