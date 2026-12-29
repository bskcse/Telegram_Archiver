from __future__ import annotations

import sqlite3

import pytest

from conftest import make_record
from telegram_archiver.database import Database


def test_batch_checkpoint_and_message_are_persistent(database, dialog_id, tmp_path):
    database.save_message_batch(dialog_id, [make_record(dialog_id, 50)], checkpoint=50)
    reopened = Database(database.path)
    assert reopened.get_last_message_id(dialog_id) == 50
    assert reopened.count_messages(dialog_id) == 1
    assert reopened.get_download(dialog_id, 50)["status"] == "pending"


def test_failed_batch_rolls_back_messages_and_checkpoint(database, dialog_id):
    valid = make_record(dialog_id, 1)
    invalid = make_record(999999, 2)
    with pytest.raises(sqlite3.IntegrityError):
        database.save_message_batch(dialog_id, [valid, invalid], checkpoint=2)
    assert database.count_messages(dialog_id) == 0
    assert database.get_last_message_id(dialog_id) == 0


def test_edit_preserves_completed_download_but_changed_media_requeues(database, dialog_id, tmp_path):
    database.save_message_batch(dialog_id, [make_record(dialog_id)], checkpoint=1)
    target = tmp_path / "book.epub"
    target.write_bytes(b"book")
    database.complete_download(dialog_id, 1, target)

    database.save_message_batch(
        dialog_id, [make_record(dialog_id, text="Edytowany opis")], checkpoint=1
    )
    assert database.get_messages(dialog_id)[0]["text"] == "Edytowany opis"
    assert database.get_download(dialog_id, 1)["status"] == "completed"

    database.save_message_batch(
        dialog_id, [make_record(dialog_id, media_key="document:100")], checkpoint=1
    )
    changed = database.get_download(dialog_id, 1)
    assert changed["status"] == "pending"
    assert changed["local_path"] is None


def test_restart_skips_valid_file_and_requeues_missing_or_truncated(database, dialog_id, tmp_path):
    database.save_message_batch(dialog_id, [make_record(dialog_id)], checkpoint=1)
    target = tmp_path / "book.epub"
    target.write_bytes(b"book")
    database.complete_download(dialog_id, 1, target)
    database.prepare_downloads(dialog_id)
    assert database.pending_downloads(dialog_id) == []
    assert database.reconcile_completed(dialog_id) == 0

    target.write_bytes(b"no")
    assert database.reconcile_completed(dialog_id) == 1
    assert database.get_download(dialog_id, 1)["status"] == "pending"
    database.complete_download(dialog_id, 1, target)
    target.unlink()
    assert database.reconcile_completed(dialog_id) == 1


def test_interrupted_and_failed_downloads_can_be_retried(database, dialog_id):
    database.save_message_batch(dialog_id, [make_record(dialog_id)], checkpoint=1)
    database.mark_downloading(dialog_id, 1)
    database.reset_downloading(dialog_id)
    assert database.get_download(dialog_id, 1)["status"] == "pending"
    database.fail_download(dialog_id, 1, "Brak sieci")
    assert database.retry_failed(dialog_id) == 1
    assert database.get_download(dialog_id, 1)["error"] is None


def test_search_filter_and_pagination(database, dialog_id):
    records = [
        make_record(dialog_id, index, text=f"Książka numer {index}", media_key=None)
        for index in range(1, 6)
    ]
    database.save_message_batch(dialog_id, records, checkpoint=5)
    assert database.count_messages(dialog_id, search="numer 3") == 1
    assert database.count_messages(dialog_id, media_only=True) == 0
    page = database.get_messages(dialog_id, limit=2, offset=2)
    assert [row["message_id"] for row in page] == [3, 2]
