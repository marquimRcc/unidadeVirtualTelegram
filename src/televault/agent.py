from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path
from typing import Iterable

from .catalog import Catalog
from .domain import Backend, ConflictError, FileRecord, LogicalPath, NotFoundError


class Agent:
    def __init__(self, catalog: Catalog, profile_id: str, backend: Backend) -> None:
        self.catalog = catalog
        self.profile_id = profile_id
        self.backend = backend
        self.catalog.recover_interrupted_operations()

    def enqueue_upload(
        self,
        operation_id: str,
        source: Path,
        target: LogicalPath,
    ) -> None:
        if not source.is_file():
            raise NotFoundError(f"Local file not found: {source}")
        payload = json.dumps({"source": str(source)})
        self.catalog.enqueue(operation_id, "upload", target=target, payload=payload)

    def process_pending(self) -> int:
        processed = 0
        for row in self.catalog.pending_operations():
            operation_id = row["operation_id"]
            self.catalog.claim_operation(operation_id)
            try:
                kind = row["kind"]
                if kind == "upload":
                    payload = json.loads(row["payload"] or "{}")
                    source = Path(payload["source"])
                    content = source.read_bytes()
                    target = LogicalPath(row["target_path"])
                    record = self.backend.open_write(target, content, operation_id)
                    self.catalog.put_file(record)
                elif kind == "remove":
                    path = LogicalPath(row["source_path"])
                    self.backend.remove(path)
                    self.catalog.remove_file(self.profile_id, path)
                elif kind == "rename":
                    source = LogicalPath(row["source_path"])
                    target = LogicalPath(row["target_path"])
                    self.backend.rename(source, target)
                    self.catalog.rename_file(self.profile_id, source, target)
                else:
                    raise RuntimeError(f"Unsupported operation kind: {kind}")
                bytes_written = row["attempt_count"] if False else 0
                if kind == "upload":
                    bytes_written = len(source.read_bytes())
                self.catalog.complete_operation(operation_id, bytes_written)
                processed += 1
            except Exception as error:
                self.catalog.fail_operation(operation_id, f"{type(error).__name__}: {error}")
        return processed

    def reconcile(self) -> dict[str, int]:
        remote = self.backend.list(LogicalPath("/"))
        remote_by_path = {record.path.value: record for record in remote}
        local = self.catalog.list_files(self.profile_id, LogicalPath("/"))
        local_by_path = {record.path.value: record for record in local}

        added = updated = removed = 0
        for path, record in remote_by_path.items():
            if path not in local_by_path:
                self.catalog.put_file(record)
                added += 1
            elif local_by_path[path].sha256 != record.sha256:
                self.catalog.put_file(record)
                updated += 1
        for path, record in local_by_path.items():
            if path not in remote_by_path:
                self.catalog.remove_file(self.profile_id, record.path)
                removed += 1
        return {"added": added, "updated": updated, "removed": removed}


class DebouncedWatcher:
    """Poll a directory tree and coalesce changes before scheduling jobs."""

    def __init__(
        self,
        roots: Iterable[Path],
        on_change,
        interval_seconds: float = 1.0,
        debounce_seconds: float = 2.0,
    ) -> None:
        self.roots = [Path(root) for root in roots]
        self.on_change = on_change
        self.interval_seconds = interval_seconds
        self.debounce_seconds = debounce_seconds
        self._snapshot: dict[str, str] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._timer: threading.Timer | None = None

    def start(self) -> None:
        self._snapshot = self._scan()
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)
        if self._timer:
            self._timer.cancel()

    def _loop(self) -> None:
        while not self._stop.wait(self.interval_seconds):
            current = self._scan()
            if current != self._snapshot:
                self._snapshot = current
                self._schedule_change()

    def _schedule_change(self) -> None:
        if self._timer:
            self._timer.cancel()
        self._timer = threading.Timer(self.debounce_seconds, self._emit)
        self._timer.daemon = True
        self._timer.start()

    def _emit(self) -> None:
        if not self._stop.is_set():
            self.on_change(tuple(str(root) for root in self.roots))

    def _scan(self) -> dict[str, str]:
        snapshot: dict[str, str] = {}
        for root in self.roots:
            if not root.exists():
                snapshot[str(root)] = "missing"
                continue
            for path in root.rglob("*"):
                if path.is_file():
                    digest = hashlib.sha256()
                    try:
                        with path.open("rb") as stream:
                            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                                digest.update(chunk)
                        snapshot[str(path)] = digest.hexdigest()
                    except OSError:
                        snapshot[str(path)] = "unreadable"
        return snapshot
