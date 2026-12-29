"""Zakresy dat w czasie lokalnym z konwersją do granic UTC."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from .models import to_utc_iso


@dataclass(frozen=True)
class DateRange:
    start: datetime | None = None
    end: datetime | None = None

    @property
    def active(self) -> bool:
        return self.start is not None or self.end is not None

    def sql_bounds(self) -> tuple[str | None, str | None]:
        return to_utc_iso(self.start), to_utc_iso(self.end)


def local_dates_to_utc(start: date | None, end: date | None) -> DateRange:
    """Konwertuje daty lokalne; koniec dnia jest zamieniany na wyłączną granicę UTC."""
    if start and end and start > end:
        raise ValueError("Data początkowa nie może być późniejsza niż końcowa")
    if start is None and end is None:
        return DateRange()

    def midnight(value: date) -> datetime:
        return datetime.combine(value, time.min).astimezone().astimezone(timezone.utc)

    return DateRange(
        start=midnight(start) if start else None,
        end=midnight(end + timedelta(days=1)) if end else None,
    )
