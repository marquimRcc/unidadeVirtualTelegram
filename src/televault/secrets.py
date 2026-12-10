from __future__ import annotations

import os
from pathlib import Path


class CredentialStore:
    """Stores credentials outside the SQLite catalog."""

    def __init__(self, directory: str | Path) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        os.chmod(self.directory, 0o700)

    def put(self, profile_id: str, secret: str) -> None:
        path = self._path(profile_id)
        path.write_text(secret, encoding="utf-8")
        os.chmod(path, 0o600)

    def get(self, profile_id: str) -> str:
        path = self._path(profile_id)
        if not path.exists():
            raise KeyError(f"No credential for profile {profile_id}")
        return path.read_text(encoding="utf-8")

    def delete(self, profile_id: str) -> None:
        path = self._path(profile_id)
        if path.exists():
            path.unlink()

    def _path(self, profile_id: str) -> Path:
        safe = "".join(char if char.isalnum() or char in "-_" else "_" for char in profile_id)
        return self.directory / f"{safe}.credential"
