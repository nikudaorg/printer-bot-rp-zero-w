from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .settings import PrintSettings


class Storage:
    def __init__(self, path: Path, default_paper: str) -> None:
        self.path = path
        self.default_paper = default_paper
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS allowed_users (
                    user_id INTEGER PRIMARY KEY,
                    added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS user_settings (
                    user_id INTEGER PRIMARY KEY,
                    settings_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )

    def allow_user(self, user_id: int) -> None:
        with self._connect() as conn:
            conn.execute("INSERT OR IGNORE INTO allowed_users(user_id) VALUES (?)", (user_id,))

    def is_allowed(self, user_id: int, owner_id: int) -> bool:
        if user_id == owner_id:
            return True
        with self._connect() as conn:
            row = conn.execute("SELECT 1 FROM allowed_users WHERE user_id = ?", (user_id,)).fetchone()
        return row is not None

    def get_settings(self, user_id: int) -> PrintSettings:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT settings_json FROM user_settings WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        if row is None:
            return PrintSettings.defaults(self.default_paper)
        return PrintSettings.from_dict(json.loads(row["settings_json"]), self.default_paper)

    def save_settings(self, user_id: int, settings: PrintSettings) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO user_settings(user_id, settings_json, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(user_id) DO UPDATE SET
                    settings_json = excluded.settings_json,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (user_id, json.dumps(settings.to_dict(), sort_keys=True)),
            )
