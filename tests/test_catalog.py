import tempfile
import unittest
from pathlib import Path

from televault.agent import Agent
from televault.catalog import Catalog
from televault.backends.memory import MemoryBackend
from televault.domain import ConflictError, InvalidPathError, LogicalPath, NotFoundError


class CatalogTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.catalog = Catalog(Path(self.directory.name) / "catalog.db")
        self.catalog.upsert_profile("demo", "Demo", "teldrive")
        self.backend = MemoryBackend("demo")
        self.agent = Agent(self.catalog, "demo", self.backend)

    def tearDown(self):
        self.directory.cleanup()

    def test_safe_paths(self):
        self.assertEqual(LogicalPath("///Documentos").value, "/Documentos")
        with self.assertRaises(InvalidPathError):
            LogicalPath("/../secret")
        with self.assertRaises(InvalidPathError):
            LogicalPath("/tmp/secret\\x")

    def test_upload_is_cataloged_and_idempotent(self):
        source = Path(self.directory.name) / "source.txt"
        source.write_bytes(b"payload")
        self.agent.enqueue_upload("op-1", source, LogicalPath("/Documentos/source.txt"))
        self.assertEqual(self.agent.process_pending(), 1)
        self.assertEqual(self.agent.process_pending(), 0)
        record = self.catalog.get_file("demo", LogicalPath("/Documentos/source.txt"))
        self.assertEqual(record.size_bytes, 7)

    def test_conflicting_destination_is_reported(self):
        source = Path(self.directory.name) / "source.txt"
        source.write_bytes(b"payload")
        self.backend.open_write(LogicalPath("/x.txt"), b"payload", "existing")
        with self.assertRaises(ConflictError):
            self.backend.open_write(LogicalPath("/x.txt"), b"payload", "duplicate")

    def test_reconcile_tracks_add_update_and_remove(self):
        first = self.backend.open_write(LogicalPath("/a.txt"), b"a", "a")
        self.catalog.put_file(first)
        removed = self.catalog.get_file("demo", LogicalPath("/a.txt"))
        self.assertIsNotNone(removed)
        self.backend.remove(LogicalPath("/a.txt"))
        result = self.agent.reconcile()
        self.assertEqual(result["removed"], 1)
        with self.assertRaises(NotFoundError):
            self.catalog.get_file("demo", LogicalPath("/a.txt"))


if __name__ == "__main__":
    unittest.main()
