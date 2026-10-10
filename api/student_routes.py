"""
Student routes.

Students live in the shared `users` table (role='student'), same table
teacher/driver will use later — but this file, its endpoints, and its
validation are dedicated to students only, per the "separate route file
per role" structure. Copy this file's shape for teacher_routes.py /
driver_routes.py when those are built; only the role string and `meta`
fields change.

A student's stop is stored as `stop_id` (a real FK into the `stops`
table) — never the stop's name/coordinates repeated on every student row.
Postgres enforces the FK, so a bad stop_id fails the insert with a
23503 error, which we translate into a clean 422 response.

Endpoints:
  POST /api/admin/students/register       -> admin creates ONE student
  POST /api/admin/students/register-bulk  -> admin creates MANY students at once
  POST /api/student/login                  -> student logs in, sets auth cookie
  POST /api/student/logout                 -> invalidates session + clears cookie
  GET  /api/student/me                     -> current student's profile

DB call budget:
  - single register: 1 select (dupe check) + 1 insert
  - bulk register:    1 select (dupe check for ALL emails, via IN) + 1 insert (ALL rows)
  - login:            1 select
  - protected routes: 0 DB calls to check auth (JWT decode + 1 Redis GET only)
"""

from flask import Blueprint, request

from services.database import Database, DatabaseError
from services.auth_service import AuthService
from utils.decorators import admin_required, student_required
from utils.responses import success, error
from utils.cookies import set_auth_cookie, clear_auth_cookie

student_bp = Blueprint("students", __name__)

USER_TABLE = "users"
ROLE = "student"
MAX_BULK_STUDENTS = 200  # sane upper bound on one bulk-register request

UNIQUE_VIOLATION = "23505"  # duplicate email
FK_VIOLATION = "23503"      # stop_id doesn't exist in `stops`


# ---------------------------------------------------------------------- #
# Shared validation, used by both single and bulk register so the rules
# only live in one place.
# ---------------------------------------------------------------------- #
def _validate_student_payload(payload: dict, created_by: str):
    name = payload.get("name")
    email = payload.get("email")
    uni_id = payload.get("uni_id")
    password = payload.get("password")
    phone = payload.get("phone")
    bus_id = payload.get("bus_id")
    route_id = payload.get("route_id")

    stop_id = payload.get("stop_id")
    meta = payload.get("meta", {})  # e.g. {"roll_number": "21CS045", "class": "10-B"}

    if not all([name, email, password, stop_id, uni_id, phone,bus_id,route_id]):
        return None, "name, email, password, uni_id, phone and stop_id are required"

    if not isinstance(meta, dict):
        return None, "meta must be an object"

    return {
        "name": name,
        "uni_id":uni_id,
        "email": str(email).strip(),
        "phone":phone,
        "password_hash": AuthService.hash_password(password),
        "role": ROLE,
        "stop_id": stop_id,
        "is_active": True,
        "created_by": created_by,
        "meta": meta,
        "bus_id" : bus_id,
        "route_id" : route_id
    }, None


def _public_student(user: dict) -> dict:
    """Strip sensitive fields before sending a student object back to the client."""
    return {
        "id": user["id"],
        "name": user["name"],
        "email": user["email"],
        "stop_id": user.get("stop_id"),
        "meta": user.get("meta", {}),
        "is_active": user.get("is_active", True),
        "bus_id" : user.get("bus_id"),
        "route_id" : user.get("route_id")
    }


def _friendly_db_error(e: DatabaseError):
    if e.code == UNIQUE_VIOLATION:
        return error("A user with this email already exists", 409)
    if e.code == FK_VIOLATION:
        return error("Invalid stop_id — no such stop exists", 422)
    return error("Could not register student", 500)


# ---------------------------------------------------------------------- #
# Admin-only: register students
# ---------------------------------------------------------------------- #
@student_bp.route("/api/admin/students/register", methods=["POST"])
@admin_required
def register_student():
    """Register ONE student. Admin-only (verified via JWT + session)."""
    body = request.get_json(silent=True) or {}
    data, err = _validate_student_payload(body, created_by=request.user["id"])
    if err:
        return error(err, 422)

    existing = Database.select(USER_TABLE, filters={"email": data["email"]}, single=True)
    if existing:
        return error("A user with this email already exists", 409)

    try:
        created = Database.insert(USER_TABLE, data)
    except DatabaseError as e:
        return _friendly_db_error(e)

    return success("Student registered successfully", _public_student(created[0]), 201)


@student_bp.route("/api/admin/students/register-bulk", methods=["POST"])
@admin_required
def register_students_bulk():
    """
    Register MANY students in one call. Admin-only.

    Body: {"students": [{name, email, password, stop_id, meta?}, ...]}

    Validates every row locally first (no DB call), then does exactly ONE
    select (IN-query across all emails) to find dupes already in the DB,
    and ONE insert for every row that passes -> DB call count doesn't
    grow with batch size. A bad stop_id in the batch fails the whole
    insert (Postgres FK constraint); we surface that as a 422 rather
    than silently dropping rows.
    """
    body = request.get_json(silent=True) or {}
    students_payload = body.get("students")

    if not isinstance(students_payload, list) or not students_payload:
        return error("Provide a non-empty 'students' array", 422)

    if len(students_payload) > MAX_BULK_STUDENTS:
        return error(f"Cannot register more than {MAX_BULK_STUDENTS} students in one request", 422)

    prepared = []
    failed = []
    seen_emails = set()

    for index, item in enumerate(students_payload):
        if not isinstance(item, dict):
            failed.append({"index": index, "error": "Each entry must be an object"})
            continue

        data, err = _validate_student_payload(item, created_by=request.user["id"])
        if err:
            failed.append({"index": index, "email": item.get("email"), "error": err})
            continue

        if data["email"] in seen_emails:
            failed.append({"index": index, "email": data["email"], "error": "Duplicate email within this request"})
            continue

        seen_emails.add(data["email"])
        prepared.append(data)

    if not prepared:
        return error("All rows failed validation", 422, errors=failed)

    # ONE query (IN-filter) to check which of the valid emails already exist in the DB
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

    # ONE insert call for every surviving row, regardless of batch size.
    # If any row has an invalid stop_id, Postgres rejects the WHOLE insert
    # (FK constraint) -> surfaced as a single clear 422 rather than a
    # partially-registered batch.
    try:
        created = Database.insert(USER_TABLE, to_insert)
    except DatabaseError as e:
        if e.code == FK_VIOLATION:
            return error("Batch rejected: one or more stop_id values don't exist. Fix and resubmit the whole batch.", 422)
        return error("Could not register students", 500)

    message = f"{len(created)} student(s) registered"
    if failed:
        message += f", {len(failed)} failed"

    return success(
        message,
        {"created": [_public_student(u) for u in created], "failed": failed},
        status=201 if not failed else 207,  # 207 Multi-Status: partial success
    )


# ---------------------------------------------------------------------- #
# Self-service: student login / logout / profile
# ---------------------------------------------------------------------- #
@student_bp.route("/api/student/login", methods=["POST"])
def login_student():
    body = request.get_json(silent=True) or {}

    print(body,type(body))
    uni_id = body.get("uni_id")
    password = body.get("password")

    if not all([uni_id, password]):
        return error("Roll No. and password are required", 422)

    uni_id = uni_id.strip()
    student = Database.select(USER_TABLE, filters={"uni_id": uni_id, "role": ROLE}, single=True)

    # Same error for "no such student" and "wrong password" -> don't leak which one
    if not student or not student.get("is_active", True):
        return error("Invalid credentials", 401)

    if not AuthService.verify_password(password, student["password_hash"]):
        return error("Invalid credentials", 401)

    token, jti = AuthService.generate_token(student["id"], student["uni_id"], role=ROLE)

    # Overwrites any existing session for this student in Redis -> single-device
    # login, same mechanism admin uses, just keyed under role="student".
    AuthService.create_session(ROLE, student["id"], jti)

    resp, status = success("Login successful", {"student": _public_student(student)})
    resp.status_code = status
    set_auth_cookie(resp, token)
    return resp


@student_bp.route("/api/student/logout", methods=["POST"])
@student_required
def logout_student():
    AuthService.destroy_session(ROLE, request.user["id"])
    resp, status = success("Logged out successfully")
    resp.status_code = status
    clear_auth_cookie(resp)
    return resp


@student_bp.route("/api/student/me", methods=["GET"])
@student_required
def get_me():
    print(request.user)
    student = Database.select(USER_TABLE, filters={"id": request.user["id"], "role": ROLE}, single=True)
    if not student:
        return error("Student not found", 404)
    return success("Student profile", _public_student(student))