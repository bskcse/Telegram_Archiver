"""Funkcje pomocnicze dla nazw plików i prezentacji danych."""

from __future__ import annotations

import re
from pathlib import Path

_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
             *(f"LPT{i}" for i in range(1, 10))}


def safe_filename(value: str, fallback: str = "plik", max_length: int = 140) -> str:
    """Zwraca nazwę bezpieczną na Windows, zachowując rozszerzenie."""
    name = _INVALID.sub("_", (value or "").strip()).strip(" .")
    name = re.sub(r"\s+", " ", name)
    if not name:
        name = fallback
    if name.split(".")[0].upper() in _RESERVED:
        name = f"_{name}"
    if len(name) <= max_length:
        return name
    suffix = Path(name).suffix[:20]
    stem_limit = max(1, max_length - len(suffix))
    return f"{name[:stem_limit].rstrip(' .')}{suffix}"


def dialog_folder(title: str, dialog_id: int) -> str:
    return safe_filename(f"{title} [{dialog_id}]", fallback=f"dialog [{dialog_id}]", max_length=100)


def media_filename(message_id: int, original_name: str | None) -> str:
    original = safe_filename(original_name or f"{message_id}.bin", fallback=f"{message_id}.bin")
    return safe_filename(f"{message_id} - {original}", max_length=180)


def file_extension(filename: str | None) -> str:
    """Znormalizowane rozszerzenie bez kropki, używane w filtrach pobierania."""
    if not filename:
        return "brak"
    return Path(filename).suffix.lower().lstrip(".") or "brak"


def human_size(value: int | None) -> str:
    if value is None:
        return "—"
    size = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"
