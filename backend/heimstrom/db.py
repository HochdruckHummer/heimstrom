import time
from importlib import resources

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .config import settings

_pool: ConnectionPool | None = None


def pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            settings().database_url,
            min_size=1,
            max_size=5,
            kwargs={"row_factory": dict_row, "autocommit": True},
            open=True,
        )
    return _pool


def migrate(retries: int = 30) -> None:
    """Legt das Schema an. Wartet, bis die Datenbank erreichbar ist."""
    sql = resources.files("heimstrom").joinpath("schema.sql").read_text()
    for attempt in range(retries):
        try:
            with psycopg.connect(settings().database_url, autocommit=True) as conn:
                conn.execute(sql)
            return
        except psycopg.OperationalError:
            if attempt == retries - 1:
                raise
            time.sleep(2)


def query(sql: str, params=None) -> list[dict]:
    with pool().connection() as conn:
        return conn.execute(sql, params).fetchall()


def execute(sql: str, params=None) -> None:
    with pool().connection() as conn:
        conn.execute(sql, params)


def executemany(sql: str, rows) -> None:
    with pool().connection() as conn:
        with conn.cursor() as cur:
            cur.executemany(sql, rows)
