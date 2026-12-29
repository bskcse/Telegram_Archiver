"""Asynchroniczny silnik Telethon niezależny od interfejsu graficznego."""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from datetime import timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import Awaitable, Callable, Optional

import qrcode
from telethon import TelegramClient
from telethon.errors import FloodWaitError, SessionPasswordNeededError
from telethon.tl import functions
from telethon.tl.types import MessageMediaDocument, MessageMediaPhoto, MessageMediaWebPage, User

from .database import Database
from .crypto_backend import crypto_backend_name
from .date_ranges import DateRange
from .file_index import LocalFileIndex
from .models import (
    DialogInfo, DownloadStats, MediaInfo, MessageRecord, OperationCancelled, SyncStats,
    TopicInfo, to_utc_iso, utc_now,
)
from .utils import dialog_folder, media_filename
from .telemetry import DownloadTelemetry

log = logging.getLogger(__name__)
ProgressCallback = Callable[[str, int, int, str], None]
LogCallback = Callable[[str], None]


class TelegramService:
    def __init__(
        self, session_path: Path, database: Database, download_root: Path,
        max_concurrent_downloads: int = 3,
    ):
        self.session_path = session_path
        self.database = database
        self.download_root = download_root
        self.max_concurrent_downloads = max(1, min(max_concurrent_downloads, 8))
        self.crypto_backend = crypto_backend_name()
        log.info("Backend szyfrowania Telethona: %s", self.crypto_backend)
        self._client: Optional[TelegramClient] = None
        self._credentials: Optional[tuple[int, str]] = None
        self._entities: dict[int, object] = {}
        self._paused = threading.Event()
        self._cancelled = threading.Event()

    @property
    def client(self) -> TelegramClient:
        if self._client is None:
            raise RuntimeError("Najpierw skonfiguruj połączenie z Telegramem")
        return self._client

    async def configure(self, api_id: int, api_hash: str) -> None:
        credentials = (int(api_id), api_hash)
        if self._client is not None and self._credentials == credentials:
            return
        if self._client is not None:
            await self._client.disconnect()
        self.session_path.parent.mkdir(parents=True, exist_ok=True)
        self._client = TelegramClient(str(self.session_path), int(api_id), api_hash)
        self._credentials = credentials
        self._entities.clear()

    async def close(self) -> None:
        if self._client is not None:
            await self._client.disconnect()

    @staticmethod
    def _me_dict(me) -> dict:
        name = " ".join(filter(None, [getattr(me, "first_name", None), getattr(me, "last_name", None)]))
        return {
            "id": me.id,
            "name": name or getattr(me, "username", None) or str(me.id),
            "username": getattr(me, "username", None),
            "phone": getattr(me, "phone", None),
        }

    async def connect(self) -> dict:
        await self.client.connect()
        authorized = await self.client.is_user_authorized()
        if not authorized:
            return {"authorized": False}
        return {"authorized": True, "user": self._me_dict(await self.client.get_me())}

    async def phone_login(self, phone: str, ask_user: Callable[[str], Awaitable[str]]) -> dict:
        sent = await self.client.send_code_request(phone)
        code = await ask_user("code")
        try:
            await self.client.sign_in(
                phone=phone, code=code.strip(), phone_code_hash=sent.phone_code_hash
            )
        except SessionPasswordNeededError:
            password = await ask_user("password")
            await self.client.sign_in(password=password)
        return self._me_dict(await self.client.get_me())

    async def qr_login(
        self, ask_user: Callable[[str], Awaitable[str]],
        show_qr: Callable[[bytes], None], notify: LogCallback,
    ) -> dict:
        while True:
            self._check_cancelled()
            login = await self.client.qr_login()
            image = qrcode.make(login.url)
            buffer = BytesIO()
            image.save(buffer, format="PNG")
            show_qr(buffer.getvalue())
            try:
                await asyncio.wait_for(login.wait(), timeout=45)
                break
            except asyncio.TimeoutError:
                notify("Kod QR wygasł — generuję nowy.")
            except SessionPasswordNeededError:
                password = await ask_user("password")
                await self.client.sign_in(password=password)
                break
        return self._me_dict(await self.client.get_me())

    async def list_dialogs(self) -> list[DialogInfo]:
        result: list[DialogInfo] = []
        async for dialog in self.client.iter_dialogs():
            if dialog.id == 777000:
                continue
            entity = dialog.entity
            if dialog.is_group:
                kind = "group"
            elif dialog.is_channel:
                kind = "channel"
            elif dialog.is_user:
                kind = "bot" if getattr(entity, "bot", False) else "private"
            else:
                kind = "other"
            info = DialogInfo(
                id=dialog.id,
                title=dialog.title or dialog.name or str(dialog.id),
                kind=kind,
                username=getattr(entity, "username", None),
                is_forum=bool(getattr(entity, "forum", False)),
            )
            result.append(info)
            self._entities[info.id] = entity
        self.database.upsert_dialogs(result)
        return result

    async def list_topics(self, dialog_id: int) -> list[TopicInfo]:
        """Pobiera wszystkie strony tematów forum, bez pobierania ich wiadomości."""
        entity = await self._get_entity(dialog_id)
        if not getattr(entity, "forum", False):
            return []
        peer = await self.client.get_input_entity(entity)
        found: dict[int, TopicInfo] = {}
        offset_date = None
        offset_id = 0
        offset_topic = 0
        while True:
            self._check_cancelled()
            response = await self.client(functions.messages.GetForumTopicsRequest(
                peer=peer, offset_date=offset_date, offset_id=offset_id,
                offset_topic=offset_topic, limit=100,
            ))
            topics = list(response.topics)
            if not topics:
                break
            for topic in topics:
                found[int(topic.id)] = TopicInfo(
                    dialog_id=dialog_id,
                    topic_id=int(topic.id),
                    title=topic.title or f"Temat {topic.id}",
                    top_message_id=int(getattr(topic, "top_message", 0) or 0),
                    closed=bool(getattr(topic, "closed", False)),
                    hidden=bool(getattr(topic, "hidden", False)),
                )
            if len(topics) < 100 or len(found) >= int(response.count):
                break
            last = topics[-1]
            next_page = (last.date, int(last.top_message), int(last.id))
            if next_page == (offset_date, offset_id, offset_topic):
                break
            offset_date, offset_id, offset_topic = next_page
        result = sorted(found.values(), key=lambda item: item.top_message_id, reverse=True)
        self.database.upsert_topics(result)
        return result

    def _topic_scope(self, dialog_id: int, topic_id: int | None) -> int | None:
        dialog = self.database.get_dialog(dialog_id)
        if dialog and dialog["is_forum"]:
            if topic_id is None or topic_id <= 0:
                raise ValueError(
                    "To grupa tematyczna. Wybierz konkretny temat — synchronizacja całej grupy jest zablokowana."
                )
            if self.database.get_topic(dialog_id, topic_id) is None:
                raise ValueError("Najpierw odśwież listę tematów i wybierz jeden z nich.")
            return topic_id
        return None

    async def _get_entity(self, dialog_id: int):
        if dialog_id not in self._entities:
            try:
                self._entities[dialog_id] = await self.client.get_entity(dialog_id)
            except (ValueError, TypeError):
                await self.list_dialogs()
        if dialog_id not in self._entities:
            raise ValueError("Nie znaleziono dialogu. Odśwież listę grup i spróbuj ponownie.")
        return self._entities[dialog_id]

    @staticmethod
    def extract_media(message) -> Optional[MediaInfo]:
        media = getattr(message, "media", None)
        if not media or isinstance(media, MessageMediaWebPage):
            return None
        file = getattr(message, "file", None)
        if isinstance(media, MessageMediaPhoto) and getattr(message, "photo", None):
            key = f"photo:{message.photo.id}"
            kind = "photo"
            fallback_extension = ".jpg"
        elif isinstance(media, MessageMediaDocument) and getattr(message, "document", None):
            key = f"document:{message.document.id}"
            if getattr(message, "voice", None):
                kind = "voice"
            elif getattr(message, "video_note", None):
                kind = "video_note"
            elif getattr(message, "video", None):
                kind = "video"
            elif getattr(message, "audio", None):
                kind = "audio"
            elif getattr(message, "gif", None):
                kind = "gif"
            elif getattr(message, "sticker", None):
                kind = "sticker"
            else:
                kind = "document"
            fallback_extension = ".bin"
        else:
            return None
        filename = getattr(file, "name", None)
        if not filename:
            extension = getattr(file, "ext", None) or fallback_extension
            filename = f"{message.id}{extension}"
        return MediaInfo(
            key=key,
            kind=kind,
            filename=filename,
            mime_type=getattr(file, "mime_type", None),
            size=getattr(file, "size", None),
        )

    async def message_record(
        self, dialog_id: int, message, topic_id: int | None = None
    ) -> MessageRecord:
        sender = await message.get_sender()
        if isinstance(sender, User):
            sender_name = " ".join(
                filter(None, [sender.first_name, sender.last_name])
            ) or sender.username
        else:
            sender_name = getattr(sender, "title", None)
        media = self.extract_media(message)
        reply = getattr(message, "reply_to", None)
        inferred_topic = getattr(reply, "reply_to_top_id", None)
        if not inferred_topic and getattr(reply, "forum_topic", False):
            inferred_topic = getattr(reply, "reply_to_msg_id", None)
        effective_topic = topic_id if topic_id is not None else int(inferred_topic or 0)
        return MessageRecord(
            dialog_id=dialog_id,
            message_id=message.id,
            date_utc=to_utc_iso(message.date) or utc_now(),
            edit_date_utc=to_utc_iso(getattr(message, "edit_date", None)),
            sender_id=getattr(message, "sender_id", None),
            sender_name=sender_name,
            sender_username=getattr(sender, "username", None),
            text=message.message or "",
            reply_to_msg_id=getattr(reply, "reply_to_msg_id", None),
            grouped_id=getattr(message, "grouped_id", None),
            media_key=media.key if media else None,
            media_kind=media.kind if media else None,
            original_filename=media.filename if media else None,
            mime_type=media.mime_type if media else None,
            media_size=media.size if media else None,
            raw_type=message.media.__class__.__name__ if message.media else None,
            topic_id=effective_topic,
        )

    def _check_cancelled(self) -> None:
        if self._cancelled.is_set():
            raise OperationCancelled("Operacja anulowana przez użytkownika")

    async def _checkpoint(self) -> None:
        self._check_cancelled()
        while self._paused.is_set():
            self._check_cancelled()
            await asyncio.sleep(0.2)

    def pause(self) -> None:
        self._paused.set()

    def resume(self) -> None:
        self._paused.clear()

    def cancel(self) -> None:
        self._cancelled.set()
        self._paused.clear()

    def reset_control(self) -> None:
        self._cancelled.clear()
        self._paused.clear()

    async def sync_dialog(
        self, dialog_id: int, progress: ProgressCallback, notify: LogCallback,
        topic_id: int | None = None, date_range: DateRange | None = None,
    ) -> dict:
        self._check_cancelled()
        topic_id = self._topic_scope(dialog_id, topic_id)
        entity = await self._get_entity(dialog_id)
        bounded = bool(date_range and date_range.active)
        offset = 0 if bounded else self.database.get_last_message_id(dialog_id, topic_id)
        stats = SyncStats(last_message_id=offset)
        batch: list[MessageRecord] = []
        scope = f"temat {topic_id}" if topic_id is not None else "czat"
        notify(f"Synchronizacja: {scope}, od wiadomości ID {offset}.")
        if bounded:
            notify(
                f"Aktywny zakres dat UTC: {date_range.start or 'początek'} — "
                f"{date_range.end or 'koniec'} (koniec wyłączny)."
            )
        thread_kwargs = {"reply_to": topic_id} if topic_id is not None else {}
        offset_date = date_range.start - timedelta(seconds=1) if bounded and date_range.start else None
        iterator = self.client.iter_messages(
            entity, min_id=offset, reverse=True, offset_date=offset_date, **thread_kwargs
        )
        async for message in iterator:
            await self._checkpoint()
            if bounded:
                message_date = message.date
                if message_date.tzinfo is None:
                    message_date = message_date.replace(tzinfo=timezone.utc)
                else:
                    message_date = message_date.astimezone(timezone.utc)
                if date_range.start and message_date < date_range.start:
                    continue
                if date_range.end and message_date >= date_range.end:
                    break
            record = await self.message_record(dialog_id, message, topic_id=topic_id)
            batch.append(record)
            stats.last_message_id = message.id
            if len(batch) >= 100:
                self.database.save_message_batch(
                    dialog_id, batch, stats.last_message_id, topic_id=topic_id
                )
                stats.messages += len(batch)
                batch.clear()
                total = int(getattr(iterator, "total", 0) or 0)
                progress("sync", stats.messages, total, f"Zapisano {stats.messages} wiadomości")
        if batch:
            self.database.save_message_batch(
                dialog_id, batch, stats.last_message_id, topic_id=topic_id
            )
            stats.messages += len(batch)
            batch.clear()
        self.database.mark_synced(dialog_id, stats.last_message_id, topic_id=topic_id)
        total = int(getattr(iterator, "total", 0) or stats.messages)
        progress("sync", stats.messages, total, f"Zsynchronizowano {stats.messages} wiadomości")
        notify(f"Zakończono synchronizację: {stats.messages} nowych wiadomości ({scope}).")
        result = stats.__dict__
        result["topic_id"] = topic_id
        return result

    @staticmethod
    def _valid_file(
        path: Path, expected_size: Optional[int], file_index: LocalFileIndex | None = None
    ) -> bool:
        if file_index is not None:
            return file_index.is_valid(path, expected_size)
        return path.is_file() and (
            expected_size is None or path.stat().st_size == expected_size
        )

    async def _download_one(
        self, dialog_id: int, message, row, semaphore: asyncio.Semaphore,
        notify: LogCallback, topic_id: int | None = None,
        telemetry: DownloadTelemetry | None = None,
        extensions: set[str] | None = None,
        file_index: LocalFileIndex | None = None,
        date_from: str | None = None, date_to: str | None = None,
    ) -> str:
        message_id = int(row["message_id"])
        async with semaphore:
            await self._checkpoint()
            self.database.mark_downloading(dialog_id, message_id)
            expected_size = row["expected_size"]
            previous = Path(row["local_path"]) if row["local_path"] else None
            if previous and self._valid_file(previous, expected_size, file_index):
                self.database.complete_download(dialog_id, message_id, previous)
                return "skipped"
            try:
                media = self.extract_media(message)
                if media is None:
                    raise ValueError("Wiadomość nie zawiera już obsługiwanego załącznika")
                expected_size = media.size if media.size is not None else expected_size
                dialog = self.database.get_dialog(dialog_id)
                folder = dialog_folder(dialog["title"], dialog_id)
                target_dir = self.download_root / folder / "media"
                target_dir.mkdir(parents=True, exist_ok=True)
                final_path = target_dir / media_filename(message_id, media.filename)
                partial_path = final_path.with_name(final_path.name + ".part")

                if self._valid_file(final_path, expected_size, file_index):
                    self.database.complete_download(dialog_id, message_id, final_path)
                    return "skipped"

                if telemetry:
                    telemetry.start(message_id, media.filename)
                progress_callback = None
                if telemetry:
                    progress_callback = lambda current, total: telemetry.update(
                        message_id, current, total
                    )
                for attempt in range(3):
                    try:
                        await self._checkpoint()
                        downloaded = await self.client.download_media(
                            message, file=str(partial_path), progress_callback=progress_callback
                        )
                        source = Path(downloaded) if downloaded else partial_path
                        if not source.is_file():
                            raise IOError("Telethon nie zwrócił pobranego pliku")
                        if expected_size is not None and source.stat().st_size != expected_size:
                            raise IOError(
                                f"Niepełny plik: {source.stat().st_size} z {expected_size} bajtów"
                            )
                        actual_size = source.stat().st_size if expected_size is None else expected_size
                        if source.resolve() != final_path.resolve():
                            os.replace(source, final_path)
                        if file_index is not None:
                            file_index.add(final_path, actual_size)
                        self.database.complete_download(dialog_id, message_id, final_path)
                        notify(f"Pobrano: {media.filename}")
                        return "downloaded"
                    except FloodWaitError as exc:
                        if attempt == 2:
                            raise
                        wait = max(1, int(exc.seconds))
                        notify(f"Limit Telegrama: wznowienie za {wait} s.")
                        await asyncio.sleep(wait)
                    except OperationCancelled:
                        raise
                    except Exception:
                        if attempt == 2:
                            raise
                        await asyncio.sleep(2 ** attempt)
            except (OperationCancelled, asyncio.CancelledError):
                self.database.reset_downloading(
                    dialog_id, topic_id=topic_id, extensions=extensions,
                    date_from=date_from, date_to=date_to,
                )
                raise
            except Exception as exc:
                self.database.fail_download(dialog_id, message_id, str(exc))
                log.exception("Błąd pobierania %s/%s", dialog_id, message_id)
                notify(f"Błąd pliku {message_id}: {exc}")
                return "failed"
        return "failed"

    async def download_dialog(
        self, dialog_id: int, progress: ProgressCallback, notify: LogCallback,
        retry_failed: bool = True, topic_id: int | None = None,
        byte_progress: Callable[[dict], None] | None = None,
        extensions: set[str] | None = None,
        date_range: DateRange | None = None,
    ) -> dict:
        self._check_cancelled()
        topic_id = self._topic_scope(dialog_id, topic_id)
        date_from, date_to = (
            date_range.sql_bounds() if date_range and date_range.active else (None, None)
        )
        entity = await self._get_entity(dialog_id)
        file_index = LocalFileIndex()
        self.database.prepare_downloads(
            dialog_id, retry_failed=retry_failed, topic_id=topic_id,
            extensions=extensions, date_from=date_from, date_to=date_to,
        )
        requeued = self.database.reconcile_completed(
            dialog_id, topic_id=topic_id, extensions=extensions, file_index=file_index,
            date_from=date_from, date_to=date_to,
        )
        if requeued:
            notify(f"Ponownie zakolejkowano {requeued} brakujących lub niepełnych plików.")
        pending = self.database.pending_downloads(
            dialog_id, topic_id=topic_id, extensions=extensions,
            date_from=date_from, date_to=date_to,
        )
        stats = DownloadStats(total=len(pending))
        saved = self.database.download_progress(
            dialog_id, topic_id=topic_id, extensions=extensions,
            date_from=date_from, date_to=date_to,
        )
        initial_completed = saved["completed_count"]
        total_count = saved["total_count"]
        telemetry = None
        if byte_progress:
            telemetry = DownloadTelemetry(
                saved["file_totals"], byte_progress,
                completed_bytes=saved["completed_bytes"],
            )
            byte_progress(telemetry.snapshot())
        progress(
            "download", initial_completed, total_count,
            f"Stan zapisany: {initial_completed}/{total_count} plików",
        )
        if not pending:
            progress(
                "download", initial_completed, total_count,
                "Wszystkie wybrane pliki są już pobrane",
            )
            return stats.__dict__
        if extensions is not None:
            notify(f"Aktywny filtr formatów: {', '.join(sorted(extensions))}.")
        if date_range and date_range.active:
            notify("Pobieranie jest ograniczone do wybranego zakresu dat.")
        notify(f"Do pobrania: {len(pending)} plików.")

        def report_done(task: asyncio.Task, key: int) -> None:
            if telemetry is None:
                return
            if task.cancelled():
                outcome = "cancelled"
            else:
                try:
                    outcome = task.result()
                except Exception:
                    outcome = "failed"
            telemetry.finish(key, outcome)

        semaphore = asyncio.Semaphore(self.max_concurrent_downloads)
        processed = 0
        active_tasks: set[asyncio.Task] = set()
        try:
            for start in range(0, len(pending), 20):
                await self._checkpoint()
                chunk = pending[start:start + 20]
                ids = [int(row["message_id"]) for row in chunk]
                fetched = await self.client.get_messages(entity, ids=ids)
                messages = fetched if isinstance(fetched, (list, tuple)) else [fetched]
                by_id = {message.id: message for message in messages if message is not None}
                tasks = []
                for row in chunk:
                    message = by_id.get(int(row["message_id"]))
                    if message is None:
                        self.database.fail_download(
                            dialog_id, int(row["message_id"]),
                            "Wiadomość jest niedostępna lub została usunięta",
                        )
                        stats.failed += 1
                        processed += 1
                        if telemetry:
                            telemetry.finish(int(row["message_id"]), "failed")
                    else:
                        task = asyncio.create_task(
                            self._download_one(
                                dialog_id, message, row, semaphore, notify,
                                topic_id=topic_id, telemetry=telemetry, extensions=extensions,
                                file_index=file_index, date_from=date_from, date_to=date_to,
                            )
                        )
                        active_tasks.add(task)
                        task.add_done_callback(active_tasks.discard)
                        task.add_done_callback(
                            lambda completed, key=int(row["message_id"]): report_done(completed, key)
                        )
                        tasks.append((row, task))
                for row, task in tasks:
                    outcome = await task
                    if outcome == "downloaded":
                        stats.downloaded += 1
                    elif outcome == "skipped":
                        stats.skipped += 1
                    else:
                        stats.failed += 1
                    processed += 1
                    progress(
                        "download", initial_completed + processed, total_count,
                        f"Pliki {initial_completed + processed}/{total_count}; błędy: {stats.failed}",
                    )
        finally:
            for task in tuple(active_tasks):
                task.cancel()
            if active_tasks:
                await asyncio.gather(*tuple(active_tasks), return_exceptions=True)
            self.database.reset_downloading(
                dialog_id, topic_id=topic_id, extensions=extensions,
                date_from=date_from, date_to=date_to,
            )
        notify(
            f"Pobieranie zakończone: {stats.downloaded} nowych, "
            f"{stats.skipped} pominiętych, {stats.failed} błędów."
        )
        return stats.__dict__
