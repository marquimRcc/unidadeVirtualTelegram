from __future__ import annotations

import threading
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
                    self.on_change()
                    continue
                message_id = self.session.upload(
                    job.chat_id,
                    job.topic_id,
                    job.local_path,
                    job.filename,
                )
                self.queue.mark_uploaded(job.job_id, message_id)
            except Exception as error:
                self.queue.mark_failed(
                    job.job_id,
                    f"{type(error).__name__}: {error}",
                )
            self.on_change()
