"""Strona konfiguracji API i logowania do Telegrama."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

from ..settings import SettingsStore


class LoginPage(QWidget):
    connect_requested = Signal(int, str)
    phone_requested = Signal(int, str, str)
    qr_requested = Signal(int, str)
    response_submitted = Signal(str)
    cancel_requested = Signal()
    download_dir_change_requested = Signal(object)

    def __init__(self, settings: SettingsStore):
        super().__init__()
        self.settings = settings
        api_id, api_hash = settings.load_api_credentials()

        title = QLabel("Telegram Archiver")
        title.setObjectName("title")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        subtitle = QLabel("Archiwizuj wiadomości i wszystkie typy plików ze swoich grup.")
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        subtitle.setWordWrap(True)

        credentials_group = QGroupBox("1. Dane aplikacji API")
        credentials_form = QFormLayout(credentials_group)
        self.api_id = QLineEdit(str(api_id) if api_id else "")
        self.api_id.setPlaceholderText("Np. 12345678")
        self.api_hash = QLineEdit(api_hash)
        self.api_hash.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_hash.setPlaceholderText("API Hash z my.telegram.org")
        credentials_form.addRow("API ID:", self.api_id)
        credentials_form.addRow("API Hash:", self.api_hash)
        help_label = QLabel(
            'Dane utworzysz na <a href="https://my.telegram.org/auth">my.telegram.org</a> '
            '→ API development tools. Nie udostępniaj ich nikomu.'
        )
        help_label.setOpenExternalLinks(True)
        help_label.setWordWrap(True)
        credentials_form.addRow(help_label)

        self.download_dir = QLineEdit(str(settings.download_dir))
        browse = QPushButton("Wybierz…")
        browse.clicked.connect(self._browse)
        download_row = QHBoxLayout()
        download_row.addWidget(self.download_dir, 1)
        download_row.addWidget(browse)
        credentials_form.addRow("Katalog pobierania:", download_row)

        session_group = QGroupBox("2. Połączenie i autoryzacja")
        session_layout = QVBoxLayout(session_group)
        self.connect_button = QPushButton("Połącz z zapisaną sesją")
        self.connect_button.clicked.connect(self._connect)
        session_layout.addWidget(self.connect_button)
        session_layout.addWidget(QLabel("Jeśli to pierwsze uruchomienie, zaloguj się jedną z metod:"))

        self.phone = QLineEdit()
        self.phone.setPlaceholderText("Numer telefonu z kodem kraju, np. +48123456789")
        self.phone_button = QPushButton("Zaloguj telefonem")
        self.phone_button.clicked.connect(self._phone_login)
        phone_row = QHBoxLayout()
        phone_row.addWidget(self.phone, 1)
        phone_row.addWidget(self.phone_button)
        session_layout.addLayout(phone_row)
        self.qr_button = QPushButton("Pokaż kod QR i zaloguj")
        self.qr_button.clicked.connect(self._qr_login)
        self.cancel_button = QPushButton("Anuluj operację")
        self.cancel_button.clicked.connect(self.cancel_requested.emit)
        self.cancel_button.setVisible(False)
        auth_buttons = QHBoxLayout()
        auth_buttons.addWidget(self.qr_button, 1)
        auth_buttons.addWidget(self.cancel_button)
        session_layout.addLayout(auth_buttons)

        self.qr_label = QLabel("Kod QR pojawi się tutaj")
        self.qr_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.qr_label.setMinimumSize(260, 260)
        self.qr_label.setVisible(False)
        session_layout.addWidget(self.qr_label, alignment=Qt.AlignmentFlag.AlignCenter)

        self.challenge_label = QLabel()
        self.challenge_input = QLineEdit()
        self.challenge_button = QPushButton("Potwierdź")
        self.challenge_button.clicked.connect(self._submit_response)
        self.challenge_input.returnPressed.connect(self._submit_response)
        challenge_row = QHBoxLayout()
        challenge_row.addWidget(self.challenge_label)
        challenge_row.addWidget(self.challenge_input, 1)
        challenge_row.addWidget(self.challenge_button)
        session_layout.addLayout(challenge_row)
        self.challenge_label.setVisible(False)
        self.challenge_input.setVisible(False)
        self.challenge_button.setVisible(False)

        self.status = QLabel("Wprowadź dane API i wybierz sposób połączenia.")
        self.status.setWordWrap(True)
        self.set_busy(False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.addWidget(title)
        layout.addWidget(subtitle)
        layout.addSpacing(15)
        layout.addWidget(credentials_group)
        layout.addWidget(session_group)
        layout.addWidget(self.status)
        layout.addStretch(1)

    def _browse(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self, "Wybierz katalog pobierania", self.download_dir.text()
        )
        if selected:
            self.download_dir.setText(selected)

    def _credentials(self) -> tuple[int, str] | None:
        try:
            api_id = int(self.api_id.text().strip())
            if api_id <= 0:
                raise ValueError
        except ValueError:
            QMessageBox.warning(self, "Błędne API ID", "API ID musi być dodatnią liczbą całkowitą.")
            return None
        api_hash = self.api_hash.text().strip()
        if not api_hash:
            QMessageBox.warning(self, "Brak API Hash", "Wprowadź API Hash z my.telegram.org.")
            return None
        try:
            if not self.download_dir.text().strip():
                raise OSError("Katalog pobierania nie może być pusty")
            download_path = Path(self.download_dir.text().strip())
            self.download_dir_change_requested.emit(download_path)
            self.download_dir.setText(str(self.settings.download_dir))
            self.settings.save_api_credentials(api_id, api_hash)
        except OSError as exc:
            QMessageBox.critical(self, "Błąd katalogu", str(exc))
            return None
        return api_id, api_hash

    def _connect(self) -> None:
        credentials = self._credentials()
        if credentials:
            self.connect_requested.emit(*credentials)

    def _phone_login(self) -> None:
        credentials = self._credentials()
        phone = self.phone.text().strip()
        if not phone:
            QMessageBox.warning(self, "Brak numeru", "Wprowadź numer telefonu z kodem kraju.")
            return
        if credentials:
            self.phone_requested.emit(credentials[0], credentials[1], phone)

    def _qr_login(self) -> None:
        credentials = self._credentials()
        if credentials:
            self.qr_requested.emit(*credentials)

    def _submit_response(self) -> None:
        value = self.challenge_input.text()
        if not value.strip():
            return
        self.challenge_input.setEnabled(False)
        self.challenge_button.setEnabled(False)
        self.response_submitted.emit(value)

    def show_challenge(self, kind: str) -> None:
        self.challenge_input.clear()
        self.challenge_input.setEnabled(True)
        self.challenge_button.setEnabled(True)
        if kind == "code":
            self.challenge_label.setText("Kod z Telegrama:")
            self.challenge_input.setEchoMode(QLineEdit.EchoMode.Normal)
            self.status.setText("Wpisz kod otrzymany w aplikacji Telegram lub SMS-em.")
        else:
            self.challenge_label.setText("Hasło 2FA:")
            self.challenge_input.setEchoMode(QLineEdit.EchoMode.Password)
            self.status.setText("Konto ma włączone 2FA. Wprowadź hasło chmury Telegrama.")
        for widget in (self.challenge_label, self.challenge_input, self.challenge_button):
            widget.setVisible(True)
        self.challenge_input.setFocus()

    def show_qr(self, data: bytes) -> None:
        pixmap = QPixmap()
        if pixmap.loadFromData(data):
            self.qr_label.setPixmap(pixmap.scaled(
                250, 250, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            ))
            self.qr_label.setVisible(True)
            self.status.setText(
                "W Telegramie na telefonie wybierz Ustawienia → Urządzenia → Skanuj QR."
            )

    def set_busy(self, busy: bool) -> None:
        for widget in (
            self.api_id, self.api_hash, self.download_dir, self.phone,
            self.connect_button, self.phone_button, self.qr_button,
        ):
            widget.setEnabled(not busy)
        self.cancel_button.setVisible(busy)
        if not busy:
            self.challenge_input.setEnabled(False)
            self.challenge_button.setEnabled(False)

    def show_status(self, text: str) -> None:
        self.status.setText(text)
