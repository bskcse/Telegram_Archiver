from __future__ import annotations

import csv
import json

import pytest

from conftest import make_record
from telegram_archiver.exporting import export_messages


@pytest.mark.parametrize("file_format", ["json", "csv", "txt"])
def test_exports_all_messages(database, dialog_id, tmp_path, file_format):
    records = [
        make_record(dialog_id, 1, text="Zażółć gęślą jaźń"),
        make_record(dialog_id, 2, text="Druga wiadomość", media_key=None),
    ]
    database.save_message_batch(dialog_id, records, checkpoint=2)
    target = tmp_path / f"chat.{file_format}"
    assert export_messages(database, dialog_id, target, file_format) == 2
    assert not (tmp_path / f"chat.{file_format}.tmp").exists()

    if file_format == "json":
        data = json.loads(target.read_text(encoding="utf-8"))
        assert data[0]["text"] == "Zażółć gęślą jaźń"
        assert data[1]["media_key"] is None
    elif file_format == "csv":
        with target.open(encoding="utf-8-sig", newline="") as handle:
            data = list(csv.DictReader(handle))
        assert len(data) == 2
        assert data[0]["original_filename"] == "ksiazka.epub"
    else:
        content = target.read_text(encoding="utf-8")
        assert "Zażółć gęślą jaźń" in content
        assert "Druga wiadomość" in content
