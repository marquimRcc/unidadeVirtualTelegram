from __future__ import annotations

import asyncio
import inspect
import threading
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Coroutine


@dataclass(frozen=True)
class ForumGroup:
    chat_id: int
    title: str

    def __str__(self) -> str:
        return f"{self.title} ({self.chat_id})"


@dataclass(frozen=True)
class TelegramGroupCandidate:
    chat_id: int
    title: str
    forum_enabled: bool
    is_private: bool


@dataclass(frozen=True)
class ForumTopic:
    topic_id: int
    title: str


@dataclass(frozen=True)
class ForumFile:
    message_id: int
    name: str
    size: int
    date: float


class TelegramUserSession:
    """Runs Telethon on one event-loop thread for use by UI and FUSE callers."""

    def __init__(
        self,
        api_id: int,
        api_hash: str,
        session_path: str | Path,
    ) -> None:
        self.api_id = api_id
        self.api_hash = api_hash
        self.session_path = str(session_path)
        self._loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._closed = False
        self._startup_error: BaseException | None = None
        self._code_hash: str | None = None
        self._thread = threading.Thread(target=self._serve, name="televault-telegram", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout=20):
            raise RuntimeError("Telegram session event loop did not start")
        if self._startup_error is not None:
            raise RuntimeError(f"Could not start Telegram session: {self._startup_error}") from self._startup_error

    def _serve(self) -> None:
        asyncio.set_event_loop(self._loop)
        try:
            from telethon import TelegramClient

            self._client = TelegramClient(self.session_path, self.api_id, self.api_hash)
            self._loop.run_until_complete(self._client.connect())
        except BaseException as error:
            self._startup_error = error
            self._ready.set()
            self._loop.close()
            return
        self._ready.set()
        try:
            self._loop.run_forever()
        finally:
            try:
                disconnect = self._client.disconnect()
                if inspect.isawaitable(disconnect):
                    self._loop.run_until_complete(disconnect)
            finally:
                self._loop.close()

    def _call(self, coroutine: Coroutine[Any, Any, Any], timeout: float = 120) -> Any:
        if self._closed:
            coroutine.close()
            raise RuntimeError("Telegram session is closed")
        future: Future = asyncio.run_coroutine_threadsafe(coroutine, self._loop)
        return future.result(timeout=timeout)

    def is_authorized(self) -> bool:
        return self._call(self._client.is_user_authorized())

    def request_code(self, phone: str) -> None:
        sent = self._call(self._client.send_code_request(phone))
        self._code_hash = sent.phone_code_hash

    def verify_code(self, phone: str, code: str) -> str:
        from telethon.errors import SessionPasswordNeededError

        if not self._code_hash:
            raise RuntimeError("Request a new Telegram login code first")
        try:
            self._call(
                self._client.sign_in(
                    phone=phone,
                    code=code,
                    phone_code_hash=self._code_hash,
                )
            )
        except SessionPasswordNeededError:
            return "password_required"
        self._code_hash = None
        return "authorized"

    def verify_password(self, password: str) -> None:
        self._call(self._client.sign_in(password=password))

    def forum_groups(self) -> list[ForumGroup]:
        return [
            ForumGroup(group.chat_id, group.title)
            for group in self.group_candidates()
            if group.forum_enabled and group.is_private
        ]

    def group_candidates(self) -> list[TelegramGroupCandidate]:
        return self._call(self._group_candidates())

    async def _group_candidates(self) -> list[TelegramGroupCandidate]:
        from telethon import utils

        dialogs = await self._client.get_dialogs(limit=None)
        groups: list[TelegramGroupCandidate] = []
        for dialog in dialogs:
            entity = dialog.entity
            if getattr(entity, "megagroup", False):
                groups.append(
                    TelegramGroupCandidate(
                        chat_id=utils.get_peer_id(entity),
                        title=dialog.name,
                        forum_enabled=bool(getattr(entity, "forum", False)),
                        is_private=not bool(getattr(entity, "username", None)),
                    )
                )
        return groups

    def topics(self, chat_id: int) -> list[ForumTopic]:
        return self._call(self._topics(chat_id))

    async def _topics(self, chat_id: int) -> list[ForumTopic]:
        from telethon.tl.functions.messages import GetForumTopicsRequest

        entity = await self._client.get_entity(chat_id)
        topics: list[ForumTopic] = []
        seen_ids: set[int] = set()
        offset_topic = 0
        while True:
            response = await self._client(
                GetForumTopicsRequest(
                    peer=entity,
                    q=None,
                    offset_date=None,
                    offset_id=0,
                    offset_topic=offset_topic,
                    limit=100,
                )
            )
            page = list(response.topics)
            new_topics = [topic for topic in page if topic.id not in seen_ids]
            topics.extend(
                ForumTopic(topic_id=topic.id, title=topic.title)
                for topic in new_topics
            )
            seen_ids.update(topic.id for topic in new_topics)
            if len(page) < 100:
                break
            if not new_topics:
                raise RuntimeError("Telegram topic pagination did not advance")
            offset_topic = page[-1].id
        return topics

    def files(self, chat_id: int, topic_id: int) -> list[ForumFile]:
        return self._call(self._files(chat_id, topic_id))

    async def _files(self, chat_id: int, topic_id: int) -> list[ForumFile]:
        entity = await self._client.get_entity(chat_id)
        results = []
        async for message in self._client.iter_messages(
            entity,
            reply_to=topic_id,
            limit=None,
        ):
            if not message.document:
                continue
            name = message.file.name or f"telegram-{message.id}"
            results.append(
                ForumFile(
                    message_id=message.id,
                    name=name,
                    size=message.file.size or 0,
                    date=message.date.timestamp(),
                )
            )
        return results

    def download(self, chat_id: int, message_id: int) -> bytes:
        return self._call(self._download(chat_id, message_id), timeout=600)

    def download_to(self, chat_id: int, message_id: int, destination: str | Path) -> None:
        self._call(
            self._download_to(chat_id, message_id, str(destination)),
            timeout=3600,
        )

    async def _download(self, chat_id: int, message_id: int) -> bytes:
        entity = await self._client.get_entity(chat_id)
        message = await self._client.get_messages(entity, ids=message_id)
        if not message or not message.document:
            raise FileNotFoundError(f"Telegram message {message_id} has no document")
        content = await self._client.download_media(message, bytes)
        if content is None:
            raise OSError(f"Could not download Telegram message {message_id}")
        return content

    async def _download_to(self, chat_id: int, message_id: int, destination: str) -> None:
        entity = await self._client.get_entity(chat_id)
        message = await self._client.get_messages(entity, ids=message_id)
        if not message or not message.document:
            raise FileNotFoundError(f"Telegram message {message_id} has no document")
        downloaded = await self._client.download_media(message, destination)
        if downloaded is None:
            raise OSError(f"Could not download Telegram message {message_id}")

    def upload(
        self,
        chat_id: int,
        topic_id: int,
        source_path: str | Path,
        filename: str | None = None,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> int:
        return self._call(
            self._upload(
                chat_id,
                topic_id,
                str(source_path),
                filename,
                progress_callback,
            ),
            timeout=3600,
        )

    async def _upload(
        self,
        chat_id: int,
        topic_id: int,
        source_path: str,
        filename: str | None,
        progress_callback: Callable[[int, int], None] | None,
    ) -> int:
        from telethon.tl.types import DocumentAttributeFilename

        entity = await self._client.get_entity(chat_id)
        message = await self._client.send_file(
            entity,
            source_path,
            reply_to=topic_id,
            force_document=True,
            attributes=[DocumentAttributeFilename(filename)] if filename else None,
            progress_callback=progress_callback,
        )
        return message.id

    def delete(self, chat_id: int, message_id: int) -> None:
        self._call(self._delete(chat_id, message_id))

    async def _delete(self, chat_id: int, message_id: int) -> None:
        entity = await self._client.get_entity(chat_id)
        await self._client.delete_messages(entity, message_id)

    def create_topic(self, chat_id: int, title: str) -> ForumTopic:
        return self._call(self._create_topic(chat_id, title))

    async def _create_topic(self, chat_id: int, title: str) -> ForumTopic:
        from telethon.tl.functions.messages import CreateForumTopicRequest

        entity = await self._client.get_entity(chat_id)
        response = await self._client(CreateForumTopicRequest(peer=entity, title=title[:128]))
        for update in response.updates:
            message = getattr(update, "message", None)
            action = getattr(message, "action", None)
            if message and getattr(action, "title", None) == title[:128]:
                return ForumTopic(topic_id=message.id, title=title[:128])
        raise RuntimeError("Telegram created the topic but did not return its topic id")

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(timeout=10)
