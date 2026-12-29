"""Wątki Qt dla Telegrama i eksportu — bez blokowania GUI."""

from __future__ import annotations

import asyncio
import logging
import threading
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from .database import Database
from .exporting import export_messages
from .models import OperationCancelled
from .paths import AppPaths
from .settings import SettingsStore
from .telegram_service import TelegramService

log = logging.getLogger(__name__)


class TelegramWorker(QThread):
    task_succeeded = Signal(str, object)
    task_failed = Signal(str, str)
    task_cancelled = Signal(str)
    progress_changed = Signal(str, int, int, str)
    byte_progress = Signal(dict)
    log_message = Signal(str)
    qr_ready = Signal(bytes)
    auth_input_required = Signal(str)
    busy_changed = Signal(bool)
    ready = Signal()

    def __init__(self, paths: AppPaths, database: Database, settings: SettingsStore, parent=None):
        super().__init__(parent)
        self.paths = paths
        self.database = database
        self.settings = settings
        self.service: TelegramService | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self._loop_ready = threading.Event()
        self._current: asyncio.Task | None = None
        self._challenge: asyncio.Future | None = None
        self._closing = False

    def run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self.loop = loop
        self.service = TelegramService(
            session_path=self.paths.session,
            database=self.database,
            download_root=self.settings.download_dir,
            max_concurrent_downloads=int(self.settings.get("max_concurrent_downloads", 3)),
        )
        self._loop_ready.set()
        self.ready.emit()
        try:
            loop.run_forever()
        finally:
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()

    def submit(self, operation: str, **kwargs) -> bool:
        if self._closing:
            return False
        if not self._loop_ready.wait(timeout=5) or self.loop is None:
            self.task_failed.emit(operation, "Wątek Telegrama nie został uruchomiony")
            return False

        def start() -> None:
            if self._current is not None and not self._current.done():
                self.task_failed.emit(operation, "Inna operacja jest jeszcze w toku")
                return
            self._current = self.loop.create_task(self._execute(operation, kwargs))

        self.loop.call_soon_threadsafe(start)
        return True

    async def _ask_user(self, kind: str) -> str:
        if self._challenge is not None and not self._challenge.done():
            raise RuntimeError("Oczekiwanie na inną odpowiedź użytkownika")
        self._challenge = self.loop.create_future()
        self.auth_input_required.emit(kind)
        try:
            return await self._challenge
        finally:
            self._challenge = None

    def provide_response(self, value: str) -> None:
        if not self.loop:
            return

        def respond() -> None:
            if self._challenge is not None and not self._challenge.done():
                self._challenge.set_result(value)

        self.loop.call_soon_threadsafe(respond)

    def pause(self) -> None:
        if self.service:
            self.service.pause()

    def resume(self) -> None:
        if self.service:
            self.service.resume()

    def cancel_current(self) -> None:
        if self.service:
            self.service.cancel()
        if self.loop and self._current and not self._current.done():
            self.loop.call_soon_threadsafe(self._current.cancel)

    async def _execute(self, operation: str, kwargs: dict):
        assert self.service is not None
        self.service.reset_control()
        self.busy_changed.emit(True)
        try:
            if operation in {"connect", "phone_login", "qr_login"}:
                await self.service.configure(kwargs["api_id"], kwargs["api_hash"])
                await self.service.client.connect()
            if operation == "connect":
                result = await self.service.connect()
            elif operation == "phone_login":
                result = await self.service.phone_login(kwargs["phone"], self._ask_user)
            elif operation == "qr_login":
                result = await self.service.qr_login(
                    self._ask_user, self.qr_ready.emit, self.log_message.emit
                )
            elif operation == "list_dialogs":
                dialogs = await self.service.list_dialogs()
                result = [dialog.to_dict() for dialog in dialogs]
            elif operation == "list_topics":
                topics = await self.service.list_topics(kwargs["dialog_id"])
                result = [topic.to_dict() for topic in topics]
            elif operation == "sync":
                result = await self.service.sync_dialog(
                    kwargs["dialog_id"], self.progress_changed.emit, self.log_message.emit,
                    topic_id=kwargs.get("topic_id"), date_range=kwargs.get("date_range"),
                )
            elif operation == "download":
                result = await self.service.download_dialog(
                    kwargs["dialog_id"], self.progress_changed.emit, self.log_message.emit,
                    topic_id=kwargs.get("topic_id"), byte_progress=self.byte_progress.emit,
                    extensions=kwargs.get("extensions"), date_range=kwargs.get("date_range"),
                )
            elif operation == "archive":
                await self.service.sync_dialog(
                    kwargs["dialog_id"], self.progress_changed.emit, self.log_message.emit,
                    topic_id=kwargs.get("topic_id"), date_range=kwargs.get("date_range"),
                )
                result = await self.service.download_dialog(
                    kwargs["dialog_id"], self.progress_changed.emit, self.log_message.emit,
                    topic_id=kwargs.get("topic_id"), byte_progress=self.byte_progress.emit,
                    extensions=kwargs.get("extensions"), date_range=kwargs.get("date_range"),
                )
            else:
                raise ValueError(f"Nieznana operacja: {operation}")
            self.task_succeeded.emit(operation, result)
        except (OperationCancelled, asyncio.CancelledError):
            self.task_cancelled.emit(operation)
        except Exception as exc:
            log.exception("Operacja %s zakończyła się błędem", operation)
            self.task_failed.emit(operation, str(exc) or exc.__class__.__name__)
        finally:
            self._current = None
            self.busy_changed.emit(False)

    async def _close(self) -> None:
        current = self._current
        if current is not None and not current.done():
            if self.service:
                self.service.cancel()
            current.cancel()
            await asyncio.gather(current, return_exceptions=True)
        if self.service:
            await self.service.close()
        self.loop.stop()

    def shutdown(self) -> None:
        self._closing = True
        if self._loop_ready.wait(timeout=2) and self.loop and self.loop.is_running():
            future = asyncio.run_coroutine_threadsafe(self._close(), self.loop)
            try:
                future.result(timeout=10)
            except Exception:
                log.exception("Nie udało się poprawnie zamknąć klienta Telegrama")
                self.loop.call_soon_threadsafe(self.loop.stop)
        self.wait(5000)


class ExportThread(QThread):
    succeeded = Signal(str, int)
    failed = Signal(str)

    def __init__(
        self, database: Database, dialog_id: int, destination: Path, file_format: str,
        topic_id: int | None = None,
    ):
        super().__init__()
        self.database = database
        self.dialog_id = dialog_id
        self.destination = destination
        self.file_format = file_format
        self.topic_id = topic_id

    def run(self) -> None:
        try:
            count = export_messages(
                self.database, self.dialog_id, self.destination, self.file_format,
                topic_id=self.topic_id,
            )
            self.succeeded.emit(str(self.destination), count)
        except Exception as exc:
            log.exception("Błąd eksportu")
            self.failed.emit(str(exc) or exc.__class__.__name__)
