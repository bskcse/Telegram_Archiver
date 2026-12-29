from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from telethon.tl.types import MessageMediaDocument, MessageMediaPhoto, MessageMediaWebPage

from conftest import make_record
from telegram_archiver.telegram_service import TelegramService


class FakeIterator:
    def __init__(self, messages):
        self.messages = iter(messages)
        self.total = len(messages)

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self.messages)
        except StopIteration:
            raise StopAsyncIteration


class FakeMessage:
    def __init__(self, message_id=1, with_media=True, topic_id=0):
        self.id = message_id
        self.topic_id = topic_id
        self.date = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.edit_date = None
        self.sender_id = 42
        self.message = f"Wiadomość {message_id}"
        self.reply_to = None
        self.grouped_id = None
        self.photo = None
        self.document = SimpleNamespace(id=99) if with_media else None
        self.media = MessageMediaDocument(document=None) if with_media else None
        self.file = SimpleNamespace(
            name="ksiazka.epub", ext=".epub", mime_type="application/epub+zip", size=4,
        ) if with_media else None
        self.voice = self.video_note = self.video = None
        self.audio = self.gif = self.sticker = None

    async def get_sender(self):
        return SimpleNamespace(title="Autor", username="autor")


class FakeClient:
    def __init__(self, messages):
        self.messages = messages
        self.download_calls = 0
        self.last_offset = None

    def iter_messages(self, _entity, min_id=0, reverse=False, offset_date=None, reply_to=None):
        assert reverse is True
        self.last_offset = min_id
        self.last_reply_to = reply_to
        self.last_offset_date = offset_date
        return FakeIterator([
            message for message in self.messages
            if message.id > min_id and (reply_to is None or message.topic_id == reply_to)
            and (offset_date is None or message.date > offset_date)
        ])

    async def get_messages(self, _entity, ids):
        return [next((m for m in self.messages if m.id == value), None) for value in ids]

    async def download_media(self, _message, file, progress_callback=None):
        self.download_calls += 1
        Path(file).write_bytes(b"bo")
        if progress_callback:
            progress_callback(2, 4)
        Path(file).write_bytes(b"book")
        if progress_callback:
            progress_callback(4, 4)
        return file


def make_service(database, tmp_path, client):
    service = TelegramService(tmp_path / "telegram.session", database, tmp_path / "downloads")
    service._client = client
    return service


def test_media_extraction_accepts_any_document_extension():
    message = FakeMessage()
    media = TelegramService.extract_media(message)
    assert media.key == "document:99"
    assert media.filename == "ksiazka.epub"
    assert media.mime_type == "application/epub+zip"

    message.media = MessageMediaWebPage(webpage=None)
    assert TelegramService.extract_media(message) is None

    message.media = MessageMediaPhoto(photo=None)
    message.photo = SimpleNamespace(id=123)
    message.file = SimpleNamespace(name=None, ext=".jpg", mime_type="image/jpeg", size=4)
    assert TelegramService.extract_media(message).key == "photo:123"


def test_sync_is_incremental_and_checkpointed(database, dialog_id, tmp_path):
    client = FakeClient([FakeMessage(1, False), FakeMessage(2, False)])
    service = make_service(database, tmp_path, client)
    service._entities[dialog_id] = object()

    first = asyncio.run(service.sync_dialog(dialog_id, lambda *args: None, lambda text: None))
    second = asyncio.run(service.sync_dialog(dialog_id, lambda *args: None, lambda text: None))

    assert first["messages"] == 2
    assert second["messages"] == 0
    assert client.last_offset == 2
    assert database.get_last_message_id(dialog_id) == 2
    assert database.count_messages(dialog_id) == 2


def test_completed_file_is_not_downloaded_again(database, dialog_id, tmp_path):
    message = FakeMessage(1, True)
    client = FakeClient([message])
    service = make_service(database, tmp_path, client)
    service._entities[dialog_id] = object()
    database.save_message_batch(dialog_id, [make_record(dialog_id)], checkpoint=1)
    row = database.pending_downloads(dialog_id)[0]

    async def scenario():
        outcome = await service._download_one(
            dialog_id, message, row, asyncio.Semaphore(1), lambda text: None
        )
        assert outcome == "downloaded"
        return await service.download_dialog(dialog_id, lambda *args: None, lambda text: None)

    stats = asyncio.run(scenario())
    assert stats["total"] == 0
    assert client.download_calls == 1
    assert database.get_download(dialog_id, 1)["status"] == "completed"
    files = list((tmp_path / "downloads").rglob("*.epub"))
    assert len(files) == 1
    assert files[0].read_bytes() == b"book"
    assert not list((tmp_path / "downloads").rglob("*.part"))
