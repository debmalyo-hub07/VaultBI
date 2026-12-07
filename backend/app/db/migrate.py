"""Ordered SQL migration runner for db/migrations/*.sql using DATABASE_URL_DIRECT."""

from __future__ import annotations

from pathlib import Path

import psycopg

from app.db.connection import DEFAULT_SEARCH_PATH, connect_direct, set_search_path

DEFAULT_MIGRATIONS_DIR = Path(__file__).resolve().parents[3] / "db" / "migrations"


def list_migration_files(migrations_dir: Path = DEFAULT_MIGRATIONS_DIR) -> list[Path]:
    """Return sorted SQL migration files."""
    if not migrations_dir.exists():
        raise FileNotFoundError(f"Migrations directory not found: {migrations_dir}")
    files = sorted(p for p in migrations_dir.iterdir() if p.is_file() and p.suffix == ".sql")
    if not files:
        raise FileNotFoundError(f"No .sql migration files found in: {migrations_dir}")
    return files


def _run_migration_files(conn: psycopg.Connection, files: list[Path]) -> list[str]:
    applied: list[str] = []
    for path in files:
        sql_text = path.read_text(encoding="utf-8")
        with conn.transaction():
            conn.execute(sql_text)
        applied.append(path.name)
    with conn.transaction():
        set_search_path(conn, DEFAULT_SEARCH_PATH, local=False)
    return applied


def apply_migrations(
    conn: psycopg.Connection | None = None,
    migrations_dir: Path = DEFAULT_MIGRATIONS_DIR,
) -> list[str]:
    """Execute all migration files in order inside explicit transactions."""
    files = list_migration_files(migrations_dir)

    if conn is not None:
        return _run_migration_files(conn, files)

    with connect_direct() as direct_conn:
        return _run_migration_files(direct_conn, files)


def main() -> int:
    applied = apply_migrations()
    print(f"Applied {len(applied)} migrations: {', '.join(applied)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
