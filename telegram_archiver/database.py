"""Trwała baza wiadomości, tematów, checkpointów oraz statusów pobierania."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable, Iterator, Optional

from .download_store import DownloadStore
from .models import DialogInfo, MessageRecord, TopicInfo, utc_now
from .utils import file_extension


class Database(DownloadStore):
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    @contextmanager
    def connection(self):
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def initialize(self) -> None:
        with self.connection() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS dialogs (
                    id INTEGER PRIMARY KEY, title TEXT NOT NULL, kind TEXT NOT NULL,
                    username TEXT, is_forum INTEGER NOT NULL DEFAULT 0,
                    last_message_id INTEGER NOT NULL DEFAULT 0, last_sync_at TEXT
                );
                CREATE TABLE IF NOT EXISTS topics (
                    dialog_id INTEGER NOT NULL, topic_id INTEGER NOT NULL,
                    title TEXT NOT NULL, top_message_id INTEGER NOT NULL DEFAULT 0,
                    closed INTEGER NOT NULL DEFAULT 0, hidden INTEGER NOT NULL DEFAULT 0,
                    last_message_id INTEGER NOT NULL DEFAULT 0, last_sync_at TEXT,
                    PRIMARY KEY (dialog_id, topic_id),
                    FOREIGN KEY (dialog_id) REFERENCES dialogs(id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS messages (
                    dialog_id INTEGER NOT NULL, message_id INTEGER NOT NULL,
                    topic_id INTEGER NOT NULL DEFAULT 0, date_utc TEXT NOT NULL,
                    edit_date_utc TEXT, sender_id INTEGER, sender_name TEXT,
                    sender_username TEXT, text TEXT NOT NULL DEFAULT '',
                    reply_to_msg_id INTEGER, grouped_id INTEGER, media_key TEXT,
                    media_kind TEXT, original_filename TEXT, extension TEXT NOT NULL DEFAULT '',
                    mime_type TEXT, media_size INTEGER, raw_type TEXT,
                    PRIMARY KEY (dialog_id, message_id),
                    FOREIGN KEY (dialog_id) REFERENCES dialogs(id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS downloads (
                    dialog_id INTEGER NOT NULL, message_id INTEGER NOT NULL,
                    media_key TEXT NOT NULL, original_filename TEXT, expected_size INTEGER,
                    status TEXT NOT NULL DEFAULT 'pending'
                        CHECK(status IN ('pending','downloading','completed','failed','skipped')),
                    local_path TEXT, error TEXT, attempts INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL, completed_at TEXT,
                    PRIMARY KEY (dialog_id, message_id),
                    FOREIGN KEY (dialog_id, message_id)
                        REFERENCES messages(dialog_id, message_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_messages_dialog_date
                    ON messages(dialog_id, date_utc);
                CREATE INDEX IF NOT EXISTS idx_messages_media
                    ON messages(dialog_id, media_key) WHERE media_key IS NOT NULL;
                CREATE INDEX IF NOT EXISTS idx_downloads_status
                    ON downloads(dialog_id, status, message_id);
                """
            )
            # Idempotentna migracja z wersji 1 bez usuwania danych.
            dialog_columns = {row["name"] for row in conn.execute("PRAGMA table_info(dialogs)")}
            if "is_forum" not in dialog_columns:
                conn.execute("ALTER TABLE dialogs ADD COLUMN is_forum INTEGER NOT NULL DEFAULT 0")
            message_columns = {row["name"] for row in conn.execute("PRAGMA table_info(messages)")}
            if "topic_id" not in message_columns:
                conn.execute("ALTER TABLE messages ADD COLUMN topic_id INTEGER NOT NULL DEFAULT 0")
            if "extension" not in message_columns:
                conn.execute("ALTER TABLE messages ADD COLUMN extension TEXT NOT NULL DEFAULT ''")
                legacy = conn.execute(
                    "SELECT dialog_id, message_id, original_filename FROM messages"
                ).fetchall()
                conn.executemany(
                    "UPDATE messages SET extension = ? WHERE dialog_id = ? AND message_id = ?",
                    [
                        (file_extension(row["original_filename"]), row["dialog_id"], row["message_id"])
                        for row in legacy
                    ],
                )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_messages_topic "
                "ON messages(dialog_id, topic_id, message_id)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_messages_extension "
                "ON messages(dialog_id, topic_id, extension)"
            )
            conn.execute("PRAGMA user_version = 3")

    def upsert_dialogs(self, dialogs: Iterable[DialogInfo]) -> None:
        rows = [(d.id, d.title, d.kind, d.username, int(d.is_forum)) for d in dialogs]
        if not rows:
            return
        with self.connection() as conn:
            conn.executemany(
                """
                INSERT INTO dialogs(id, title, kind, username, is_forum) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET title = excluded.title, kind = excluded.kind,
                    username = excluded.username, is_forum = excluded.is_forum
                """,
                rows,
            )

    def ensure_dialog(self, dialog: DialogInfo) -> None:
        self.upsert_dialogs([dialog])

    def get_dialog(self, dialog_id: int) -> Optional[sqlite3.Row]:
        with self.connection() as conn:
            return conn.execute("SELECT * FROM dialogs WHERE id = ?", (dialog_id,)).fetchone()

    def upsert_topics(self, topics: Iterable[TopicInfo]) -> None:
        rows = [
            (t.dialog_id, t.topic_id, t.title, t.top_message_id, int(t.closed), int(t.hidden))
            for t in topics
        ]
        if not rows:
            return
        with self.connection() as conn:
            conn.executemany(
                """
                INSERT INTO topics(dialog_id, topic_id, title, top_message_id, closed, hidden)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(dialog_id, topic_id) DO UPDATE SET title = excluded.title,
                    top_message_id = excluded.top_message_id, closed = excluded.closed,
                    hidden = excluded.hidden
                """,
                rows,
            )

    def get_topic(self, dialog_id: int, topic_id: int) -> Optional[sqlite3.Row]:
        with self.connection() as conn:
            return conn.execute(
                "SELECT * FROM topics WHERE dialog_id = ? AND topic_id = ?",
                (dialog_id, topic_id),
            ).fetchone()

    def list_topics(self, dialog_id: int) -> list[sqlite3.Row]:
        with self.connection() as conn:
            return conn.execute(
                """
                SELECT t.*,
                    (SELECT COUNT(*) FROM messages m
                        WHERE m.dialog_id = t.dialog_id AND m.topic_id = t.topic_id) AS message_count,
                    (SELECT COUNT(*) FROM messages m
                        WHERE m.dialog_id = t.dialog_id AND m.topic_id = t.topic_id
                        AND m.media_key IS NOT NULL) AS media_count,
                    (SELECT COUNT(*) FROM downloads d JOIN messages m
                        ON m.dialog_id = d.dialog_id AND m.message_id = d.message_id
                        WHERE d.dialog_id = t.dialog_id AND m.topic_id = t.topic_id
                        AND d.status = 'completed') AS download_count
                FROM topics t WHERE t.dialog_id = ?
                ORDER BY t.top_message_id DESC, t.title COLLATE NOCASE
                """,
                (dialog_id,),
            ).fetchall()

    def list_media_formats(
        self, dialog_id: int, topic_id: int | None = None,
        date_from: str | None = None, date_to: str | None = None,
    ) -> list[sqlite3.Row]:
        topic_sql, params = ("", [])
        if topic_id is not None:
            topic_sql, params = " AND m.topic_id = ?", [topic_id]
        if date_from:
            topic_sql += " AND m.date_utc >= ?"
            params.append(date_from)
        if date_to:
            topic_sql += " AND m.date_utc < ?"
            params.append(date_to)
        with self.connection() as conn:
            return conn.execute(
                f"""
                SELECT m.extension, COUNT(*) AS file_count,
                    SUM(COALESCE(m.media_size, 0)) AS total_size,
                    SUM(CASE WHEN d.status = 'completed' THEN 1 ELSE 0 END) AS completed_count
                FROM messages m
                LEFT JOIN downloads d ON d.dialog_id = m.dialog_id AND d.message_id = m.message_id
                WHERE m.dialog_id = ? AND m.media_key IS NOT NULL {topic_sql}
                GROUP BY m.extension ORDER BY m.extension
                """,
                [dialog_id, *params],
            ).fetchall()

    def clear_topic_history(self, dialog_id: int, topic_id: int | None) -> dict[str, int]:
        """Usuwa historię jednego zakresu z bazy, nie wykonując operacji na plikach."""
        topic_id = topic_id or 0
        with self.connection() as conn:
            dialog = conn.execute("SELECT is_forum FROM dialogs WHERE id = ?", (dialog_id,)).fetchone()
            if dialog is None:
                raise ValueError("Nie znaleziono wybranej grupy w bazie")
            message_count = conn.execute(
                "SELECT COUNT(*) FROM messages WHERE dialog_id = ? AND topic_id = ?",
                (dialog_id, topic_id),
            ).fetchone()[0]
            download_count = conn.execute(
                """SELECT COUNT(*) FROM downloads WHERE dialog_id = ? AND message_id IN (
                    SELECT message_id FROM messages WHERE dialog_id = ? AND topic_id = ?)""",
                (dialog_id, dialog_id, topic_id),
            ).fetchone()[0]
            conn.execute(
                """DELETE FROM downloads WHERE dialog_id = ? AND message_id IN (
                    SELECT message_id FROM messages WHERE dialog_id = ? AND topic_id = ?)""",
                (dialog_id, dialog_id, topic_id),
            )
            conn.execute(
                "DELETE FROM messages WHERE dialog_id = ? AND topic_id = ?",
                (dialog_id, topic_id),
            )
            if dialog["is_forum"]:
                if topic_id > 0:
                    conn.execute(
                        """UPDATE topics SET last_message_id = 0, last_sync_at = NULL
                           WHERE dialog_id = ? AND topic_id = ?""",
                        (dialog_id, topic_id),
                    )
            else:
                conn.execute(
                    "UPDATE dialogs SET last_message_id = 0, last_sync_at = NULL WHERE id = ?",
                    (dialog_id,),
                )
        return {"messages": message_count, "downloads": download_count}

    def get_last_message_id(self, dialog_id: int, topic_id: int | None = None) -> int:
        if topic_id is not None and topic_id > 0:
            row = self.get_topic(dialog_id, topic_id)
        else:
            row = self.get_dialog(dialog_id)
        return int(row["last_message_id"]) if row else 0

    def list_dialogs(self, kind: str = "groups_channels") -> list[sqlite3.Row]:
        conditions = {
            "groups_channels": "d.kind IN ('group', 'channel')",
            "group": "d.kind = 'group'", "channel": "d.kind = 'channel'",
            "private": "d.kind IN ('private', 'bot')", "all": "1 = 1",
        }
        where = conditions.get(kind, conditions["groups_channels"])
        with self.connection() as conn:
            return conn.execute(
                f"""
                SELECT d.*,
                    (SELECT COUNT(*) FROM messages m WHERE m.dialog_id = d.id) AS message_count,
                    (SELECT COUNT(*) FROM messages m
                        WHERE m.dialog_id = d.id AND m.media_key IS NOT NULL) AS media_count,
                    (SELECT COUNT(*) FROM downloads x
                        WHERE x.dialog_id = d.id AND x.status = 'completed') AS download_count
                FROM dialogs d WHERE {where} ORDER BY d.title COLLATE NOCASE
                """
            ).fetchall()

    def save_message_batch(
        self, dialog_id: int, messages: Iterable[MessageRecord], checkpoint: Optional[int] = None,
        topic_id: int | None = None,
    ) -> None:
        """Zapisuje wiadomości, kolejkę i właściwy checkpoint w jednej transakcji."""
        items = list(messages)
        if not items:
            return
        values = [
            (
                m.dialog_id, m.message_id, m.date_utc, m.edit_date_utc, m.sender_id,
                m.sender_name, m.sender_username, m.text, m.reply_to_msg_id, m.grouped_id,
                m.media_key, m.media_kind, m.original_filename, m.mime_type, m.media_size,
                m.raw_type, m.topic_id, file_extension(m.original_filename),
            )
            for m in items
        ]
        now = utc_now()
        with self.connection() as conn:
            conn.executemany(
                """
                INSERT INTO messages(
                    dialog_id, message_id, date_utc, edit_date_utc, sender_id, sender_name,
                    sender_username, text, reply_to_msg_id, grouped_id, media_key, media_kind,
                    original_filename, mime_type, media_size, raw_type, topic_id, extension
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(dialog_id, message_id) DO UPDATE SET
                    date_utc = excluded.date_utc, edit_date_utc = excluded.edit_date_utc,
                    sender_id = excluded.sender_id, sender_name = excluded.sender_name,
                    sender_username = excluded.sender_username, text = excluded.text,
                    reply_to_msg_id = excluded.reply_to_msg_id, grouped_id = excluded.grouped_id,
                    media_key = excluded.media_key, media_kind = excluded.media_kind,
                    original_filename = excluded.original_filename, mime_type = excluded.mime_type,
                    media_size = excluded.media_size, raw_type = excluded.raw_type,
                    topic_id = excluded.topic_id, extension = excluded.extension
                """,
                values,
            )
            media_values = [
                (m.dialog_id, m.message_id, m.media_key, m.original_filename, m.media_size, now)
                for m in items if m.media_key
            ]
            conn.executemany(
                """
                INSERT INTO downloads(
                    dialog_id, message_id, media_key, original_filename, expected_size, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(dialog_id, message_id) DO UPDATE SET
                    status = CASE WHEN downloads.media_key != excluded.media_key
                        THEN 'pending' ELSE downloads.status END,
                    local_path = CASE WHEN downloads.media_key != excluded.media_key
                        THEN NULL ELSE downloads.local_path END,
                    error = CASE WHEN downloads.media_key != excluded.media_key
                        THEN NULL ELSE downloads.error END,
                    attempts = CASE WHEN downloads.media_key != excluded.media_key
                        THEN 0 ELSE downloads.attempts END,
                    completed_at = CASE WHEN downloads.media_key != excluded.media_key
                        THEN NULL ELSE downloads.completed_at END,
                    updated_at = CASE WHEN downloads.media_key != excluded.media_key
                        THEN excluded.updated_at ELSE downloads.updated_at END,
                    media_key = excluded.media_key,
                    original_filename = excluded.original_filename,
                    expected_size = excluded.expected_size
                """,
                media_values,
            )
            if checkpoint is not None:
                if topic_id is not None and topic_id > 0:
                    conn.execute(
                        """UPDATE topics SET last_message_id = MAX(last_message_id, ?)
                           WHERE dialog_id = ? AND topic_id = ?""",
                        (checkpoint, dialog_id, topic_id),
                    )
                else:
                    conn.execute(
                        """UPDATE dialogs SET last_message_id = MAX(last_message_id, ?)
                           WHERE id = ?""",
                        (checkpoint, dialog_id),
                    )

    def mark_synced(
        self, dialog_id: int, checkpoint: Optional[int] = None, topic_id: int | None = None
    ) -> None:
        with self.connection() as conn:
            if topic_id is not None and topic_id > 0:
                conn.execute(
                    """UPDATE topics SET last_sync_at = ?,
                       last_message_id = CASE WHEN ? IS NULL THEN last_message_id
                           ELSE MAX(last_message_id, ?) END
                       WHERE dialog_id = ? AND topic_id = ?""",
                    (utc_now(), checkpoint, checkpoint, dialog_id, topic_id),
                )
            else:
                conn.execute(
                    """UPDATE dialogs SET last_sync_at = ?,
                       last_message_id = CASE WHEN ? IS NULL THEN last_message_id
                           ELSE MAX(last_message_id, ?) END WHERE id = ?""",
                    (utc_now(), checkpoint, checkpoint, dialog_id),
                )

    @staticmethod
    def _message_filter(
        dialog_id: int, search: str = "", media_only: bool = False,
        topic_id: int | None = None,
    ):
        conditions = ["m.dialog_id = ?"]
        params: list = [dialog_id]
        if topic_id is not None:
            conditions.append("m.topic_id = ?")
            params.append(topic_id)
        if search.strip():
            pattern = f"%{search.strip()}%"
            conditions.append("(m.text LIKE ? OR m.sender_name LIKE ? OR m.original_filename LIKE ?)")
            params.extend([pattern, pattern, pattern])
        if media_only:
            conditions.append("m.media_key IS NOT NULL")
        return " AND ".join(conditions), params

    def count_messages(
        self, dialog_id: int, search: str = "", media_only: bool = False,
        topic_id: int | None = None,
    ) -> int:
        where, params = self._message_filter(dialog_id, search, media_only, topic_id)
        with self.connection() as conn:
            row = conn.execute(f"SELECT COUNT(*) FROM messages m WHERE {where}", params).fetchone()
            return int(row[0])

    def get_messages(
        self, dialog_id: int, limit: int = 200, offset: int = 0,
        search: str = "", media_only: bool = False, topic_id: int | None = None,
    ) -> list[sqlite3.Row]:
        where, params = self._message_filter(dialog_id, search, media_only, topic_id)
        with self.connection() as conn:
            return conn.execute(
                f"""
                SELECT m.*, d.status AS download_status, d.local_path, d.error AS download_error
                FROM messages m
                LEFT JOIN downloads d ON d.dialog_id = m.dialog_id AND d.message_id = m.message_id
                WHERE {where} ORDER BY m.message_id DESC LIMIT ? OFFSET ?
                """,
                [*params, max(1, min(limit, 1000)), max(0, offset)],
            ).fetchall()

    def iter_messages(self, dialog_id: int, topic_id: int | None = None) -> Iterator[sqlite3.Row]:
        where, params = self._message_filter(dialog_id, topic_id=topic_id)
        with self.connection() as conn:
            cursor = conn.execute(
                f"""
                SELECT m.*, d.status AS download_status, d.local_path
                FROM messages m
                LEFT JOIN downloads d ON d.dialog_id = m.dialog_id AND d.message_id = m.message_id
                WHERE {where} ORDER BY m.message_id
                """,
                params,
            )
            while True:
                rows = cursor.fetchmany(1000)
                if not rows:
                    break
                yield from rows
