from __future__ import annotations

import time
import threading
from collections import deque
from pathlib import Path
from typing import Callable

from .upload_queue import UploadQueue
from .user_telegram import TelegramUserSession


class UploadWorker:
    """Uploads durable local jobs independently of the FUSE request loop."""

    def __init__(
        self,
        queue: UploadQueue,
        session: TelegramUserSession,
        on_change: Callable[[], None] | None = None,
    ) -> None:
        self.queue = queue
        self.session = session
        self.on_change = on_change or (lambda: None)
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._progress_lock = threading.Lock()
        self._progress: dict | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="televault-upload-worker",
            daemon=True,
        )
        self._thread.start()

    def pause(self) -> None:
        self.queue.set_paused(True)
        self._wake.set()
        self.on_change()

    def resume(self) -> None:
        self.queue.set_paused(False)
        self._wake.set()
        self.on_change()

    def sync_now(self) -> int:
        retried = self.queue.retry_failed()
        self.queue.set_paused(False)
        self._wake.set()
        self.on_change()
        return retried

    def stop(self, timeout: float = 30) -> bool:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout)
            return not self._thread.is_alive()
        return True

    def progress_snapshot(self) -> dict | None:
        with self._progress_lock:
            return dict(self._progress) if self._progress else None

    def _track_progress(self, job) -> Callable[[int, int], None]:
        samples: deque[tuple[float, int]] = deque()

        def update(current: int, total: int) -> None:
            now = time.monotonic()
            sent = max(0, int(current))
            total_bytes = max(0, int(total))
            samples.append((now, sent))
            while samples and now - samples[0][0] > 5:
                samples.popleft()
            elapsed = now - samples[0][0] if samples else 0
            speed = (
                max(0, sent - samples[0][1]) / elapsed
                if elapsed >= 0.25
                else 0.0
            )
            with self._progress_lock:
                self._progress = {
                    "job_id": job.job_id,
                    "filename": job.filename,
                    "mount_path": job.mount_path,
                    "bytes_sent": sent,
                    "total_bytes": total_bytes,
                    "bytes_per_second": speed,
                    "updated_at": time.time(),
                }

        update(0, job.size_bytes)
        return update

    def _clear_progress(self, job_id: str) -> None:
        with self._progress_lock:
            if self._progress and self._progress["job_id"] == job_id:
                self._progress = None

    def _run(self) -> None:
        while not self._stop.is_set():
            job = self.queue.claim_next()
            if job is None:
                self._wake.wait(1)
                self._wake.clear()
                continue
            self.on_change()
            try:
                if not Path(job.local_path).is_file():
                    raise FileNotFoundError(
                        f"Staged upload data is missing for job {job.job_id}"
                    )
                if job.size_bytes == 0:
                    self.queue.mark_failed(
                        job.job_id,
                        "Telegram does not accept an empty document upload",
                        max_attempts=1,
                    )
                    continue
                progress_callback = self._track_progress(job)
                message_id = self.session.upload(
                    job.chat_id,
                    job.topic_id,
                    job.local_path,
                    job.filename,
                    progress_callback=progress_callback,
                )
                self.queue.mark_uploaded(job.job_id, message_id)
            except Exception as error:
                self.queue.mark_failed(
                    job.job_id,
                    f"{type(error).__name__}: {error}",
                )
            finally:
                self._clear_progress(job.job_id)
            self.on_change()
