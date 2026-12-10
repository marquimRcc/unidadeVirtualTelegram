import os
import threading
import tempfile
import time
import unittest
from pathlib import Path

from fuse import FuseOSError

from televault.fuse_filesystem import TelegramForumFilesystem
from televault.user_telegram import ForumFile, ForumTopic
from televault.upload_queue import UploadQueue
from televault.upload_worker import UploadWorker


class FakeTelegramSession:
    def __init__(self):
        self.uploads = []
        self.deleted = []
        self.document = b"existing file"
        self.fail_upload = False

    def topics(self, chat_id):
        return [ForumTopic(42, "Documents")]

    def files(self, chat_id, topic_id):
        uploaded = [
            ForumFile(101, filename, len(content), 2.0)
            for _, _, filename, content in self.uploads
        ]
        return [ForumFile(99, "report.txt", len(self.document), 1.0), *uploaded]

    def download_to(self, chat_id, message_id, destination):
        Path(destination).write_bytes(self.document)

    def upload(self, chat_id, topic_id, source_path, filename, progress_callback=None):
        if self.fail_upload:
            raise OSError("network unavailable")
        content = Path(source_path).read_bytes()
        if progress_callback:
            progress_callback(len(content), len(content))
        self.uploads.append((chat_id, topic_id, filename, content))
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
            UploadQueue(
                Path(self.directory.name) / "queue.sqlite3",
                Path(self.directory.name) / "spool",
            ),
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
        self.assertEqual(self.session.uploads, [])
        self.assertEqual(self.filesystem.getattr("/Documents/new.txt")["st_size"], 11)
        job = self.filesystem.upload_queue.get_by_path(-1001, "/Documents/new.txt")
        self.assertIsNotNone(job)
        self.assertEqual(job.state, "pending")
        self.assertEqual(Path(job.local_path).read_bytes(), b"new content")

    def test_path_truncate_before_writes_supports_file_manager_copy(self):
        path = "/Documents/copied.txt"
        handle = self.filesystem.create(path, 0o644)
        self.filesystem.truncate(path, 12)
        self.filesystem.write(path, b"hello world!", 0, handle)
        self.filesystem.release(path, handle)

        self.assertEqual(self.session.uploads, [])
        job = self.filesystem.upload_queue.get_by_path(-1001, path)
        self.assertEqual(Path(job.local_path).read_bytes(), b"hello world!")

    def test_part_file_is_committed_locally_after_file_manager_renames_it(self):
        partial = "/Documents/notes.txt.part"
        handle = self.filesystem.create(partial, 0o644)
        self.filesystem.write(partial, b"complete file", 0, handle)
        self.filesystem.release(partial, handle)

        self.assertEqual(self.session.uploads, [])
        self.filesystem.rename(partial, "/Documents/notes.txt")

        job = self.filesystem.upload_queue.get_by_path(-1001, "/Documents/notes.txt")
        self.assertEqual(job.state, "pending")
        self.assertEqual(Path(job.local_path).read_bytes(), b"complete file")
        self.assertEqual(self.filesystem.getattr("/Documents/notes.txt")["st_size"], 13)

    def test_empty_part_file_can_be_committed_without_waiting_for_telegram(self):
        partial = "/Documents/notes.txt.part"
        handle = self.filesystem.create(partial, 0o644)
        self.filesystem.release(partial, handle)

        self.filesystem.rename(partial, "/Documents/notes.txt")

        self.assertEqual(self.session.uploads, [])
        job = self.filesystem.upload_queue.get_by_path(-1001, "/Documents/notes.txt")
        self.assertEqual(job.state, "pending")
        self.assertEqual(Path(job.local_path).stat().st_size, 0)

    def test_rename_before_release_updates_the_uploaded_filename(self):
        partial = "/Documents/notes.txt.part"
        destination = "/Documents/notes.txt"
        handle = self.filesystem.create(partial, 0o644)
        self.filesystem.write(partial, b"complete file", 0, handle)
        self.filesystem.rename(partial, destination)
        self.filesystem.release(destination, handle)

        job = self.filesystem.upload_queue.get_by_path(-1001, destination)
        self.assertEqual(job.state, "pending")
        self.assertEqual(Path(job.local_path).read_bytes(), b"complete file")

    def test_unrenamed_part_file_can_be_seen_and_cancelled(self):
        partial = "/Documents/notes.txt.part"
        handle = self.filesystem.create(partial, 0o644)
        self.filesystem.write(partial, b"partial data", 0, handle)
        self.filesystem.release(partial, handle)
        job = self.filesystem.upload_queue.get_by_path(-1001, partial)
        staged_path = Path(job.local_path)

        self.assertIn("notes.txt.part", self.filesystem.readdir("/Documents", 0))
        self.filesystem.unlink(partial)

        self.assertFalse(staged_path.exists())
        self.assertNotIn("notes.txt.part", self.filesystem.readdir("/Documents", 0))

    def test_existing_files_are_read_only(self):
        with self.assertRaises(FuseOSError):
            self.filesystem.open("/Documents/report.txt", os.O_WRONLY)

    def test_statfs_reports_available_space_from_upload_cache_filesystem(self):
        actual = os.statvfs(self.filesystem.cache_directory)
        reported = self.filesystem.statfs("/")

        self.assertEqual(reported["f_bsize"], actual.f_bsize)
        self.assertEqual(reported["f_bavail"], actual.f_bavail)

    def test_delete_removes_the_remote_message(self):
        self.filesystem.unlink("/Documents/report.txt")
        self.assertEqual(self.session.deleted, [(-1001, 99)])

    def test_delete_uploaded_job_uses_remote_message_not_stale_queue_state(self):
        path = "/Documents/saved.txt"
        job = self.filesystem.upload_queue.create_job(
            -1001,
            42,
            path,
            "saved.txt",
        )
        Path(job.local_path).write_bytes(b"saved")
        self.filesystem.upload_queue.finish_write(job.job_id, 5)
        self.filesystem.upload_queue.claim_next()
        self.filesystem.upload_queue.mark_uploaded(job.job_id, 101)
        self.filesystem._queued_uploads[path] = job
        self.session.uploads.append((-1001, 42, "saved.txt", b"saved"))

        self.filesystem.unlink(path)

        self.assertEqual(self.session.deleted, [(-1001, 101)])
        self.assertIsNone(self.filesystem.upload_queue.get(job.job_id))

    def test_worker_uploads_queued_file_without_blocking_fuse_release(self):
        handle = self.filesystem.create("/Documents/queued.txt", 0o644)
        self.filesystem.write("/Documents/queued.txt", b"queued data", 0, handle)
        self.filesystem.release("/Documents/queued.txt", handle)
        job = self.filesystem.upload_queue.get_by_path(-1001, "/Documents/queued.txt")

        worker = UploadWorker(self.filesystem.upload_queue, self.session)
        worker.start()
        try:
            for _ in range(100):
                job = self.filesystem.upload_queue.get(job.job_id)
                if job.state == "uploaded":
                    break
                time.sleep(0.01)
        finally:
            worker.stop()

        self.assertEqual(job.state, "uploaded")
        self.assertEqual(
            self.session.uploads,
            [(-1001, 42, "queued.txt", b"queued data")],
        )
        self.assertTrue(Path(job.local_path).exists())

    def test_worker_reports_live_upload_progress_and_speed(self):
        class ProgressSession:
            def __init__(self):
                self.started = threading.Event()
                self.progressed = threading.Event()
                self.finish = threading.Event()

            def upload(self, chat_id, topic_id, source_path, filename, progress_callback=None):
                progress_callback(100, 1000)
                self.started.set()
                time.sleep(0.3)
                progress_callback(700, 1000)
                self.progressed.set()
                self.finish.wait(2)
                return 102

        session = ProgressSession()
        job = self.filesystem.upload_queue.create_job(
            -1001,
            42,
            "/Documents/progress.bin",
            "progress.bin",
        )
        Path(job.local_path).write_bytes(b"x" * 1000)
        self.filesystem.upload_queue.finish_write(job.job_id, 1000)
        worker = UploadWorker(self.filesystem.upload_queue, session)
        worker.start()
        try:
            self.assertTrue(session.started.wait(1))
            self.assertTrue(session.progressed.wait(1))
            progress = worker.progress_snapshot()
            self.assertEqual(progress["bytes_sent"], 700)
            self.assertEqual(progress["total_bytes"], 1000)
            self.assertGreater(progress["bytes_per_second"], 0)
        finally:
            session.finish.set()
            worker.stop()

    def test_failed_upload_preserves_the_local_staged_data(self):
        self.session.fail_upload = True
        handle = self.filesystem.create("/Documents/retry.txt", 0o644)
        self.filesystem.write("/Documents/retry.txt", b"keep me", 0, handle)
        self.filesystem.release("/Documents/retry.txt", handle)
        job = self.filesystem.upload_queue.get_by_path(-1001, "/Documents/retry.txt")
        worker = UploadWorker(self.filesystem.upload_queue, self.session)
        worker.start()
        try:
            for _ in range(100):
                job = self.filesystem.upload_queue.get(job.job_id)
                if job.state != "uploading" and job.attempts:
                    break
                time.sleep(0.01)
        finally:
            worker.stop()

        self.assertEqual(job.state, "pending")
        self.assertEqual(Path(job.local_path).read_bytes(), b"keep me")


if __name__ == "__main__":
    unittest.main()
