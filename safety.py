"""Four independent safety layers. A query must pass all four to run.

1. Single statement      - no stacked queries ("SELECT 1; DROP TABLE x").
2. Read-only verb        - must start with SELECT or WITH; write/DDL keywords rejected.
3. Table allowlist       - only tables the agent is allowed to see.
4. SQLite authorizer     - enforced by the database engine itself, so even a query
                           that slips past 1-3 cannot write, attach or change pragmas.
Plus: a hard row cap and a statement timeout.
"""
import re
import sqlite3

ALLOWED_TABLES = {"customers", "products", "orders"}
FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|replace|attach|detach|pragma|vacuum|reindex|truncate|grant)\b",
    re.IGNORECASE,
)
MAX_ROWS = 500


class UnsafeQueryError(ValueError):
    """Raised when a query fails a safety layer. `layer` names which one."""

    def __init__(self, layer: str, message: str):
        super().__init__(f"[{layer}] {message}")
        self.layer = layer


def _strip_strings_and_comments(sql: str) -> str:
    sql = re.sub(r"--[^\n]*", " ", sql)
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    return re.sub(r"'(?:[^']|'')*'", "''", sql)


def check_static(sql: str) -> str:
    """Layers 1-3. Returns the cleaned SQL or raises UnsafeQueryError."""
    cleaned = sql.strip().rstrip(";").strip()
    bare = _strip_strings_and_comments(cleaned)
    if ";" in bare:
        raise UnsafeQueryError("single-statement", "multiple statements are not allowed")
    if not re.match(r"^\s*(select|with)\b", bare, re.IGNORECASE):
        raise UnsafeQueryError("read-only", "only SELECT queries are allowed")
    if FORBIDDEN.search(bare):
        raise UnsafeQueryError("read-only", "write or DDL keyword found")
    referenced = {m.lower() for m in re.findall(r"\b(?:from|join)\s+([A-Za-z_][A-Za-z0-9_]*)", bare, re.IGNORECASE)}
    ctes = {m.lower() for m in re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\s+as\s*\(", bare, re.IGNORECASE)}
    unknown = referenced - ALLOWED_TABLES - ctes
    if unknown:
        raise UnsafeQueryError("table-allowlist", f"table(s) not allowed: {sorted(unknown)}")
    return cleaned


def _authorizer(action, arg1, arg2, db_name, trigger):
    allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}
    if action in allowed:
        if action == sqlite3.SQLITE_READ and arg1 and arg1.lower() not in ALLOWED_TABLES and not arg1.startswith("sqlite_"):
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    if action == getattr(sqlite3, "SQLITE_RECURSIVE", -1):
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def run_readonly(conn: sqlite3.Connection, sql: str, timeout_steps: int = 2_000_000):
    """Runs SQL behind all four layers. Returns (columns, rows)."""
    cleaned = check_static(sql)
    steps = {"n": 0}

    def _progress():
        steps["n"] += 1
        return 1 if steps["n"] > timeout_steps // 1000 else 0

    conn.set_authorizer(_authorizer)
    conn.set_progress_handler(_progress, 1000)
    try:
        cur = conn.execute(cleaned)
        rows = cur.fetchmany(MAX_ROWS)
        cols = [d[0] for d in cur.description] if cur.description else []
        return cols, rows
    except sqlite3.DatabaseError as e:
        if "not authorized" in str(e):
            raise UnsafeQueryError("sqlite-authorizer", str(e)) from e
        raise
    finally:
        conn.set_authorizer(None)
        conn.set_progress_handler(None, 0)
