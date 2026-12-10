import tempfile
import unittest
from pathlib import Path

from televault.control import ControlServer, send_control_request


class ControlServerTest(unittest.TestCase):
    def test_handles_commands_and_removes_socket_on_close(self):
        with tempfile.TemporaryDirectory() as directory:
            socket_path = Path(directory) / "service.sock"
            server = ControlServer(
                socket_path,
                lambda command: {"ok": True, "command": command},
            )
            server.start()
            try:
                response = send_control_request(socket_path, "status")
                self.assertEqual(response, {"ok": True, "command": "status"})
                self.assertEqual(socket_path.stat().st_mode & 0o777, 0o600)
            finally:
                server.close()

            self.assertFalse(socket_path.exists())

    def test_returns_callback_errors_as_failed_responses(self):
        with tempfile.TemporaryDirectory() as directory:
            socket_path = Path(directory) / "service.sock"

            def fail(command):
                raise ValueError(f"unsupported: {command}")

            server = ControlServer(socket_path, fail)
            server.start()
            try:
                response = send_control_request(socket_path, "bad-command")
            finally:
                server.close()

            self.assertFalse(response["ok"])
            self.assertIn("unsupported: bad-command", response["error"])


if __name__ == "__main__":
    unittest.main()
