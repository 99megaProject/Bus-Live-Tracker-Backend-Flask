"""
Admin auth routes.

Endpoints:
  POST /api/admin/setup-root   -> one-time bootstrap of the first (root) admin
  POST /api/admin/register     -> logged-in admin registers a new admin (verified via JWT)
  POST /api/admin/login        -> sets httpOnly auth cookie, enforces single-device session
  POST /api/admin/logout       -> invalidates current session + clears cookie
  GET  /api/admin/me           -> current admin's profile

DB calls per request are kept to the minimum needed for correctness:
  - login: 1 select (fetch by email)
  - register: 1 select (dupe-email check) + 1 insert
  - protected routes: 0 DB calls to check auth (JWT decode + 1 Redis GET only)
"""

from flask import Blueprint, request

from services.database import Database
from services.auth_service import AuthService
from utils.decorators import admin_required, root_admin_required
from utils.responses import success, error
from utils.cookies import set_auth_cookie, clear_auth_cookie
from config import Config

admin_bp = Blueprint("admin", __name__, url_prefix="/api/admin")

ADMIN_TABLE = "admins"
ROLE = "admin"  # the `role` claim stored in this route's JWTs


@admin_bp.route("/setup-root", methods=["POST"])
def setup_root_admin():
    """
    Creates the very first admin (admin_role='root').

    Locked down by two independent checks so it's safe to leave deployed:
      1. Caller must supply ROOT_ADMIN_SETUP_KEY from .env
      2. Only works while the admins table is empty (count == 0)

    Recommended: rotate/remove ROOT_ADMIN_SETUP_KEY from .env after first use.
    """
    body = request.get_json(silent=True) or {}
    setup_key = body.get("setup_key")
    name = body.get("name")
    email = body.get("email")
    password = body.get("password")

    if not setup_key or setup_key != Config.ROOT_ADMIN_SETUP_KEY:
        return error("Invalid setup key", 403)

    if not all([name, email, password]):
        return error("name, email and password are required", 422)

    if Database.count(ADMIN_TABLE) > 0:
        return error("Root admin already exists. Use /register instead.", 409)

    created = Database.insert(ADMIN_TABLE, {
        "name": name,
        "email": email.lower().strip(),
        "password_hash": AuthService.hash_password(password),
        "role": "root",
        "is_active": True,
    })

    return success("Root admin created successfully", {"admin_id": created[0]["id"]}, 201)


@admin_bp.route("/register", methods=["POST"])
@admin_required
def register_admin():
    """Only a currently-authenticated admin (valid JWT + valid session) can register another admin."""
    body = request.get_json(silent=True) or {}
    name = body.get("name")
    email = body.get("email")
    phone = body.get("phone")
    password = body.get("password")

    if not all([name, email, phone, password]):
        return error("name, email, phone and password are required", 422)

    email = email.strip()

    existing = Database.select(ADMIN_TABLE, filters={"email": email}, single=True)
    if existing:
        return error("An admin with this email already exists", 409)

    created = Database.insert(ADMIN_TABLE, {
        "name": name,
        "email": email,
        "phone": phone,
        "password_hash": AuthService.hash_password(password),
        # "role": "admin",
        "is_active": True,
        # "created_by": request.user["id"],
    })

    return success("Admin registered successfully", {"admin_id": created[0]["id"]}, 201)


@admin_bp.route("/login", methods=["POST"])
def login_admin():
    body = request.get_json(silent=True) or {}
    phone = body.get("phone")
    password = body.get("password")

    if not all([phone, password]):
        return error("phone and password are required", 422)

    # phone = phone.lower().strip()
    admin = Database.select(ADMIN_TABLE, filters={"phone": phone}, single=True)

    # Same error for "no such admin" and "wrong password" -> don't leak which one
    if not admin or not admin.get("is_active", True):
        return error("Invalid credentials", 401)

    if not AuthService.verify_password(password, admin["password_hash"]):
        return error("Invalid credentials", 401)

    token, jti = AuthService.generate_token(
        admin["id"], admin["phone"], role=ROLE,
        extra_claims={"admin_role": admin.get("role", "admin")},
    )

    # Overwrites any existing session for this admin in Redis.
    # Any token issued to a previous device stops passing is_session_valid()
    # on its very next request -> effectively single-device login.
    AuthService.create_session(ROLE, admin["id"], jti)

    resp, status = success("Login successful", {
        "admin": {
            "id": admin["id"],
            "name": admin["name"],
            "email": admin["email"],
            # "role": admin.get("role", "admin"),
        },
    })
    resp.status_code = status
    set_auth_cookie(resp, token)
    return resp


@admin_bp.route("/logout", methods=["POST"])
@admin_required
def logout_admin():
    AuthService.destroy_session(ROLE, request.user["id"])
    resp, status = success("Logged out successfully")
    resp.status_code = status
    clear_auth_cookie(resp)
    return resp


@admin_bp.route("/me", methods=["GET"])
@admin_required
def get_me():
    admin = Database.select(ADMIN_TABLE, filters={"id": request.user["id"]}, single=True)
    if not admin:
        return error("Admin not found", 404)
    admin.pop("password_hash", None)
    return success("Admin profile", admin)