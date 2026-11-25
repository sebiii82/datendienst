"""Datenbankzugriff (PostgreSQL über psycopg 3)."""
from __future__ import annotations

import datetime as dt
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable, Sequence

import psycopg

SCHEMA = Path(__file__).with_name("schema.sql")


def connect(url: str) -> psycopg.Connection:
    return psycopg.connect(url, autocommit=False)


def apply_schema(url: str) -> None:
    with connect(url) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(470211)")  # sync und mcp starten gleichzeitig
        conn.execute(SCHEMA.read_text())
        conn.commit()


@contextmanager
def sync_run(conn: psycopg.Connection, source: str, target: str,
             date_from: dt.date | None = None, date_to: dt.date | None = None):
    """Protokolliert einen Abruf in sync_log. yield gibt ein dict zurück, in das 'rows' geschrieben wird."""
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO sync_log (source, target, date_from, date_to, status) "
            "VALUES (%s, %s, %s, %s, 'running') RETURNING id",
            (source, target, date_from, date_to))
        run_id = cur.fetchone()[0]
    conn.commit()
    info = {"rows": 0}
    try:
        yield info
    except Exception as exc:  # noqa: BLE001 – Fehler wird protokolliert und weitergereicht
        conn.rollback()
        conn.execute(
            "UPDATE sync_log SET status='error', message=%s, finished_at=now() WHERE id=%s",
            (str(exc)[:2000], run_id))
        conn.commit()
        raise
    else:
        conn.execute(
            "UPDATE sync_log SET status='ok', rows=%s, finished_at=now() WHERE id=%s",
            (info["rows"], run_id))
        conn.commit()


def replace_range(conn: psycopg.Connection, table: str, key_col: str, key: str,
                  date_from: dt.date, date_to: dt.date,
                  columns: Sequence[str], rows: Iterable[Sequence]) -> int:
    """Löscht den Zeitraum für eine Property und schreibt die neuen Zeilen (in derselben Transaktion)."""
    conn.execute(
        f"DELETE FROM {table} WHERE {key_col} = %s AND date BETWEEN %s AND %s",
        (key, date_from, date_to))
    count = 0
    with conn.cursor() as cur:
        with cur.copy(f"COPY {table} ({', '.join(columns)}) FROM STDIN") as copy:
            for row in rows:
                copy.write_row(row)
                count += 1
    return count


def upsert(conn: psycopg.Connection, table: str, columns: Sequence[str],
           key_columns: Sequence[str], rows: Iterable[Sequence]) -> int:
    rows = list(rows)
    if not rows:
        return 0
    cols = ", ".join(columns)
    placeholders = ", ".join(["%s"] * len(columns))
    updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in columns if c not in key_columns)
    sql = (f"INSERT INTO {table} ({cols}) VALUES ({placeholders}) "
           f"ON CONFLICT ({', '.join(key_columns)}) DO UPDATE SET {updates}")
    with conn.cursor() as cur:
        cur.executemany(sql, rows)
    return len(rows)


def max_date(conn: psycopg.Connection, table: str, key_col: str, key: str) -> dt.date | None:
    row = conn.execute(f"SELECT max(date) FROM {table} WHERE {key_col} = %s", (key,)).fetchone()
    return row[0] if row else None
