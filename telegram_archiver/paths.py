"""Stabilne lokalizacje danych niezależne od katalogu uruchomienia."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AppPaths:
    data_dir: Path

    @classmethod
    def default(cls) -> "AppPaths":
        override = os.environ.get("TELEGRAM_ARCHIVER_DATA_DIR")
        if override:
            root = Path(override).expanduser()
        elif sys.platform == "win32":
            base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
            root = base / "TelegramArchiver"
        else:
            base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
            root = base / "TelegramArchiver"
        return cls(root)

    def ensure(self) -> "AppPaths":
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "logs").mkdir(parents=True, exist_ok=True)
        return self

    @property
    def database(self) -> Path:
        return self.data_dir / "library.db"

    @property
    def settings(self) -> Path:
        return self.data_dir / "settings.json"

    @property
    def session(self) -> Path:
        return self.data_dir / "telegram.session"

    @property
    def log_file(self) -> Path:
        return self.data_dir / "logs" / "archiver.log"

    @property
    def default_download_dir(self) -> Path:
        return Path.home() / "Downloads" / "TelegramArchiver"
