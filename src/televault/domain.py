from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import PurePosixPath
from typing import Protocol


class TeleVaultError(Exception):
    """Base error for recoverable and operational failures."""


class ConflictError(TeleVaultError):
    """Raised when a catalog operation conflicts with existing state."""


class NotFoundError(TeleVaultError):
    """Raised when a logical path or remote object does not exist."""


class InvalidPathError(TeleVaultError):
    """Raised for unsafe or malformed logical paths."""


class FileState(str, Enum):
    ACTIVE = "active"
    UPLOADING = "uploading"
    DELETED = "deleted"


@dataclass(frozen=True, order=True)
class LogicalPath:
    value: str

    def __post_init__(self) -> None:
        if not self.value:
            object.__setattr__(self, "value", "/")
        if not self.value.startswith("/"):
            raise InvalidPathError("Logical paths must be absolute")
        normalized = PurePosixPath(self.value)
        if ".." in normalized.parts:
            raise InvalidPathError("Logical paths cannot contain '..'")
        if "\\" in self.value or "\0" in self.value:
            raise InvalidPathError("Logical paths contain an unsupported character")
        object.__setattr__(self, "value", str(normalized))

    @property
    def name(self) -> str:
        return PurePosixPath(self.value).name


@dataclass(frozen=True)
class FileRecord:
    profile_id: str
    path: LogicalPath
    size_bytes: int
    sha256: str
    remote_id: str
    state: FileState = FileState.ACTIVE


@dataclass(frozen=True)
class TopicRecord:
    profile_id: str
    topic_id: str
    logical_path: LogicalPath
    title: str


class Backend(Protocol):
    def list(self, path: LogicalPath) -> list[FileRecord]: ...

    def stat(self, path: LogicalPath) -> FileRecord: ...

    def mkdir(self, path: LogicalPath) -> TopicRecord: ...

    def open_read(self, path: LogicalPath) -> bytes: ...

    def open_write(self, path: LogicalPath, content: bytes, operation_id: str) -> FileRecord: ...

    def rename(self, source: LogicalPath, target: LogicalPath) -> None: ...

    def remove(self, path: LogicalPath) -> None: ...
