import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from televault.user_telegram import ForumTopic, TelegramGroupCandidate, TelegramUserSession


class TelegramGroupDiscoveryTest(unittest.TestCase):
    def test_only_private_forum_groups_are_selectable(self):
        candidates = [
            TelegramGroupCandidate(1, "Private forum", forum_enabled=True, is_private=True),
            TelegramGroupCandidate(2, "Public forum", forum_enabled=True, is_private=False),
            TelegramGroupCandidate(3, "Private chat", forum_enabled=False, is_private=True),
        ]
        session = object.__new__(TelegramUserSession)

        with patch.object(TelegramUserSession, "group_candidates", return_value=candidates):
            self.assertEqual(
                [str(group) for group in session.forum_groups()],
                ["Private forum (1)"],
            )


class FakeTopicClient:
    def __init__(self, response):
        self.response = response
        self.request = None

    async def get_entity(self, chat_id):
        return chat_id

    async def __call__(self, request):
        self.request = request
        return self.response


class FakeUploadClient:
    def __init__(self):
        self.options = None

    async def get_entity(self, chat_id):
        return chat_id

    async def send_file(self, entity, source_path, **options):
        self.options = options
        return SimpleNamespace(id=77)


class TelegramForumRequestsTest(unittest.TestCase):
    def test_topics_are_requested_with_current_telethon_api(self):
        client = FakeTopicClient(SimpleNamespace(topics=[]))
        session = object.__new__(TelegramUserSession)
        session._client = client

        self.assertEqual(asyncio.run(session._topics(123)), [])
        self.assertEqual(type(client.request).__name__, "GetForumTopicsRequest")
        self.assertEqual(client.request.peer, 123)

    def test_topic_creation_uses_current_telethon_api(self):
        message = SimpleNamespace(
            id=42,
            action=SimpleNamespace(title="Documents"),
        )
        response = SimpleNamespace(updates=[SimpleNamespace(message=message)])
        client = FakeTopicClient(response)
        session = object.__new__(TelegramUserSession)
        session._client = client

        self.assertEqual(
            asyncio.run(session._create_topic(123, "Documents")),
            ForumTopic(topic_id=42, title="Documents"),
        )
        self.assertEqual(type(client.request).__name__, "CreateForumTopicRequest")
        self.assertEqual(client.request.peer, 123)

    def test_upload_forwards_progress_callback_to_telethon(self):
        callback = lambda current, total: None
        client = FakeUploadClient()
        session = object.__new__(TelegramUserSession)
        session._client = client

        message_id = asyncio.run(
            session._upload(123, 42, "/tmp/upload.bin", "upload.bin", callback)
        )

        self.assertEqual(message_id, 77)
        self.assertIs(client.options["progress_callback"], callback)


if __name__ == "__main__":
    unittest.main()
