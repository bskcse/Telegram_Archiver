"""Ustawienia aplikacji i przechowywanie API hash w sejfie systemowym."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Optional

from .paths import AppPaths

log = logging.getLogger(__name__)
_SERVICE = "TelegramArchiver"


class SettingsStore:
    def __init__(self, paths: AppPaths):
        self.paths = paths.ensure()
        self._data = self._load()
        self.secret_storage_warning: Optional[str] = None

    def _defaults(self) -> dict[str, Any]:
        return {
            "api_id": None,
            "download_dir": str(self.paths.default_download_dir),
            "last_used_download_dir": None,
            "format_filters": {},
            "date_filters": {},
            "max_concurrent_downloads": 3,
            "page_size": 200,
        }

    def _load(self) -> dict[str, Any]:
        data = self._defaults()
        if not self.paths.settings.exists():
            return data
        try:
            loaded = json.loads(self.paths.settings.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data.update(loaded)
        except (OSError, ValueError):
            log.exception("Nie można odczytać ustawień; używam wartości domyślnych")
        return data

    def save(self) -> None:
        self.paths.ensure()
        temporary = self.paths.settings.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(temporary, self.paths.settings)

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self._data[key] = value
        self.save()

    @property
    def download_dir(self) -> Path:
        return Path(self._data["download_dir"]).expanduser()

    @download_dir.setter
    def download_dir(self, value: Path | str) -> None:
        resolved = str(Path(value).expanduser().resolve())
        self._data["download_dir"] = resolved
        self._data["last_used_download_dir"] = resolved
        self.save()

    def get_format_filter(self, dialog_id: int, topic_id: int | None) -> set[str] | None:
        key = f"{dialog_id}:{topic_id or 0}"
        filters = self._data.get("format_filters", {})
        if key not in filters:
            return None
        return set(filters[key])

    def set_format_filter(
        self, dialog_id: int, topic_id: int | None, extensions: set[str] | None
    ) -> None:
        key = f"{dialog_id}:{topic_id or 0}"
        filters = dict(self._data.get("format_filters", {}))
        if extensions is None:
            filters.pop(key, None)
        else:
            filters[key] = sorted(extensions)
        self._data["format_filters"] = filters
        self.save()

    def get_date_filter(self, dialog_id: int, topic_id: int | None) -> dict:
        key = f"{dialog_id}:{topic_id or 0}"
        default = {"enabled": False, "start": None, "end": None}
        stored = self._data.get("date_filters", {}).get(key, {})
        return {**default, **stored}

    def set_date_filter(
        self, dialog_id: int, topic_id: int | None, enabled: bool,
        start: str | None, end: str | None,
    ) -> None:
        key = f"{dialog_id}:{topic_id or 0}"
        filters = dict(self._data.get("date_filters", {}))
        filters[key] = {"enabled": bool(enabled), "start": start, "end": end}
        self._data["date_filters"] = filters
        self.save()

    def load_api_credentials(self) -> tuple[Optional[int], str]:
        api_id = self._data.get("api_id")
        try:
            api_id = int(api_id) if api_id is not None else None
        except (TypeError, ValueError):
            api_id = None
        api_hash = ""
        try:
            import keyring

            api_hash = keyring.get_password(_SERVICE, "api_hash") or ""
        except Exception:
            log.exception("Sejf systemowy jest niedostępny")
        if not api_hash:
            # Obsługa konfiguracji przeniesionej ze starszej wersji.
            api_hash = self._data.get("api_hash", "")
        return api_id, api_hash

    def save_api_credentials(self, api_id: int, api_hash: str) -> None:
        self._data["api_id"] = int(api_id)
        self.secret_storage_warning = None
        try:
            import keyring

            keyring.set_password(_SERVICE, "api_hash", api_hash)
            self._data.pop("api_hash", None)
        except Exception as exc:
            # Awaryjnie zachowujemy możliwość działania także poza Windowsem.
            self._data["api_hash"] = api_hash
            self.secret_storage_warning = str(exc)
            log.warning("API hash zapisany lokalnie: sejf systemowy niedostępny")
        self.save()
