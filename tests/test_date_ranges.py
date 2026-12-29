from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import date, datetime, timezone, timedelta

import pytest

from conftest import make_record
from test_telegram_service import FakeClient, FakeMessage, make_service
from telegram_archiver.date_ranges import DateRange, local_dates_to_utc
from telegram_archiver.paths import AppPaths
from telegram_archiver.settings import SettingsStore


def test_local_date_range_uses_inclusive_last_day():
    result = local_dates_to_utc(date(2024, 1, 1), date(2024, 1, 31))
    assert result.active
    assert result.start < result.end
    assert result.end - result.start == timedelta(days=31)
    assert result.sql_bounds()[0].endswith("+00:00")
    assert result.sql_bounds()[1].endswith("+00:00")
    with pytest.raises(ValueError):
        local_dates_to_utc(date(2024, 2, 1), date(2024, 1, 1))


def test_sync_date_range_reopens_history_without_resetting_checkpoint(database, dialog_id, tmp_path):
    messages = [FakeMessage(index, False) for index in range(1, 5)]
    years = [2020, 2022, 2024, 2024]
    for message, year in zip(messages, years):
        message.date = datetime(year, 1, 1, tzinfo=timezone.utc)
    messages[3].date = datetime(2024, 2, 1, tzinfo=timezone.utc)
    client = FakeClient(messages)
    service = make_service(database, tmp_path, client)
    service._entities[dialog_id] = object()
    database.mark_synced(dialog_id, 4)
    date_range = DateRange(
        start=datetime(2022, 1, 1, tzinfo=timezone.utc),
        end=datetime(2024, 1, 1, tzinfo=timezone.utc),
    )

    result = asyncio.run(service.sync_dialog(
        dialog_id, lambda *args: None, lambda text: None, date_range=date_range
    ))
    assert result["messages"] == 1
    assert database.count_messages(dialog_id) == 1
    assert database.get_messages(dialog_id)[0]["message_id"] == 2
    assert database.get_last_message_id(dialog_id) == 4
    assert client.last_offset == 0
    assert client.last_offset_date == datetime(2021, 12, 31, 23, 59, 59, tzinfo=timezone.utc)


def test_download_and_formats_share_date_filter(database, dialog_id, tmp_path):
    records = [make_record(dialog_id, index) for index in range(1, 4)]
    years = [2020, 2022, 2024]
    records = [
        replace(record, date_utc=f"{year}-01-01T00:00:00+00:00")
        for record, year in zip(records, years)
    ]
    database.save_message_batch(dialog_id, records, checkpoint=3)
    messages = [FakeMessage(index, True) for index in range(1, 4)]
    client = FakeClient(messages)
    service = make_service(database, tmp_path, client)
    service._entities[dialog_id] = object()
    date_range = DateRange(
        start=datetime(2022, 1, 1, tzinfo=timezone.utc),
        end=datetime(2023, 1, 1, tzinfo=timezone.utc),
    )

    stats = asyncio.run(service.download_dialog(
        dialog_id, lambda *args: None, lambda text: None, date_range=date_range
    ))
    assert stats["downloaded"] == 1
    assert client.download_calls == 1
    assert database.get_download(dialog_id, 2)["status"] == "completed"
    assert database.get_download(dialog_id, 1)["status"] == "pending"
    assert database.get_download(dialog_id, 3)["status"] == "pending"

    formats = database.list_media_formats(
        dialog_id, date_from="2022-01-01T00:00:00+00:00",
        date_to="2023-01-01T00:00:00+00:00",
    )
    assert len(formats) == 1
    assert formats[0]["file_count"] == 1


def test_settings_remember_date_filter_per_topic(tmp_path):
    paths = AppPaths(tmp_path / "settings")
    settings = SettingsStore(paths)
    settings.set_date_filter(-100, 11, True, "2020-01-01", "2024-12-31")
    reopened = SettingsStore(paths)
    assert reopened.get_date_filter(-100, 11) == {
        "enabled": True, "start": "2020-01-01", "end": "2024-12-31",
    }
    assert reopened.get_date_filter(-100, 22)["enabled"] is False
