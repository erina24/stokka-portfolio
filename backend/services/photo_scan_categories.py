"""Read-only classification lookup; no household is taken from client input."""

import os

import psycopg


def load_scan_categories() -> list[tuple[str, str, str | None, str | None]]:
    with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=3) as connection:
        return connection.execute("""
            SELECT c.code, c.name, s.code, s.name
            FROM categories AS c
            LEFT JOIN subcategories AS s ON s.category_id = c.id
            ORDER BY c.sort_order, c.code, s.sort_order, s.code
        """).fetchall()
