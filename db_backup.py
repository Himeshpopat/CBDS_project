"""WAL-safe SQLite online backup, integrity verification, and recovery utilities."""

import argparse
from datetime import datetime, timezone
import os
import shutil
import sqlite3
import sys

from config import DEFAULT_DB_PATH, DIRECT_DATABASE_URL, logger, normalize_postgres_url


def verify_postgres_schema(direct_url: str | None = None) -> tuple[bool, str]:
    """Verify PostgreSQL connectivity and presence of all expected CBDS tables, indexes, and view."""
    import psycopg
    from psycopg.rows import dict_row

    dsn = normalize_postgres_url(direct_url) if direct_url else DIRECT_DATABASE_URL
    if not dsn:
        return False, "DIRECT_DATABASE_URL is not configured."

    expected_tables = {"users", "test_results", "otp_codes", "login_attempts"}
    expected_indexes = {
        "idx_users_email",
        "idx_users_username",
        "idx_test_results_user_id",
        "idx_test_results_user_id_desc",
        "idx_test_results_user_type_id",
        "idx_test_results_diagnosis",
        "idx_otp_codes_lookup",
    }
    try:
        with psycopg.connect(dsn, row_factory=dict_row, connect_timeout=15) as conn:
            tables = {
                r["tablename"]
                for r in conn.execute(
                    "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
                ).fetchall()
            }
            indexes = {
                r["indexname"]
                for r in conn.execute(
                    "SELECT indexname FROM pg_indexes WHERE schemaname = 'public'"
                ).fetchall()
            }
            views = {
                r["table_name"]
                for r in conn.execute(
                    "SELECT table_name FROM information_schema.views WHERE table_schema = 'public'"
                ).fetchall()
            }
        missing_tables = expected_tables - tables
        missing_indexes = expected_indexes - indexes
        missing_view = "user_test_records" not in views
        if missing_tables or missing_indexes or missing_view:
            return (
                False,
                f"Missing schema objects: tables={sorted(missing_tables)} "
                f"indexes={sorted(missing_indexes)} view_missing={missing_view}",
            )
        return True, "All 4 tables, 7 indexes, and user_test_records view verified."
    except psycopg.Error as exc:
        return False, f"PostgreSQL verification error: {type(exc).__name__}"


def verify_database_integrity(db_path: str) -> tuple[bool, str]:
    """Run SQLite PRAGMA integrity_check on db_path."""
    if not os.path.exists(db_path):
        return False, f"Database file does not exist: {db_path}"
    conn = sqlite3.connect(db_path, timeout=15.0)
    try:
        rows = conn.execute("PRAGMA integrity_check").fetchall()
        messages = [r[0] for r in rows if r]
        ok = messages == ["ok"]
        return ok, "; ".join(messages) or "empty integrity check result"
    except sqlite3.Error as exc:
        return False, f"SQLite error during integrity_check: {type(exc).__name__}"
    finally:
        conn.close()


def backup_database(
    source_path: str | None = None,
    backup_dir: str | None = None,
    keep_last: int = 10,
) -> str:
    """
    Create a consistent online backup of the SQLite database (safe in WAL mode),
    verify its integrity, and prune older backups beyond keep_last.
    """
    src = source_path or os.environ.get("CBDS_DB_PATH") or DEFAULT_DB_PATH
    if not os.path.exists(src):
        raise FileNotFoundError(f"Source database not found: {src}")

    dest_dir = backup_dir or os.path.join(os.path.dirname(os.path.abspath(src)), "backups")
    os.makedirs(dest_dir, exist_ok=True)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%SZ")
    dest_path = os.path.join(dest_dir, f"cbds_backup_{stamp}.db")
    counter = 1
    while os.path.exists(dest_path):
        dest_path = os.path.join(dest_dir, f"cbds_backup_{stamp}_{counter}.db")
        counter += 1

    src_conn = sqlite3.connect(src, timeout=30.0)
    dst_conn = sqlite3.connect(dest_path, timeout=30.0)
    try:
        src_conn.backup(dst_conn)
        dst_conn.commit()
    finally:
        dst_conn.close()
        src_conn.close()

    ok, msg = verify_database_integrity(dest_path)
    if not ok:
        if os.path.exists(dest_path):
            os.remove(dest_path)
        raise RuntimeError(f"Backup failed integrity check: {msg}")

    if keep_last > 0:
        prune_backups(dest_dir, keep_last=keep_last)

    logger.info("SQLite backup created and verified: %s", os.path.basename(dest_path))
    return dest_path


def prune_backups(backup_dir: str, keep_last: int = 10) -> int:
    """Keep the newest keep_last cbds_backup_*.db files and remove older ones."""
    if not os.path.isdir(backup_dir) or keep_last < 1:
        return 0
    files = sorted(
        (
            os.path.join(backup_dir, f)
            for f in os.listdir(backup_dir)
            if f.startswith("cbds_backup_") and f.endswith(".db")
        ),
        key=lambda p: os.path.getmtime(p),
        reverse=True,
    )
    removed = 0
    for stale in files[keep_last:]:
        try:
            os.remove(stale)
            removed += 1
        except OSError:
            pass
    return removed


def restore_database(backup_path: str, target_path: str | None = None) -> str:
    """
    Verify backup_path integrity and safely restore it into target_path using
    SQLite's online backup API (falling back to atomic replacement if target is corrupt).
    """
    ok, msg = verify_database_integrity(backup_path)
    if not ok:
        raise RuntimeError(f"Cannot restore from invalid backup ({msg})")

    dst = target_path or os.environ.get("CBDS_DB_PATH") or DEFAULT_DB_PATH
    dst_dir = os.path.dirname(os.path.abspath(dst))
    if dst_dir:
        os.makedirs(dst_dir, exist_ok=True)

    # Save a pre-restore safety copy if target exists
    if os.path.exists(dst):
        pre_restore = f"{dst}.pre_restore"
        shutil.copy2(dst, pre_restore)

    # Remove stale WAL/SHM sidecars if replacing a damaged DB
    for suffix in ("-wal", "-shm"):
        sidecar = dst + suffix
        if os.path.exists(sidecar):
            try:
                os.remove(sidecar)
            except OSError:
                pass

    tmp_restore = f"{dst}.restoring"
    src_conn = sqlite3.connect(backup_path, timeout=30.0)
    tmp_conn = sqlite3.connect(tmp_restore, timeout=30.0)
    try:
        src_conn.backup(tmp_conn)
        tmp_conn.commit()
    finally:
        tmp_conn.close()
        src_conn.close()

    ok_restored, msg_restored = verify_database_integrity(tmp_restore)
    if not ok_restored:
        if os.path.exists(tmp_restore):
            os.remove(tmp_restore)
        raise RuntimeError(f"Restored DB failed integrity check: {msg_restored}")

    os.replace(tmp_restore, dst)
    logger.info("SQLite database restored from verified backup: %s", os.path.basename(backup_path))
    return dst


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CBDS SQLite backup & recovery tool")
    sub = parser.add_subparsers(dest="command", required=True)

    p_bak = sub.add_parser("backup", help="Create a verified online SQLite backup")
    p_bak.add_argument("--db", default=None, help="Source SQLite DB path")
    p_bak.add_argument("--dir", default=None, help="Backup directory")
    p_bak.add_argument("--keep", type=int, default=10, help="Number of backups to retain")

    p_ver = sub.add_parser("verify", help="Verify SQLite database integrity")
    p_ver.add_argument("path", help="SQLite DB or backup file path")

    p_res = sub.add_parser("restore", help="Restore SQLite database from a backup")
    p_res.add_argument("backup_file", help="Path to backup .db file")
    p_res.add_argument("--db", default=None, help="Target SQLite DB path")

    p_pg = sub.add_parser("verify-pg", help="Verify PostgreSQL schema via DIRECT_DATABASE_URL")
    p_pg.add_argument("--url", default=None, help="Direct PostgreSQL URL override")

    args = parser.parse_args(argv)
    if args.command == "backup":
        out = backup_database(args.db, args.dir, keep_last=args.keep)
        print(f"Backup verified: {out}")
        return 0
    if args.command == "verify":
        ok, msg = verify_database_integrity(args.path)
        print(f"Integrity {'OK' if ok else 'FAILED'}: {msg}")
        return 0 if ok else 1
    if args.command == "restore":
        out = restore_database(args.backup_file, args.db)
        print(f"Database restored and verified: {out}")
        return 0
    if args.command == "verify-pg":
        ok, msg = verify_postgres_schema(args.url)
        print(f"PostgreSQL Schema {'OK' if ok else 'FAILED'}: {msg}")
        return 0 if ok else 1
    return 1


if __name__ == "__main__":
    sys.exit(main())
