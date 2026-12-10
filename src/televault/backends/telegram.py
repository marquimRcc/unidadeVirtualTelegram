from __future__ import annotations

import hashlib
import json
import urllib.parse
import urllib.request
from dataclasses import replace

from ..domain import Backend, ConflictError, FileRecord, LogicalPath, NotFoundError, TopicRecord


class TelegramForumBackend:
    """Telegram Bot API adapter with catalog-backed Forum topic mapping.

    The adapter deliberately requires a private supergroup and an explicit topic id.
    Authentication and health checks use the Bot API; Bot user migration and MTProto
    should be implemented as another adapter rather than leaking Telegram details
    into mount or application code.
    """

    def __init__(self, bot_token: str, chat_id: str, profile_id: str) -> None:
        self.bot_token = bot_token
        self.chat_id = chat_id
        self.profile_id = profile_id
        self._base_url = f"https://api.telegram.org/bot{bot_token}"
        self._topics: dict[LogicalPath, TopicRecord] = {}
        self._files: dict[LogicalPath, tuple[FileRecord, bytes]] = {}

    def health(self) -> dict:
        return self._request("getMe")

    def load_topic(self, topic: TopicRecord) -> None:
        self._topics[topic.logical_path] = topic

    def load_file(self, record: FileRecord) -> None:
        self._files[record.path] = (record, b"")

    def mkdir(self, path: LogicalPath) -> TopicRecord:
        if path in self._topics:
            raise ConflictError(f"Topic already exists: {path.value}")
        response = self._request(
            "createForumTopic",
            {"chat_id": self.chat_id, "name": path.name[:128]},
        )
        topic_id = str(response["message_thread_id"])
        record = TopicRecord(self.profile_id, topic_id, path, path.name)
        self._topics[path] = record
        return record

    def list(self, path: LogicalPath) -> list[FileRecord]:
        prefix = path.value.rstrip("/") + "/"
        if path.value == "/":
            prefix = "/"
        return [
            record
            for logical_path, (record, _) in self._files.items()
            if logical_path.value.startswith(prefix)
        ]

    def stat(self, path: LogicalPath) -> FileRecord:
        if path not in self._files:
            raise NotFoundError(f"File not found: {path.value}")
        return self._files[path][0]

    def open_read(self, path: LogicalPath) -> bytes:
        if path not in self._files:
            raise NotFoundError(f"File not found: {path.value}")
        record, payload = self._files[path]
        if payload:
            return payload
        parts = record.remote_id.split(":", 1)
        file_id = parts[1] if len(parts) == 2 else record.remote_id
        response = self._request(
            "getFile",
            {"file_id": file_id},
        )
        file_url = f"https://api.telegram.org/file/bot{self.bot_token}/{response['file_path']}"
        with urllib.request.urlopen(file_url, timeout=60) as response_stream:
            return response_stream.read()

    def open_write(self, path: LogicalPath, content: bytes, operation_id: str) -> FileRecord:
        if path in self._files:
            raise ConflictError(f"Destination already exists: {path.value}")
        parent = str(LogicalPath(str(LogicalPath(path.value).value.rsplit("/", 1)[0] or "/")))
        topic = self._topics.get(LogicalPath(parent))
        if topic is None:
            raise NotFoundError(f"Topic not found: {parent}")

        boundary = f"televault-{operation_id}"
        body = bytearray()
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(
            f'Content-Disposition: form-data; name="chat_id"\r\n\r\n{self.chat_id}\r\n'.encode()
        )
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(
            f'Content-Disposition: form-data; name="message_thread_id"\r\n\r\n{topic.topic_id}\r\n'.encode()
        )
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(
            f'Content-Disposition: form-data; name="document"; filename="{path.name}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n".encode()
        )
        body.extend(content)
        body.extend(f"\r\n--{boundary}--\r\n".encode())

        request = urllib.request.Request(
            f"{self._base_url}/sendDocument",
            data=bytes(body),
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        response = self._execute(request)
        document = response["document"]
        record = FileRecord(
            profile_id=self.profile_id,
            path=path,
            size_bytes=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
            remote_id=f"{response['message_id']}:{document['file_id']}",
        )
        self._files[path] = (record, content)
        return record

    def rename(self, source: LogicalPath, target: LogicalPath) -> None:
        if source not in self._files:
            raise NotFoundError(f"File not found: {source.value}")
        if target in self._files:
            raise ConflictError(f"Destination already exists: {target.value}")
        record, payload = self._files.pop(source)
        self._files[target] = (replace(record, path=target), payload)

    def remove(self, path: LogicalPath) -> None:
        if path not in self._files:
            raise NotFoundError(f"File not found: {path.value}")
        record, _ = self._files[path]
        message_id, _ = record.remote_id.split(":", 1)
        self._request(
            "deleteMessage",
            {"chat_id": self.chat_id, "message_id": message_id},
        )
        del self._files[path]

    def _request(self, method: str, params: dict | None = None) -> dict:
        data = urllib.parse.urlencode(params or {}).encode()
        request = urllib.request.Request(
            f"{self._base_url}/{method}",
            data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        return self._execute(request)

    def _execute(self, request: urllib.request.Request) -> dict:
        with urllib.request.urlopen(request, timeout=60) as response:
            result = json.loads(response.read().decode())
        if not result.get("ok"):
            raise RuntimeError(result.get("description", "Telegram API error"))
        return result["result"]
