import os
import tempfile
import unittest
from pathlib import Path

from fuse import FuseOSError

from televault.fuse_filesystem import TelegramForumFilesystem
from televault.user_telegram import ForumFile, ForumTopic


class FakeTelegramSession:
    def __init__(self):
        self.uploads = []
        self.deleted = []
        self.document = b"existing file"
        self.fail_upload = False

    def topics(self, chat_id):
        return [ForumTopic(42, "Documents")]

    def files(self, chat_id, topic_id):
        return [ForumFile(99, "report.txt", len(self.document), 1.0)]

    def download_to(self, chat_id, message_id, destination):
        Path(destination).write_bytes(self.document)

    def upload(self, chat_id, topic_id, source_path, filename):
        if self.fail_upload:
            raise OSError("network unavailable")
        self.uploads.append((chat_id, topic_id, filename, Path(source_path).read_bytes()))
        return 101

    def delete(self, chat_id, message_id):
        self.deleted.append((chat_id, message_id))

    def create_topic(self, chat_id, title):
        return ForumTopic(43, title)


class TelegramFilesystemTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.session = FakeTelegramSession()
        self.filesystem = TelegramForumFilesystem(
            self.session,
            -1001,
            Path(self.directory.name) / "cache",
        )

    def tearDown(self):
        self.directory.cleanup()

    def test_lists_topics_and_downloads_files_from_cache(self):
        self.assertIn("Documents", self.filesystem.readdir("/", 0))
        self.assertIn("report.txt", self.filesystem.readdir("/Documents", 0))

        handle = self.filesystem.open("/Documents/report.txt", os.O_RDONLY)
        self.assertEqual(self.filesystem.read("/Documents/report.txt", 100, 0, handle), b"existing file")
        self.filesystem.release("/Documents/report.txt", handle)

    def test_writes_are_uploaded_to_the_selected_forum_topic(self):
        handle = self.filesystem.create("/Documents/new.txt", 0o644)
        self.filesystem.write("/Documents/new.txt", b"new content", 0, handle)
        self.filesystem.release("/Documents/new.txt", handle)
        self.assertEqual(self.session.uploads, [(-1001, 42, "new.txt", b"new content")])
        self.assertEqual(self.filesystem.getattr("/Documents/new.txt")["st_size"], 11)

    def test_existing_files_are_read_only(self):
        with self.assertRaises(FuseOSError):
            self.filesystem.open("/Documents/report.txt", os.O_WRONLY)

    def test_delete_removes_the_remote_message(self):
        self.filesystem.unlink("/Documents/report.txt")
        self.assertEqual(self.session.deleted, [(-1001, 99)])

    def test_failed_upload_preserves_the_local_staged_data(self):
        self.session.fail_upload = True
        handle = self.filesystem.create("/Documents/retry.txt", 0o644)
        self.filesystem.write("/Documents/retry.txt", b"keep me", 0, handle)
        with self.assertRaises(FuseOSError):
            self.filesystem.release("/Documents/retry.txt", handle)
        staged = list((Path(self.directory.name) / "cache").glob("televault-upload-*"))
        self.assertEqual(len(staged), 1)
        self.assertEqual(staged[0].read_bytes(), b"keep me")


if __name__ == "__main__":
    unittest.main()
