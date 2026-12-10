from __future__ import annotations

import hashlib
from dataclasses import replace

from ..domain import ConflictError, FileRecord, LogicalPath, NotFoundError, TopicRecord


class MemoryBackend:
    """Deterministic in-process backend for tests and the local demo."""

    def __init__(self, profile_id: str) -> None:
        self.profile_id = profile_id
        self._files: dict[LogicalPath, FileRecord] = {}
        self._topics: dict[LogicalPath, TopicRecord] = {}
        self._payloads: dict[LogicalPath, bytes] = {}
        self._operation_results: dict[str, LogicalPath] = {}
        self._counter = 0

    def list(self, path: LogicalPath) -> list[FileRecord]:
        prefix = path.value.rstrip("/") + "/"
        if path.value == "/":
            prefix = "/"
        return [
            record
            for logical_path, record in self._files.items()
            if logical_path.value.startswith(prefix)
        ]

    def stat(self, path: LogicalPath) -> FileRecord:
        if path not in self._files:
            raise NotFoundError(f"File not found: {path.value}")
        return self._files[path]

    def mkdir(self, path: LogicalPath) -> TopicRecord:
        if path in self._topics:
            raise ConflictError(f"Topic already exists: {path.value}")
        topic = TopicRecord(
            profile_id=self.profile_id,
            topic_id=f"topic-{len(self._topics) + 1}",
            logical_path=path,
            title=path.name,
        )
        self._topics[path] = topic
        return topic

    def open_read(self, path: LogicalPath) -> bytes:
        if path not in self._payloads:
            raise NotFoundError(f"File not found: {path.value}")
        return self._payloads[path]

    def open_write(self, path: LogicalPath, content: bytes, operation_id: str) -> FileRecord:
        previous_path = self._operation_results.get(operation_id)
        if previous_path is not None:
            if previous_path in self._files:
                return self._files[previous_path]
        if path in self._files:
            raise ConflictError(f"Destination already exists: {path.value}")
        self._counter += 1
        record = FileRecord(
            profile_id=self.profile_id,
            path=path,
            size_bytes=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
            remote_id=f"{operation_id}:{self._counter}",
        )
        self._files[path] = record
        self._payloads[path] = content
        self._operation_results[operation_id] = path
        return record

    def rename(self, source: LogicalPath, target: LogicalPath) -> None:
        if source not in self._files:
            raise NotFoundError(f"File not found: {source.value}")
        if target in self._files:
            raise ConflictError(f"Destination already exists: {target.value}")
        record = replace(self._files.pop(source), path=target)
        payload = self._payloads.pop(source)
        self._files[target] = record
        self._payloads[target] = payload

    def remove(self, path: LogicalPath) -> None:
        if path not in self._files:
            raise NotFoundError(f"File not found: {path.value}")
        del self._files[path]
        del self._payloads[path]
