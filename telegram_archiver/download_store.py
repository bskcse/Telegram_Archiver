"""Kolejka pobierania: temat, formaty, postęp i zmiana katalogu docelowego."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Optional

from .models import utc_now
from .file_index import LocalFileIndex
from .utils import dialog_folder, media_filename


class DownloadStore:
    @staticmethod
    def _extension_clause(extensions: set[str] | None, alias: str) -> tuple[str, list[str]]:
        if extensions is None:
            return "", []
        normalized = sorted({value.lower().lstrip(".") or "brak" for value in extensions})
        if not normalized:
            return " AND 1 = 0", []
        placeholders = ",".join("?" for _ in normalized)
        return f" AND {alias}.extension IN ({placeholders})", normalized

    @staticmethod
    def _date_clause(date_from: str | None, date_to: str | None, alias: str) -> tuple[str, list[str]]:
        sql, params = "", []
        if date_from:
            sql += f" AND {alias}.date_utc >= ?"
            params.append(date_from)
        if date_to:
            sql += f" AND {alias}.date_utc < ?"
            params.append(date_to)
        return sql, params

    @staticmethod
    def _topic_clause(
        topic_id: Optional[int], alias: str = "m", extensions: set[str] | None = None,
        date_from: str | None = None, date_to: str | None = None,
    ) -> tuple[str, list]:
        sql, params = "", []
        if topic_id is not None:
            sql += f" AND {alias}.topic_id = ?"
            params.append(topic_id)
        extension_sql, extension_params = DownloadStore._extension_clause(extensions, alias)
        date_sql, date_params = DownloadStore._date_clause(date_from, date_to, alias)
        return sql + extension_sql + date_sql, [*params, *extension_params, *date_params]

    @staticmethod
    def _update_topic_clause(
        topic_id: Optional[int], extensions: set[str] | None = None,
        date_from: str | None = None, date_to: str | None = None,
    ) -> tuple[str, list]:
        conditions = [
            "m.dialog_id = downloads.dialog_id",
            "m.message_id = downloads.message_id",
        ]
        params: list = []
        if topic_id is not None:
            conditions.append("m.topic_id = ?")
            params.append(topic_id)
        extension_sql, extension_params = DownloadStore._extension_clause(extensions, "m")
        date_sql, date_params = DownloadStore._date_clause(date_from, date_to, "m")
        exists = " AND ".join(conditions)
        return f" AND EXISTS (SELECT 1 FROM messages m WHERE {exists}{extension_sql}{date_sql})", [
            *params, *extension_params, *date_params
        ]

    def prepare_downloads(
        self, dialog_id: int, retry_failed: bool = True, topic_id: int | None = None,
        extensions: set[str] | None = None,
        date_from: str | None = None, date_to: str | None = None,
    ) -> None:
        topic_sql, topic_params = self._topic_clause(
            topic_id, extensions=extensions, date_from=date_from, date_to=date_to
        )
        update_sql, update_params = self._update_topic_clause(
            topic_id, extensions, date_from, date_to
        )
        with self.connection() as conn:
            conn.execute(
                f"""
                INSERT INTO downloads(
                    dialog_id, message_id, media_key, original_filename, expected_size, updated_at
                )
                SELECT m.dialog_id, m.message_id, m.media_key, m.original_filename, m.media_size, ?
                FROM messages m
                WHERE m.dialog_id = ? AND m.media_key IS NOT NULL {topic_sql}
                ON CONFLICT(dialog_id, message_id) DO NOTHING
                """,
                [utc_now(), dialog_id, *topic_params],
            )
            statuses = "('downloading', 'failed')" if retry_failed else "('downloading')"
            conn.execute(
                f"""UPDATE downloads SET status = 'pending', error = NULL, updated_at = ?
                    WHERE dialog_id = ? AND status IN {statuses} {update_sql}""",
                [utc_now(), dialog_id, *update_params],
            )

    def reconcile_completed(
        self, dialog_id: int, topic_id: int | None = None,
        extensions: set[str] | None = None,
        file_index: LocalFileIndex | None = None,
        date_from: str | None = None, date_to: str | None = None,
    ) -> int:
        topic_sql, topic_params = self._topic_clause(
            topic_id, extensions=extensions, date_from=date_from, date_to=date_to
        )
        file_index = file_index or LocalFileIndex()
        missing: list[tuple[int, str]] = []
        with self.connection() as conn:
            rows = conn.execute(
                f"""SELECT DISTINCT d.* FROM downloads d
                    JOIN messages m ON m.dialog_id = d.dialog_id AND m.message_id = d.message_id
                    WHERE d.dialog_id = ? AND d.status = 'completed' {topic_sql}""",
                [dialog_id, *topic_params],
            ).fetchall()
        for row in rows:
            size = file_index.size(row["local_path"])
            problem = None
            if size is None:
                problem = "Plik lokalny nie istnieje"
            elif row["expected_size"] is not None and size != row["expected_size"]:
                problem = "Rozmiar pliku lokalnego nie zgadza się z Telegramem"
            if problem:
                missing.append((row["message_id"], problem))
        if missing:
            with self.connection() as conn:
                conn.executemany(
                    """UPDATE downloads SET status = 'pending', error = ?, local_path = NULL,
                       completed_at = NULL, updated_at = ? WHERE dialog_id = ? AND message_id = ?""",
                    [(reason, utc_now(), dialog_id, message_id) for message_id, reason in missing],
                )
        return len(missing)

    def pending_downloads(
        self, dialog_id: int, topic_id: int | None = None,
        extensions: set[str] | None = None,
        date_from: str | None = None, date_to: str | None = None,
    ) -> list[sqlite3.Row]:
        topic_sql, topic_params = self._topic_clause(
            topic_id, extensions=extensions, date_from=date_from, date_to=date_to
        )
        with self.connection() as conn:
            return conn.execute(
                f"""SELECT DISTINCT d.* FROM downloads d
                    JOIN messages m ON m.dialog_id = d.dialog_id AND m.message_id = d.message_id
                    WHERE d.dialog_id = ? AND d.status = 'pending' {topic_sql}
                    ORDER BY d.message_id""",
                [dialog_id, *topic_params],
            ).fetchall()

    def mark_downloading(self, dialog_id: int, message_id: int) -> None:
        with self.connection() as conn:
            conn.execute(
                """UPDATE downloads SET status = 'downloading', attempts = attempts + 1,
                   error = NULL, updated_at = ? WHERE dialog_id = ? AND message_id = ?""",
                (utc_now(), dialog_id, message_id),
            )

    def complete_download(self, dialog_id: int, message_id: int, path: Path) -> None:
        now = utc_now()
        with self.connection() as conn:
            conn.execute(
                """UPDATE downloads SET status = 'completed', local_path = ?, error = NULL,
                   updated_at = ?, completed_at = ? WHERE dialog_id = ? AND message_id = ?""",
                (str(path.resolve()), now, now, dialog_id, message_id),
            )

    def fail_download(self, dialog_id: int, message_id: int, error: str) -> None:
        with self.connection() as conn:
            conn.execute(
                """UPDATE downloads SET status = 'failed', error = ?, updated_at = ?
                   WHERE dialog_id = ? AND message_id = ?""",
                (error[:4000], utc_now(), dialog_id, message_id),
            )

    def reset_downloading(
        self, dialog_id: int, topic_id: int | None = None,
        extensions: set[str] | None = None,
        date_from: str | None = None, date_to: str | None = None,
    ) -> None:
        topic_sql, topic_params = self._update_topic_clause(
            topic_id, extensions, date_from, date_to
        )
        with self.connection() as conn:
            conn.execute(
                f"""UPDATE downloads SET status = 'pending', updated_at = ?
                    WHERE dialog_id = ? AND status = 'downloading' {topic_sql}""",
                [utc_now(), dialog_id, *topic_params],
            )

    def retry_failed(
        self, dialog_id: int, topic_id: int | None = None,
        extensions: set[str] | None = None,
        date_from: str | None = None, date_to: str | None = None,
    ) -> int:
        topic_sql, topic_params = self._update_topic_clause(
            topic_id, extensions, date_from, date_to
        )
        with self.connection() as conn:
            cursor = conn.execute(
                f"""UPDATE downloads SET status = 'pending', error = NULL, updated_at = ?
                    WHERE dialog_id = ? AND status = 'failed' {topic_sql}""",
                [utc_now(), dialog_id, *topic_params],
            )
            return cursor.rowcount

    def get_download(self, dialog_id: int, message_id: int) -> Optional[sqlite3.Row]:
        with self.connection() as conn:
            return conn.execute(
                "SELECT * FROM downloads WHERE dialog_id = ? AND message_id = ?",
                (dialog_id, message_id),
            ).fetchone()

    def download_counts(
        self, dialog_id: int, topic_id: int | None = None,
        extensions: set[str] | None = None,
        date_from: str | None = None, date_to: str | None = None,
    ) -> dict[str, int]:
        result = {"pending": 0, "downloading": 0, "completed": 0, "failed": 0, "skipped": 0}
        topic_sql, topic_params = self._topic_clause(
            topic_id, extensions=extensions, date_from=date_from, date_to=date_to
        )
        with self.connection() as conn:
            rows = conn.execute(
                f"""SELECT d.status, COUNT(DISTINCT d.message_id) AS count FROM downloads d
                    JOIN messages m ON m.dialog_id = d.dialog_id AND m.message_id = d.message_id
                    WHERE d.dialog_id = ? {topic_sql} GROUP BY d.status""",
                [dialog_id, *topic_params],
            ).fetchall()
        for row in rows:
            result[row["status"]] = row["count"]
        return result

    def download_summary(
        self, dialog_id: int, topic_id: int | None = None,
        extensions: set[str] | None = None,
        date_from: str | None = None, date_to: str | None = None,
    ) -> dict[str, int]:
        """Szybkie podsumowanie dla GUI — jedno zapytanie, zero operacji na plikach."""
        topic_sql, topic_params = self._topic_clause(
            topic_id, extensions=extensions, date_from=date_from, date_to=date_to
        )
        with self.connection() as conn:
            row = conn.execute(
                f"""
                SELECT COUNT(*) AS total_count,
                    COALESCE(SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END), 0) AS completed_count,
                    COALESCE(SUM(CASE WHEN status = 'completed' THEN COALESCE(expected_size, 0) ELSE 0 END), 0) AS completed_bytes,
                    COALESCE(SUM(COALESCE(expected_size, 0)), 0) AS total_bytes
                FROM (
                    SELECT DISTINCT d.message_id, d.expected_size, d.status
                    FROM downloads d JOIN messages m
                    ON m.dialog_id = d.dialog_id AND m.message_id = d.message_id
                    WHERE d.dialog_id = ? {topic_sql}
                )
                """,
                [dialog_id, *topic_params],
            ).fetchone()
        return {key: int(row[key] or 0) for key in (
            "total_count", "completed_count", "completed_bytes", "total_bytes"
        )}

    def download_progress(
        self, dialog_id: int, topic_id: int | None = None,
        extensions: set[str] | None = None, verify_files: bool = False,
        file_index: LocalFileIndex | None = None,
        date_from: str | None = None, date_to: str | None = None,
    ) -> dict:
        """Zwraca pełny stan zakresu; GUI nie wykonuje odwołań do systemu plików."""
        topic_sql, topic_params = self._topic_clause(
            topic_id, extensions=extensions, date_from=date_from, date_to=date_to
        )
        with self.connection() as conn:
            rows = conn.execute(
                f"""SELECT DISTINCT d.message_id, d.expected_size, d.status, d.local_path
                    FROM downloads d JOIN messages m
                    ON m.dialog_id = d.dialog_id AND d.message_id = d.message_id
                    WHERE d.dialog_id = ? {topic_sql}""",
                [dialog_id, *topic_params],
            ).fetchall()
        totals = {int(row["message_id"]): row["expected_size"] for row in rows}
        completed_bytes = 0
        completed_count = 0
        if verify_files:
            file_index = file_index or LocalFileIndex()
        for row in rows:
            if row["status"] != "completed":
                continue
            if verify_files:
                size = file_index.size(row["local_path"])
                if size is None or (
                    row["expected_size"] is not None and size != row["expected_size"]
                ):
                    continue
                completed_bytes += size
            else:
                completed_bytes += row["expected_size"] or 0
            completed_count += 1
        return {
            "file_totals": totals,
            "completed_bytes": completed_bytes,
            "completed_count": completed_count,
            "total_count": len(totals),
        }

    def retarget_downloads(self, old_root: Path | str, new_root: Path | str) -> dict[str, int]:
        """Sprawdza nowy katalog i zachowuje ukończenie tylko dla zgodnych plików."""
        old_root = Path(old_root).expanduser().resolve()
        new_root = Path(new_root).expanduser().resolve()
        if old_root == new_root:
            return {"found": 0, "requeued": 0}
        with self.connection() as conn:
            rows = conn.execute(
                """SELECT d.*, g.title AS dialog_title FROM downloads d
                   JOIN dialogs g ON g.id = d.dialog_id"""
            ).fetchall()
        updates = []
        found = 0
        requeued = 0
        file_index = LocalFileIndex()
        for row in rows:
            old_path = Path(row["local_path"]) if row["local_path"] else None
            relative = None
            if old_path:
                try:
                    relative = old_path.relative_to(old_root)
                except ValueError:
                    relative = None
            if relative is not None:
                candidate = new_root / relative
            else:
                candidate = (
                    new_root / dialog_folder(row["dialog_title"], row["dialog_id"])
                    / "media" / media_filename(row["message_id"], row["original_filename"])
                )
            valid = file_index.is_valid(candidate, row["expected_size"])
            old_status = row["status"]
            if valid:
                status = "completed"
                local_path = str(candidate.resolve())
                found += 1
            else:
                local_path = None
                status = "pending" if old_status in {"completed", "downloading"} else old_status
            if status != old_status and status == "pending":
                requeued += 1
            updates.append((
                status, local_path, utc_now(), row["dialog_id"], row["message_id"],
            ))
        with self.connection() as conn:
            conn.executemany(
                """UPDATE downloads SET status = ?, local_path = ?, error = NULL,
                   completed_at = CASE WHEN ? = 'completed' THEN COALESCE(completed_at, ?) ELSE NULL END,
                   updated_at = ? WHERE dialog_id = ? AND message_id = ?""",
                [
                    (status, path, status, utc_now(), updated, dialog_id, message_id)
                    for status, path, updated, dialog_id, message_id in updates
                ],
            )
        return {"found": found, "requeued": requeued}
