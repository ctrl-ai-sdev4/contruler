"""Read-only PostgreSQL SSL/schema probe. Never print credentials or raw DB errors."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from capability_server.db_config import DatabaseSettings, db_environment

AXES = ("action", "resource", "data", "scope", "side_effect", "privilege", "egress", "impact")


def smoke():
    import psycopg
    settings = DatabaseSettings.load()
    with settings.connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
            cursor.execute("SELECT 1, current_database()")
            one, database = cursor.fetchone()
            if one != 1 or database != settings.dbname or not connection.pgconn.ssl_in_use:
                raise RuntimeError("SSL/database validation failed")
            cursor.execute("SELECT to_regclass('public.static_capability_profiles') IS NOT NULL")
            if not cursor.fetchone()[0]:
                raise RuntimeError("Expected table is missing")
            cursor.execute("""SELECT column_name, data_type, is_nullable FROM information_schema.columns
                              WHERE table_schema = 'public' AND table_name = 'static_capability_profiles'""")
            columns = {name: {"type": kind, "nullable": nullable} for name, kind, nullable in cursor.fetchall()}
            for name in (*AXES, "core_result"):
                if columns.get(name, {}).get("type") != "jsonb":
                    raise RuntimeError("Expected JSONB column missing or incompatible: " + name)
            if columns.get("integrity_digest", {}).get("type") != "text":
                raise RuntimeError("Expected integrity_digest TEXT column is missing")
            cursor.execute("SELECT count(*) FROM public.static_capability_profiles")
            count = cursor.fetchone()[0]
    return {"driver_import": True, "ssl": True, "select_1": True, "database_match": True,
            "table_select": True, "row_count": count, "columns": columns, "passed": True}


def main():
    values = db_environment()
    print(json.dumps({name: "SET" if value else "NOT SET" for name, value in values.items()}, indent=2))
    try:
        report = smoke()
    except Exception as exc:
        # Category only: never print exception text, traceback or settings.
        print(json.dumps({"passed": False, "error_type": type(exc).__name__,
                          "sqlstate": getattr(exc, "sqlstate", None)}))
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
