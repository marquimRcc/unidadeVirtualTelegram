from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from threading import RLock
from typing import Iterator

from .domain import (
    ConflictError,
    FileRecord,
    FileState,
    LogicalPath,
    NotFoundError,
    TopicRecord,
)


class Catalog:
    def __init__(self, database: str | Path) -> None:
        self.database = str(database)
        self._lock = RLock()
        Path(self.database).parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as connection:
            connection.executescript(
                """
                PRAGMA foreign_keys = ON;
                PRAGMA journal_mode = WAL;
                PRAGMA synchronous = FULL;

                CREATE TABLE IF NOT EXISTS profiles (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    kind TEXT NOT NULL CHECK(kind IN ('teldrive', 'telegram_forum')),
                    config TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS topics (
                    profile_id TEXT NOT NULL,
                    topic_id TEXT NOT NULL,
                    logical_path TEXT NOT NULL,
                    title TEXT NOT NULL,
                    state TEXT NOT NULL DEFAULT 'active',
                    PRIMARY KEY(profile_id, topic_id),
                    FOREIGN KEY(profile_id) REFERENCES profiles(id) ON DELETE CASCADE,
                    UNIQUE(profile_id, logical_path)
                );

                CREATE TABLE IF NOT EXISTS files (
                    profile_id TEXT NOT NULL,
                    path TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    sha256 TEXT NOT NULL,
                    remote_id TEXT NOT NULL,
                    state TEXT NOT NULL DEFAULT 'active',
                    PRIMARY KEY(profile_id, path),
                    FOREIGN KEY(profile_id) REFERENCES profiles(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS operations (
                    operation_id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    source_path TEXT,
                    target_path TEXT,
                    state TEXT NOT NULL DEFAULT 'pending'
                        CHECK(state IN ('pending', 'running', 'completed', 'failed')),
                    attempt_count INTEGER NOT NULL DEFAULT 0,
                    error TEXT,
                    payload TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS run_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    operation_id TEXT,
                    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    finished_at TEXT,
                    bytes INTEGER NOT NULL DEFAULT 0,
                    error TEXT
                );

                CREATE INDEX IF NOT EXISTS files_state_idx ON files(state);
                CREATE INDEX IF NOT EXISTS operations_state_idx ON operations(state);
                """
            )

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.database, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def upsert_profile(self, profile_id: str, name: str, kind: str, config: str = "{}") -> None:
        if kind not in {"teldrive", "telegram_forum"}:
            raise ValueError("Unsupported profile kind")
        with self._lock, self._connection() as connection:
            connection.execute(
                "INSERT INTO profiles(id, name, kind, config) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET name=excluded.name, kind=excluded.kind, config=excluded.config",
                (profile_id, name, kind, config),
            )

    def put_topic(self, topic: TopicRecord) -> None:
        with self._lock, self._connection() as connection:
            connection.execute(
                "INSERT INTO topics(profile_id, topic_id, logical_path, title, state) "
                "VALUES (?, ?, ?, ?, 'active') "
                "ON CONFLICT(profile_id, topic_id) DO UPDATE SET "
                "logical_path=excluded.logical_path, title=excluded.title, state='active'",
                (topic.profile_id, topic.topic_id, topic.logical_path.value, topic.title),
            )

    def put_file(self, record: FileRecord) -> None:
        with self._lock, self._connection() as connection:
            connection.execute(
                "INSERT INTO files(profile_id, path, size_bytes, sha256, remote_id, state) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(profile_id, path) DO UPDATE SET "
                "size_bytes=excluded.size_bytes, sha256=excluded.sha256, "
                "remote_id=excluded.remote_id, state=excluded.state",
                (
                    record.profile_id,
                    record.path.value,
                    record.size_bytes,
                    record.sha256,
                    record.remote_id,
                    record.state.value,
                ),
            )

    def get_file(self, profile_id: str, path: LogicalPath) -> FileRecord:
        with self._lock, self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM files WHERE profile_id=? AND path=?",
                (profile_id, path.value),
            ).fetchone()
        if row is None or row["state"] == FileState.DELETED.value:
            raise NotFoundError(f"File not found: {path.value}")
        return self._file_from_row(row)

    def list_files(self, profile_id: str, directory: LogicalPath) -> list[FileRecord]:
        prefix = directory.value.rstrip("/") + "/"
        if directory.value == "/":
            prefix = "/"
        with self._lock, self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM files WHERE profile_id=? AND state!='deleted'",
                (profile_id,),
            ).fetchall()
        records = []
        for row in rows:
            path = LogicalPath(row["path"])
            if path.value == "/" or path.value.startswith(prefix):
                records.append(self._file_from_row(row))
        return records

    def rename_file(self, profile_id: str, source: LogicalPath, target: LogicalPath) -> None:
        with self._lock, self._connection() as connection:
            existing = connection.execute(
                "SELECT 1 FROM files WHERE profile_id=? AND path=? AND state!='deleted'",
                (profile_id, target.value),
            ).fetchone()
            if existing:
                raise ConflictError(f"Destination already exists: {target.value}")
            cursor = connection.execute(
                "UPDATE files SET path=? WHERE profile_id=? AND path=? AND state!='deleted'",
                (target.value, profile_id, source.value),
            )
            if cursor.rowcount != 1:
                raise NotFoundError(f"File not found: {source.value}")

    def remove_file(self, profile_id: str, path: LogicalPath) -> None:
        with self._lock, self._connection() as connection:
            cursor = connection.execute(
                "UPDATE files SET state='deleted' WHERE profile_id=? AND path=?",
                (profile_id, path.value),
            )
            if cursor.rowcount != 1:
                raise NotFoundError(f"File not found: {path.value}")

    def enqueue(
        self,
        operation_id: str,
        kind: str,
        source: LogicalPath | None = None,
        target: LogicalPath | None = None,
        payload: str | None = None,
    ) -> None:
        with self._lock, self._connection() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO operations"
                "(operation_id, kind, source_path, target_path, payload) VALUES (?, ?, ?, ?, ?)",
                (
                    operation_id,
                    kind,
                    source.value if source else None,
                    target.value if target else None,
                    payload,
                ),
            )

    def claim_operation(self, operation_id: str) -> None:
        with self._lock, self._connection() as connection:
            connection.execute(
                "UPDATE operations SET state='running', attempt_count=attempt_count+1, "
                "updated_at=CURRENT_TIMESTAMP WHERE operation_id=?",
                (operation_id,),
            )
            connection.execute(
                "INSERT INTO run_history(operation_id) VALUES (?)",
                (operation_id,),
            )

    def complete_operation(self, operation_id: str, bytes_written: int = 0) -> None:
        with self._lock, self._connection() as connection:
            connection.execute(
                "UPDATE operations SET state='completed', error=NULL, updated_at=CURRENT_TIMESTAMP "
                "WHERE operation_id=?",
                (operation_id,),
            )
            connection.execute(
                "UPDATE run_history SET finished_at=CURRENT_TIMESTAMP, bytes=? "
                "WHERE id=(SELECT id FROM run_history WHERE operation_id=? ORDER BY id DESC LIMIT 1)",
                (bytes_written, operation_id),
            )

    def fail_operation(self, operation_id: str, error: str) -> None:
        with self._lock, self._connection() as connection:
            connection.execute(
                "UPDATE operations SET state='failed', error=?, updated_at=CURRENT_TIMESTAMP "
                "WHERE operation_id=?",
                (error, operation_id),
            )
            connection.execute(
                "UPDATE run_history SET finished_at=CURRENT_TIMESTAMP, error=? "
                "WHERE id=(SELECT id FROM run_history WHERE operation_id=? ORDER BY id DESC LIMIT 1)",
                (error, operation_id),
            )

    def pending_operations(self) -> list[sqlite3.Row]:
        with self._lock, self._connection() as connection:
            return connection.execute(
                "SELECT * FROM operations WHERE state='pending' "
                "ORDER BY created_at LIMIT 100"
            ).fetchall()

    def reset_failed_operations(self) -> int:
        with self._lock, self._connection() as connection:
            cursor = connection.execute(
                "UPDATE operations SET state='pending', error=NULL "
                "WHERE state='failed'"
            )
            return cursor.rowcount

    def recover_interrupted_operations(self) -> int:
        with self._lock, self._connection() as connection:
            cursor = connection.execute(
                "UPDATE operations SET state='pending', error=NULL "
                "WHERE state='running'"
            )
            return cursor.rowcount

    def list_topics(self, profile_id: str) -> list[TopicRecord]:
        with self._lock, self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM topics WHERE profile_id=? AND state='active'",
                (profile_id,),
            ).fetchall()
        return [
            TopicRecord(
                profile_id=row["profile_id"],
                topic_id=row["topic_id"],
                logical_path=LogicalPath(row["logical_path"]),
                title=row["title"],
            )
            for row in rows
        ]

    @staticmethod
    def _file_from_row(row: sqlite3.Row) -> FileRecord:
        return FileRecord(
            profile_id=row["profile_id"],
            path=LogicalPath(row["path"]),
            size_bytes=row["size_bytes"],
            sha256=row["sha256"],
            remote_id=row["remote_id"],
            state=FileState(row["state"]),
        )
