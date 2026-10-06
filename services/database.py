"""
Single source of truth for all database access (Supabase / Postgres + PostGIS).

Every route file (admin, student, teacher, driver) should talk to the DB
ONLY through this class. Do not instantiate a Supabase client anywhere else.

Why a classmethod + cached client pattern:
- Supabase client is thread-safe and cheap to reuse -> create it once per process.
- Keeps every route file down to `Database.select(...)`, `Database.insert(...)`
  with no boilerplate, so adding student/teacher/driver routes later is trivial.
"""

from supabase import create_client, Client
from postgrest.exceptions import APIError
from config import Config


class DatabaseError(Exception):
    """
    Wraps Postgres/Postgrest errors so route files never need to know about
    postgrest internals. Common `code` values (Postgres SQLSTATE):
      23505 -> unique_violation   (e.g. duplicate email)
      23503 -> foreign_key_violation (e.g. bad stop_id)
    """

    def __init__(self, message: str, code: str | None = None, details: str | None = None):
        self.message = message
        self.code = code
        self.details = details
        super().__init__(message)


class Database:
    _client: Client = None

    # ------------------------------------------------------------------ #
    # Connection
    # ------------------------------------------------------------------ #
    @classmethod
    def get_client(cls) -> Client:
        if cls._client is None:
            cls._client = create_client(
                Config.SUPABASE_URL, Config.SUPABASE_SERVICE_ROLE_KEY
            )
        return cls._client

    @staticmethod
    def _run(query):
        """Executes a query, translating postgrest errors into DatabaseError."""
        try:
            return query.execute()
        except APIError as e:
            raise DatabaseError(e.message, code=e.code, details=e.details) from e

    # ------------------------------------------------------------------ #
    # Generic CRUD (covers ~95% of needs across all roles)
    # ------------------------------------------------------------------ #
    @classmethod
    def insert(cls, table: str, data: dict | list[dict]):
        """Insert one row (dict) or many rows (list of dict) in a SINGLE round trip.
        Raises DatabaseError on constraint violations (duplicate/FK/etc)."""
        res = cls._run(cls.get_client().table(table).insert(data))
        return res.data

    @classmethod
    def select(
        cls,
        table: str,
        filters: dict | None = None,
        columns: str = "*",
        single: bool = False,
        limit: int | None = None,
        order_by: str | None = None,
        desc: bool = False,
    ):
        """
        filters: equality filters, e.g. {"email": "x@y.com", "is_active": True}.
          A list/tuple value does an "IN" match instead, e.g.
          {"email": ["a@x.com", "b@x.com"]} -> one query for many rows,
          handy for bulk-duplicate checks instead of one query per row.
        single: return one row (or None) instead of a list
        """
        query = cls.get_client().table(table).select(columns)

        if filters:
            for key, value in filters.items():
                if isinstance(value, (list, tuple, set)):
                    query = query.in_(key, list(value))
                else:
                    query = query.eq(key, value)

        if order_by:
            query = query.order(order_by, desc=desc)

        if limit:
            query = query.limit(limit)

        res = query.execute()
        data = res.data

        if single:
            return data[0] if data else None
        return data

    @classmethod
    def update(cls, table: str, filters: dict, data: dict):
        """filters select which rows to update, data is the patch to apply."""
        query = cls.get_client().table(table).update(data)
        for key, value in filters.items():
            query = query.eq(key, value)
        res = cls._run(query)
        return res.data

    @classmethod
    def delete(cls, table: str, filters: dict):
        query = cls.get_client().table(table).delete()
        for key, value in filters.items():
            query = query.eq(key, value)
        res = cls._run(query)
        return res.data

    @classmethod
    def count(cls, table: str, filters: dict | None = None) -> int:
        """Cheap existence/row-count check (e.g. 'does any admin exist yet?')."""
        query = cls.get_client().table(table).select("id", count="exact")
        if filters:
            for key, value in filters.items():
                query = query.eq(key, value)
        res = query.execute()
        return res.count or 0

    @classmethod
    def select_in(cls, table: str, column: str, values: list, columns: str = "*"):
        """
        Bulk lookup: WHERE column IN (values). One round trip instead of N.
        Used e.g. to check which of a batch of emails already exist before
        a bulk insert.
        """
        if not values:
            return []
        res = cls.get_client().table(table).select(columns).in_(column, values).execute()
        return res.data

    @classmethod
    def rpc(cls, fn_name: str, params: dict | None = None):
        """Call a Postgres function (useful later for PostGIS distance/ETA queries)."""
        res = cls.get_client().rpc(fn_name, params or {}).execute()
        return res.data