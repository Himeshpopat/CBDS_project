"""Database management supporting Neon PostgreSQL (Psycopg 3) and local SQLite fallback."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import sqlite3
import sys
import threading
import time as _time

from flask import current_app, has_app_context
import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from config import (
    DATABASE_URL,
    DB_POOL_MAX_IDLE,
    DB_POOL_MAX_LIFETIME,
    DB_POOL_MAX_SIZE,
    DB_POOL_MIN_SIZE,
    DB_POOL_TIMEOUT,
    DEFAULT_DB_PATH,
    DIRECT_DATABASE_URL,
    logger,
    normalize_postgres_url,
)

DBError = (psycopg.Error, sqlite3.Error)
DBIntegrityError = (psycopg.IntegrityError, sqlite3.IntegrityError)

_GLOBAL_STATS_CACHE: dict = {}
_POOL_LOCK = threading.Lock()
_PG_POOLS: dict[str, ConnectionPool] = {}


def _app_config_value(key: str, default):
    if has_app_context():
        return current_app.config.get(key, default)
    app_mod = sys.modules.get("app")
    if app_mod is not None and hasattr(app_mod, "app"):
        return app_mod.app.config.get(key, default)
    return default


def _active_database_url() -> str:
    val = _app_config_value("DATABASE_URL", DATABASE_URL)
    return normalize_postgres_url(val) if val else ""


def _active_direct_database_url() -> str:
    val = _app_config_value("DIRECT_DATABASE_URL", DIRECT_DATABASE_URL)
    return normalize_postgres_url(val) if val else ""


def is_postgres() -> bool:
    """Return True when a PostgreSQL DATABASE_URL is active."""
    return bool(_active_database_url())


def _resolve_db_path(db_path: str | None = None) -> str:
    """Resolve active SQLite database path for local development/testing fallback."""
    if db_path:
        return db_path
    return _app_config_value("DB_PATH", DEFAULT_DB_PATH)


def convert_pg_to_sqlite_placeholders(sql: str) -> str:
    """
    Token-aware SQL converter transforming Psycopg %s placeholders to SQLite ?
    while preserving single-quoted strings, double-quoted identifiers, and SQL comments.
    """
    out: list[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]

        # Single-quoted string literal ('...' with '' or \' escapes)
        if ch == "'":
            out.append(ch)
            i += 1
            while i < n:
                c = sql[i]
                out.append(c)
                if c == "'" and i + 1 < n and sql[i + 1] == "'":
                    out.append(sql[i + 1])
                    i += 2
                    continue
                if c == "\\" and i + 1 < n:
                    out.append(sql[i + 1])
                    i += 2
                    continue
                if c == "%" and i + 1 < n and sql[i + 1] == "%":
                    # Psycopg '%%' is a literal percent sign; mirror that on SQLite.
                    i += 2
                    continue
                i += 1
                if c == "'":
                    break
            continue

        # Double-quoted identifier ("..." with "" escapes)
        if ch == '"':
            out.append(ch)
            i += 1
            while i < n:
                c = sql[i]
                out.append(c)
                if c == '"' and i + 1 < n and sql[i + 1] == '"':
                    out.append(sql[i + 1])
                    i += 2
                    continue
                i += 1
                if c == '"':
                    break
            continue

        # Line comment (-- ... newline)
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            while i < n and sql[i] != "\n":
                out.append(sql[i])
                i += 1
            continue

        # Block comment (/* ... */)
        if ch == "/" and i + 1 < n and sql[i + 1] == "*":
            out.append("/*")
            i += 2
            while i < n:
                if sql[i] == "*" and i + 1 < n and sql[i + 1] == "/":
                    out.append("*/")
                    i += 2
                    break
                out.append(sql[i])
                i += 1
            continue

        # Escaped literal percent (%%) outside quotes and comments
        if ch == "%" and i + 1 < n and sql[i + 1] == "%":
            out.append("%")
            i += 2
            continue

        # Parameter placeholder %s outside quotes and comments
        if ch == "%" and i + 1 < n and sql[i + 1] == "s":
            out.append("?")
            i += 2
            continue

        out.append(ch)
        i += 1

    return "".join(out)


class _SQLiteCompatConn:
    """Thin SQLite wrapper translating Psycopg %s placeholders cleanly."""

    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    def execute(self, sql: str, params=()):
        translated = convert_pg_to_sqlite_placeholders(sql)
        return self._conn.execute(translated, params)

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()


def _get_pg_pool(dsn: str) -> ConnectionPool:
    """Lazily create and return a Psycopg 3 connection pool for the given DSN."""
    with _POOL_LOCK:
        pool = _PG_POOLS.get(dsn)
        if pool is None:
            pool = ConnectionPool(
                conninfo=dsn,
                min_size=DB_POOL_MIN_SIZE,
                max_size=DB_POOL_MAX_SIZE,
                open=True,
                timeout=DB_POOL_TIMEOUT,
                max_lifetime=DB_POOL_MAX_LIFETIME,
                max_idle=DB_POOL_MAX_IDLE,
                check=ConnectionPool.check_connection,
                kwargs={"row_factory": dict_row, "prepare_threshold": None},
            )
            _PG_POOLS[dsn] = pool
        return pool


def close_pg_pools() -> None:
    """Close all active Psycopg connection pools cleanly."""
    with _POOL_LOCK:
        pools = list(_PG_POOLS.values())
        _PG_POOLS.clear()
    for pool in pools:
        try:
            pool.close()
        except Exception as exc:
            logger.debug("Ignoring pool close error: %s", type(exc).__name__)


@contextmanager
def get_db(db_path: str | None = None):
    """Yield a managed PostgreSQL (pooled) or SQLite connection with transaction handling."""
    pg_url = _active_database_url() if not db_path else ""
    if pg_url:
        pool = _get_pg_pool(pg_url)
        with pool.connection() as conn:
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return

    raw_conn = sqlite3.connect(_resolve_db_path(db_path), timeout=15.0)
    raw_conn.row_factory = sqlite3.Row
    raw_conn.execute("PRAGMA foreign_keys = ON")
    compat = _SQLiteCompatConn(raw_conn)
    try:
        yield compat
        compat.commit()
    except Exception:
        compat.rollback()
        raise
    finally:
        compat.close()


def _init_postgres_schema(direct_dsn: str) -> None:
    """Create the complete fresh PostgreSQL schema, indexes, and view via direct connection."""
    with psycopg.connect(
        direct_dsn, row_factory=dict_row, prepare_threshold=None, connect_timeout=15
    ) as conn:
        # 1. Users table
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                name TEXT NOT NULL,
                username TEXT UNIQUE NOT NULL,
                email TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL,
                age INTEGER,
                gender TEXT,
                session_version INTEGER NOT NULL DEFAULT 1,
                failed_login_attempts INTEGER NOT NULL DEFAULT 0,
                locked_until TEXT,
                created_at TEXT
            )
            """
        )

        # 2. test_results table with foreign key to users(id) ON DELETE CASCADE
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS test_results (
                id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                test_type TEXT NOT NULL,
                score INTEGER NOT NULL,
                total_questions INTEGER NOT NULL,
                diagnosis TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                answers_json TEXT,
                report_data TEXT,
                user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                username TEXT DEFAULT 'Guest'
            )
            """
        )

        # 3. Server-side OTP storage table
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS otp_codes (
                id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                email TEXT NOT NULL,
                purpose TEXT NOT NULL,
                code_hash TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                used INTEGER NOT NULL DEFAULT 0,
                verified_token_hash TEXT,
                verified_expires_at TEXT,
                token_used INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )

        # 4. IP-based progressive login lockout table
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS login_attempts (
                ip TEXT PRIMARY KEY,
                failed_count INTEGER NOT NULL DEFAULT 0,
                locked_until TEXT,
                last_attempt_at TEXT NOT NULL
            )
            """
        )

        # 5. Indexes (7 total, matching SQLite schema)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_users_email ON users(email)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_users_username ON users(username)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_test_results_user_id ON test_results(user_id)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_test_results_user_id_desc "
            "ON test_results(user_id, id DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_test_results_user_type_id "
            "ON test_results(user_id, test_type, id DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_test_results_diagnosis "
            "ON test_results(diagnosis)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_otp_codes_lookup "
            "ON otp_codes(email, purpose, created_at)"
        )

        # 6. View (COALESCE replaces SQLite IFNULL)
        conn.execute(
            """
            CREATE OR REPLACE VIEW user_test_records AS
            SELECT
                test_results.id AS "Test_ID",
                COALESCE(users.name, 'Guest') AS "Patient_Name",
                COALESCE(users.email, 'No Email (Guest)') AS "Email",
                test_results.test_type AS "Test_Type",
                test_results.score AS "Score",
                test_results.total_questions AS "Total",
                test_results.diagnosis AS "Diagnosis",
                test_results.timestamp AS "Time_Taken"
            FROM test_results
            LEFT JOIN users ON test_results.user_id = users.id
            ORDER BY test_results.timestamp DESC
            """
        )
        conn.commit()
    logger.info("PostgreSQL schema initialized via direct connection.")


def _init_sqlite_schema(db_path: str | None = None) -> None:
    """Initialize local SQLite database for development/testing fallback."""
    conn = sqlite3.connect(_resolve_db_path(db_path), timeout=15.0)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    try:
        c.execute("PRAGMA journal_mode = WAL")
    except sqlite3.Error:
        pass

    c.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            username TEXT UNIQUE NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            age INTEGER,
            gender TEXT,
            session_version INTEGER NOT NULL DEFAULT 1,
            failed_login_attempts INTEGER NOT NULL DEFAULT 0,
            locked_until TEXT,
            created_at TEXT
        )
        """
    )

    c.execute("PRAGMA table_info(users)")
    user_cols = {col[1] for col in c.fetchall()}
    if "session_version" not in user_cols:
        c.execute(
            "ALTER TABLE users ADD COLUMN session_version INTEGER NOT NULL DEFAULT 1"
        )
    if "failed_login_attempts" not in user_cols:
        c.execute(
            "ALTER TABLE users ADD COLUMN failed_login_attempts INTEGER NOT NULL DEFAULT 0"
        )
    if "locked_until" not in user_cols:
        c.execute("ALTER TABLE users ADD COLUMN locked_until TEXT")
    if "created_at" not in user_cols:
        c.execute("ALTER TABLE users ADD COLUMN created_at TEXT")

    c.execute(
        """
        CREATE TABLE IF NOT EXISTS test_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            test_type TEXT NOT NULL,
            score INTEGER NOT NULL,
            total_questions INTEGER NOT NULL,
            diagnosis TEXT NOT NULL,
            timestamp TEXT NOT NULL,
            answers_json TEXT,
            report_data TEXT,
            user_id INTEGER,
            username TEXT DEFAULT 'Guest',
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )
        """
    )

    c.execute(
        """
        CREATE VIEW IF NOT EXISTS user_test_records AS
        SELECT
            test_results.id AS Test_ID,
            COALESCE(users.name, 'Guest') AS Patient_Name,
            COALESCE(users.email, 'No Email (Guest)') AS Email,
            test_results.test_type AS Test_Type,
            test_results.score AS Score,
            test_results.total_questions AS Total,
            test_results.diagnosis AS Diagnosis,
            test_results.timestamp AS Time_Taken
        FROM test_results
        LEFT JOIN users ON test_results.user_id = users.id
        ORDER BY test_results.timestamp DESC
        """
    )

    c.execute(
        """
        CREATE TABLE IF NOT EXISTS otp_codes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL,
            purpose TEXT NOT NULL,
            code_hash TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            used INTEGER NOT NULL DEFAULT 0,
            verified_token_hash TEXT,
            verified_expires_at TEXT,
            token_used INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
        """
    )

    c.execute(
        """
        CREATE TABLE IF NOT EXISTS login_attempts (
            ip TEXT PRIMARY KEY,
            failed_count INTEGER NOT NULL DEFAULT 0,
            locked_until TEXT,
            last_attempt_at TEXT NOT NULL
        )
        """
    )

    c.execute("CREATE INDEX IF NOT EXISTS idx_users_email ON users(email)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_users_username ON users(username)")
    c.execute(
        "CREATE INDEX IF NOT EXISTS idx_test_results_user_id ON test_results(user_id)"
    )
    c.execute(
        "CREATE INDEX IF NOT EXISTS idx_test_results_user_id_desc "
        "ON test_results(user_id, id DESC)"
    )
    c.execute(
        "CREATE INDEX IF NOT EXISTS idx_test_results_user_type_id "
        "ON test_results(user_id, test_type, id DESC)"
    )
    c.execute(
        "CREATE INDEX IF NOT EXISTS idx_test_results_diagnosis "
        "ON test_results(diagnosis)"
    )
    c.execute(
        "CREATE INDEX IF NOT EXISTS idx_otp_codes_lookup "
        "ON otp_codes(email, purpose, created_at)"
    )

    conn.commit()
    conn.close()


def init_db(db_path: str | None = None, direct_url: str | None = None) -> None:
    """
    Initialize database schema.
    When PostgreSQL is active, strictly requires DIRECT_DATABASE_URL (never falls back to pooled URL).
    """
    if not db_path and is_postgres():
        direct_dsn = normalize_postgres_url(direct_url) if direct_url else _active_direct_database_url()
        if not direct_dsn:
            raise RuntimeError(
                "DIRECT_DATABASE_URL is required for PostgreSQL schema initialization. "
                "Do not run schema migrations through the pooled DATABASE_URL."
            )
        _init_postgres_schema(direct_dsn)
        return
    _init_sqlite_schema(db_path)


def _invalidate_global_stats_cache() -> None:
    _GLOBAL_STATS_CACHE.clear()


def _get_global_stats() -> dict:
    """Aggregate global screening counts across all stored test results with short TTL cache."""
    db_key = _active_database_url() or _resolve_db_path()
    now_mono = _time.monotonic()
    cached = _GLOBAL_STATS_CACHE.get(db_key)
    if cached and now_mono < cached["expires"]:
        return cached["value"]

    with get_db() as conn:
        total_raw = conn.execute(
            "SELECT COUNT(*) AS cnt FROM test_results"
        ).fetchone()["cnt"]
        stats_rows = conn.execute(
            "SELECT diagnosis, COUNT(*) AS count FROM test_results "
            "WHERE COALESCE(diagnosis, '') NOT LIKE '%%Inconclusive%%' "
            "AND COALESCE(diagnosis, '') NOT LIKE '%%Insufficient%%' "
            "GROUP BY diagnosis"
        ).fetchall()

    merged_stats = {}
    valid_total = 0
    for row in stats_rows:
        raw_diag = row["diagnosis"] if row["diagnosis"] else "Normal Color Vision"
        clean_diag = (
            raw_diag.replace("blind", "Blind").replace("weak", "Weak").strip()
        )
        cnt = row["count"]
        merged_stats[clean_diag] = merged_stats.get(clean_diag, 0) + cnt
        valid_total += cnt

    result = {
        "total": valid_total,
        "total_raw": total_raw,
        "inconclusive_count": max(0, total_raw - valid_total),
        "labels": list(merged_stats.keys()),
        "data": list(merged_stats.values()),
    }
    _GLOBAL_STATS_CACHE[db_key] = {"expires": now_mono + 30.0, "value": result}
    return result


def save_test_result(
    test_type: str,
    score: int,
    total: int,
    diagnosis: str,
    answers_json: str = None,
    report_data: dict = None,
) -> int:
    """Save a test result to the database. Returns the new row id."""
    from flask import session

    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    report_str = json.dumps(report_data) if report_data else None
    user_id = session.get("user_id")
    username = session.get("user_name") or "Guest"

    with get_db() as conn:
        row = conn.execute(
            "INSERT INTO test_results "
            "(test_type, score, total_questions, diagnosis, timestamp, answers_json, report_data, user_id, username) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (
                test_type,
                score,
                total,
                diagnosis,
                ts,
                answers_json,
                report_str,
                user_id,
                username,
            ),
        ).fetchone()
        row_id = row["id"]

        if not user_id:
            cutoff_ts = (datetime.now(timezone.utc) - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
            conn.execute(
                "DELETE FROM test_results WHERE user_id IS NULL AND id != %s AND timestamp < %s",
                (row_id, cutoff_ts),
            )

    if not user_id:
        session["guest_test_id"] = row_id
        guest_ids = list(session.get("guest_test_ids") or [])
        if row_id not in guest_ids:
            guest_ids.append(row_id)
        session["guest_test_ids"] = guest_ids[-10:]

    _invalidate_global_stats_cache()
    return row_id


def store_report(report: dict) -> None:
    """Store the latest report in the session so result.html can display it."""
    from flask import session

    session["last_report"] = report


def get_all_test_results(user_id, include_payloads: bool = True):
    """Fetch all test results belonging strictly to user_id."""
    if not user_id:
        return []
    with get_db() as conn:
        if include_payloads:
            rows = conn.execute(
                "SELECT id, test_type, score, total_questions, diagnosis, timestamp, answers_json, report_data "
                "FROM test_results WHERE user_id = %s ORDER BY id DESC",
                (user_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, test_type, score, total_questions, diagnosis, timestamp "
                "FROM test_results WHERE user_id = %s ORDER BY id DESC",
                (user_id,),
            ).fetchall()
    return [dict(row) for row in rows]


def _get_latest_modality_rows(user_id) -> list[dict]:
    """Fetch at most 1 latest row (with report_data) per test_type for user_id."""
    if not user_id:
        return []
    with get_db() as conn:
        rows = conn.execute(
            "SELECT id, test_type, score, total_questions, diagnosis, timestamp, report_data "
            "FROM test_results WHERE id IN ("
            "  SELECT MAX(id) FROM test_results WHERE user_id = %s GROUP BY test_type"
            ") ORDER BY id DESC",
            (user_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def get_test_result_by_id(result_id: int) -> dict | None:
    """Fetch a single test result by id (including user_id for ownership checks)."""
    with get_db() as conn:
        row = conn.execute(
            "SELECT id, test_type, score, total_questions, diagnosis, timestamp, "
            "answers_json, report_data, user_id "
            "FROM test_results WHERE id = %s",
            (result_id,),
        ).fetchone()
    return dict(row) if row else None


def _guest_session_ids() -> set[int]:
    """Return the integer test ids recorded in the current guest session."""
    from flask import session

    ids: set[int] = set()
    for gid in list(session.get("guest_test_ids") or []) + [session.get("guest_test_id")]:
        if isinstance(gid, int) and not isinstance(gid, bool):
            ids.add(gid)
    return ids


def guest_has_session_data() -> bool:
    """True when a not-logged-in visitor has screening results saved in this session."""
    from flask import session

    return not session.get("user_id") and bool(_guest_session_ids())


def get_guest_session_results(include_payloads: bool = False) -> list[dict]:
    """Rows (newest first) for the current guest session; never other guests' rows."""
    guest_ids = sorted(_guest_session_ids(), reverse=True)
    if not guest_ids:
        return []
    # Static per-id lookups (a guest session holds at most ~11 ids) keep the SQL free of
    # string formatting.
    rows = []
    with get_db() as conn:
        for gid in guest_ids:
            if include_payloads:
                row = conn.execute(
                    "SELECT id, test_type, score, total_questions, diagnosis, timestamp, report_data "
                    "FROM test_results WHERE id = %s AND user_id IS NULL",
                    (gid,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT id, test_type, score, total_questions, diagnosis, timestamp "
                    "FROM test_results WHERE id = %s AND user_id IS NULL",
                    (gid,),
                ).fetchone()
            if row is not None:
                rows.append(row)
    return [dict(r) for r in rows]


def _get_user_or_guest_tests() -> list[dict]:
    """Return latest-per-modality test rows owned by the logged-in user or current guest session."""
    from flask import session

    user_id = session.get("user_id")
    if user_id:
        return _get_latest_modality_rows(user_id)
    return get_guest_session_results(include_payloads=True)


def _get_authorized_report(report_id: int) -> dict | None:
    """
    Verify that report_id belongs to the current logged-in user, or to the
    guest session that created it. Returns None otherwise (callers abort 404).
    """
    from flask import session

    row = get_test_result_by_id(report_id)
    if not row:
        return None
    user_id = session.get("user_id")
    if user_id is not None:
        return row if row.get("user_id") == user_id else None

    guest_ids = set(session.get("guest_test_ids") or [])
    if session.get("guest_test_id") is not None:
        guest_ids.add(session.get("guest_test_id"))
    if row.get("user_id") is None and row["id"] in guest_ids:
        return row
    return None


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "init":
        init_db()
        print("Database schema initialized successfully.")
    else:
        print("Usage: python db.py init")
        sys.exit(1)
