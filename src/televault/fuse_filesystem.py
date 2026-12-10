from __future__ import annotations

import errno
import hashlib
import os
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from fuse import FuseOSError, Operations

from .user_telegram import ForumFile, ForumTopic, TelegramUserSession

MAX_CACHE_BYTES = 20 * 1024 * 1024 * 1024


@dataclass(frozen=True)
class _WriteHandle:
    directory: str
    filename: str
    temporary_path: str


class TelegramForumFilesystem(Operations):
    """Expose forum topics as folders and topic documents as files."""

    def __init__(
        self,
        session: TelegramUserSession,
        chat_id: int,
        cache_directory: str | Path,
    ) -> None:
        self.session = session
        self.chat_id = chat_id
        self.cache_directory = Path(cache_directory)
        self.cache_directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.cache_directory, 0o700)
        self._topics: dict[str, ForumTopic] = {}
        self._files: dict[str, ForumFile] = {}
        self._pending_files: dict[str, ForumFile] = {}
        self._handles: dict[int, tuple[str, str | _WriteHandle]] = {}
        self._write_handles_by_path: dict[str, int] = {}
        self._refresh_topics()

    @staticmethod
    def _safe_name(name: str) -> str:
        return name.replace("/", "_").replace("\\", "_").replace("\0", "_") or "unnamed"

    def _refresh_topics(self) -> None:
        topics = {}
        for topic in self._remote(self.session.topics, self.chat_id):
            name = self._safe_name(topic.title)
            if name in {".", ".."}:
                name = f"topic-{topic.topic_id}"
            if f"/{name}" in topics:
                name = f"{name}-{topic.topic_id}"
            topics[f"/{name}"] = topic
        self._topics = topics

    def _refresh_files(self, directory: str) -> None:
        topic = self._topics.get(directory)
        if topic is None:
            raise FuseOSError(errno.ENOENT)
        files = {}
        for item in self._remote(self.session.files, self.chat_id, topic.topic_id):
            name = self._safe_name(item.name)
            if name in {".", ".."}:
                name = f"file-{item.message_id}"
            path = f"{directory}/{name}"
            if path in files:
                path = f"{directory}/{name}-{item.message_id}"
            files[path] = item
        remote_ids = {item.message_id for item in files.values()}
        for path, item in list(self._pending_files.items()):
            if path.startswith(f"{directory}/"):
                if item.message_id in remote_ids:
                    del self._pending_files[path]
                else:
                    files[path] = item
        self._files = files

    @staticmethod
    def _directory_attributes() -> dict:
        return {
            "st_mode": 0o40755,
            "st_nlink": 2,
            "st_size": 0,
            "st_ctime": time.time(),
            "st_mtime": time.time(),
            "st_atime": time.time(),
        }

    def getattr(self, path: str, fh: int | None = None) -> dict:
        if path == "/":
            return self._directory_attributes()
        if path in self._topics:
            return self._directory_attributes()
        write_fh = self._write_handles_by_path.get(path)
        if write_fh is not None:
            handle = self._handles.get(write_fh)
            if handle and isinstance(handle[1], _WriteHandle):
                stat = os.stat(handle[1].temporary_path)
                return {
                    "st_mode": 0o100644,
                    "st_nlink": 1,
                    "st_size": stat.st_size,
                    "st_ctime": stat.st_ctime,
                    "st_mtime": stat.st_mtime,
                    "st_atime": stat.st_atime,
                }
        parent, _, name = path.rpartition("/")
        parent = parent or "/"
        if parent in self._topics:
            self._refresh_files(parent)
        item = self._files.get(path)
        if item is None:
            raise FuseOSError(errno.ENOENT)
        return {
            "st_mode": 0o100644,
            "st_nlink": 1,
            "st_size": item.size,
            "st_ctime": item.date,
            "st_mtime": item.date,
            "st_atime": item.date,
        }

    def readdir(self, path: str, fh: int):
        if path == "/":
            self._refresh_topics()
            return [".", "..", *(name.rsplit("/", 1)[-1] for name in self._topics)]
        if path not in self._topics:
            raise FuseOSError(errno.ENOENT)
        self._refresh_files(path)
        return [".", "..", *(name.rsplit("/", 1)[-1] for name in self._files)]

    def opendir(self, path: str) -> int:
        if path == "/":
            return 0
        if path in self._topics:
            return 0
        raise FuseOSError(errno.ENOTDIR)

    def open(self, path: str, flags: int) -> int:
        if path in self._write_handles_by_path:
            return self._write_handles_by_path[path]
        if flags & os.O_ACCMODE != os.O_RDONLY:
            raise FuseOSError(errno.EROFS)
        item = self._lookup_file(path)
        cache_key = hashlib.sha256(f"{self.chat_id}:{item.message_id}".encode()).hexdigest()
        cached_path = self.cache_directory / cache_key
        if not cached_path.exists():
            temporary = cached_path.with_suffix(".tmp")
            try:
                self._remote(
                    self.session.download_to,
                    self.chat_id,
                    item.message_id,
                    temporary,
                )
                os.chmod(temporary, 0o600)
                temporary.replace(cached_path)
                self._prune_cache(exclude=cached_path)
            except Exception:
                temporary.unlink(missing_ok=True)
                raise
        handle = os.open(cached_path, os.O_RDONLY)
        os.utime(cached_path, None)
        self._handles[handle] = ("read", str(cached_path))
        return handle

    def read(self, path: str, size: int, offset: int, fh: int) -> bytes:
        return os.pread(fh, size, offset)

    def create(self, path: str, mode: int) -> int:
        directory, _, filename = path.rpartition("/")
        directory = directory or "/"
        if directory not in self._topics or not filename or filename in {".", ".."}:
            raise FuseOSError(errno.EINVAL)
        self._refresh_files(directory)
        if f"{directory}/{self._safe_name(filename)}" in self._files:
            raise FuseOSError(errno.EEXIST)
        file_descriptor, temporary_path = tempfile.mkstemp(
            prefix="televault-upload-",
            dir=self.cache_directory,
        )
        os.fchmod(file_descriptor, 0o600)
        self._handles[file_descriptor] = (
            "write",
            _WriteHandle(directory, filename, temporary_path),
        )
        self._write_handles_by_path[path] = file_descriptor
        return file_descriptor

    def write(self, path: str, data: bytes, offset: int, fh: int) -> int:
        try:
            return os.pwrite(fh, data, offset)
        except OSError as error:
            raise FuseOSError(error.errno or errno.EIO) from error

    def release(self, path: str, fh: int) -> int:
        handle = self._handles.pop(fh, None)
        self._write_handles_by_path.pop(path, None)
        if handle is None:
            return 0
        kind, value = handle
        if kind == "read":
            os.close(fh)
            return 0

        if not isinstance(value, _WriteHandle):
            os.close(fh)
            raise FuseOSError(errno.EIO)
        os.fsync(fh)
        os.close(fh)
        topic = self._topics.get(value.directory)
        if topic is None:
            raise FuseOSError(errno.ENOENT)
        uploaded_size = Path(value.temporary_path).stat().st_size
        try:
            message_id = self._remote(
                self.session.upload,
                self.chat_id,
                topic.topic_id,
                value.temporary_path,
                value.filename,
            )
        except Exception as error:
            print(
                f"Upload failed; local data preserved at {value.temporary_path}: {error}",
                file=sys.stderr,
                flush=True,
            )
            raise FuseOSError(errno.EIO) from error
        Path(value.temporary_path).unlink(missing_ok=True)
        path = f"{value.directory}/{self._safe_name(value.filename)}"
        uploaded = ForumFile(
            message_id=message_id,
            name=value.filename,
            size=uploaded_size,
            date=time.time(),
        )
        self._pending_files[path] = uploaded
        self._files[path] = uploaded
        return 0

    def mkdir(self, path: str, mode: int) -> int:
        if path.count("/") != 1 or path == "/":
            raise FuseOSError(errno.ENOTSUP)
        if path in self._topics:
            raise FuseOSError(errno.EEXIST)
        title = path.rsplit("/", 1)[-1]
        topic = self._remote(self.session.create_topic, self.chat_id, title)
        self._topics[path] = topic
        return 0

    def unlink(self, path: str) -> int:
        item = self._lookup_file(path)
        try:
            self._remote(self.session.delete, self.chat_id, item.message_id)
        except Exception as error:
            raise FuseOSError(errno.EIO) from error
        self._files.pop(path, None)
        self._pending_files.pop(path, None)
        cache_key = hashlib.sha256(f"{self.chat_id}:{item.message_id}".encode()).hexdigest()
        (self.cache_directory / cache_key).unlink(missing_ok=True)
        return 0

    def rmdir(self, path: str) -> int:
        if path not in self._topics:
            raise FuseOSError(errno.ENOENT)
        raise FuseOSError(errno.ENOTSUP)

    def rename(self, old: str, new: str) -> int:
        raise FuseOSError(errno.ENOTSUP)

    def truncate(self, path: str, length: int, fh: int | None = None) -> int:
        if fh is not None:
            os.ftruncate(fh, length)
            return 0
        raise FuseOSError(errno.ENOTSUP)

    def flush(self, path: str, fh: int) -> int:
        if fh in self._handles and self._handles[fh][0] == "write":
            os.fsync(fh)
        return 0

    def _lookup_file(self, path: str) -> ForumFile:
        parent, _, _ = path.rpartition("/")
        parent = parent or "/"
        if parent not in self._topics:
            raise FuseOSError(errno.ENOENT)
        self._refresh_files(parent)
        item = self._files.get(path)
        if item is None:
            raise FuseOSError(errno.ENOENT)
        return item

    @staticmethod
    def _remote(operation, *arguments):
        try:
            return operation(*arguments)
        except Exception as error:
            print(
                f"Telegram operation failed: {type(error).__name__}: {error}",
                file=sys.stderr,
                flush=True,
            )
            raise FuseOSError(errno.EIO) from error

    def _prune_cache(self, exclude: Path) -> None:
        cache_files = [
            path
            for path in self.cache_directory.iterdir()
            if path.is_file() and not path.name.startswith("televault-upload-")
        ]
        total_size = sum(path.stat().st_size for path in cache_files)
        open_files = {
            Path(value)
            for kind, value in self._handles.values()
            if kind == "read" and isinstance(value, str)
        }
        for path in sorted(cache_files, key=lambda item: item.stat().st_mtime):
            if total_size <= MAX_CACHE_BYTES:
                break
            if path == exclude or path in open_files:
                continue
            size = path.stat().st_size
            path.unlink(missing_ok=True)
            total_size -= size
