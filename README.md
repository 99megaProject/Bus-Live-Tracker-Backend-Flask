# Live Bus Tracker — Backend (Prototype 2)

Stack: **Flask** + **Supabase (Postgres + PostGIS)** + **Upstash Redis**

## Structure

```
├── config.py                # env vars, one place
├── run.py                   # Flask app factory / entrypoint
├── schema.sql                # admins table (run in Supabase SQL editor)
├── services/
│   ├── database.py          # ALL Postgres/Supabase CRUD — every route uses only this
│   ├── cache.py              # Upstash Redis wrapper (sessions now, live GPS cache later)
│   └── auth_service.py       # password hashing, JWT, single-device session logic
├── api/
│   └── admin_routes.py       # admin register/login/logout (student/teacher/driver next)
└── utils/
    ├── decorators.py         # @admin_token_required, @root_admin_required
    └── responses.py          # success()/error() JSON helpers
```

This layout is meant to scale to P3+: adding a new role is just a new
`api/<role>_routes.py` file that reuses `Database`, `AuthService`, and the
decorators/response helpers — no new plumbing needed.

## Setup

1. `pip install -r requirements.txt`
2. Copy `.env.example` → `.env` and fill in real values.
3. Run `schema.sql` in the Supabase SQL editor.
4. `python run.py`

## Bootstrapping the root admin

There's a chicken-and-egg problem: registering an admin requires being
logged in as an admin, but the DB starts empty. `/api/admin/setup-root`
solves this — it only works once (checks `admins` table is empty) and
requires `ROOT_ADMIN_SETUP_KEY` from `.env`. Rotate/remove that key after
first use.

## Endpoints

| Method | Route                     | Auth              | Purpose                          |
|--------|---------------------------|-------------------|-----------------------------------|
| POST   | `/api/admin/setup-root`   | setup key, one-time | create the first (root) admin   |
| POST   | `/api/admin/register`     | Bearer JWT (admin) | logged-in admin registers another |
| POST   | `/api/admin/login`        | none              | issues JWT, kicks other devices  |
| POST   | `/api/admin/logout`       | Bearer JWT        | invalidates current session      |
| GET    | `/api/admin/me`           | Bearer JWT        | current admin profile            |

### Example: setup root admin

```bash
curl -X POST localhost:5000/api/admin/setup-root \
  -H "Content-Type: application/json" \
  -d '{"setup_key":"...", "name":"Root Admin", "email":"root@example.com", "password":"..."}'
```

### Example: login

```bash
curl -X POST localhost:5000/api/admin/login \
  -H "Content-Type: application/json" \
  -d '{"email":"root@example.com", "password":"..."}'
```

Use the returned `token` as `Authorization: Bearer <token>` on protected routes.

## Single-device login — how it works

- Every JWT carries a unique `jti`.
- On login, Redis key `admin_session:{admin_id}` is overwritten with the new `jti` (TTL = token lifetime).
- Every protected request does: decode JWT (no I/O) → 1 Redis `GET` to confirm the token's `jti` still matches.
- Logging in on a second device overwrites the Redis value, so the first device's token fails that check on its very next request — no Postgres hit needed to enforce it.

## DB call budget (per request)

- Login: 1 `select`
- Register: 1 `select` (dupe check) + 1 `insert`
- Any protected route's auth check: **0** DB calls — just JWT decode + 1 Redis `GET`
