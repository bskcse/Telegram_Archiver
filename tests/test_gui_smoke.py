from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox

from conftest import make_record
from telegram_archiver.models import DialogInfo
from telegram_archiver.paths import AppPaths
from telegram_archiver.settings import SettingsStore


def test_gui_starts_and_displays_local_archive(tmp_path, monkeypatch):
    monkeypatch.setattr(SettingsStore, "load_api_credentials", lambda self: (None, ""))
    app = QApplication.instance() or QApplication([])
    from telegram_archiver.gui.main_window import MainWindow

    window = MainWindow(AppPaths(tmp_path / "appdata"))
    dialog_id = -1001234567890
    window.database.ensure_dialog(DialogInfo(dialog_id, "Książki", "group"))
    window.database.save_message_batch(
        dialog_id, [make_record(dialog_id, 1), make_record(dialog_id, 2)], checkpoint=2
    )
    existing = tmp_path / "pobrany.epub"
    existing.write_bytes(b"book")
    window.database.complete_download(dialog_id, 1, existing)
    window.refresh_dialog_list()
    window.show()
    app.processEvents()

    assert window.archive_page.dialog_table.rowCount() == 1
    assert window.archive_page.message_table.rowCount() == 2
    assert window.archive_page.message_table.item(0, 4).text().startswith("ksiazka.epub")
    assert window.selected_dialog_id == dialog_id
    assert window.archive_page.progress.maximum() == 2
    assert window.archive_page.progress.value() == 1
    assert "50.0%" in window.archive_page.speed_label.text()

    assert window._format_eta(3661) == "1:01:01"
    assert window._format_eta(None) == "—"
    window._byte_progress_changed({
        "downloaded": 50, "total": 100, "percentage": 50.0,
        "rate_bps": 1_000_000, "average_bps": 500_000, "eta_seconds": 50,
        "active_count": 1,
        "active_files": [{
            "filename": "ksiazka.epub", "current": 50, "total": 100, "percentage": 50.0,
        }],
    })
    assert "8.00 Mb/s" in window.archive_page.speed_label.text()
    assert "aktywne: 1" in window.archive_page.speed_label.text()

    old_directory = window.settings.download_dir
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.No
    )
    assert not window._request_download_dir_change(tmp_path / "odrzucony")
    assert window.settings.download_dir == old_directory

    monkeypatch.setattr(
        QMessageBox, "warning", lambda *args, **kwargs: QMessageBox.StandardButton.Yes
    )
    window._clear_selected_history()
    assert window.database.count_messages(dialog_id) == 0
    assert existing.is_file()

    window.close()
    app.processEvents()
    assert not window.worker.isRunning()
