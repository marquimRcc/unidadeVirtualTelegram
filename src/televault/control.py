from __future__ import annotations

import json
import os
import socket
import socketserver
import threading
from pathlib import Path
from typing import Callable


class _RequestHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        line = self.rfile.readline(65537)
        if len(line) > 65536:
            response = {"ok": False, "error": "Control request is too large"}
        else:
            try:
                request = json.loads(line.decode("utf-8"))
                if not isinstance(request, dict) or not isinstance(request.get("command"), str):
                    raise ValueError("A command is required")
                response = self.server.callback(request["command"])
            except Exception as error:
                response = {"ok": False, "error": f"{type(error).__name__}: {error}"}
        self.wfile.write(json.dumps(response).encode("utf-8") + b"\n")


class _UnixControlServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(
        self,
        path: str,
        callback: Callable[[str], dict],
    ) -> None:
        self.callback = callback
        super().__init__(path, _RequestHandler)


class ControlServer:
    def __init__(
        self,
        path: str | Path,
        callback: Callable[[str], dict],
    ) -> None:
        self.path = Path(path)
        self.callback = callback
        self._server: _UnixControlServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.path.parent, 0o700)
        if self.path.exists():
            probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                probe.settimeout(0.5)
                probe.connect(str(self.path))
            except OSError:
                self.path.unlink(missing_ok=True)
            else:
                raise RuntimeError(f"TeleVault control socket already active: {self.path}")
            finally:
                probe.close()

        self._server = _UnixControlServer(str(self.path), self.callback)
        os.chmod(self.path, 0o600)
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="televault-control",
            daemon=True,
        )
        self._thread.start()

    def close(self) -> None:
        if self._server is None:
            return
        self._server.shutdown()
        self._server.server_close()
        if self._thread:
            self._thread.join(timeout=3)
        self.path.unlink(missing_ok=True)
        self._server = None
        self._thread = None


def send_control_request(
    path: str | Path,
    command: str,
    timeout: float = 3,
) -> dict:
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        client.settimeout(timeout)
        client.connect(str(path))
        client.sendall(json.dumps({"command": command}).encode("utf-8") + b"\n")
        response = b""
        while not response.endswith(b"\n"):
            chunk = client.recv(4096)
            if not chunk:
                break
            response += chunk
            if len(response) > 65536:
                raise RuntimeError("TeleVault control response is too large")
        if not response:
            raise RuntimeError("TeleVault service returned no response")
        result = json.loads(response.decode("utf-8"))
        if not isinstance(result, dict):
            raise RuntimeError("TeleVault service returned an invalid response")
        return result
    finally:
        client.close()
