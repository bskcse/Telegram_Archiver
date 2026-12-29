"""Pomiar postępu bajtowego i prędkości wielu równoległych pobrań."""

from __future__ import annotations

import time
from collections import deque
from typing import Callable, Optional


class DownloadTelemetry:
    """Agreguje callbacki Telethona i ogranicza liczbę aktualizacji GUI."""

    def __init__(
        self,
        file_totals: dict[int, Optional[int]],
        emit: Callable[[dict], None],
        *,
        clock: Callable[[], float] = time.monotonic,
        interval: float = 0.5,
        window: float = 5.0,
        completed_bytes: int = 0,
    ):
        self._totals = dict(file_totals)
        self._emit_callback = emit
        self._clock = clock
        self._interval = interval
        self._window = window
        self._started_at = clock()
        self._last_emit: float | None = None
        self._current: dict[int, int] = {}
        self._names: dict[int, str] = {}
        self._finished: set[int] = set()
        self._completed_bytes = max(0, int(completed_bytes))
        self._network_bytes = 0
        self._samples: deque[tuple[float, int]] = deque()

    @property
    def total_bytes(self) -> int:
        return sum(max(0, size or 0) for size in self._totals.values())

    @property
    def downloaded_bytes(self) -> int:
        return self._completed_bytes + sum(self._current.values())

    def start(self, key: int, filename: str) -> None:
        if key not in self._finished:
            self._current[key] = 0
            self._names[key] = filename

    def update(self, key: int, current: int, total: int | None = None) -> None:
        if key in self._finished:
            return
        current = max(0, int(current))
        previous = self._current.get(key, 0)
        # Ponowienie może rozpocząć plik od zera. Nie odejmujemy bajtów sieci.
        if current < previous:
            previous = 0
        self._network_bytes += max(0, current - previous)
        self._current[key] = current
        self._names.setdefault(key, str(key))
        if total:
            self._totals[key] = int(total)
        now = self._clock()
        self._samples.append((now, self._network_bytes))
        self._prune_samples(now)
        if self._last_emit is None or now - self._last_emit >= self._interval:
            self._emit(now)

    def finish(self, key: int, outcome: str) -> None:
        current = self._current.pop(key, 0)
        self._names.pop(key, None)
        if key not in self._finished:
            if outcome in {"downloaded", "skipped"}:
                self._completed_bytes += self._totals.get(key) or current
            self._finished.add(key)
        self._emit(self._clock())

    def _prune_samples(self, now: float) -> None:
        cutoff = now - self._window
        # Zachowaj jeden punkt sprzed okna jako podstawę chwilowej prędkości.
        while len(self._samples) > 1 and self._samples[1][0] < cutoff:
            self._samples.popleft()

    def _rate(self, now: float) -> tuple[float, float]:
        elapsed = max(1e-9, now - self._started_at)
        average = self._network_bytes / elapsed
        if len(self._samples) < 2:
            return average, average
        first_time, first_bytes = self._samples[0]
        last_time, last_bytes = self._samples[-1]
        duration = last_time - first_time
        current = (last_bytes - first_bytes) / duration if duration > 0 else average
        return max(0.0, current), average

    def _emit(self, now: float) -> None:
        self._last_emit = now
        self._emit_callback(self.snapshot(now))

    def snapshot(self, now: float | None = None) -> dict:
        now = self._clock() if now is None else now
        rate, average = self._rate(now)
        total = self.total_bytes
        downloaded = self.downloaded_bytes
        remaining = max(0, total - downloaded)
        percentage = min(100.0, downloaded / total * 100) if total else None
        eta = remaining / rate if total and rate > 0 else None
        active = []
        for key, current in self._current.items():
            file_total = self._totals.get(key)
            active.append({
                "key": key,
                "filename": self._names.get(key, str(key)),
                "current": current,
                "total": file_total,
                "percentage": current / file_total * 100 if file_total else None,
            })
        return {
            "downloaded": downloaded,
            "total": total,
            "remaining": remaining,
            "percentage": percentage,
            "rate_bps": rate,
            "average_bps": average,
            "eta_seconds": eta,
            "network_bytes": self._network_bytes,
            "active_count": len(active),
            "active_files": active,
        }
