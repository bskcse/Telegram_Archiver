from __future__ import annotations

import asyncio
import json
import sqlite3
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from conftest import make_record
from test_telegram_service import FakeClient, FakeMessage, make_service
from telegram_archiver.database import Database
from telegram_archiver.exporting import export_messages
from telegram_archiver.models import DialogInfo, TopicInfo


def test_migration_from_version_one_preserves_messages(tmp_path):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as conn:
        conn.executescript(
            """
            CREATE TABLE dialogs (
                id INTEGER PRIMARY KEY, title TEXT NOT NULL, kind TEXT NOT NULL,
                username TEXT, last_message_id INTEGER NOT NULL DEFAULT 0, last_sync_at TEXT
            );
            CREATE TABLE messages (
                dialog_id INTEGER NOT NULL, message_id INTEGER NOT NULL,
                date_utc TEXT NOT NULL, edit_date_utc TEXT, sender_id INTEGER,
                sender_name TEXT, sender_username TEXT, text TEXT NOT NULL DEFAULT '',
                reply_to_msg_id INTEGER, grouped_id INTEGER, media_key TEXT,
                media_kind TEXT, original_filename TEXT, mime_type TEXT,
                media_size INTEGER, raw_type TEXT,
                PRIMARY KEY (dialog_id, message_id),
                FOREIGN KEY (dialog_id) REFERENCES dialogs(id) ON DELETE CASCADE
            );
            INSERT INTO dialogs(id, title, kind) VALUES (-100, 'Książki', 'group');
            INSERT INTO messages(dialog_id, message_id, date_utc, text)
                VALUES (-100, 7, '2026-01-01T00:00:00+00:00', 'Zachowana wiadomość');
            PRAGMA user_version = 1;
            """
        )
    database = Database(path)
    assert database.count_messages(-100) == 1
    assert database.get_messages(-100)[0]["topic_id"] == 0
    assert database.get_messages(-100)[0]["extension"] == "brak"
    assert database.get_dialog(-100)["is_forum"] == 0
    with database.connection() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 3


def test_topic_checkpoints_downloads_and_export_are_isolated(database, tmp_path):
    dialog_id = -100
    database.ensure_dialog(DialogInfo(dialog_id, "Forum", "group", is_forum=True))
    database.upsert_topics([
        TopicInfo(dialog_id, 11, "Fantastyka"), TopicInfo(dialog_id, 22, "Historia")
    ])
    database.save_message_batch(
        dialog_id, [make_record(dialog_id, 1, topic_id=11)], checkpoint=1, topic_id=11
    )
    database.save_message_batch(
        dialog_id, [make_record(dialog_id, 2, topic_id=22)], checkpoint=2, topic_id=22
    )
    assert database.get_last_message_id(dialog_id, 11) == 1
    assert database.get_last_message_id(dialog_id, 22) == 2
    assert database.get_last_message_id(dialog_id) == 0

    database.prepare_downloads(dialog_id, topic_id=11)
    assert [row["message_id"] for row in database.pending_downloads(dialog_id, 11)] == [1]
    database.fail_download(dialog_id, 1, "Testowy błąd")
    database.retry_failed(dialog_id, topic_id=11)
    assert database.get_download(dialog_id, 2)["status"] == "pending"
    assert database.count_messages(dialog_id, topic_id=11) == 1
    assert database.get_messages(dialog_id, topic_id=22)[0]["message_id"] == 2

    target = tmp_path / "topic.json"
    assert export_messages(database, dialog_id, target, "json", topic_id=11) == 1
    exported = json.loads(target.read_text(encoding="utf-8"))
    assert [row["message_id"] for row in exported] == [1]
    assert exported[0]["topic_id"] == 11


def test_forum_sync_requires_topic_and_uses_reply_to(database, tmp_path):
    dialog_id = -100
    database.ensure_dialog(DialogInfo(dialog_id, "Forum", "group", is_forum=True))
    database.upsert_topics([TopicInfo(dialog_id, 11, "Fantastyka")])
    client = FakeClient([
        FakeMessage(1, False, topic_id=11), FakeMessage(2, False, topic_id=22)
    ])
    service = make_service(database, tmp_path, client)
    service._entities[dialog_id] = SimpleNamespace(forum=True)

    with pytest.raises(ValueError, match="Wybierz konkretny temat"):
        asyncio.run(service.sync_dialog(dialog_id, lambda *args: None, lambda text: None))
    result = asyncio.run(service.sync_dialog(
        dialog_id, lambda *args: None, lambda text: None, topic_id=11
    ))
    assert result["messages"] == 1
    assert client.last_reply_to == 11
    assert database.get_messages(dialog_id, topic_id=11)[0]["topic_id"] == 11
    assert database.count_messages(dialog_id, topic_id=22) == 0


class ForumTopicClient(FakeClient):
    def __init__(self):
        super().__init__([])
        self.offsets = []
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.first_page = [
            SimpleNamespace(
                id=index, date=now, top_message=1000 + index,
                title=f"Temat {index}", closed=False, hidden=False,
            )
            for index in range(1, 101)
        ]
        self.second_page = [
            self.first_page[-1],
            SimpleNamespace(
                id=101, date=now, top_message=1101,
                title="Temat 101", closed=False, hidden=False,
            ),
        ]

    async def get_input_entity(self, entity):
        return entity

    async def __call__(self, request):
        self.offsets.append(request.offset_topic)
        topics = self.first_page if request.offset_topic == 0 else self.second_page
        return SimpleNamespace(topics=topics, count=101)


def test_forum_topic_list_paginates_and_deduplicates(database, tmp_path):
    dialog_id = -100
    database.ensure_dialog(DialogInfo(dialog_id, "Forum", "group", is_forum=True))
    client = ForumTopicClient()
    service = make_service(database, tmp_path, client)
    service._entities[dialog_id] = SimpleNamespace(forum=True)

    topics = asyncio.run(service.list_topics(dialog_id))
    assert len(topics) == 101
    assert {topic.topic_id for topic in topics} == set(range(1, 102))
    assert client.offsets == [0, 100]
    assert len(database.list_topics(dialog_id)) == 101
