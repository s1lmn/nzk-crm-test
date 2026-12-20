"""SQLite connection and schema management."""

import sqlite3
from pathlib import Path

SQL_DIR = Path(__file__).parent / "sql"


def connect(path: str | Path) -> sqlite3.Connection:
    """Open a database with foreign keys enabled for this connection."""
    connection = sqlite3.connect(path, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize(connection: sqlite3.Connection) -> None:
    connection.executescript((SQL_DIR / "schema.sql").read_text(encoding="utf-8"))
