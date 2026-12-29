from __future__ import annotations

import asyncio

import pytest

from conftest import make_record
from test_telegram_service import FakeClient, FakeMessage, make_service
from telegram_archiver.crypto_backend import crypto_backend_name
from telegram_archiver.telemetry import DownloadTelemetry


def test_telemetry_aggregates_files_and_calculates_eta():
    now = [0.0]
    snapshots = []
    meter = DownloadTelemetry(
        {1: 100, 2: 100}, snapshots.append,
        clock=lambda: now[0], interval=0.5, window=5.0,
    )
    meter.start(1, "pierwszy.bin")
    now[0] = 1.0
    meter.update(1, 50, 100)
    assert snapshots[-1]["rate_bps"] == pytest.approx(50)
    assert snapshots[-1]["percentage"] == pytest.approx(25)

    now[0] = 2.0
    meter.update(1, 100, 100)
    assert snapshots[-1]["eta_seconds"] == pytest.approx(2)
    meter.start(2, "drugi.bin")
    now[0] = 3.0
    meter.update(2, 100, 100)
    assert snapshots[-1]["network_bytes"] == 200
    assert snapshots[-1]["rate_bps"] == pytest.approx(75)
    assert snapshots[-1]["active_count"] == 2

    meter.finish(1, "downloaded")
    meter.finish(2, "downloaded")
    final = snapshots[-1]
    assert final["downloaded"] == 200
    assert final["percentage"] == 100
    assert final["active_count"] == 0
    assert final["eta_seconds"] == 0


def test_retry_does_not_reduce_network_count_and_skip_has_no_network_cost():
    now = [0.0]
    meter = DownloadTelemetry({1: 100, 2: 100}, lambda data: None, clock=lambda: now[0])
    meter.start(1, "retry.bin")
    now[0] = 1.0
    meter.update(1, 80, 100)
    now[0] = 2.0
    meter.update(1, 0, 100)
    now[0] = 3.0
    meter.update(1, 20, 100)
    snapshot = meter.snapshot()
    assert snapshot["network_bytes"] == 100
    assert snapshot["downloaded"] == 20

    meter.finish(2, "skipped")
    snapshot = meter.snapshot()
    assert snapshot["downloaded"] == 120
    assert snapshot["network_bytes"] == 100


def test_native_cryptg_backend_and_aes_roundtrip():
    from telethon.crypto import aes

    assert aes.cryptg is not None
    assert crypto_backend_name() == "cryptg (natywny)"
    key = bytes(range(32))
    iv = bytes(range(32, 64))
    plain = bytes(range(64))
    encrypted = aes.AES.encrypt_ige(plain, key, iv)
    assert encrypted != plain
    assert aes.AES.decrypt_ige(encrypted, key, iv) == plain


def test_download_service_emits_final_byte_progress(database, dialog_id, tmp_path):
    message = FakeMessage(1, True)
    client = FakeClient([message])
    service = make_service(database, tmp_path, client)
    service._entities[dialog_id] = object()
    database.save_message_batch(dialog_id, [make_record(dialog_id)], checkpoint=1)
    snapshots = []

    stats = asyncio.run(service.download_dialog(
        dialog_id, lambda *args: None, lambda text: None,
        byte_progress=snapshots.append,
    ))
    assert stats["downloaded"] == 1
    assert snapshots[-1]["network_bytes"] == 4
    assert snapshots[-1]["downloaded"] == 4
    assert snapshots[-1]["total"] == 4
    assert snapshots[-1]["percentage"] == 100
    assert snapshots[-1]["active_count"] == 0
