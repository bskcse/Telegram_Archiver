"""Modele przekazywane między warstwą Telegrama, bazą i interfejsem."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Optional


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def to_utc_iso(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class DialogInfo:
    id: int
    title: str
    kind: str
    username: Optional[str] = None
    is_forum: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class TopicInfo:
    dialog_id: int
    topic_id: int
    title: str
    top_message_id: int = 0
    closed: bool = False
    hidden: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class MediaInfo:
    key: str
    kind: str
    filename: str
    mime_type: Optional[str]
    size: Optional[int]


@dataclass(frozen=True)
class MessageRecord:
    dialog_id: int
    message_id: int
    date_utc: str
    edit_date_utc: Optional[str]
    sender_id: Optional[int]
    sender_name: Optional[str]
    sender_username: Optional[str]
    text: str
    reply_to_msg_id: Optional[int]
    grouped_id: Optional[int]
    media_key: Optional[str]
    media_kind: Optional[str]
    original_filename: Optional[str]
    mime_type: Optional[str]
    media_size: Optional[int]
    raw_type: Optional[str]
    topic_id: int = 0


@dataclass
class SyncStats:
    messages: int = 0
    new_files: int = 0
    last_message_id: int = 0


@dataclass
class DownloadStats:
    total: int = 0
    downloaded: int = 0
    skipped: int = 0
    failed: int = 0


class OperationCancelled(Exception):
    """Operacja została anulowana przez użytkownika."""
