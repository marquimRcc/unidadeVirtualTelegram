from __future__ import annotations

import os
import sqlite3
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from threading import RLock


@dataclass(frozen=True)
class UploadJob:
    job_id: str
    chat_id: int
    topic_id: int
    mount_path: str
    filename: str
    local_path: str
    size_bytes: int
    state: str
    attempts: int
    next_attempt_at: float
    error: str | None
    message_id: int | None
    updated_at: float


class UploadQueue:
    """Durable local outbox for files waiting to be uploaded to Telegram."""

    VISIBLE_STATES = ("writing", "staged", "pending", "uploading", "failed", "uploaded")

    def __init__(self, database: str | Path, spool_directory: str | Path) -> None:
        self.database = Path(database)
        self.spool_directory = Path(spool_directory)
        self.database.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.spool_directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.spool_directory, 0o700)
        self._lock = RLock()
        with self._connection() as connection:
            connection.executescript(
                """
                PRAGMA journal_mode = WAL;
                PRAGMA synchronous = FULL;

                CREATE TABLE IF NOT EXISTS upload_jobs (
                    job_id TEXT PRIMARY KEY,
                    chat_id INTEGER NOT NULL,
                    topic_id INTEGER NOT NULL,
                    mount_path TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    local_path TEXT NOT NULL UNIQUE,
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    state TEXT NOT NULL CHECK(state IN (
                        'writing', 'staged', 'pending', 'uploading',
                        'failed', 'uploaded'
                    )),
                    attempts INTEGER NOT NULL DEFAULT 0,
                    next_attempt_at REAL NOT NULL DEFAULT 0,
                    error TEXT,
                    message_id INTEGER,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );

                CREATE INDEX IF NOT EXISTS upload_jobs_ready_idx
                    ON upload_jobs(state, next_attempt_at, created_at);
                CREATE INDEX IF NOT EXISTS upload_jobs_topic_idx
                    ON upload_jobs(chat_id, topic_id, state);

                CREATE TABLE IF NOT EXISTS upload_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS upload_history (
                    job_id TEXT PRIMARY KEY,
                    chat_id INTEGER NOT NULL,
                    topic_id INTEGER NOT NULL,
                    mount_path TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    message_id INTEGER NOT NULL,
                    uploaded_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS upload_history_time_idx
                    ON upload_history(uploaded_at DESC);
                INSERT OR IGNORE INTO upload_settings(key, value)
                    VALUES ('paused', '0');
                """
            )
            connection.execute(
                "INSERT OR IGNORE INTO upload_history "
                "(job_id, chat_id, topic_id, mount_path, filename, size_bytes, "
                "message_id, uploaded_at) "
                "SELECT job_id, chat_id, topic_id, mount_path, filename, size_bytes, "
                "COALESCE(message_id, 0), updated_at FROM upload_jobs "
                "WHERE state='uploaded'"
            )
        os.chmod(self.database, 0o600)
        self.recover_interrupted()

    def _connection(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA synchronous = FULL")
        return connection

    def create_job(
        self,
        chat_id: int,
        topic_id: int,
        mount_path: str,
        filename: str,
    ) -> UploadJob:
        job_id = str(uuid.uuid4())
        descriptor, local_path = tempfile.mkstemp(
            prefix=f"upload-{job_id}-",
            dir=self.spool_directory,
        )
        os.fchmod(descriptor, 0o600)
        os.close(descriptor)
        now = time.time()
        try:
            with self._lock, self._connection() as connection:
                exists = connection.execute(
                    "SELECT 1 FROM upload_jobs WHERE chat_id=? AND mount_path=? "
                    "AND state!='uploaded'",
                    (chat_id, mount_path),
                ).fetchone()
                if exists:
                    raise FileExistsError(mount_path)
                connection.execute(
                    "INSERT INTO upload_jobs "
                    "(job_id, chat_id, topic_id, mount_path, filename, local_path, "
                    "state, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, 'writing', ?, ?)",
                    (
                        job_id,
                        chat_id,
                        topic_id,
                        mount_path,
                        filename,
                        local_path,
                        now,
                        now,
                    ),
                )
                row = connection.execute(
                    "SELECT * FROM upload_jobs WHERE job_id=?", (job_id,)
                ).fetchone()
        except Exception:
            Path(local_path).unlink(missing_ok=True)
            raise
        return self._from_row(row)

    def get(self, job_id: str) -> UploadJob | None:
        with self._lock, self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM upload_jobs WHERE job_id=?", (job_id,)
            ).fetchone()
        return self._from_row(row) if row else None

    def get_by_path(self, chat_id: int, mount_path: str) -> UploadJob | None:
        with self._lock, self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM upload_jobs WHERE chat_id=? AND mount_path=? "
                "AND state!='uploaded' ORDER BY created_at DESC LIMIT 1",
                (chat_id, mount_path),
            ).fetchone()
        return self._from_row(row) if row else None

    def list_for_topic(self, chat_id: int, topic_id: int) -> list[UploadJob]:
        states = ",".join("?" for _ in self.VISIBLE_STATES)
        with self._lock, self._connection() as connection:
            rows = connection.execute(
                f"SELECT * FROM upload_jobs WHERE chat_id=? AND topic_id=? "
                f"AND state IN ({states}) ORDER BY created_at",
                (chat_id, topic_id, *self.VISIBLE_STATES),
            ).fetchall()
        return [self._from_row(row) for row in rows]

    def finish_write(self, job_id: str, size_bytes: int) -> UploadJob:
        with self._lock, self._connection() as connection:
            row = connection.execute(
                "SELECT filename FROM upload_jobs WHERE job_id=?", (job_id,)
            ).fetchone()
            if row is None:
                raise KeyError(job_id)
            state = "staged" if row["filename"].endswith(".part") else "pending"
            connection.execute(
                "UPDATE upload_jobs SET size_bytes=?, state=?, updated_at=? "
                "WHERE job_id=?",
                (size_bytes, state, time.time(), job_id),
            )
        job = self.get(job_id)
        assert job is not None
        return job

    def rename_job(
        self,
        job_id: str,
        mount_path: str,
        filename: str,
    ) -> UploadJob:
        with self._lock, self._connection() as connection:
            row = connection.execute(
                "SELECT chat_id, state FROM upload_jobs WHERE job_id=?", (job_id,)
            ).fetchone()
            if row is None:
                raise KeyError(job_id)
            if row["state"] not in {"writing", "staged", "pending", "failed"}:
                raise ValueError(f"Upload cannot be renamed in state {row['state']}")
            duplicate = connection.execute(
                "SELECT 1 FROM upload_jobs WHERE chat_id=? AND mount_path=? "
                "AND job_id!=? AND state!='uploaded'",
                (row["chat_id"], mount_path, job_id),
            ).fetchone()
            if duplicate:
                raise FileExistsError(mount_path)
            state = row["state"]
            if state == "staged":
                state = "staged" if filename.endswith(".part") else "pending"
            elif state in {"pending", "failed"} and filename.endswith(".part"):
                state = "staged"
            connection.execute(
                "UPDATE upload_jobs SET mount_path=?, filename=?, state=?, "
                "next_attempt_at=0, error=NULL, updated_at=? WHERE job_id=?",
                (mount_path, filename, state, time.time(), job_id),
            )
        job = self.get(job_id)
        assert job is not None
        return job

    def claim_next(self) -> UploadJob | None:
        now = time.time()
        with self._lock, self._connection() as connection:
            paused = connection.execute(
                "SELECT value FROM upload_settings WHERE key='paused'"
            ).fetchone()
            if paused and paused["value"] == "1":
                return None
            row = connection.execute(
                "SELECT * FROM upload_jobs WHERE state='pending' "
                "AND next_attempt_at<=? ORDER BY created_at LIMIT 1",
                (now,),
            ).fetchone()
            if row is None:
                return None
            connection.execute(
                "UPDATE upload_jobs SET state='uploading', attempts=attempts+1, "
                "updated_at=? WHERE job_id=? AND state='pending'",
                (now, row["job_id"]),
            )
            claimed = connection.execute(
                "SELECT * FROM upload_jobs WHERE job_id=?", (row["job_id"],)
            ).fetchone()
        return self._from_row(claimed)

    def mark_uploaded(self, job_id: str, message_id: int) -> None:
        uploaded_at = time.time()
        with self._lock, self._connection() as connection:
            row = connection.execute(
                "SELECT chat_id, topic_id, mount_path, filename, size_bytes "
                "FROM upload_jobs WHERE job_id=? AND state='uploading'",
                (job_id,),
            ).fetchone()
            if row is None:
                return
            connection.execute(
                "UPDATE upload_jobs SET state='uploaded', message_id=?, error=NULL, "
                "updated_at=? WHERE job_id=? AND state='uploading'",
                (message_id, uploaded_at, job_id),
            )
            connection.execute(
                "INSERT OR REPLACE INTO upload_history "
                "(job_id, chat_id, topic_id, mount_path, filename, size_bytes, "
                "message_id, uploaded_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    job_id,
                    row["chat_id"],
                    row["topic_id"],
                    row["mount_path"],
                    row["filename"],
                    row["size_bytes"],
                    message_id,
                    uploaded_at,
                ),
            )

    def dashboard_jobs(self, limit: int = 100) -> list[dict]:
        with self._lock, self._connection() as connection:
            rows = connection.execute(
                "SELECT job_id, mount_path, filename, size_bytes, state, attempts, "
                "next_attempt_at, error, updated_at FROM upload_jobs "
                "WHERE state!='uploaded' "
                "ORDER BY CASE state WHEN 'uploading' THEN 0 WHEN 'writing' THEN 1 "
                "WHEN 'pending' THEN 2 WHEN 'staged' THEN 3 ELSE 4 END, created_at "
                "LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def recent_uploads(self, limit: int = 50) -> list[dict]:
        with self._lock, self._connection() as connection:
            rows = connection.execute(
                "SELECT job_id, mount_path, filename, size_bytes, message_id, uploaded_at "
                "FROM upload_history ORDER BY uploaded_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def mark_failed(self, job_id: str, error: str, max_attempts: int = 8) -> None:
        with self._lock, self._connection() as connection:
            row = connection.execute(
                "SELECT attempts FROM upload_jobs WHERE job_id=?", (job_id,)
            ).fetchone()
            if row is None:
                return
            attempts = int(row["attempts"])
            if attempts >= max_attempts:
                state = "failed"
                next_attempt = 0
            else:
                state = "pending"
                next_attempt = time.time() + min(900, 2 ** attempts * 5)
            connection.execute(
                "UPDATE upload_jobs SET state=?, error=?, next_attempt_at=?, "
                "updated_at=? WHERE job_id=?",
                (state, error[:1000], next_attempt, time.time(), job_id),
            )

    def retry_failed(self) -> int:
        with self._lock, self._connection() as connection:
            cursor = connection.execute(
                "UPDATE upload_jobs SET state='pending', attempts=0, "
                "next_attempt_at=0, error=NULL, updated_at=? WHERE state='failed'",
                (time.time(),),
            )
            return cursor.rowcount

    def cancel(self, job_id: str) -> bool:
        with self._lock, self._connection() as connection:
            row = connection.execute(
                "SELECT local_path, state FROM upload_jobs WHERE job_id=?",
                (job_id,),
            ).fetchone()
            if row is None or row["state"] in {"uploading", "uploaded"}:
                return False
            connection.execute("DELETE FROM upload_jobs WHERE job_id=?", (job_id,))
        Path(row["local_path"]).unlink(missing_ok=True)
        return True

    def forget_uploaded(self, job_id: str) -> None:
        with self._lock, self._connection() as connection:
            row = connection.execute(
                "SELECT local_path, state FROM upload_jobs WHERE job_id=?",
                (job_id,),
            ).fetchone()
            if row is None or row["state"] != "uploaded":
                return
            connection.execute("DELETE FROM upload_jobs WHERE job_id=?", (job_id,))
        Path(row["local_path"]).unlink(missing_ok=True)

    def set_paused(self, paused: bool) -> None:
        with self._lock, self._connection() as connection:
            connection.execute(
                "INSERT INTO upload_settings(key, value) VALUES ('paused', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                ("1" if paused else "0",),
            )

    def is_paused(self) -> bool:
        with self._lock, self._connection() as connection:
            row = connection.execute(
                "SELECT value FROM upload_settings WHERE key='paused'"
            ).fetchone()
        return bool(row and row["value"] == "1")

    def status(self) -> dict[str, int | bool]:
        with self._lock, self._connection() as connection:
            rows = connection.execute(
                "SELECT state, COUNT(*) AS count FROM upload_jobs GROUP BY state"
            ).fetchall()
        result: dict[str, int | bool] = {row["state"]: int(row["count"]) for row in rows}
        result["paused"] = self.is_paused()
        return result

    def recover_interrupted(self) -> int:
        with self._lock, self._connection() as connection:
            upload_cursor = connection.execute(
                "UPDATE upload_jobs SET state='pending', next_attempt_at=0, "
                "error='Upload interrupted; scheduled for retry', updated_at=? "
                "WHERE state='uploading'",
                (time.time(),),
            )
            cursor = connection.execute(
                "UPDATE upload_jobs SET state=CASE "
                "WHEN filename LIKE '%.part' THEN 'staged' ELSE 'failed' END, "
                "error='Copy interrupted before it was committed', updated_at=? "
                "WHERE state='writing'",
                (time.time(),),
            )
        return upload_cursor.rowcount + cursor.rowcount

    @staticmethod
    def _from_row(row: sqlite3.Row) -> UploadJob:
        return UploadJob(
            job_id=row["job_id"],
            chat_id=row["chat_id"],
            topic_id=row["topic_id"],
            mount_path=row["mount_path"],
            filename=row["filename"],
            local_path=row["local_path"],
            size_bytes=row["size_bytes"],
            state=row["state"],
            attempts=row["attempts"],
            next_attempt_at=row["next_attempt_at"],
            error=row["error"],
            message_id=row["message_id"],
            updated_at=row["updated_at"],
        )
