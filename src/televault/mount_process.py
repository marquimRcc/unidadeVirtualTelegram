from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="televault-mount")
    parser.add_argument("--settings", required=True)
    parser.add_argument("--session", required=True)
    parser.add_argument("--chat-id", type=int, required=True)
    parser.add_argument("--mount-path", required=True)
    parser.add_argument("--cache-path", required=True)
    arguments = parser.parse_args(argv)

    from fuse import FUSE

    from .fuse_filesystem import TelegramForumFilesystem
    from .upload_queue import UploadQueue
    from .upload_worker import UploadWorker
    from .user_telegram import TelegramUserSession

    settings_path = Path(arguments.settings).expanduser()
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    mount_path = Path(arguments.mount_path).expanduser().resolve()
    mount_path.mkdir(parents=True, exist_ok=True)
    cache_path = Path(arguments.cache_path).expanduser()
    cache_path.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(cache_path, 0o700)

    session = TelegramUserSession(
        int(settings["api_id"]),
        settings["api_hash"],
        arguments.session,
    )
    data_directory = cache_path.parent
    queue = UploadQueue(
        data_directory / "upload-queue.sqlite3",
        data_directory / "upload-spool",
    )
    worker = UploadWorker(queue, session)
    try:
        if not session.is_authorized():
            raise RuntimeError("Telegram session is not authorized; sign in in the desktop app first")
        worker.start()
        filesystem = TelegramForumFilesystem(
            session,
            arguments.chat_id,
            cache_path,
            queue,
        )
        FUSE(
            filesystem,
            str(mount_path),
            foreground=True,
            nothreads=True,
            allow_other=False,
        )
    finally:
        worker.stop(timeout=660)
        session.close()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"TeleVault mount failed: {type(error).__name__}: {error}", file=sys.stderr)
        raise SystemExit(1)
