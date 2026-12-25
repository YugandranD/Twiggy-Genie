"""Short-lived transactions over a bounded psycopg pool."""

import os
import re
from contextlib import contextmanager
from threading import Lock

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

_pool = None
_mutex = Lock()


def pool():
    global _pool
    with _mutex:
        if _pool is None:
            _pool = ConnectionPool(
                os.environ["DATABASE_URL"],
                min_size=0,
                max_size=3,
                max_idle=45,
                timeout=10,
                check=ConnectionPool.check_connection,
                kwargs={
                    "prepare_threshold": None,
                    "connect_timeout": 8,
                    "row_factory": dict_row,
                },
                open=True,
            )
        return _pool


def close():
    global _pool
    with _mutex:
        if _pool:
            _pool.close()
            _pool = None


class Statements:
    """Translate the shared SQL's placeholders and reserved column name.
    Values always travel separately as bound parameters.
    """

    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=()):
        statement = re.sub(r"\buser\b", '"user"', sql).replace("?", "%s")
        return self.conn.execute(statement, params)


@contextmanager
def transaction(principal=None, group=None):
    with pool().connection() as conn:
        with conn.transaction():
            conn.execute("SET LOCAL search_path TO pg_catalog, twiggy")
            conn.execute("SET LOCAL lock_timeout='5s'")
            conn.execute(
                "SELECT set_config('twiggy.uid',%s,true),set_config('twiggy.invite',%s,true)",
                (str(principal or ""), group or ""),
            )
            if principal is not None:
                # Serialize mutations and preview consumption across function instances.
                conn.execute("SELECT pg_advisory_xact_lock(%s::bigint)", (principal,))
            if group is not None:
                conn.execute("SELECT pg_advisory_xact_lock(2,hashtext(%s))", (group,))
            yield Statements(conn)
