from __future__ import annotations

import subprocess
import threading
import tkinter as tk
from collections.abc import Callable

from .control import send_control_request
from .icon import create_app_icon
from .service import CONTROL_SOCKET


class TrayController:
    def __init__(
        self,
        root: tk.Tk,
        on_feedback: Callable[[str], None],
        on_exit: Callable[[], None],
        on_open_uploads: Callable[[], None],
    ) -> None:
        self.root = root
        self.on_feedback = on_feedback
        self.on_exit = on_exit
        self.on_open_uploads = on_open_uploads
        self._icon = None
        self._status: dict = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()

    def start(self) -> None:
        import pystray

        self._stop.clear()
        image = create_app_icon(64)
        menu = pystray.Menu(
            pystray.MenuItem("Abrir TeleVault", self._open, default=True),
            pystray.MenuItem("Uploads e sincronização", self._open_uploads),
            pystray.MenuItem(
                "Abrir pasta do drive",
                self._open_mount_folder,
                visible=lambda _: self._mounted(),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Montar drive", self._mount, visible=lambda _: not self._mounted()),
            pystray.MenuItem("Desmontar drive", self._unmount, visible=lambda _: self._mounted()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Sincronizar agora", self._sync),
            pystray.MenuItem("Pausar uploads", self._pause, visible=lambda _: not self._paused()),
            pystray.MenuItem("Retomar uploads", self._resume, visible=lambda _: self._paused()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Parar serviço e desmontar", self._stop_service),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Sair do tray (drive continua)", self._exit),
        )
        self._icon = pystray.Icon(
            "televault",
            image,
            "TeleVault",
            menu,
        )
        self._icon.run_detached()
        threading.Thread(
            target=self._poll_status,
            name="televault-tray-status",
            daemon=True,
        ).start()

    def stop(self) -> None:
        self._stop.set()
        if self._icon:
            self._icon.stop()
            self._icon = None

    def _open(self, icon, item) -> None:
        self.root.after(0, self._show_window)

    def _open_uploads(self, icon, item) -> None:
        self.root.after(0, self.on_open_uploads)

    def _open_mount_folder(self, icon, item) -> None:
        with self._lock:
            mount_path = self._status.get("mount_path")
        if not mount_path:
            self.root.after(0, self.on_feedback, "TeleVault: caminho do drive indisponível.")
            return
        try:
            subprocess.Popen(
                ["xdg-open", str(mount_path)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as error:
            self.root.after(
                0,
                self.on_feedback,
                f"Não foi possível abrir a pasta: {type(error).__name__}: {error}",
            )

    def _show_window(self) -> None:
        self.root.deiconify()
        self.root.lift()

    def _mount(self, icon, item) -> None:
        self._send("mount")

    def _unmount(self, icon, item) -> None:
        self._send("unmount")

    def _sync(self, icon, item) -> None:
        self._send("sync_now")

    def _pause(self, icon, item) -> None:
        self._send("pause")

    def _resume(self, icon, item) -> None:
        self._send("resume")

    def _stop_service(self, icon, item) -> None:
        self._send("shutdown")

    def _exit(self, icon, item) -> None:
        self.stop()
        self.root.after(0, self.on_exit)

    def _send(self, command: str) -> None:
        threading.Thread(
            target=self._send_in_background,
            args=(command,),
            name=f"televault-tray-{command}",
            daemon=True,
        ).start()

    def _send_in_background(self, command: str) -> None:
        try:
            try:
                response = send_control_request(CONTROL_SOCKET, command)
            except OSError:
                if command != "mount":
                    raise
                subprocess.run(
                    ["systemctl", "--user", "enable", "--now", "televault.service"],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                response = send_control_request(CONTROL_SOCKET, command, timeout=30)
            if not response.get("ok"):
                raise RuntimeError(response.get("error", "TeleVault rejected the command"))
            if command == "shutdown":
                with self._lock:
                    self._status = {}
            else:
                self._refresh_status()
            self.root.after(0, self.on_feedback, self._success_message(command))
        except Exception as error:
            self.root.after(
                0,
                self.on_feedback,
                f"TeleVault: {type(error).__name__}: {error}",
            )

    def _poll_status(self) -> None:
        while not self._stop.wait(3):
            try:
                self._refresh_status()
            except OSError:
                with self._lock:
                    self._status = {}
            if self._icon:
                self._icon.update_menu()

    def _refresh_status(self) -> None:
        status = send_control_request(CONTROL_SOCKET, "status", timeout=1)
        with self._lock:
            self._status = status

    def _mounted(self) -> bool:
        with self._lock:
            return bool(self._status.get("mounted"))

    def _paused(self) -> bool:
        with self._lock:
            uploads = self._status.get("uploads", {})
            return bool(uploads.get("paused")) if isinstance(uploads, dict) else False

    @staticmethod
    def _success_message(command: str) -> str:
        return {
            "mount": "Drive montado; uploads continuam em segundo plano.",
            "unmount": "Drive desmontado; a fila local foi preservada.",
            "sync_now": "Sincronização iniciada.",
            "pause": "Novos uploads pausados.",
            "resume": "Uploads retomados.",
            "shutdown": "Serviço parado; o drive foi desmontado.",
        }.get(command, "Comando concluído.")
