from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from .control import ControlServer
from .fuse_filesystem import TelegramForumFilesystem
from .upload_queue import UploadQueue
from .upload_worker import UploadWorker
from .user_telegram import TelegramUserSession

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", "~/.config")).expanduser() / "televault"
DATA_DIR = Path(os.environ.get("XDG_DATA_HOME", "~/.local/share")).expanduser() / "televault"
SETTINGS_FILE = CONFIG_DIR / "desktop.json"
SESSION_FILE = DATA_DIR / "telegram-user"
CONTROL_SOCKET = DATA_DIR / "service.sock"
CACHE_DIR = DATA_DIR / "cache"
SPOOL_DIR = DATA_DIR / "upload-spool"
QUEUE_DB = DATA_DIR / "upload-queue.sqlite3"


class BackgroundService:
    """Owns the Telegram session, FUSE mount, and durable upload worker."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._stopping = threading.Event()
        self._settings: dict = {}
        self._session: TelegramUserSession | None = None
        self._queue: UploadQueue | None = None
        self._worker: UploadWorker | None = None
        self._filesystem: TelegramForumFilesystem | None = None
        self._mount_thread: threading.Thread | None = None
        self._mounted = False
        self._last_error: str | None = None
        self._control = ControlServer(CONTROL_SOCKET, self._handle_command)

    def run(self) -> int:
        self._control.start()
        self._install_signal_handlers()
        self._settings = self._read_settings()
        try:
            if self._settings.get("auto_mount"):
                self.mount()
            elif self._has_resumable_jobs():
                self._ensure_worker()
        except Exception as error:
            self._set_error(error)
            print(f"TeleVault background startup failed: {error}", file=sys.stderr, flush=True)

        try:
            self._stopping.wait()
        finally:
            self._shutdown()
        return 0

    def _install_signal_handlers(self) -> None:
        signal.signal(signal.SIGTERM, lambda *_: self._stopping.set())
        signal.signal(signal.SIGINT, lambda *_: self._stopping.set())

    def _read_settings(self) -> dict:
        if not SETTINGS_FILE.exists():
            return {}
        settings = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        if not isinstance(settings, dict):
            raise RuntimeError("TeleVault settings must be a JSON object")
        return settings

    def _write_settings(self) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary = SETTINGS_FILE.with_suffix(".json.tmp")
        temporary.write_text(
            json.dumps(self._settings, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.chmod(temporary, 0o600)
        temporary.replace(SETTINGS_FILE)
        os.chmod(SETTINGS_FILE, 0o600)

    def _ensure_queue(self) -> UploadQueue:
        with self._lock:
            if self._queue is None:
                self._queue = UploadQueue(QUEUE_DB, SPOOL_DIR)
            return self._queue

    def _ensure_session(self) -> TelegramUserSession:
        with self._lock:
            if self._session is not None:
                return self._session
            if not self._settings:
                self._settings = self._read_settings()
            if not self._settings.get("api_id") or not self._settings.get("api_hash"):
                raise RuntimeError("Connect a Telegram account in the TeleVault desktop app first")
            session = TelegramUserSession(
                int(self._settings["api_id"]),
                str(self._settings["api_hash"]),
                SESSION_FILE,
            )
            try:
                if not session.is_authorized():
                    raise RuntimeError("The saved Telegram session is not authorized")
            except Exception:
                session.close()
                raise
            self._session = session
            return session

    def _ensure_worker(self) -> UploadWorker:
        with self._lock:
            if self._worker is not None:
                return self._worker
            worker = UploadWorker(self._ensure_queue(), self._ensure_session())
            worker.start()
            self._worker = worker
            return worker

    def _has_resumable_jobs(self) -> bool:
        queue = self._ensure_queue()
        status = queue.status()
        return bool(status.get("pending") or status.get("uploading"))

    def mount(self) -> dict:
        with self._lock:
            if self._mounted and self._mount_thread and self._mount_thread.is_alive():
                return {"ok": True, "mounted": True}
            self._settings = self._read_settings()
            mount_path = Path(str(self._settings.get("mount_path", ""))).expanduser()
            chat_id = self._settings.get("chat_id")
            if not mount_path.is_absolute() or chat_id is None:
                raise RuntimeError("Choose a forum group and mount folder in TeleVault first")
            mount_path.mkdir(parents=True, exist_ok=True)
            if not os.path.ismount(mount_path) and any(mount_path.iterdir()):
                raise RuntimeError(f"Mount folder is not empty: {mount_path}")

            session = self._ensure_session()
            queue = self._ensure_queue()
            self._ensure_worker()
            self._filesystem = TelegramForumFilesystem(
                session,
                int(chat_id),
                CACHE_DIR,
                queue,
            )
            self._last_error = None
            self._mounted = False
            self._mount_thread = threading.Thread(
                target=self._run_fuse,
                args=(mount_path,),
                name="televault-fuse",
                daemon=True,
            )
            self._mount_thread.start()

        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if os.path.ismount(mount_path):
                with self._lock:
                    self._mounted = True
                self._settings["auto_mount"] = True
                self._write_settings()
                return {"ok": True, "mounted": True, "mount_path": str(mount_path)}
            if self._mount_thread and not self._mount_thread.is_alive():
                break
            time.sleep(0.1)
        if self._mount_thread and self._mount_thread.is_alive():
            raise TimeoutError("TeleVault mount did not become ready within 20 seconds")
        raise RuntimeError(self._last_error or "TeleVault mount exited before becoming ready")

    def _run_fuse(self, mount_path: Path) -> None:
        try:
            from fuse import FUSE

            if self._filesystem is None:
                raise RuntimeError("Filesystem was not initialized")
            FUSE(
                self._filesystem,
                str(mount_path),
                foreground=True,
                nothreads=True,
                allow_other=False,
            )
        except Exception as error:
            self._set_error(error)
        finally:
            with self._lock:
                self._mounted = False

    def unmount(self, *, update_autostart: bool = True) -> dict:
        with self._lock:
            self._settings = self._read_settings()
            mount_path = Path(str(self._settings.get("mount_path", ""))).expanduser()
            if update_autostart:
                self._settings["auto_mount"] = False
                self._write_settings()
            mount_thread = self._mount_thread

        if not mount_path.is_absolute() or not os.path.ismount(mount_path):
            with self._lock:
                self._mounted = False
            return {"ok": True, "mounted": False}

        command = "fusermount3" if self._command_exists("fusermount3") else "fusermount"
        result = subprocess.run(
            [command, "-u", str(mount_path)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode:
            details = result.stderr.strip() or result.stdout.strip()
            raise RuntimeError(details or "Could not unmount the TeleVault drive")
        if mount_thread:
            mount_thread.join(timeout=20)
            if mount_thread.is_alive():
                raise TimeoutError("The TeleVault filesystem did not stop after unmount")
        with self._lock:
            self._mounted = False
            self._filesystem = None
            self._mount_thread = None
        return {"ok": True, "mounted": False}

    @staticmethod
    def _command_exists(name: str) -> bool:
        from shutil import which

        return which(name) is not None

    def _handle_command(self, command: str) -> dict:
        if command == "status":
            return self.status()
        if command == "mount":
            return self.mount()
        if command == "unmount":
            return self.unmount()
        if command == "pause":
            self._ensure_queue().set_paused(True)
            return {"ok": True, "paused": True}
        if command == "resume":
            self._ensure_worker().resume()
            return {"ok": True, "paused": False}
        if command == "sync_now":
            retried = self._ensure_worker().sync_now()
            return {"ok": True, "retried": retried}
        if command == "uploads":
            queue = self._ensure_queue()
            progress = self._worker.progress_snapshot() if self._worker else None
            return {
                "ok": True,
                "jobs": queue.dashboard_jobs(),
                "history": queue.recent_uploads(),
                "progress": progress,
                "paused": queue.is_paused(),
            }
        if command == "groups":
            groups = self._ensure_session().group_candidates()
            return {
                "ok": True,
                "groups": [
                    {
                        "chat_id": group.chat_id,
                        "title": group.title,
                        "forum_enabled": group.forum_enabled,
                        "is_private": group.is_private,
                    }
                    for group in groups
                ],
            }
        if command == "shutdown":
            self._stopping.set()
            return {"ok": True}
        raise ValueError(f"Unsupported TeleVault command: {command}")

    def status(self) -> dict:
        with self._lock:
            mount_path = str(self._settings.get("mount_path", ""))
            mounted = bool(
                mount_path
                and os.path.ismount(Path(mount_path).expanduser())
                and self._mount_thread
                and self._mount_thread.is_alive()
            )
            self._mounted = mounted
            queue_status = self._ensure_queue().status()
            return {
                "ok": True,
                "service_active": True,
                "mounted": mounted,
                "mount_path": mount_path,
                "uploads": queue_status,
                "last_error": self._last_error,
            }

    def _set_error(self, error: BaseException) -> None:
        with self._lock:
            self._last_error = f"{type(error).__name__}: {error}"

    def _shutdown(self) -> None:
        try:
            self.unmount(update_autostart=False)
        except Exception as error:
            print(f"TeleVault unmount during shutdown failed: {error}", file=sys.stderr, flush=True)
        self._control.close()
        if self._worker:
            if not self._worker.stop(timeout=660):
                print("TeleVault upload worker did not stop cleanly", file=sys.stderr, flush=True)
        if self._session:
            self._session.close()


def main() -> int:
    return BackgroundService().run()
