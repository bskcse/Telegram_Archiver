from __future__ import annotations

import asyncio
from pathlib import Path

from conftest import make_record
from test_telegram_service import FakeClient, FakeMessage, make_service
from telegram_archiver.paths import AppPaths
from telegram_archiver.settings import SettingsStore
from telegram_archiver.telemetry import DownloadTelemetry
from telegram_archiver.utils import dialog_folder, media_filename


def test_telemetry_restores_saved_percentage():
    meter = DownloadTelemetry(
        {1: 100, 2: 100}, lambda data: None, completed_bytes=40
    )
    initial = meter.snapshot()
    assert initial["downloaded"] == 40
    assert initial["percentage"] == 20
    assert initial["network_bytes"] == 0
    meter.start(2, "nowy.bin")
    meter.update(2, 30, 100)
    resumed = meter.snapshot()
    assert resumed["downloaded"] == 70
    assert resumed["percentage"] == 35
    assert resumed["network_bytes"] == 30


def test_format_discovery_and_filter_isolation(database, dialog_id):
    records = [
        make_record(dialog_id, 1, filename="archiwum.RAR"),
        make_record(dialog_id, 2, filename="ksiazka.epub"),
        make_record(dialog_id, 3, filename="ksiazka.mobi"),
        make_record(dialog_id, 4, filename="inna.epub"),
    ]
    database.save_message_batch(dialog_id, records, checkpoint=4)
    formats = {row["extension"]: row for row in database.list_media_formats(dialog_id)}
    assert set(formats) == {"rar", "epub", "mobi"}
    assert formats["epub"]["file_count"] == 2
    assert formats["epub"]["total_size"] == 8

    database.fail_download(dialog_id, 1, "RAR zostawiamy")
    database.fail_download(dialog_id, 2, "EPUB ponawiamy")
    database.prepare_downloads(dialog_id, extensions={"epub"})
    assert database.get_download(dialog_id, 1)["status"] == "failed"
    assert database.get_download(dialog_id, 2)["status"] == "pending"
    pending = database.pending_downloads(dialog_id, extensions={"epub"})
    assert [row["message_id"] for row in pending] == [2, 4]


def test_retarget_checks_new_folder_and_preserves_only_valid_files(database, dialog_id, tmp_path):
    old_root = tmp_path / "stary"
    new_root = tmp_path / "nowy"
    dialog = database.get_dialog(dialog_id)
    records = [
        make_record(dialog_id, 1, filename="jeden.epub"),
        make_record(dialog_id, 2, filename="dwa.mobi"),
    ]
    database.save_message_batch(dialog_id, records, checkpoint=2)
    relative = Path(dialog_folder(dialog["title"], dialog_id)) / "media"
    for record in records:
        target = old_root / relative / media_filename(record.message_id, record.original_filename)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"book")
        database.complete_download(dialog_id, record.message_id, target)

    copied = new_root / relative / media_filename(1, "jeden.epub")
    copied.parent.mkdir(parents=True, exist_ok=True)
    copied.write_bytes(b"book")
    result = database.retarget_downloads(old_root, new_root)

    assert result == {"found": 1, "requeued": 1}
    first = database.get_download(dialog_id, 1)
    second = database.get_download(dialog_id, 2)
    assert first["status"] == "completed"
    assert first["local_path"] == str(copied.resolve())
    assert second["status"] == "pending"
    assert second["local_path"] is None
    progress = database.download_progress(dialog_id)
    assert progress["completed_count"] == 1, progress
    assert progress["total_count"] == 2
    assert progress["completed_bytes"] == 4


def test_service_downloads_only_selected_extension(database, dialog_id, tmp_path):
    messages = [FakeMessage(1, True), FakeMessage(2, True)]
    messages[0].file.name = "pierwszy.epub"
    messages[1].file.name = "drugi.mobi"
    client = FakeClient(messages)
    service = make_service(database, tmp_path, client)
    service._entities[dialog_id] = object()
    database.save_message_batch(dialog_id, [
        make_record(dialog_id, 1, filename="pierwszy.epub"),
        make_record(dialog_id, 2, filename="drugi.mobi"),
    ], checkpoint=2)
    progress_events = []

    stats = asyncio.run(service.download_dialog(
        dialog_id, lambda *args: progress_events.append(args), lambda text: None,
        extensions={"epub"},
    ))
    assert stats["downloaded"] == 1
    assert client.download_calls == 1
    assert database.get_download(dialog_id, 1)["status"] == "completed"
    assert database.get_download(dialog_id, 2)["status"] == "pending"


def test_service_progress_starts_with_completed_files(database, dialog_id, tmp_path):
    messages = [FakeMessage(1, True), FakeMessage(2, True)]
    client = FakeClient(messages)
    service = make_service(database, tmp_path, client)
    service._entities[dialog_id] = object()
    database.save_message_batch(dialog_id, [
        make_record(dialog_id, 1), make_record(dialog_id, 2),
    ], checkpoint=2)
    existing = tmp_path / "juz-pobrany.epub"
    existing.write_bytes(b"book")
    database.complete_download(dialog_id, 1, existing)
    events = []
    snapshots = []

    asyncio.run(service.download_dialog(
        dialog_id, lambda *args: events.append(args), lambda text: None,
        byte_progress=snapshots.append,
    ))
    assert events[0][0] == "download"
    assert events[0][1:3] == (1, 2), events
    assert snapshots[0]["percentage"] == 50
    assert snapshots[-1]["percentage"] == 100
    assert client.download_calls == 1


def test_settings_remember_format_filter_per_topic(tmp_path):
    paths = AppPaths(tmp_path / "settings")
    settings = SettingsStore(paths)
    settings.set_format_filter(-100, 11, {"epub", "rar"})
    reopened = SettingsStore(paths)
    assert reopened.get_format_filter(-100, 11) == {"epub", "rar"}
    assert reopened.get_format_filter(-100, 22) is None
    reopened.set_format_filter(-100, 11, None)
    assert reopened.get_format_filter(-100, 11) is None
