"""Small, single-guild SQLite store shared by every game system."""

import sqlite3
from contextlib import contextmanager
from pathlib import Path


class GameError(ValueError):
    """A rule violation whose message can be shown to a player."""


class Database:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _connect(self):
        conn = sqlite3.connect(self.path, timeout=8, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextmanager
    def read(self):
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self):
        with self.read() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.commit()
            except BaseException:
                conn.rollback()
                raise

    def initialize(self, guild_id: int):
        with self.read() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
        with self.transaction() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            conn.execute("INSERT OR IGNORE INTO metadata VALUES ('guild_id', ?)", (str(guild_id),))
            bound_id = conn.execute("SELECT value FROM metadata WHERE key='guild_id'").fetchone()[0]
            if bound_id != str(guild_id):
                raise GameError("この保存データは別のDiscordサーバーのものです。サーバーIDと保存先を確認してください。")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS players (
                    user_id INTEGER PRIMARY KEY,
                    han TEXT NOT NULL,
                    joined_at INTEGER NOT NULL
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS players_han ON players(han, user_id)")
