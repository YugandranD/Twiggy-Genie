"""Install the private PostgreSQL schema and optionally copy a stopped SQLite database."""

import argparse
import os
import sqlite3
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
TABLES = (
    "users",
    "sessions",
    "cart",
    "orders",
    "chat",
    "messages",
    "groups",
    "group_items",
)


def copy_data(conn, source):
    if not source.is_file():
        raise SystemExit("SQLite source does not exist")
    with conn.transaction():
        conn.execute("SET LOCAL search_path TO twiggy")
        conn.execute("LOCK TABLE users IN ACCESS EXCLUSIVE MODE")
        if conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            raise SystemExit(
                "Refusing to merge with existing users. Use an empty database."
            )
        src = sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            src.execute("BEGIN")
            for table in TABLES:
                identifier = sql.Identifier(table)
                if not src.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                    (table,),
                ).fetchone():
                    continue
                dest = conn.execute(
                    sql.SQL("SELECT * FROM {} LIMIT 0").format(identifier)
                )
                permitted = {col.name for col in dest.description}
                columns = [
                    r[1]
                    for r in src.execute(f'PRAGMA table_info("{table}")')
                    if r[1] in permitted
                ]
                fields = sql.SQL(",").join(map(sql.Identifier, columns))
                insert = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                    identifier,
                    fields,
                    sql.SQL(",").join(sql.Placeholder() for _ in columns),
                )
                select = (
                    sql.SQL("SELECT {} FROM {}")
                    .format(fields, identifier)
                    .as_string(conn)
                )
                count = 0
                for row in src.execute(select):
                    conn.execute(insert, row)
                    count += 1
                print(table, count)
            for table in ("users", "messages"):
                conn.execute(
                    sql.SQL(
                        "SELECT setval(pg_get_serial_sequence(%s,'id'),COALESCE(MAX(id),1),MAX(id) IS NOT NULL) FROM {}"
                    ).format(sql.Identifier(table)),
                    (table,),
                )
            conn.execute(
                """UPDATE chat SET state=(state::jsonb-'code'-'second')::text"""
            )
        finally:
            src.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--sqlite", type=Path)
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    url = os.getenv("DATABASE_URL")
    if not url:
        raise SystemExit("Set DATABASE_URL first")
    with psycopg.connect(url, autocommit=True, prepare_threshold=None) as conn:
        conn.execute((ROOT / "migrations/001_twiggy.sql").read_text(encoding="utf-8"))
        if args.sqlite:
            copy_data(conn, args.sqlite)
    print("PostgreSQL schema ready. Generate fresh order previews.")
