from __future__ import annotations

import argparse
import json
import os
import time
import uuid
from pathlib import Path

from .agent import Agent
from .backends.memory import MemoryBackend
from .backends.telegram import TelegramForumBackend
from .catalog import Catalog
from .domain import LogicalPath, TopicRecord


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="televault")
    subcommands = parser.add_subparsers(dest="command", required=True)

    init = subcommands.add_parser("init", help="Initialize a local catalog")
    init.add_argument("--database", default="~/.local/share/televault/catalog.db")

    demo = subcommands.add_parser("demo", help="Run an end-to-end local memory backend demo")
    demo.add_argument("--database", default="~/.local/share/televault/catalog.db")

    reconcile = subcommands.add_parser("reconcile", help="Reconcile catalog with backend")
    reconcile.add_argument("--database", default="~/.local/share/televault/catalog.db")

    subcommands.add_parser("reset-failed", help="Put failed operations back in the queue")
    subcommands._name_parser_map["reset-failed"].add_argument(
        "--database", default="~/.local/share/televault/catalog.db"
    )

    telegram = subcommands.add_parser("telegram", help="Configure and use Telegram Forum")
    telegram_subcommands = telegram.add_subparsers(dest="telegram_command", required=True)

    telegram_health = telegram_subcommands.add_parser("health")
    telegram_health.add_argument("--token", default=os.environ.get("TELEVAULT_BOT_TOKEN"))

    telegram_topic = telegram_subcommands.add_parser("add-topic")
    telegram_topic.add_argument("path")
    telegram_topic.add_argument("title")
    telegram_topic.add_argument("--topic-id", required=True)
    telegram_topic.add_argument("--chat-id", required=True)
    telegram_topic.add_argument("--profile", default="telegram")
    telegram_topic.add_argument("--database", default="~/.local/share/televault/catalog.db")

    telegram_upload = telegram_subcommands.add_parser("upload")
    telegram_upload.add_argument("local_file")
    telegram_upload.add_argument("remote_path")
    telegram_upload.add_argument("--token", default=os.environ.get("TELEVAULT_BOT_TOKEN"))
    telegram_upload.add_argument("--chat-id", required=True)
    telegram_upload.add_argument("--profile", default="telegram")
    telegram_upload.add_argument("--database", default="~/.local/share/televault/catalog.db")

    telegram_download = telegram_subcommands.add_parser("download")
    telegram_download.add_argument("remote_path")
    telegram_download.add_argument("local_file")
    telegram_download.add_argument("--token", default=os.environ.get("TELEVAULT_BOT_TOKEN"))
    telegram_download.add_argument("--chat-id", required=True)
    telegram_download.add_argument("--profile", default="telegram")
    telegram_download.add_argument("--database", default="~/.local/share/televault/catalog.db")

    telegram_list = telegram_subcommands.add_parser("list")
    telegram_list.add_argument("--profile", default="telegram")
    telegram_list.add_argument("--database", default="~/.local/share/televault/catalog.db")

    telegram_process = telegram_subcommands.add_parser("process")
    telegram_process.add_argument("--database", default="~/.local/share/televault/catalog.db")
    telegram_process.add_argument("--profile", default="telegram")
    telegram_process.add_argument("--token", default=os.environ.get("TELEVAULT_BOT_TOKEN"))
    telegram_process.add_argument("--chat-id", required=True)

    daemon = subcommands.add_parser("daemon", help="Run queue and reconciliation loop")
    daemon.add_argument("--database", default="~/.local/share/televault/catalog.db")
    daemon.add_argument("--profile", default="telegram")
    daemon.add_argument("--token", default=os.environ.get("TELEVAULT_BOT_TOKEN"))
    daemon.add_argument("--chat-id", required=True)
    daemon.add_argument("--interval", type=int, default=30)

    subcommands.add_parser("service", help="Run the persistent Telegram drive service")
    control = subcommands.add_parser("service-control", help="Control the persistent drive service")
    control.add_argument(
        "action",
        choices=(
            "status",
            "uploads",
            "mount",
            "unmount",
            "pause",
            "resume",
            "sync_now",
            "shutdown",
        ),
    )

    subcommands.add_parser("desktop", help="Open the Telegram Drive desktop interface")

    return parser


def expand(path: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(path)))


def main(argv: list[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)

    if arguments.command == "desktop":
        from .desktop import main as desktop_main

        return desktop_main()

    if arguments.command == "service":
        from .service import main as service_main

        return service_main()

    if arguments.command == "service-control":
        from .control import send_control_request
        from .service import CONTROL_SOCKET

        response = send_control_request(CONTROL_SOCKET, arguments.action, timeout=30)
        print(json.dumps(response, ensure_ascii=False))
        return 0 if response.get("ok") else 1

    if arguments.command == "telegram":
        if arguments.telegram_command == "health":
            if not arguments.token:
                raise SystemExit("Use --token or set TELEVAULT_BOT_TOKEN")
            backend = TelegramForumBackend(arguments.token, "0", "telegram")
            print(backend.health()["username"])
            return 0

        database = expand(getattr(arguments, "database", "~/.local/share/televault/catalog.db"))
        catalog = Catalog(database)
        profile = arguments.profile

        if arguments.telegram_command == "add-topic":
            catalog.upsert_profile(profile, "Telegram Forum", "telegram_forum")
            catalog.put_topic(
                TopicRecord(
                    profile_id=profile,
                    topic_id=arguments.topic_id,
                    logical_path=LogicalPath(arguments.path),
                    title=arguments.title,
                )
            )
            print(arguments.topic_id)
            return 0

        if arguments.telegram_command == "list":
            catalog.upsert_profile(profile, "Telegram Forum", "telegram_forum")
            for topic in catalog.list_topics(profile):
                print(f"{topic.logical_path.value}\t{topic.title}\t{topic.topic_id}")
            for record in catalog.list_files(profile, LogicalPath("/")):
                print(f"{record.path.value}\t{record.size_bytes}\t{record.sha256[:12]}")
            return 0

        if not arguments.token:
            raise SystemExit("Use --token or set TELEVAULT_BOT_TOKEN")
        backend = TelegramForumBackend(arguments.token, arguments.chat_id, profile)
        for topic in catalog.list_topics(profile):
            backend.load_topic(topic)
        for record in catalog.list_files(profile, LogicalPath("/")):
            backend.load_file(record)
        catalog.upsert_profile(profile, "Telegram Forum", "telegram_forum")

        if arguments.telegram_command == "upload":
            local_file = expand(arguments.local_file)
            if not local_file.is_file():
                raise SystemExit(f"File not found: {local_file}")
            agent = Agent(catalog, profile, backend)
            operation_id = str(uuid.uuid4())
            agent.enqueue_upload(
                operation_id,
                local_file,
                LogicalPath(arguments.remote_path),
            )
            processed = agent.process_pending()
            print(f"queued_or_processed={processed}")
            return 0

        if arguments.telegram_command == "download":
            remote_path = LogicalPath(arguments.remote_path)
            record = catalog.get_file(profile, remote_path)
            content = backend.open_read(remote_path)
            local_file = expand(arguments.local_file)
            local_file.parent.mkdir(parents=True, exist_ok=True)
            local_file.write_bytes(content)
            os.chmod(local_file, 0o600)
            import hashlib
            digest = hashlib.sha256(content).hexdigest()
            if digest != record.sha256:
                raise SystemExit("Downloaded file checksum does not match the catalog")
            print(local_file)
            return 0

        if arguments.telegram_command == "process":
            processed = Agent(catalog, profile, backend).process_pending()
            print(processed)
            return 0

    if arguments.command == "daemon":
        if not arguments.token:
            raise SystemExit("Use --token or set TELEVAULT_BOT_TOKEN")
        database = expand(arguments.database)
        catalog = Catalog(database)
        catalog.upsert_profile(arguments.profile, "Telegram Forum", "telegram_forum")
        backend = TelegramForumBackend(
            arguments.token,
            arguments.chat_id,
            arguments.profile,
        )
        for topic in catalog.list_topics(arguments.profile):
            backend.load_topic(topic)
        for record in catalog.list_files(arguments.profile, LogicalPath("/")):
            backend.load_file(record)
        agent = Agent(catalog, arguments.profile, backend)
        backend.health()
        print(
            f"TeleVault daemon started; interval={arguments.interval}s",
            flush=True,
        )
        while True:
            try:
                processed = agent.process_pending()
                if processed:
                    print(f"processed_operations={processed}", flush=True)
            except Exception as error:
                print(f"daemon_error={type(error).__name__}: {error}", flush=True)
            time.sleep(max(arguments.interval, 5))

    database = expand(getattr(arguments, "database", "~/.local/share/televault/catalog.db"))
    catalog = Catalog(database)

    if arguments.command == "init":
        catalog.upsert_profile("demo", "Local demo", "teldrive")
        print(database)
        return 0

    if arguments.command == "reset-failed":
        print(catalog.reset_failed_operations())
        return 0

    if arguments.command == "demo":
        catalog.upsert_profile("demo", "Local demo", "teldrive")
        backend = MemoryBackend("demo")
        topic = backend.mkdir(LogicalPath("/Documentos"))
        catalog.put_topic(topic)
        payload = b"TeleVault architecture is backed by an idempotent operation queue."
        local_file = expand("~/TeleVault-documento.txt")
        local_file.parent.mkdir(parents=True, exist_ok=True)
        local_file.write_bytes(payload)
        os.chmod(local_file, 0o600)

        agent = Agent(catalog, "demo", backend)
        operation_id = str(uuid.uuid4())
        agent.enqueue_upload(operation_id, local_file, LogicalPath("/Documentos/demo.txt"))
        processed = agent.process_pending()
        reconciliation = agent.reconcile()
        print(f"processed={processed}")
        print(reconciliation)
        print(catalog.get_file("demo", LogicalPath("/Documentos/demo.txt")).sha256)
        return 0

    if arguments.command == "reconcile":
        catalog.upsert_profile("demo", "Local demo", "teldrive")
        backend = MemoryBackend("demo")
        reconciliation = Agent(catalog, "demo", backend).reconcile()
        print(reconciliation)
        return 0

    return 2
