"""Zbiorczy indeks plików lokalnych i sieciowych zamiast tysięcy wywołań stat."""

from __future__ import annotations

import os
from pathlib import Path


class LocalFileIndex:
    """Listuje każdy katalog raz i przechowuje rozmiary w pamięci operacji."""

    def __init__(self):
        self._files: dict[str, int] = {}
        self._scanned_directories: set[str] = set()

    @staticmethod
    def _key(path: Path | str) -> str:
        return os.path.normcase(os.path.normpath(os.path.abspath(os.fspath(path))))

    @property
    def scanned_directories(self) -> int:
        return len(self._scanned_directories)

    def _scan(self, directory: str) -> None:
        if directory in self._scanned_directories:
            return
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    try:
                        if entry.is_file(follow_symlinks=False):
                            self._files[self._key(entry.path)] = entry.stat(
                                follow_symlinks=False
                            ).st_size
                    except OSError:
                        # Jeden niedostępny element nie może blokować całego indeksu.
                        continue
        except FileNotFoundError:
            pass
        except OSError:
            # Błąd sieci/uprawnień nie może powodować ponownego pobrania wszystkiego.
            self._scanned_directories.discard(directory)
            raise
        self._scanned_directories.add(directory)

    def size(self, path: Path | str | None) -> int | None:
        if not path:
            return None
        normalized = self._key(path)
        self._scan(os.path.dirname(normalized))
        return self._files.get(normalized)

    def is_valid(self, path: Path | str | None, expected_size: int | None) -> bool:
        size = self.size(path)
        return size is not None and (expected_size is None or size == expected_size)

    def add(self, path: Path | str, size: int | None = None) -> None:
        normalized = self._key(path)
        if size is None:
            size = os.path.getsize(normalized)
        self._files[normalized] = size
        self._scanned_directories.add(os.path.dirname(normalized))
