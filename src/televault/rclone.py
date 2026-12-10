from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


class RcloneRunner:
    def __init__(self, executable: str = "rclone", timeout: int = 3600) -> None:
        if not shutil.which(executable):
            raise RuntimeError("rclone is not installed or not in PATH")
        self.executable = executable
        self.timeout = timeout

    def health(self, remote: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [self.executable, "lsf", remote],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def copy(self, source: Path | str, remote: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [self.executable, "copy", str(source), remote],
            check=True,
            capture_output=True,
            text=True,
            timeout=self.timeout,
        )
