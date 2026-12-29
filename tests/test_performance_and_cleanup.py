from __future__ import annotations

from pathlib import Path

from conftest import make_record
from telegram_archiver.file_index import LocalFileIndex
from telegram_archiver.models import DialogInfo, TopicInfo


def test_file_index_scans_each_directory_once_and_tracks_new_file(tmp_path):
    first = tmp_path / "a.bin"
    second = tmp_path / "b.bin"
    first.write_bytes(b"1234")
    second.write_bytes(b"12")
    index = LocalFileIndex()
    assert index.size(first) == 4
    assert index.size(second) == 2
    assert index.size(tmp_path / "brak.bin") is None
    assert index.scanned_directories == 1
    third = tmp_path / "c.bin"
    third.write_bytes(b"123")
    index.add(third)
    assert index.size(third) == 3
    assert index.scanned_directories == 1


def test_gui_summary_does_not_touch_filesystem(database, dialog_id, tmp_path, monkeypatch):
    database.save_message_batch(dialog_id, [make_record(dialog_id)], checkpoint=1)
    target = tmp_path / "book.epub"
    target.write_bytes(b"book")
    database.complete_download(dialog_id, 1, target)

    def forbidden(_self):
        raise AssertionError("GUI nie może wywoływać Path.is_file na każdym pliku")

    monkeypatch.setattr(Path, "is_file", forbidden)
    summary = database.download_summary(dialog_id)
    detailed = database.download_progress(dialog_id)
    assert summary == {
        "total_count": 1, "completed_count": 1, "completed_bytes": 4, "total_bytes": 4,
    }
    assert detailed["completed_count"] == 1
    assert detailed["completed_bytes"] == 4


def test_reconcile_uses_one_directory_listing(database, dialog_id, tmp_path):
    records = [make_record(dialog_id, index) for index in range(1, 4)]
    database.save_message_batch(dialog_id, records, checkpoint=3)
    for record in records:
        target = tmp_path / f"{record.message_id}.epub"
        target.write_bytes(b"book")
        database.complete_download(dialog_id, record.message_id, target)

    index = LocalFileIndex()
    assert database.reconcile_completed(dialog_id, file_index=index) == 0
    assert index.scanned_directories == 1
    (tmp_path / "2.epub").unlink()
    assert database.reconcile_completed(dialog_id, file_index=LocalFileIndex()) == 1
    assert database.get_download(dialog_id, 2)["status"] == "pending"


def test_clear_forum_topic_preserves_files_and_other_topics(database, dialog_id, tmp_path):
    database.ensure_dialog(DialogInfo(dialog_id, "Forum", "group", is_forum=True))
    database.upsert_topics([
        TopicInfo(dialog_id, 11, "Usuwany"), TopicInfo(dialog_id, 22, "Zachowany")
    ])
    database.save_message_batch(
        dialog_id, [make_record(dialog_id, 1, topic_id=11)], checkpoint=1, topic_id=11
    )
    database.save_message_batch(
        dialog_id, [make_record(dialog_id, 2, topic_id=22)], checkpoint=2, topic_id=22
    )
    target = tmp_path / "book.epub"
    target.write_bytes(b"book")
    database.complete_download(dialog_id, 1, target)

    result = database.clear_topic_history(dialog_id, 11)
    assert result == {"messages": 1, "downloads": 1}
    assert target.read_bytes() == b"book"
    assert database.count_messages(dialog_id, topic_id=11) == 0
    assert database.get_last_message_id(dialog_id, 11) == 0
    assert database.get_last_message_id(dialog_id, 22) == 2
    assert database.count_messages(dialog_id, topic_id=22) == 1
    assert database.get_download(dialog_id, 2)["status"] == "pending"


def test_clear_regular_chat_resets_checkpoint_without_deleting_file(database, dialog_id, tmp_path):
    database.save_message_batch(dialog_id, [make_record(dialog_id)], checkpoint=1)
    target = tmp_path / "book.epub"
    target.write_bytes(b"book")
    database.complete_download(dialog_id, 1, target)
    database.clear_topic_history(dialog_id, 0)
    assert database.get_last_message_id(dialog_id) == 0
    assert database.count_messages(dialog_id) == 0
    assert database.download_counts(dialog_id)["completed"] == 0
    assert target.is_file()
