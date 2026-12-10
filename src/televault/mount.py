from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from enum import Enum

from .domain import Backend


class MountPlatform(str, Enum):
    LINUX = "linux"
    WINDOWS = "windows"


@dataclass(frozen=True)
class MountSpec:
    platform: MountPlatform
    remote: str
    mount_path: str
    cache_path: str
    read_only: bool = False


class MountManager:
    """Runs FUSE/WinFsp mounts only after explicit platform capability checks."""

    def __init__(self, runner=subprocess.run) -> None:
        self.runner = runner

    def verify(self, spec: MountSpec) -> str:
        if spec.platform == MountPlatform.LINUX:
            if not shutil.which("fusermount3") and not shutil.which("fusermount"):
                raise RuntimeError("FUSE is unavailable; install a fusermount implementation")
            if not shutil.which("rclone"):
                raise RuntimeError("rclone is unavailable")
            return "linux-fuse-rclone"
        if not shutil.which("rclone"):
            raise RuntimeError("rclone is unavailable")
        return "windows-winfsp-rclone"

    def mount(self, spec: MountSpec) -> subprocess.CompletedProcess:
        kind = self.verify(spec)
        command = [
            "rclone",
            "mount",
            spec.remote,
            spec.mount_path,
            "--vfs-cache-mode",
            "full",
            "--cache-dir",
            spec.cache_path,
        ]
        if spec.read_only:
            command.append("--read-only")
        return self.runner(command, check=True)
