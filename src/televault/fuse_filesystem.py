from __future__ import annotations

import errno
import hashlib
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from fuse import FuseOSError, Operations

from .user_telegram import ForumFile, ForumTopic, TelegramUserSession
from .upload_queue import UploadJob, UploadQueue

MAX_CACHE_BYTES = 20 * 1024 * 1024 * 1024


@dataclass(frozen=True)
class _WriteHandle:
    job_id: str
    directory: str
    filename: str


class TelegramForumFilesystem(Operations):
    """Expose forum topics as folders and topic documents as files."""

    def __init__(
        self,
        session: TelegramUserSession,
        chat_id: int,
        cache_directory: str | Path,
        upload_queue: UploadQueue,
    ) -> None:
        self.session = session
        self.chat_id = chat_id
        self.cache_directory = Path(cache_directory)
        self.upload_queue = upload_queue
        self.cache_directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.cache_directory, 0o700)
        self._topics: dict[str, ForumTopic] = {}
        self._files: dict[str, ForumFile] = {}
        self._pending_files: dict[str, ForumFile] = {}
        self._queued_uploads: dict[str, UploadJob] = {}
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
        queued_uploads: dict[str, UploadJob] = {}
        for job in self.upload_queue.list_for_topic(self.chat_id, topic.topic_id):
            if job.state == "uploaded" and job.message_id in remote_ids:
                self.upload_queue.forget_uploaded(job.job_id)
                continue
            queued_uploads[job.mount_path] = job
            files[job.mount_path] = ForumFile(
                message_id=job.message_id or 0,
                name=job.filename,
                size=job.size_bytes,
                date=job.updated_at,
            )
        self._files = files
        self._queued_uploads.update(queued_uploads)
        for path in list(self._queued_uploads):
            if path.startswith(f"{directory}/") and path not in queued_uploads:
                del self._queued_uploads[path]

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

    def statfs(self, path: str) -> dict:
        stats = os.statvfs(self.upload_queue.spool_directory)
        return {
            "f_bsize": stats.f_bsize,
            "f_frsize": stats.f_frsize,
            "f_blocks": stats.f_blocks,
            "f_bfree": stats.f_bfree,
            "f_bavail": stats.f_bavail,
            "f_files": stats.f_files,
            "f_ffree": stats.f_ffree,
            "f_favail": stats.f_favail,
            "f_flag": stats.f_flag,
            "f_namemax": stats.f_namemax,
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
                job = self.upload_queue.get(handle[1].job_id)
                if job is None:
                    raise FuseOSError(errno.ENOENT)
                stat = os.stat(job.local_path)
                return {
                    "st_mode": 0o100644,
                    "st_nlink": 1,
                    "st_size": stat.st_size,
                    "st_ctime": stat.st_ctime,
                    "st_mtime": stat.st_mtime,
                    "st_atime": stat.st_atime,
                }
        queued = self._queued_uploads.get(path)
        if queued is not None:
            stat = os.stat(queued.local_path)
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
        names = [name.rsplit("/", 1)[-1] for name in self._files]
        return [".", "..", *dict.fromkeys(names)]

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
        queued = self._queued_uploads.get(path)
        if queued is not None and Path(queued.local_path).exists():
            handle = os.open(queued.local_path, os.O_RDONLY)
            self._handles[handle] = ("read", queued.local_path)
            return handle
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
        path = f"{directory}/{self._safe_name(filename)}"
        if (
            path in self._files
            or path in self._write_handles_by_path
        ):
            raise FuseOSError(errno.EEXIST)
        topic = self._topics[directory]
        try:
            job = self.upload_queue.create_job(
                self.chat_id,
                topic.topic_id,
                path,
                filename,
            )
        except FileExistsError as error:
            raise FuseOSError(errno.EEXIST) from error
        try:
            file_descriptor = os.open(job.local_path, os.O_RDWR)
        except OSError:
            self.upload_queue.cancel(job.job_id)
            raise
        self._handles[file_descriptor] = (
            "write",
            _WriteHandle(job.job_id, directory, filename),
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
        for write_path, write_fh in list(self._write_handles_by_path.items()):
            if write_fh == fh:
                del self._write_handles_by_path[write_path]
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
        size_bytes = os.fstat(fh).st_size
        os.close(fh)
        try:
            job = self.upload_queue.finish_write(value.job_id, size_bytes)
        except Exception as error:
            raise FuseOSError(errno.EIO) from error
        self._queued_uploads[job.mount_path] = job
        self._files[job.mount_path] = ForumFile(
            message_id=0,
            name=job.filename,
            size=job.size_bytes,
            date=job.updated_at,
        )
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
        queued = self._queued_uploads.get(path)
        if queued is not None:
            queued = self.upload_queue.get(queued.job_id)
            if queued is None:
                self._queued_uploads.pop(path, None)
            else:
                self._queued_uploads[path] = queued
        if queued is not None and queued.state != "uploaded":
            if not self.upload_queue.cancel(queued.job_id):
                raise FuseOSError(errno.EBUSY)
            self._queued_uploads.pop(path, None)
            self._files.pop(path, None)
            return 0
        item = self._lookup_file(path)
        try:
            self._remote(self.session.delete, self.chat_id, item.message_id)
        except Exception as error:
            raise FuseOSError(errno.EIO) from error
        self._files.pop(path, None)
        self._pending_files.pop(path, None)
        if queued is not None:
            self.upload_queue.forget_uploaded(queued.job_id)
        cache_key = hashlib.sha256(f"{self.chat_id}:{item.message_id}".encode()).hexdigest()
        (self.cache_directory / cache_key).unlink(missing_ok=True)
        return 0

    def rmdir(self, path: str) -> int:
        if path not in self._topics:
            raise FuseOSError(errno.ENOENT)
        raise FuseOSError(errno.ENOTSUP)

    def rename(self, old: str, new: str) -> int:
        if old == new:
            return 0
        old_directory, _, _ = old.rpartition("/")
        new_directory, _, new_name = new.rpartition("/")
        old_directory = old_directory or "/"
        new_directory = new_directory or "/"
        if (
            old_directory != new_directory
            or old_directory not in self._topics
            or not new_name
            or new_name in {".", ".."}
        ):
            raise FuseOSError(errno.ENOTSUP)

        destination = f"{new_directory}/{self._safe_name(new_name)}"
        if (
            destination in self._files and destination != old
            or destination in self._write_handles_by_path
        ):
            raise FuseOSError(errno.EEXIST)

        write_fh = self._write_handles_by_path.get(old)
        if write_fh is not None:
            handle = self._handles.get(write_fh)
            if handle is None or not isinstance(handle[1], _WriteHandle):
                raise FuseOSError(errno.EIO)
            value = handle[1]
            try:
                self.upload_queue.rename_job(
                    value.job_id,
                    destination,
                    new_name,
                )
            except FileExistsError as error:
                raise FuseOSError(errno.EEXIST) from error
            self._handles[write_fh] = (
                "write",
                _WriteHandle(value.job_id, value.directory, new_name),
            )
            del self._write_handles_by_path[old]
            self._write_handles_by_path[new] = write_fh
            return 0

        job = self._queued_uploads.get(old)
        if job is None or job.state == "uploaded":
            raise FuseOSError(errno.ENOTSUP)
        try:
            renamed = self.upload_queue.rename_job(job.job_id, destination, new_name)
        except FileExistsError as error:
            raise FuseOSError(errno.EEXIST) from error
        except ValueError as error:
            raise FuseOSError(errno.EBUSY) from error
        self._queued_uploads.pop(old, None)
        self._queued_uploads[destination] = renamed
        item = self._files.pop(old, None)
        if item is not None:
            self._files[destination] = ForumFile(
                message_id=0,
                name=new_name,
                size=renamed.size_bytes,
                date=renamed.updated_at,
            )
        return 0

    def truncate(self, path: str, length: int, fh: int | None = None) -> int:
        try:
            if fh is not None:
                os.ftruncate(fh, length)
                return 0

            write_fh = self._write_handles_by_path.get(path)
            if write_fh is not None:
                os.ftruncate(write_fh, length)
                return 0

            queued = self._queued_uploads.get(path)
            if queued is not None:
                os.truncate(queued.local_path, length)
                return 0
        except OSError as error:
            raise FuseOSError(error.errno or errno.EIO) from error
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
