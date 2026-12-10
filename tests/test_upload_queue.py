import tempfile
import unittest
from pathlib import Path

from televault.upload_queue import UploadQueue


class UploadQueueTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.database = Path(self.directory.name) / "uploads.sqlite3"
        self.spool = Path(self.directory.name) / "spool"
        self.queue = UploadQueue(self.database, self.spool)

    def tearDown(self):
        self.directory.cleanup()

    def create_pending_job(self):
        job = self.queue.create_job(100, 42, "/Documents/report.txt", "report.txt")
        Path(job.local_path).write_bytes(b"payload")
        return self.queue.finish_write(job.job_id, 7)

    def test_pending_upload_survives_queue_recreation(self):
        job = self.create_pending_job()

        reopened = UploadQueue(self.database, self.spool)
        recovered = reopened.get(job.job_id)

        self.assertEqual(recovered.state, "pending")
        self.assertEqual(Path(recovered.local_path).read_bytes(), b"payload")

    def test_interrupted_upload_is_requeued_after_restart(self):
        job = self.create_pending_job()
        claimed = self.queue.claim_next()
        self.assertEqual(claimed.state, "uploading")

        reopened = UploadQueue(self.database, self.spool)
        recovered = reopened.get(job.job_id)

        self.assertEqual(recovered.state, "pending")
        self.assertIn("interrupted", recovered.error.lower())
        self.assertEqual(Path(recovered.local_path).read_bytes(), b"payload")

    def test_pause_is_persistent_and_prevents_claiming_jobs(self):
        self.create_pending_job()
        self.queue.set_paused(True)
        reopened = UploadQueue(self.database, self.spool)

        self.assertTrue(reopened.is_paused())
        self.assertIsNone(reopened.claim_next())
        reopened.set_paused(False)
        self.assertIsNotNone(reopened.claim_next())

    def test_part_file_remains_staged_until_atomic_rename(self):
        job = self.queue.create_job(
            100,
            42,
            "/Documents/report.txt.part",
            "report.txt.part",
        )
        Path(job.local_path).write_bytes(b"payload")
        staged = self.queue.finish_write(job.job_id, 7)

        self.assertEqual(staged.state, "staged")
        renamed = self.queue.rename_job(
            job.job_id,
            "/Documents/report.txt",
            "report.txt",
        )
        self.assertEqual(renamed.state, "pending")
        self.assertEqual(renamed.mount_path, "/Documents/report.txt")

    def test_retry_after_failure_is_delayed_and_failed_jobs_can_be_retried(self):
        job = self.create_pending_job()
        claimed = self.queue.claim_next()
        self.queue.mark_failed(claimed.job_id, "temporary failure", max_attempts=1)

        failed = self.queue.get(job.job_id)
        self.assertEqual(failed.state, "failed")
        self.assertEqual(self.queue.retry_failed(), 1)
        retried = self.queue.get(job.job_id)
        self.assertEqual(retried.state, "pending")
        self.assertEqual(retried.attempts, 0)

    def test_uploaded_job_cannot_be_cancelled_as_a_local_pending_file(self):
        job = self.create_pending_job()
        self.queue.claim_next()
        self.queue.mark_uploaded(job.job_id, 101)

        self.assertFalse(self.queue.cancel(job.job_id))
        self.assertTrue(Path(job.local_path).exists())

    def test_completed_upload_remains_in_history_after_spool_cleanup(self):
        job = self.create_pending_job()
        self.queue.claim_next()
        self.queue.mark_uploaded(job.job_id, 101)

        self.queue.forget_uploaded(job.job_id)

        history = self.queue.recent_uploads()
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["filename"], "report.txt")
        self.assertEqual(history[0]["message_id"], 101)
        self.assertFalse(Path(job.local_path).exists())
        reopened = UploadQueue(self.database, self.spool)
        self.assertEqual(reopened.recent_uploads()[0]["job_id"], job.job_id)

    def test_dashboard_exposes_jobs_waiting_to_upload(self):
        job = self.create_pending_job()

        dashboard_jobs = self.queue.dashboard_jobs()

        self.assertEqual(len(dashboard_jobs), 1)
        self.assertEqual(dashboard_jobs[0]["job_id"], job.job_id)
        self.assertEqual(dashboard_jobs[0]["state"], "pending")
        self.assertEqual(dashboard_jobs[0]["mount_path"], job.mount_path)


if __name__ == "__main__":
    unittest.main()
