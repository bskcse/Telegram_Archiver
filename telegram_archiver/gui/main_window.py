"""Kontroler głównego okna aplikacji."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QTimer, Qt, QUrl, QDate
from PySide6.QtGui import QCloseEvent, QDesktopServices, QColor, QBrush
from PySide6.QtWidgets import (
    QFileDialog, QMainWindow, QMessageBox, QScrollArea, QStackedWidget, QTableWidgetItem,
    QDialog,
)

from ..database import Database
from ..date_ranges import DateRange, local_dates_to_utc
from ..paths import AppPaths
from ..settings import SettingsStore
from ..utils import dialog_folder, human_size, safe_filename
from ..workers import ExportThread, TelegramWorker
from .archive_page import ArchivePage
from .format_dialog import FormatSelectionDialog
from .login_page import LoginPage

log = logging.getLogger(__name__)
_ID_ROLE = Qt.ItemDataRole.UserRole
_PATH_ROLE = Qt.ItemDataRole.UserRole + 1


class MainWindow(QMainWindow):
    def __init__(self, paths: AppPaths | None = None):
        super().__init__()
        self.paths = (paths or AppPaths.default()).ensure()
        self.settings = SettingsStore(self.paths)
        last_used = self.settings.get("last_used_download_dir")
        self._startup_previous_download_dir = Path(last_used) if last_used else None
        if not last_used:
            self.settings.set("last_used_download_dir", str(self.settings.download_dir))
        self.database = Database(self.paths.database)
        self.selected_dialog_id: int | None = None
        self.selected_topic_id: int | None = None
        self._pending_topics_dialog_id: int | None = None
        self.page_offset = 0
        self.is_authorized = False
        self.operation_active = False
        self.export_thread: ExportThread | None = None

        self.setWindowTitle("Telegram Archiver")
        self.resize(1400, 860)
        self.setMinimumSize(760, 540)
        self.setStyleSheet(
            "QLabel#title { font-size: 28px; font-weight: 700; }"
            "QLabel#sectionTitle { font-size: 16px; font-weight: 600; }"
        )
        self.login_page = LoginPage(self.settings)
        self.login_scroll = QScrollArea()
        self.login_scroll.setWidgetResizable(True)
        self.login_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.login_scroll.setWidget(self.login_page)
        self.archive_page = ArchivePage()
        self.stack = QStackedWidget()
        self.stack.addWidget(self.login_scroll)
        self.stack.addWidget(self.archive_page)
        self.setCentralWidget(self.stack)

        self.worker = TelegramWorker(self.paths, self.database, self.settings, self)
        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(350)
        self._connect_signals()
        self._update_buttons()
        self.refresh_dialog_list()
        self.worker.start()
        QTimer.singleShot(0, self._check_startup_download_dir)
        if self.settings.secret_storage_warning:
            self.append_log("Sejf systemowy niedostępny; API hash zapisano w konfiguracji lokalnej.")

    def _connect_signals(self) -> None:
        login = self.login_page
        login.connect_requested.connect(
            lambda api_id, api_hash: self.start_operation(
                "connect", api_id=api_id, api_hash=api_hash
            )
        )
        login.phone_requested.connect(self._phone_login)
        login.qr_requested.connect(self._qr_login)
        login.response_submitted.connect(self.worker.provide_response)
        login.cancel_requested.connect(self.worker.cancel_current)
        login.download_dir_change_requested.connect(self._request_download_dir_change)

        self.worker.task_succeeded.connect(self._task_succeeded)
        self.worker.task_failed.connect(self._task_failed)
        self.worker.task_cancelled.connect(self._task_cancelled)
        self.worker.progress_changed.connect(self._progress_changed)
        self.worker.byte_progress.connect(self._byte_progress_changed)
        self.worker.log_message.connect(self.append_log)
        self.worker.qr_ready.connect(self.login_page.show_qr)
        self.worker.auth_input_required.connect(self.login_page.show_challenge)
        self.worker.busy_changed.connect(self._busy_changed)
        self.worker.ready.connect(self._worker_ready)

        page = self.archive_page
        page.refresh_button.clicked.connect(lambda: self.start_operation("list_dialogs"))
        page.sync_button.clicked.connect(lambda: self._selected_operation("sync"))
        page.download_button.clicked.connect(lambda: self._selected_operation("archive"))
        page.retry_button.clicked.connect(lambda: self._selected_operation("download"))
        page.kind_filter.currentIndexChanged.connect(self.refresh_dialog_list)
        page.dialog_search.textChanged.connect(self._filter_dialog_rows)
        page.dialog_table.itemSelectionChanged.connect(self._dialog_selected)
        page.topic_table.itemSelectionChanged.connect(self._topic_selected)
        page.refresh_topics_button.clicked.connect(self._refresh_selected_topics)
        page.formats_button.clicked.connect(self._choose_formats)
        page.clear_history_button.clicked.connect(self._clear_selected_history)
        page.date_enabled.toggled.connect(self._date_enabled_changed)
        page.date_start.dateChanged.connect(self._date_range_changed)
        page.date_end.dateChanged.connect(self._date_range_changed)
        page.message_search.textChanged.connect(lambda: self.search_timer.start())
        page.media_only.toggled.connect(self._reset_message_page)
        self.search_timer.timeout.connect(self._reset_message_page)
        page.previous_button.clicked.connect(self._previous_page)
        page.next_button.clicked.connect(self._next_page)
        page.export_button.clicked.connect(self._export_chat)
        page.open_folder_button.clicked.connect(self._open_dialog_folder)
        page.message_table.cellDoubleClicked.connect(self._open_attachment)
        page.download_dir_button.clicked.connect(self._change_download_dir)
        page.pause_button.clicked.connect(self._toggle_pause)
        page.cancel_button.clicked.connect(self.worker.cancel_current)

    def _phone_login(self, api_id: int, api_hash: str, phone: str) -> None:
        self.start_operation("phone_login", api_id=api_id, api_hash=api_hash, phone=phone)

    def _qr_login(self, api_id: int, api_hash: str) -> None:
        self.start_operation("qr_login", api_id=api_id, api_hash=api_hash)

    def start_operation(self, operation: str, **kwargs) -> None:
        if self.operation_active:
            return
        if operation not in {"connect", "phone_login", "qr_login"} and not self.is_authorized:
            return
        self.operation_active = True
        labels = {
            "connect": "Łączenie z Telegramem…", "phone_login": "Logowanie telefonem…",
            "qr_login": "Oczekiwanie na zeskanowanie QR…", "list_dialogs": "Pobieranie listy…",
            "list_topics": "Pobieranie tematów — bez synchronizacji wiadomości…",
            "sync": "Synchronizacja wybranego zakresu…", "download": "Pobieranie plików…",
            "archive": "Synchronizacja i pobieranie plików…",
        }
        self.archive_page.operation_label.setText(labels.get(operation, operation))
        self.archive_page.speed_label.setText("Prędkość: —")
        self.archive_page.progress.setRange(0, 0)
        self._update_buttons()
        if not self.worker.submit(operation, **kwargs):
            self.operation_active = False
            self._update_buttons()

    def _task_succeeded(self, operation: str, result: object) -> None:
        if operation == "connect":
            if result.get("authorized"):
                self._authorized(result["user"])
            else:
                self.login_page.show_status(
                    "Połączono, ale sesja nie jest autoryzowana. Wybierz telefon lub kod QR."
                )
        elif operation in {"phone_login", "qr_login"}:
            self._authorized(result)
        elif operation == "list_dialogs":
            self.append_log(f"Lista Telegrama zaktualizowana: {len(result)} dialogów.")
            self.archive_page.operation_label.setText("Lista dialogów zaktualizowana")
            self.refresh_dialog_list()
        elif operation == "list_topics":
            self.append_log(f"Pobrano {len(result)} tematów; wiadomości nie były synchronizowane.")
            self.archive_page.operation_label.setText("Wybierz temat do dalszej pracy")
            self.refresh_topic_list()
        elif operation == "sync":
            self.append_log(f"Synchronizacja zakończona: {result['messages']} wiadomości.")
            self.archive_page.operation_label.setText("Synchronizacja zakończona")
            self.refresh_topic_list()
            self.refresh_dialog_list()
        elif operation in {"download", "archive"}:
            self.append_log(
                f"Pliki: {result['downloaded']} pobranych, {result['skipped']} pominiętych, "
                f"{result['failed']} błędów."
            )
            self.archive_page.operation_label.setText("Pobieranie zakończone")
            self.refresh_topic_list()
            self.refresh_dialog_list()

    def _authorized(self, user: dict) -> None:
        self.is_authorized = True
        label = user.get("name") or str(user.get("id"))
        self.archive_page.user_label.setText(f"Połączono jako: {label}")
        self.stack.setCurrentWidget(self.archive_page)
        self._refresh_after_auth = True
        self.append_log(f"Autoryzowano konto: {label}.")

    def _task_failed(self, operation: str, message: str) -> None:
        self.append_log(f"BŁĄD ({operation}): {message}")
        self.login_page.show_status(f"Błąd: {message}")
        QMessageBox.warning(self, "Operacja nie powiodła się", message)

    def _task_cancelled(self, operation: str) -> None:
        self.append_log(f"Anulowano operację: {operation}.")
        self.archive_page.operation_label.setText("Operacja anulowana")
        self.load_messages()

    def _busy_changed(self, busy: bool) -> None:
        self.operation_active = busy
        self._update_buttons()
        if not busy:
            self.archive_page.progress.setRange(0, 1)
            self.archive_page.progress.setValue(0)
            self.archive_page.pause_button.setText("Pauza")
            if self.is_authorized:
                self.load_messages()
            if getattr(self, "_refresh_after_auth", False):
                self._refresh_after_auth = False
                self.start_operation("list_dialogs")
                return
            self._start_pending_topics()

    def _progress_changed(self, _stage: str, current: int, total: int, text: str) -> None:
        self.archive_page.operation_label.setText(text)
        if total > 0:
            self.archive_page.progress.setRange(0, total)
            self.archive_page.progress.setValue(min(current, total))
        else:
            self.archive_page.progress.setRange(0, 0)

    def _worker_ready(self) -> None:
        backend = self.worker.service.crypto_backend if self.worker.service else "nieznany"
        self.archive_page.speed_label.setText(f"Backend AES: {backend}")
        self.append_log(f"Backend szyfrowania: {backend}.")
        self._show_saved_progress()

    @staticmethod
    def _format_eta(seconds: float | None) -> str:
        if seconds is None:
            return "—"
        total = max(0, int(seconds + 0.5))
        hours, remainder = divmod(total, 3600)
        minutes, secs = divmod(remainder, 60)
        return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"

    def _byte_progress_changed(self, data: dict) -> None:
        rate = float(data["rate_bps"])
        mbit = rate * 8 / 1_000_000
        mbs = rate / 1_000_000
        percentage = data["percentage"]
        progress_text = (
            f"{percentage:.1f}% • " if percentage is not None else ""
        )
        progress_text += f"{human_size(data['downloaded'])}/{human_size(data['total'])}"
        eta = self._format_eta(data["eta_seconds"])
        self.archive_page.speed_label.setText(
            f"{progress_text} • {mbit:.2f} Mb/s ({mbs:.2f} MB/s) • "
            f"aktywne: {data['active_count']} • ETA {eta}"
        )
        average = data["average_bps"] * 8 / 1_000_000
        details = [f"Średnia od rozpoczęcia: {average:.2f} Mb/s"]
        for file in data["active_files"]:
            percent = file["percentage"]
            suffix = f" ({percent:.1f}%)" if percent is not None else ""
            details.append(
                f"{file['filename']}: {human_size(file['current'])}/"
                f"{human_size(file['total'])}{suffix}"
            )
        self.archive_page.speed_label.setToolTip("\n".join(details))

    def _selected_operation(self, operation: str) -> None:
        if self.selected_dialog_id is None:
            return
        dialog = self.database.get_dialog(self.selected_dialog_id)
        if dialog and dialog["is_forum"] and not self.selected_topic_id:
            return
        self.start_operation(
            operation, dialog_id=self.selected_dialog_id, topic_id=self.selected_topic_id,
            extensions=self._current_extensions(), date_range=self._current_date_range(),
        )

    def _current_extensions(self) -> set[str] | None:
        if self.selected_dialog_id is None:
            return None
        return self.settings.get_format_filter(
            self.selected_dialog_id, self.selected_topic_id
        )

    def _current_date_range(self) -> DateRange | None:
        if not self.archive_page.date_enabled.isChecked():
            return None
        return local_dates_to_utc(
            self.archive_page.date_start.date().toPython(),
            self.archive_page.date_end.date().toPython(),
        )

    def _current_sql_dates(self) -> tuple[str | None, str | None]:
        date_range = self._current_date_range()
        return date_range.sql_bounds() if date_range else (None, None)

    def _date_enabled_changed(self, checked: bool) -> None:
        enabled = bool(checked)
        self.archive_page.date_start.setEnabled(enabled)
        self.archive_page.date_end.setEnabled(enabled)
        self._save_date_filter()

    def _date_range_changed(self) -> None:
        start = self.archive_page.date_start.date()
        end = self.archive_page.date_end.date()
        if start > end:
            if self.sender() is self.archive_page.date_start:
                self.archive_page.date_end.setDate(start)
            else:
                self.archive_page.date_start.setDate(end)
        self._save_date_filter()

    def _save_date_filter(self) -> None:
        if self.selected_dialog_id is None or self.selected_topic_id is None:
            return
        self.settings.set_date_filter(
            self.selected_dialog_id, self.selected_topic_id,
            self.archive_page.date_enabled.isChecked(),
            self.archive_page.date_start.date().toString("yyyy-MM-dd"),
            self.archive_page.date_end.date().toString("yyyy-MM-dd"),
        )
        self._show_saved_progress()

    def _load_date_filter(self) -> None:
        data = self.settings.get_date_filter(
            self.selected_dialog_id, self.selected_topic_id
        )
        widgets = (
            self.archive_page.date_enabled,
            self.archive_page.date_start,
            self.archive_page.date_end,
        )
        for widget in widgets:
            widget.blockSignals(True)
        self.archive_page.date_enabled.setChecked(bool(data["enabled"]))
        if data["start"]:
            self.archive_page.date_start.setDate(QDate.fromString(data["start"], "yyyy-MM-dd"))
        if data["end"]:
            self.archive_page.date_end.setDate(QDate.fromString(data["end"], "yyyy-MM-dd"))
        enabled = bool(data["enabled"])
        self.archive_page.date_start.setEnabled(enabled)
        self.archive_page.date_end.setEnabled(enabled)
        for widget in widgets:
            widget.blockSignals(False)

    def _choose_formats(self) -> None:
        if self.selected_dialog_id is None or self.selected_topic_id is None:
            return
        formats = self.database.list_media_formats(
            self.selected_dialog_id, self.selected_topic_id,
            *self._current_sql_dates(),
        )
        if not formats:
            QMessageBox.information(
                self, "Brak danych o formatach",
                "Brak plików w wybranym zakresie. Zsynchronizuj temat lub zmień zakres dat.",
            )
            return
        dialog = FormatSelectionDialog(formats, self._current_extensions(), self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        selected = dialog.selected_extensions()
        available = {row["extension"] for row in formats}
        selection = None if selected == available else selected
        self.settings.set_format_filter(
            self.selected_dialog_id, self.selected_topic_id, selection
        )
        self._update_format_button()
        self._show_saved_progress()
        self.load_messages()

    def _update_format_button(self) -> None:
        selected = self._current_extensions()
        if selected is None:
            text = "Formaty: wszystkie"
            tooltip = "Pobierane są wszystkie wykryte rozszerzenia."
        else:
            text = f"Formaty: {len(selected)} wybrane"
            tooltip = ", ".join(sorted(selected))
        self.archive_page.formats_button.setText(text)
        self.archive_page.formats_button.setToolTip(tooltip)

    def _refresh_selected_topics(self) -> None:
        if self.selected_dialog_id is not None:
            self.start_operation("list_topics", dialog_id=self.selected_dialog_id)

    def _start_pending_topics(self) -> None:
        dialog_id = self._pending_topics_dialog_id
        if dialog_id is None or self.operation_active or not self.is_authorized:
            return
        self._pending_topics_dialog_id = None
        if dialog_id == self.selected_dialog_id:
            self.start_operation("list_topics", dialog_id=dialog_id)

    def _toggle_pause(self) -> None:
        if self.archive_page.pause_button.text() == "Pauza":
            self.worker.pause()
            self.archive_page.pause_button.setText("Wznów")
            self.archive_page.operation_label.setText("Wstrzymanie po bieżącym pliku…")
        else:
            self.worker.resume()
            self.archive_page.pause_button.setText("Pauza")

    def refresh_dialog_list(self, *_args) -> None:
        page = self.archive_page
        selected = self.selected_dialog_id
        rows = self.database.list_dialogs(page.kind_filter.currentData())
        page.dialog_table.blockSignals(True)
        page.dialog_table.setRowCount(0)
        page.dialog_table.setRowCount(len(rows))
        kind_names = {"group": "Grupa", "channel": "Kanał", "private": "Prywatny", "bot": "Bot"}
        selected_row = None
        for index, row in enumerate(rows):
            name = QTableWidgetItem(row["title"])
            name.setData(_ID_ROLE, row["id"])
            name.setToolTip(f"ID: {row['id']}\nNazwa: {row['username'] or '—'}")
            page.dialog_table.setItem(index, 0, name)
            kind_name = "Forum" if row["is_forum"] else kind_names.get(row["kind"], row["kind"])
            page.dialog_table.setItem(index, 1, QTableWidgetItem(kind_name))
            page.dialog_table.setItem(index, 2, QTableWidgetItem(str(row["message_count"])))
            files = QTableWidgetItem(f"{row['download_count']}/{row['media_count']}")
            files.setToolTip("Pobrane pliki / pliki znalezione w zarchiwizowanych wiadomościach")
            page.dialog_table.setItem(index, 3, files)
            if row["id"] == selected:
                selected_row = index
        if selected_row is not None:
            page.dialog_table.selectRow(selected_row)
        elif rows:
            page.dialog_table.selectRow(0)
        page.dialog_table.blockSignals(False)
        self._filter_dialog_rows(page.dialog_search.text())
        self._dialog_selected()

    def _filter_dialog_rows(self, text: str) -> None:
        needle = text.strip().casefold()
        for row in range(self.archive_page.dialog_table.rowCount()):
            item = self.archive_page.dialog_table.item(row, 0)
            hidden = bool(needle) and needle not in item.text().casefold()
            self.archive_page.dialog_table.setRowHidden(row, hidden)

    def _dialog_selected(self) -> None:
        items = self.archive_page.dialog_table.selectedItems()
        new_id = items[0].data(_ID_ROLE) if items else None
        new_id = int(new_id) if new_id is not None else None
        if new_id == self.selected_dialog_id and new_id is not None:
            self.refresh_topic_list()
            return
        self.selected_dialog_id = new_id
        self.selected_topic_id = None
        self.page_offset = 0
        page = self.archive_page
        dialog = self.database.get_dialog(new_id) if new_id is not None else None
        if dialog is None:
            page.selected_label.setText("Wybierz grupę z listy")
            page.topic_hint.setText("Najpierw wybierz grupę.")
            self._pending_topics_dialog_id = None
        else:
            page.selected_label.setText(dialog["title"])
            if dialog["is_forum"]:
                page.sync_button.setText("Synchronizuj temat")
                page.download_button.setText("Pobierz pliki tematu")
                page.topic_hint.setText(
                    "Grupa forum: wybierz jeden temat. Nie jest wykonywana synchronizacja całej grupy."
                )
                self._pending_topics_dialog_id = new_id
                QTimer.singleShot(0, self._start_pending_topics)
            else:
                page.sync_button.setText("Synchronizuj czat")
                page.download_button.setText("Pobierz wszystkie pliki")
                page.topic_hint.setText("Zwykły czat — operacje dotyczą zakresu „Cały czat”.")
                self._pending_topics_dialog_id = None
        self.refresh_topic_list()

    def refresh_topic_list(self) -> None:
        page = self.archive_page
        dialog_id = self.selected_dialog_id
        dialog = self.database.get_dialog(dialog_id) if dialog_id is not None else None
        previous = self.selected_topic_id
        rows = []
        if dialog is not None and not dialog["is_forum"]:
            counts = self.database.download_counts(dialog_id, topic_id=0)
            rows = [(
                0, "Cały czat", self.database.count_messages(dialog_id, topic_id=0),
                counts["completed"], self.database.count_messages(
                    dialog_id, media_only=True, topic_id=0
                ),
            )]
        elif dialog is not None:
            rows = [
                (row["topic_id"], row["title"], row["message_count"],
                 row["download_count"], row["media_count"])
                for row in self.database.list_topics(dialog_id)
            ]
            unassigned = self.database.count_messages(dialog_id, topic_id=0)
            if unassigned:
                counts = self.database.download_counts(dialog_id, topic_id=0)
                rows.append((
                    0, "Starsze nieprzypisane — tylko podgląd", unassigned,
                    counts["completed"], self.database.count_messages(
                        dialog_id, media_only=True, topic_id=0
                    ),
                ))
        page.topic_table.blockSignals(True)
        page.topic_table.setRowCount(0)
        page.topic_table.setRowCount(len(rows))
        selected_row = None
        for index, (topic_id, title, message_count, downloaded, media_count) in enumerate(rows):
            name = QTableWidgetItem(title)
            name.setData(_ID_ROLE, topic_id)
            name.setToolTip(f"ID tematu: {topic_id}\n{title}")
            page.topic_table.setItem(index, 0, name)
            page.topic_table.setItem(index, 1, QTableWidgetItem(str(message_count)))
            page.topic_table.setItem(index, 2, QTableWidgetItem(f"{downloaded}/{media_count}"))
            if previous is not None and topic_id == previous:
                selected_row = index
        if selected_row is not None:
            page.topic_table.selectRow(selected_row)
        elif dialog is not None and not dialog["is_forum"] and rows:
            page.topic_table.selectRow(0)
        page.topic_table.blockSignals(False)
        page.refresh_topics_button.setVisible(bool(dialog and dialog["is_forum"]))
        self._topic_selected()

    def _topic_selected(self) -> None:
        items = self.archive_page.topic_table.selectedItems()
        value = items[0].data(_ID_ROLE) if items else None
        self.selected_topic_id = int(value) if value is not None else None
        self.page_offset = 0
        dialog = self.database.get_dialog(self.selected_dialog_id) if self.selected_dialog_id else None
        if dialog and self.selected_topic_id is not None:
            if not dialog["is_forum"]:
                title = "Cały czat"
            elif self.selected_topic_id == 0:
                title = "Starsze nieprzypisane (tylko podgląd)"
            else:
                topic = self.database.get_topic(
                    self.selected_dialog_id, self.selected_topic_id
                )
                title = topic["title"] if topic else f"Temat {self.selected_topic_id}"
            self.archive_page.selected_label.setText(f"{dialog['title']} › {title}")
        elif dialog and dialog["is_forum"]:
            self.archive_page.selected_label.setText(f"{dialog['title']} — wybierz temat")
        self._load_date_filter()
        self._update_format_button()
        self.load_messages()
        self._update_buttons()

    def _reset_message_page(self, *_args) -> None:
        self.page_offset = 0
        self.load_messages()

    def _previous_page(self) -> None:
        size = int(self.settings.get("page_size", 200))
        self.page_offset = max(0, self.page_offset - size)
        self.load_messages()

    def _next_page(self) -> None:
        self.page_offset += int(self.settings.get("page_size", 200))
        self.load_messages()

    def load_messages(self) -> None:
        page = self.archive_page
        dialog_id = self.selected_dialog_id
        page.message_table.setRowCount(0)
        dialog = self.database.get_dialog(dialog_id) if dialog_id is not None else None
        waiting_for_topic = bool(dialog and dialog["is_forum"] and self.selected_topic_id is None)
        if dialog is None or waiting_for_topic:
            page.counts_label.clear()
            page.page_label.setText("Wybierz temat" if waiting_for_topic else "Strona 1")
            self._update_buttons()
            return
        page_size = int(self.settings.get("page_size", 200))
        search = page.message_search.text()
        media_only = page.media_only.isChecked()
        total = self.database.count_messages(
            dialog_id, search, media_only, topic_id=self.selected_topic_id
        )
        if self.page_offset >= total and self.page_offset > 0:
            self.page_offset = max(0, ((total - 1) // page_size) * page_size)
        rows = self.database.get_messages(
            dialog_id, page_size, self.page_offset, search, media_only,
            topic_id=self.selected_topic_id,
        )
        page.message_table.setRowCount(len(rows))
        status_names = {
            "pending": "Oczekuje", "downloading": "Pobieranie", "completed": "Pobrano",
            "failed": "Błąd", "skipped": "Pominięto", None: "",
        }
        for index, row in enumerate(rows):
            message_id = QTableWidgetItem(str(row["message_id"]))
            message_id.setData(_PATH_ROLE, row["local_path"])
            page.message_table.setItem(index, 0, message_id)
            date = row["date_utc"].replace("T", " ").replace("+00:00", "")
            page.message_table.setItem(index, 1, QTableWidgetItem(date))
            page.message_table.setItem(index, 2, QTableWidgetItem(row["sender_name"] or "—"))
            full_text = row["text"] or ""
            text = full_text.replace("\n", " ↵ ")
            text_item = QTableWidgetItem(text[:700])
            text_item.setToolTip(full_text[:10000])
            page.message_table.setItem(index, 3, text_item)
            attachment = row["original_filename"] or ""
            if attachment:
                attachment += f" ({human_size(row['media_size'])})"
            attachment_item = QTableWidgetItem(attachment)
            attachment_item.setToolTip(row["local_path"] or attachment)
            page.message_table.setItem(index, 4, attachment_item)
            status = row["download_status"]
            status_item = QTableWidgetItem(status_names.get(status, status or ""))
            if status == "completed":
                status_item.setForeground(QBrush(QColor("#187a36")))
            elif status == "failed":
                status_item.setForeground(QBrush(QColor("#b42318")))
                status_item.setToolTip(row["download_error"] or "Nieznany błąd")
            page.message_table.setItem(index, 5, status_item)
        current_page = self.page_offset // page_size + 1
        pages = max(1, (total + page_size - 1) // page_size)
        page.page_label.setText(f"Strona {current_page}/{pages} • {total} wiadomości")
        page.previous_button.setEnabled(self.page_offset > 0)
        page.next_button.setEnabled(self.page_offset + page_size < total)
        counts = self.database.download_counts(
            dialog_id, topic_id=self.selected_topic_id,
            extensions=self._current_extensions(),
            date_from=self._current_sql_dates()[0], date_to=self._current_sql_dates()[1],
        )
        page.counts_label.setText(
            f"Pobrane: {counts['completed']} • Oczekujące: {counts['pending']} • "
            f"Błędy: {counts['failed']}"
        )
        if not self.operation_active:
            self._show_saved_progress()

    def _show_saved_progress(self) -> None:
        if self.selected_dialog_id is None or self.operation_active:
            return
        dialog = self.database.get_dialog(self.selected_dialog_id)
        if dialog and dialog["is_forum"] and self.selected_topic_id is None:
            return
        saved = self.database.download_summary(
            self.selected_dialog_id, self.selected_topic_id,
            extensions=self._current_extensions(),
            date_from=self._current_sql_dates()[0], date_to=self._current_sql_dates()[1],
        )
        completed = saved["completed_count"]
        total = saved["total_count"]
        self.archive_page.progress.setRange(0, max(1, total))
        self.archive_page.progress.setValue(completed)
        if not total:
            self.archive_page.speed_label.setText("Zapisany postęp: brak plików w tym zakresie")
            return
        total_bytes = saved["total_bytes"]
        downloaded_bytes = saved["completed_bytes"]
        if total_bytes:
            percent = min(100.0, downloaded_bytes / total_bytes * 100)
        else:
            percent = completed / total * 100
        self.archive_page.operation_label.setText(
            f"Zapisany postęp: {completed}/{total} plików"
        )
        self.archive_page.speed_label.setText(
            f"Zapisany postęp: {percent:.1f}% • "
            f"{human_size(downloaded_bytes)}/{human_size(total_bytes)}"
        )

    def _update_buttons(self) -> None:
        page = self.archive_page
        dialog = self.database.get_dialog(self.selected_dialog_id) if self.selected_dialog_id else None
        is_forum = bool(dialog and dialog["is_forum"])
        has_operation_scope = bool(dialog) and (
            not is_forum or bool(self.selected_topic_id and self.selected_topic_id > 0)
        )
        can_use = self.is_authorized and has_operation_scope and not self.operation_active
        for button in (page.sync_button, page.download_button, page.retry_button):
            button.setEnabled(can_use)
        page.refresh_button.setEnabled(self.is_authorized and not self.operation_active)
        page.refresh_topics_button.setEnabled(
            self.is_authorized and is_forum and not self.operation_active
        )
        page.download_dir_button.setEnabled(not self.operation_active)
        page.formats_button.setEnabled(
            bool(dialog) and (not is_forum or self.selected_topic_id is not None)
            and not self.operation_active
        )
        page.clear_history_button.setEnabled(
            bool(dialog) and (not is_forum or self.selected_topic_id is not None)
            and not self.operation_active
        )
        date_scope = (
            bool(dialog) and (not is_forum or self.selected_topic_id is not None)
            and not self.operation_active
        )
        page.date_enabled.setEnabled(date_scope)
        page.date_start.setEnabled(date_scope and page.date_enabled.isChecked())
        page.date_end.setEnabled(date_scope and page.date_enabled.isChecked())
        page.open_folder_button.setEnabled(self.selected_dialog_id is not None)
        exporting = self.export_thread is not None and self.export_thread.isRunning()
        has_export_scope = bool(dialog) and (not is_forum or self.selected_topic_id is not None)
        page.export_button.setEnabled(
            self.is_authorized and has_export_scope and not self.operation_active and not exporting
        )
        page.pause_button.setEnabled(self.operation_active and self.is_authorized)
        page.cancel_button.setEnabled(self.operation_active and self.is_authorized)
        self.login_page.set_busy(self.operation_active)

    def _clear_selected_history(self) -> None:
        if self.selected_dialog_id is None or self.selected_topic_id is None:
            return
        dialog = self.database.get_dialog(self.selected_dialog_id)
        if dialog and dialog["is_forum"] and self.selected_topic_id > 0:
            topic = self.database.get_topic(self.selected_dialog_id, self.selected_topic_id)
            scope_name = topic["title"] if topic else f"Temat {self.selected_topic_id}"
        elif dialog and dialog["is_forum"]:
            scope_name = "Starsze nieprzypisane"
        else:
            scope_name = "Cały czat"
        message_count = self.database.count_messages(
            self.selected_dialog_id, topic_id=self.selected_topic_id
        )
        counts = self.database.download_counts(
            self.selected_dialog_id, self.selected_topic_id
        )
        download_count = sum(counts.values())
        answer = QMessageBox.warning(
            self, "Czyszczenie historii tematu",
            f"Zakres: {dialog['title']} › {scope_name}\n\n"
            f"Z bazy zostanie usunięte {message_count} wiadomości i "
            f"{download_count} statusów plików. Checkpoint synchronizacji zostanie zresetowany.\n\n"
            "Nie zostanie usunięty żaden plik z dysku. Przy następnej synchronizacji "
            "program ponownie odczyta ten temat i rozpozna istniejące pliki.\n\n"
            "Czy kontynuować?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        result = self.database.clear_topic_history(
            self.selected_dialog_id, self.selected_topic_id
        )
        self.append_log(
            f"Wyczyszczono historię zakresu „{scope_name}”: "
            f"{result['messages']} wiadomości, {result['downloads']} statusów. "
            "Pliki na dysku pozostawiono bez zmian."
        )
        self.refresh_dialog_list()

    def _open_attachment(self, row: int, _column: int) -> None:
        item = self.archive_page.message_table.item(row, 0)
        path = Path(item.data(_PATH_ROLE) or "") if item else None
        if path and path.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        elif item and item.data(_PATH_ROLE):
            QMessageBox.information(self, "Plik niedostępny", "Lokalny plik nie istnieje. Ponów pobieranie.")

    def _open_dialog_folder(self) -> None:
        if self.selected_dialog_id is None:
            return
        dialog = self.database.get_dialog(self.selected_dialog_id)
        path = self.settings.download_dir / dialog_folder(dialog["title"], dialog["id"])
        path.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _check_startup_download_dir(self) -> None:
        previous = self._startup_previous_download_dir
        if previous and previous.resolve() != self.settings.download_dir.resolve():
            self._request_download_dir_change(
                self.settings.download_dir, previous=previous
            )

    def _request_download_dir_change(
        self, new_path: Path | str, previous: Path | None = None
    ) -> bool:
        new_path = Path(new_path).expanduser().resolve()
        old_path = (previous or self.settings.download_dir).expanduser().resolve()
        if new_path == old_path:
            return True
        answer = QMessageBox.question(
            self, "Zmiana folderu pobierania",
            "Wykryto zmianę folderu pobierania.\n\n"
            f"Poprzedni folder:\n{old_path}\n\nNowy folder:\n{new_path}\n\n"
            "Czy pobierać do nowego folderu?\n"
            "Przed pobraniem program sprawdzi znajdujące się w nim pliki.\n"
            "Wybranie „Nie” zachowuje poprzedni folder.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            if previous is not None:
                self.settings.download_dir = old_path
                if self.worker.service:
                    self.worker.service.download_root = old_path
            self.login_page.download_dir.setText(str(self.settings.download_dir))
            self.append_log("Zmiana folderu pobierania została odrzucona.")
            return False
        try:
            new_path.mkdir(parents=True, exist_ok=True)
            result = self.database.retarget_downloads(old_path, new_path)
            self.settings.download_dir = new_path
            if self.worker.service:
                self.worker.service.download_root = new_path
        except Exception as exc:
            if previous is not None:
                self.settings.download_dir = old_path
            QMessageBox.critical(self, "Błąd zmiany folderu", str(exc))
            return False
        self.login_page.download_dir.setText(str(new_path))
        self.append_log(
            f"Zmieniono folder pobierania: {new_path}. "
            f"Znaleziono {result['found']} zgodnych plików; "
            f"do ponownej weryfikacji/pobrania: {result['requeued']}."
        )
        self.refresh_topic_list()
        self._update_buttons()
        return True

    def _change_download_dir(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self, "Wybierz katalog pobierania", str(self.settings.download_dir)
        )
        if selected:
            self._request_download_dir_change(Path(selected))

    def append_log(self, text: str) -> None:
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.archive_page.log_view.appendPlainText(f"[{timestamp}] {text}")
        log.info("%s", text)

    def _export_chat(self) -> None:
        if self.selected_dialog_id is None:
            return
        dialog = self.database.get_dialog(self.selected_dialog_id)
        if dialog["is_forum"] and self.selected_topic_id is None:
            return
        file_format = self.archive_page.export_format.currentText()
        export_dir = self.settings.download_dir / "exports"
        export_dir.mkdir(parents=True, exist_ok=True)
        topic_suffix = ""
        if dialog["is_forum"]:
            topic = self.database.get_topic(self.selected_dialog_id, self.selected_topic_id)
            topic_title = topic["title"] if topic else "starsze-nieprzypisane"
            topic_suffix = f"-{safe_filename(topic_title)}-{self.selected_topic_id}"
        suggested = export_dir / (
            f"{safe_filename(dialog['title'])}-{dialog['id']}{topic_suffix}.{file_format}"
        )
        filters = {"json": "JSON (*.json)", "csv": "CSV (*.csv)", "txt": "Tekst (*.txt)"}
        selected, _ = QFileDialog.getSaveFileName(
            self, "Eksportuj czat", str(suggested), filters[file_format]
        )
        if not selected:
            return
        destination = Path(selected)
        if destination.suffix.lower() != f".{file_format}":
            destination = destination.with_name(destination.name + f".{file_format}")
        self.export_thread = ExportThread(
            self.database, self.selected_dialog_id, destination, file_format,
            topic_id=self.selected_topic_id,
        )
        self.export_thread.succeeded.connect(self._export_succeeded)
        self.export_thread.failed.connect(self._export_failed)
        self.export_thread.finished.connect(self._export_finished)
        self.export_thread.finished.connect(self.export_thread.deleteLater)
        self.archive_page.operation_label.setText("Eksportowanie czatu…")
        self._update_buttons()
        self.export_thread.start()

    def _export_succeeded(self, path: str, count: int) -> None:
        self.append_log(f"Wyeksportowano {count} wiadomości do: {path}")
        QMessageBox.information(self, "Eksport zakończony", f"Zapisano {count} wiadomości:\n{path}")

    def _export_failed(self, message: str) -> None:
        self.append_log(f"BŁĄD eksportu: {message}")
        QMessageBox.warning(self, "Błąd eksportu", message)

    def _export_finished(self) -> None:
        self.export_thread = None
        self.archive_page.operation_label.setText("Gotowe")
        self._update_buttons()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.export_thread is not None and self.export_thread.isRunning():
            self.export_thread.wait()
        self.worker.shutdown()
        event.accept()
