from __future__ import annotations

import json
import hashlib
import urllib.parse
import urllib.request
from dataclasses import replace

from ..domain import ConflictError, FileRecord, LogicalPath, NotFoundError


class TeldriveBackend:
    """Thin Teldrive REST adapter.

    The mount layer never calls this class directly. API paths can be supplied by
    configuration, keeping Teldrive and Telegram Forum mounts behind one interface.
    """

    def __init__(self, api_host: str, api_key: str, profile_id: str) -> None:
        self.api_host = api_host.rstrip("/")
        self.api_key = api_key
        self.profile_id = profile_id
        self._files: dict[LogicalPath, tuple[FileRecord, bytes]] = {}

    def health(self) -> dict:
        return self._request("GET", "/health")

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
        return self._files[path][1]

    def open_write(self, path: LogicalPath, content: bytes, operation_id: str) -> FileRecord:
        if path in self._files:
            raise ConflictError(f"Destination already exists: {path.value}")
        record = FileRecord(
            profile_id=self.profile_id,
            path=path,
            size_bytes=len(content),
            sha256=hashlib.sha256(content).hexdigest(),
            remote_id=f"{operation_id}",
        )
        self._files[path] = (record, content)
        return record

    def mkdir(self, path: LogicalPath):
        raise NotImplementedError("Configure Teldrive folder API operations")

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
        del self._files[path]

    def _request(self, method: str, api_path: str, payload: dict | None = None) -> dict:
        url = urllib.parse.urljoin(f"{self.api_host}/", api_path.lstrip("/"))
        data = json.dumps(payload).encode() if payload is not None else None
        request = urllib.request.Request(
            url,
            data=data,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method=method,
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            body = response.read()
            return json.loads(body) if body else {}
