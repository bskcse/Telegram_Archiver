from __future__ import annotations

import pytest

from telegram_archiver.database import Database
from telegram_archiver.models import DialogInfo, MessageRecord


@pytest.fixture
def database(tmp_path):
    return Database(tmp_path / "library.db")


@pytest.fixture
def dialog_id(database):
    value = -1001234567890
    database.ensure_dialog(DialogInfo(value, "Książki", "group", "books"))
    return value


def make_record(
    dialog_id: int,
    message_id: int = 1,
    *,
    text: str = "Opis książki",
    media_key: str | None = "document:99",
    filename: str | None = "ksiazka.epub",
    size: int | None = 4,
    topic_id: int = 0,
) -> MessageRecord:
    return MessageRecord(
        dialog_id=dialog_id,
        message_id=message_id,
        date_utc=f"2026-01-01T12:{message_id % 60:02d}:00+00:00",
        edit_date_utc=None,
        sender_id=42,
        sender_name="Jan Kowalski",
        sender_username="jan",
        text=text,
        reply_to_msg_id=None,
        grouped_id=None,
        media_key=media_key,
        media_kind="document" if media_key else None,
        original_filename=filename if media_key else None,
        mime_type="application/epub+zip" if media_key else None,
        media_size=size if media_key else None,
        raw_type="MessageMediaDocument" if media_key else None,
        topic_id=topic_id,
    )
