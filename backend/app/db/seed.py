"""Load a generated world into SQLite."""

import sqlite3

from app.db.models import RECORD_TABLES, connect, create_schema
from app.world.builder import World


def load_world(conn: sqlite3.Connection, world: World) -> None:
    """Insert every record in one transaction."""
    with conn:
        for table in RECORD_TABLES:
            for record in world[table]:
                columns = ", ".join(record)
                marks = ", ".join("?" for _ in record)
                conn.execute(
                    f"INSERT INTO {table} ({columns}) VALUES ({marks})", tuple(record.values())
                )


def new_database(world: World, path: str = ":memory:") -> sqlite3.Connection:
    """Create a database holding exactly this world."""
    conn = connect(path)
    create_schema(conn)
    load_world(conn, world)
    return conn
