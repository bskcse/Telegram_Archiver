"""Strumieniowy eksport zarchiwizowanego czatu do CSV, JSON i TXT."""

from __future__ import annotations

import csv
import json
import os
from pathlib import Path

from .database import Database

_FIELDS = [
    "dialog_id", "message_id", "topic_id", "date_utc", "edit_date_utc", "sender_id", "sender_name",
    "sender_username", "text", "reply_to_msg_id", "grouped_id", "media_key", "media_kind",
    "original_filename", "extension", "mime_type", "media_size", "raw_type", "download_status", "local_path",
]


def _export_csv(rows, destination: Path) -> int:
    count = 0
    with destination.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(dict(row))
            count += 1
    return count


def _export_json(rows, destination: Path) -> int:
    count = 0
    with destination.open("w", encoding="utf-8") as handle:
        handle.write("[\n")
        for row in rows:
            if count:
                handle.write(",\n")
            json.dump(dict(row), handle, ensure_ascii=False, indent=2)
            count += 1
        handle.write("\n]\n")
    return count


def _export_txt(rows, destination: Path) -> int:
    count = 0
    with destination.open("w", encoding="utf-8") as handle:
        for row in rows:
            author = row["sender_name"] or row["sender_username"] or row["sender_id"] or "Nieznany"
            handle.write(f"[{row['date_utc']}] {author} (wiadomość {row['message_id']})\n")
            if row["text"]:
                handle.write(f"{row['text']}\n")
            if row["original_filename"]:
                handle.write(f"Załącznik: {row['original_filename']}\n")
            if row["local_path"]:
                handle.write(f"Plik lokalny: {row['local_path']}\n")
            handle.write("\n" + "-" * 72 + "\n\n")
            count += 1
    return count


def export_messages(
    database: Database, dialog_id: int, destination: Path | str, file_format: str,
    topic_id: int | None = None,
) -> int:
    """Eksportuje bez ładowania całego czatu do pamięci; wynik jest zapisywany atomowo."""
    target = Path(destination).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    exporters = {"csv": _export_csv, "json": _export_json, "txt": _export_txt}
    try:
        exporter = exporters[file_format.lower()]
    except KeyError as exc:
        raise ValueError(f"Nieobsługiwany format: {file_format}") from exc
    try:
        count = exporter(database.iter_messages(dialog_id, topic_id=topic_id), temporary)
        os.replace(temporary, target)
        return count
    finally:
        if temporary.exists():
            temporary.unlink()
