"""
Teacher routes.

Adapted directly from the student route structure[cite: 1]. Teachers live in the shared `users` table (role='teacher'), utilizing a structure identical to the student routes but tailored for teacher-specific authentication and data[cite: 1]. 

Endpoints:
  POST /api/admin/teachers/register       -> admin creates ONE teacher[cite: 1]
  POST /api/admin/teachers/register-bulk  -> admin creates MANY teachers at once[cite: 1]
  POST /api/teacher/login                 -> teacher logs in via phone number and password, sets auth cookie
  POST /api/teacher/logout                -> invalidates session + clears cookie[cite: 1]
  GET  /api/teacher/me                    -> current teacher's profile[cite: 1]
"""

from flask import Blueprint, request

from services.database import Database, DatabaseError
from services.auth_service import AuthService
from utils.decorators import admin_required, teacher_required
from utils.responses import success, error
from utils.cookies import set_auth_cookie, clear_auth_cookie

teacher_bp = Blueprint("teachers", __name__)

USER_TABLE = "users"
ROLE = "teacher"
MAX_BULK_TEACHERS = 200  

UNIQUE_VIOLATION = "23505"  
FK_VIOLATION = "23503"      


# ---------------------------------------------------------------------- #
# Shared validation
# ---------------------------------------------------------------------- #
def _validate_teacher_payload(payload: dict, created_by: str):
    name = payload.get("name")
    email = payload.get("email")
    uni_id = payload.get("uni_id")
    password = payload.get("password")
    phone = payload.get("phone")
    bus_id = payload.get("bus_id")
    route_id = payload.get("route_id")


    stop_id = payload.get("stop_id") # Optional for teachers based on schema
    meta = payload.get("meta", {})  

    # Phone is strictly required here to enable phone-based login
    if not all([name, email, password, uni_id, phone, bus_id, route_id]):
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


def _public_teacher(user: dict) -> dict:
    """Strip sensitive fields before sending a teacher object back to the client[cite: 1]."""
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
        return error("A user with this email or university ID already exists", 409)
    if e.code == FK_VIOLATION:
        return error("Invalid stop_id — no such stop exists", 422)
    return error("Could not register teacher", 500)


# ---------------------------------------------------------------------- #
# Admin-only: register teachers
# ---------------------------------------------------------------------- #
@teacher_bp.route("/api/admin/teachers/register", methods=["POST"])
@admin_required
def register_teacher():
    """Register ONE teacher. Admin-only (verified via JWT + session)[cite: 1]."""
    body = request.get_json(silent=True) or {}
    data, err = _validate_teacher_payload(body, created_by=request.user["id"])
    if err:
        return error(err, 422)

    existing = Database.select(USER_TABLE, filters={"email": data["email"]}, single=True)
    if existing:
        return error("A user with this email already exists", 409)

    try:
        created = Database.insert(USER_TABLE, data)
    except DatabaseError as e:
        return _friendly_db_error(e)

    return success("Teacher registered successfully", _public_teacher(created[0]), 201)


@teacher_bp.route("/api/admin/teachers/register-bulk", methods=["POST"])
@admin_required
def register_teachers_bulk():
    """Register MANY teachers in one call. Admin-only[cite: 1]."""
    body = request.get_json(silent=True) or {}
    teachers_payload = body.get("teachers")

    if not isinstance(teachers_payload, list) or not teachers_payload:
        return error("Provide a non-empty 'teachers' array", 422)

    if len(teachers_payload) > MAX_BULK_TEACHERS:
        return error(f"Cannot register more than {MAX_BULK_TEACHERS} teachers in one request", 422)

    prepared = []
    failed = []
    seen_emails = set()
    seen_uni_ids = set()

    for index, item in enumerate(teachers_payload):
        if not isinstance(item, dict):
            failed.append({"index": index, "error": "Each entry must be an object"})
            continue

        data, err = _validate_teacher_payload(item, created_by=request.user["id"])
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
        return error("Could not register teachers", 500)

    message = f"{len(created)} teacher(s) registered"
    if failed:
        message += f", {len(failed)} failed"

    return success(
        message,
        {"created": [_public_teacher(u) for u in created], "failed": failed},
        status=201 if not failed else 207,  
    )


# ---------------------------------------------------------------------- #
# Self-service: teacher login / logout / profile
# ---------------------------------------------------------------------- #
@teacher_bp.route("/api/teacher/login", methods=["POST"])
def login_teacher():
    body = request.get_json(silent=True) or {}

    phone = body.get("phone")
    password = body.get("password")

    if not all([phone, password]):
        return error("Phone number and password are required", 422)

    phone = phone.strip()
    
    # Query Database using the phone number for authentication instead of uni_id
    teacher = Database.select(USER_TABLE, filters={"phone": phone, "role": ROLE}, single=True)

    if not teacher or not teacher.get("is_active", True):
        return error("Invalid credentials", 401)

    if not AuthService.verify_password(password, teacher["password_hash"]):
        return error("Invalid credentials", 401)

    # Generate token using phone number as the primary identifier
    token, jti = AuthService.generate_token(teacher["id"], teacher["phone"], role=ROLE)

    AuthService.create_session(ROLE, teacher["id"], jti)

    resp, status = success("Login successful", {"teacher": _public_teacher(teacher)})
    resp.status_code = status
    set_auth_cookie(resp, token)
    return resp


@teacher_bp.route("/api/teacher/logout", methods=["POST"])
@teacher_required
def logout_teacher():
    AuthService.destroy_session(ROLE, request.user["id"])
    resp, status = success("Logged out successfully")
    resp.status_code = status
    clear_auth_cookie(resp)
    return resp


@teacher_bp.route("/api/teacher/me", methods=["GET"])
@teacher_required
def get_me():
    teacher = Database.select(USER_TABLE, filters={"id": request.user["id"], "role": ROLE}, single=True)
    if not teacher:
        return error("Teacher not found", 404)
    return success("Teacher profile", _public_teacher(teacher))