from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":
    os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

from PySide6.QtCore import QPoint, QDate
from PySide6.QtWidgets import QApplication

from conftest import make_record
from telegram_archiver.models import DialogInfo, TopicInfo
from telegram_archiver.paths import AppPaths
from telegram_archiver.settings import SettingsStore


def test_forum_requires_topic_and_layout_remains_resizable(tmp_path, monkeypatch):
    monkeypatch.setattr(SettingsStore, "load_api_credentials", lambda self: (None, ""))
    app = QApplication.instance() or QApplication([])
    from telegram_archiver.gui.main_window import MainWindow

    window = MainWindow(AppPaths(tmp_path / "appdata"))
    dialog_id = -100
    window.database.ensure_dialog(DialogInfo(dialog_id, "Forum", "group", is_forum=True))
    window.database.upsert_topics([
        TopicInfo(dialog_id, 11, "Fantastyka", top_message_id=20),
        TopicInfo(dialog_id, 22, "Historia", top_message_id=10),
    ])
    window.database.save_message_batch(
        dialog_id, [make_record(dialog_id, 1, topic_id=11)], checkpoint=1, topic_id=11
    )
    window.database.save_message_batch(
        dialog_id, [make_record(dialog_id, 2, topic_id=22)], checkpoint=2, topic_id=22
    )
    window.refresh_dialog_list()
    window.show()
    app.processEvents()

    assert window.selected_dialog_id == dialog_id
    assert window.selected_topic_id is None
    assert window.archive_page.message_table.rowCount() == 0
    window.is_authorized = True
    window._update_buttons()
    assert not window.archive_page.sync_button.isEnabled()

    calls = []
    monkeypatch.setattr(
        window, "start_operation", lambda operation, **kwargs: calls.append((operation, kwargs))
    )
    window.archive_page.topic_table.selectRow(0)
    assert window.selected_topic_id == 11
    assert window.archive_page.message_table.rowCount() == 1
    assert window.archive_page.sync_button.isEnabled()
    window._selected_operation("sync")
    assert ("sync", {"dialog_id": dialog_id, "topic_id": 11, "extensions": None, "date_range": None}) in calls

    window.archive_page.date_enabled.setChecked(True)
    window.archive_page.date_start.setDate(QDate(2020, 1, 1))
    window.archive_page.date_end.setDate(QDate(2024, 12, 31))
    window._selected_operation("sync")
    assert calls[-1][0] == "sync"
    assert calls[-1][1]["date_range"].start is not None
    assert calls[-1][1]["date_range"].end is not None

    window.resize(800, 600)
    app.processEvents()
    assert window.width() == 800
    assert window.minimumWidth() <= 760

    window.stack.setCurrentWidget(window.login_scroll)
    window.login_page.qr_label.setVisible(True)
    window.login_page.cancel_button.setVisible(True)
    app.processEvents()
    cancel_bottom = window.login_page.cancel_button.mapTo(
        window.login_page, QPoint(0, 0)
    ).y() + window.login_page.cancel_button.height()
    qr_top = window.login_page.qr_label.mapTo(window.login_page, QPoint(0, 0)).y()
    assert cancel_bottom <= qr_top
    assert window.login_scroll.widgetResizable()

    window.close()
    app.processEvents()
    assert not window.worker.isRunning()
