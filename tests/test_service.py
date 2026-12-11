import threading
import unittest
from unittest.mock import patch

from televault.service import BackgroundService


class FakeQueue:
    def status(self):
        return {"pending": 0, "paused": False}


class BackgroundServiceStatusTest(unittest.TestCase):
    def make_service(self, *, mounted, mount_thread_alive):
        service = BackgroundService.__new__(BackgroundService)
        service._lock = threading.RLock()
        service._settings = {"mount_path": "/mounted/drive"}
        service._mount_thread = type(
            "MountThread",
            (),
            {"is_alive": lambda self: mount_thread_alive},
        )()
        service._mounted = mounted
        service._queue = FakeQueue()
        service._last_error = None
        return service

    def test_status_uses_cached_mount_state_without_querying_fuse_path(self):
        service = self.make_service(mounted=True, mount_thread_alive=True)

        with patch(
            "televault.service.os.path.ismount",
            side_effect=AssertionError("status must not perform FUSE I/O"),
        ):
            status = service.status()

        self.assertTrue(status["mounted"])
        self.assertEqual(status["mount_path"], "/mounted/drive")
        self.assertEqual(status["uploads"]["pending"], 0)

    def test_status_clears_mount_state_when_mount_thread_has_exited(self):
        service = self.make_service(mounted=True, mount_thread_alive=False)

        status = service.status()

        self.assertFalse(status["mounted"])
        self.assertFalse(service._mounted)


if __name__ == "__main__":
    unittest.main()
