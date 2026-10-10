"""
Driver routes.

Adapted directly from the student route structure[cite: 1]. Drivers live in the shared `users` table (role='driver'), utilizing a structure identical to the student and teacher routes but tailored for driver-specific authentication and data[cite: 1]. 

Endpoints:
  POST /api/admin/drivers/register       -> admin creates ONE driver[cite: 1]
  POST /api/admin/drivers/register-bulk  -> admin creates MANY drivers at once[cite: 1]
  POST /api/driver/login                 -> driver logs in via phone number and password, sets auth cookie
  POST /api/driver/logout                -> invalidates session + clears cookie[cite: 1]
  GET  /api/driver/me                    -> current driver's profile[cite: 1]
"""

from flask import Blueprint, request

from services.database import Database, DatabaseError
from services.auth_service import AuthService
from utils.decorators import admin_required, driver_required
from utils.responses import success, error
from utils.cookies import set_auth_cookie, clear_auth_cookie

driver_bp = Blueprint("drivers", __name__)

USER_TABLE = "users"
ROLE = "driver"
MAX_BULK_DRIVERS = 200  

UNIQUE_VIOLATION = "23505"  
FK_VIOLATION = "23503"      


# ---------------------------------------------------------------------- #
# Shared validation
# ---------------------------------------------------------------------- #
def _validate_driver_payload(payload: dict, created_by: str):
    name = payload.get("name")
    email = payload.get("email")
    uni_id = payload.get("uni_id") # Acts as Employee ID for drivers
    password = payload.get("password")
    phone = payload.get("phone")
    bus_id = payload.get("bus_id")
    route_id = payload.get("route_id")

    stop_id = payload.get("stop_id") # Usually null for drivers, but supported by schema
    meta = payload.get("meta", {})  

    # Phone is strictly required for phone-based login
    if not all([name, email, password, uni_id, phone , bus_id, route_id ]):
        return None, "name, email, password, uni_id, bus_id, route_id and phone are required"

    if not isinstance(meta, dict):
        return None, "meta must be an object"

    return {
        "name": name,
        "uni_id": uni_id,
        "email": str(email).strip(),
        "phone": str(phone).strip(),
        "password_hash": AuthService.hash_password(password),
        "role": ROLE,
        "stop_id": stop_id,
        "is_active": True,
        "created_by": created_by,
        "meta": meta,
        "bus_id" : bus_id,
        "route_id" : route_id
    }, None


def _public_driver(user: dict) -> dict:
    """Strip sensitive fields before sending a driver object back to the client[cite: 1]."""
    return {
        "id": user["id"],
        "uni_id": user["uni_id"],
        "name": user["name"],
        "email": user["email"],
        "phone": user.get("phone"),
        "stop_id": user.get("stop_id"),
        "meta": user.get("meta", {}),
        "is_active": user.get("is_active", True),
        "bus_id" : user.get("bus_id"),
        "route_id" : user.get("route_id")
    }


def _friendly_db_error(e: DatabaseError):
    if e.code == UNIQUE_VIOLATION:
        return error("A user with this email or ID already exists", 409)
    if e.code == FK_VIOLATION:
        return error("Invalid stop_id — no such stop exists", 422)
    return error("Could not register driver", 500)


# ---------------------------------------------------------------------- #
# Admin-only: register drivers
# ---------------------------------------------------------------------- #
@driver_bp.route("/api/admin/drivers/register", methods=["POST"])
@admin_required
def register_driver():
    """Register ONE driver. Admin-only (verified via JWT + session)[cite: 1]."""
    body = request.get_json(silent=True) or {}
    data, err = _validate_driver_payload(body, created_by=request.user["id"])
    if err:
        return error(err, 422)

    existing = Database.select(USER_TABLE, filters={"email": data["email"]}, single=True)
    if existing:
        return error("A user with this email already exists", 409)

    try:
        created = Database.insert(USER_TABLE, data)
    except DatabaseError as e:
        return _friendly_db_error(e)

    return success("Driver registered successfully", _public_driver(created[0]), 201)


@driver_bp.route("/api/admin/drivers/register-bulk", methods=["POST"])
@admin_required
def register_drivers_bulk():
    """Register MANY drivers in one call. Admin-only[cite: 1]."""
    body = request.get_json(silent=True) or {}
    drivers_payload = body.get("drivers")

    if not isinstance(drivers_payload, list) or not drivers_payload:
        return error("Provide a non-empty 'drivers' array", 422)

    if len(drivers_payload) > MAX_BULK_DRIVERS:
        return error(f"Cannot register more than {MAX_BULK_DRIVERS} drivers in one request", 422)

    prepared = []
    failed = []
    seen_emails = set()
    seen_uni_ids = set()

    for index, item in enumerate(drivers_payload):
        if not isinstance(item, dict):
            failed.append({"index": index, "error": "Each entry must be an object"})
            continue

        data, err = _validate_driver_payload(item, created_by=request.user["id"])
        if err:
            failed.append({"index": index, "email": item.get("email"), "error": err})
            continue

        if data["email"] in seen_emails or data["uni_id"] in seen_uni_ids:
            failed.append({"index": index, "email": data["email"], "error": "Duplicate email or uni_id within this request"})
            continue

        seen_emails.add(data["email"])
        seen_uni_ids.add(data["uni_id"])
        prepared.append(data)

    if not prepared:
        return error("All rows failed validation", 422, errors=failed)

    existing_rows = Database.select(USER_TABLE, filters={"email": list(seen_emails)}, columns="email")
    existing_emails = {row["email"] for row in existing_rows} if existing_rows else set()

    to_insert = []
    for data in prepared:
        if data["email"] in existing_emails:
            failed.append({"email": data["email"], "error": "Email already registered"})
        else:
            to_insert.append(data)

    if not to_insert:
        return error("All rows failed validation", 422, errors=failed)

    try:
        created = Database.insert(USER_TABLE, to_insert)
    except DatabaseError as e:
        if e.code == FK_VIOLATION:
            return error("Batch rejected: one or more stop_id values don't exist. Fix and resubmit the whole batch.", 422)
        return error("Could not register drivers", 500)

    message = f"{len(created)} driver(s) registered"
    if failed:
        message += f", {len(failed)} failed"

    return success(
        message,
        {"created": [_public_driver(u) for u in created], "failed": failed},
        status=201 if not failed else 207,  
    )


# ---------------------------------------------------------------------- #
# Self-service: driver login / logout / profile
# ---------------------------------------------------------------------- #
@driver_bp.route("/api/driver/login", methods=["POST"])
def login_driver():
    body = request.get_json(silent=True) or {}

    phone = body.get("phone")
    password = body.get("password")

    if not all([phone, password]):
        return error("Phone number and password are required", 422)

    phone = phone.strip()
    
    # Query Database using the phone number for authentication
    driver = Database.select(USER_TABLE, filters={"phone": phone, "role": ROLE}, single=True)

    if not driver or not driver.get("is_active", True):
        return error("Invalid credentials", 401)

    if not AuthService.verify_password(password, driver["password_hash"]):
        return error("Invalid credentials", 401)

    # Generate token using phone number as the primary identifier
    token, jti = AuthService.generate_token(driver["id"], driver["phone"], role=ROLE)

    AuthService.create_session(ROLE, driver["id"], jti)

    resp, status = success("Login successful", {"driver": _public_driver(driver)})
    resp.status_code = status
    set_auth_cookie(resp, token)
    return resp


@driver_bp.route("/api/driver/logout", methods=["POST"])
@driver_required
def logout_driver():
    AuthService.destroy_session(ROLE, request.user["id"])
    resp, status = success("Logged out successfully")
    resp.status_code = status
    clear_auth_cookie(resp)
    return resp


@driver_bp.route("/api/driver/me", methods=["GET"])
@driver_required
def get_me():
    driver = Database.select(USER_TABLE, filters={"id": request.user["id"], "role": ROLE}, single=True)
    if not driver:
        return error("Driver not found", 404)
    return success("Driver profile", _public_driver(driver))