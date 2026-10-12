import os
from dotenv import load_dotenv

load_dotenv()


class Config:
    # Supabase (Postgres + PostGIS)
    SUPABASE_URL = os.getenv("SUPABASE_URL")
    SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY")

    # Upstash Redis
    UPSTASH_REDIS_URL = os.getenv("UPSTASH_REDIS_URL")

    # JWT
    JWT_SECRET = os.getenv("JWT_SECRET")
    JWT_ALGORITHM = "HS256"
    JWT_EXPIRY_HOURS = int(os.getenv("JWT_EXPIRY_HOURS", 12))

    ROOT_ADMIN_SETUP_KEY = os.getenv("ROOT_ADMIN_SETUP_KEY")

    FLASK_ENV = os.getenv("FLASK_ENV", "development")
    IS_PROD = FLASK_ENV == "production"

    # Comma-separated exact origins, e.g. "https://app.yourdomain.com,https://xyz.pages.dev"
    FRONTEND_ORIGINS = [
        o.strip()
        for o in os.getenv("FRONTEND_ORIGINS", "http://localhost:5173").split(",")
        if o.strip()
    ]

    # Auth cookie
    ACCESS_TOKEN_COOKIE_NAME = "access_token"
    COOKIE_SECURE = os.getenv("COOKIE_SECURE", "1" if IS_PROD else "0") == "1"
    COOKIE_SAMESITE = os.getenv("COOKIE_SAMESITE", "Lax")   # "None" only for the cross-site option

    @staticmethod
    def validate():
        """Fail fast on boot if critical config is missing or unsafe."""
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

        if Config.COOKIE_SAMESITE.lower() == "none" and not Config.COOKIE_SECURE:
            raise RuntimeError("COOKIE_SAMESITE=None requires COOKIE_SECURE=1")
        if Config.IS_PROD and not Config.COOKIE_SECURE:
            raise RuntimeError("COOKIE_SECURE must be 1 in production")
        if Config.IS_PROD and len(Config.JWT_SECRET) < 32:
            raise RuntimeError("JWT_SECRET is too short for production")