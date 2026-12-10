from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .user_telegram import ForumGroup, TelegramUserSession


APP_NAME = "TeleVault"
CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", "~/.config")).expanduser() / "televault"
DATA_DIR = Path(os.environ.get("XDG_DATA_HOME", "~/.local/share")).expanduser() / "televault"
SETTINGS_FILE = CONFIG_DIR / "desktop.json"
SESSION_FILE = DATA_DIR / "telegram-user"


class TeleVaultDesktop:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("TeleVault — Telegram Drive")
        self.root.geometry("700x760")
        self.root.minsize(600, 640)
        self._events: queue.Queue = queue.Queue()
        self._session_lock = threading.Lock()
        self.session: TelegramUserSession | None = None
        self.mount_process: subprocess.Popen | None = None
        self.groups: dict[str, ForumGroup] = {}
        self.settings = self._load_settings()
        self._build()
        self.root.after(100, self._drain_events)
        self.root.protocol("WM_DELETE_WINDOW", self._close)

        if self._has_credentials():
            self._run_task("Verificando a sessão Telegram salva…", self._restore_session)

    def _build(self) -> None:
        style = ttk.Style()
        style.configure("Title.TLabel", font=("TkDefaultFont", 18, "bold"))
        style.configure("Hint.TLabel", foreground="#5c6773")

        container = ttk.Frame(self.root)
        container.pack(fill="both", expand=True)
        canvas = tk.Canvas(container, highlightthickness=0)
        scrollbar = ttk.Scrollbar(container, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        outer = ttk.Frame(canvas, padding=22)
        content_window = canvas.create_window((0, 0), window=outer, anchor="nw")
        outer.bind(
            "<Configure>",
            lambda _event: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.bind(
            "<Configure>",
            lambda event: canvas.itemconfigure(content_window, width=event.width),
        )
        ttk.Label(outer, text="Telegram Drive", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            outer,
            text="Entre com sua conta Telegram, escolha um supergrupo com Fórum e selecione a pasta de montagem.",
            wraplength=620,
            style="Hint.TLabel",
        ).pack(anchor="w", pady=(6, 18))

        credentials = ttk.LabelFrame(outer, text="1. Conta Telegram", padding=14)
        credentials.pack(fill="x")
        self.api_id = self._entry_row(credentials, "API ID", self.settings.get("api_id", ""))
        self.api_hash = self._entry_row(
            credentials,
            "API hash",
            self.settings.get("api_hash", ""),
            show="•",
        )
        self.phone = self._entry_row(credentials, "Telefone (+código do país)", self.settings.get("phone", ""))
        ttk.Label(
            credentials,
            text="Obtenha API ID e hash em my.telegram.org. O código de login será enviado pelo Telegram.",
            style="Hint.TLabel",
            wraplength=580,
        ).pack(anchor="w", pady=(5, 10))
        auth_buttons = ttk.Frame(credentials)
        auth_buttons.pack(fill="x")
        self.request_code_button = ttk.Button(
            auth_buttons,
            text="Enviar código",
            command=self._request_code,
        )
        self.request_code_button.pack(side="left")
        self.code = self._entry_row(credentials, "Código de login", "")
        self.verify_code_button = ttk.Button(
            credentials,
            text="Verificar código",
            command=self._verify_code,
        )
        self.verify_code_button.pack(anchor="w", pady=(6, 0))
        self.password = self._entry_row(credentials, "Senha de duas etapas (se solicitada)", "", show="•")
        self.verify_password_button = ttk.Button(
            credentials,
            text="Verificar senha",
            command=self._verify_password,
        )
        self.verify_password_button.pack(anchor="w", pady=(6, 0))

        target = ttk.LabelFrame(outer, text="2. Supergrupo de destino", padding=14)
        target.pack(fill="x", pady=14)
        ttk.Label(target, text="Selecione um supergrupo privado com Fórum habilitado.").pack(anchor="w")
        group_row = ttk.Frame(target)
        group_row.pack(fill="x", pady=(8, 0))
        self.group_combo = ttk.Combobox(group_row, state="readonly")
        self.group_combo.pack(side="left", fill="x", expand=True)
        self.refresh_groups_button = ttk.Button(
            group_row,
            text="Atualizar",
            command=self._refresh_groups,
        )
        self.refresh_groups_button.pack(side="left", padx=(8, 0))

        mount = ttk.LabelFrame(outer, text="3. Pasta local do drive", padding=14)
        mount.pack(fill="x")
        ttk.Label(
            mount,
            text="Escolha uma pasta vazia. Enquanto montado, o conteúdo que já existia nela ficará oculto.",
            style="Hint.TLabel",
            wraplength=580,
        ).pack(anchor="w")
        path_row = ttk.Frame(mount)
        path_row.pack(fill="x", pady=(8, 0))
        self.mount_path = ttk.Entry(path_row)
        self.mount_path.insert(0, self.settings.get("mount_path", str(Path.home() / "TelegramDrive")))
        self.mount_path.pack(side="left", fill="x", expand=True)
        ttk.Button(path_row, text="Escolher…", command=self._choose_mount_path).pack(side="left", padx=(8, 0))
        buttons = ttk.Frame(mount)
        buttons.pack(fill="x", pady=(12, 0))
        self.mount_button = ttk.Button(buttons, text="Montar drive", command=self._mount)
        self.mount_button.pack(side="left")
        self.unmount_button = ttk.Button(buttons, text="Desmontar", command=self._unmount, state="disabled")
        self.unmount_button.pack(side="left", padx=(8, 0))

        self.status = tk.StringVar(value="Informe API ID e hash do Telegram para começar.")
        ttk.Label(outer, textvariable=self.status, wraplength=620).pack(anchor="w", pady=(16, 0))
        ttk.Label(
            outer,
            text="A sessão local do Telegram e as configurações ficam no seu usuário Linux, com permissões restritas.",
            style="Hint.TLabel",
            wraplength=620,
        ).pack(anchor="w", pady=(8, 0))

    @staticmethod
    def _entry_row(
        parent: ttk.Widget,
        label: str,
        value: str,
        show: str | None = None,
    ) -> ttk.Entry:
        ttk.Label(parent, text=label).pack(anchor="w", pady=(5, 2))
        entry = ttk.Entry(parent, show=show or "")
        entry.insert(0, value)
        entry.pack(fill="x")
        return entry

    def _load_settings(self) -> dict:
        try:
            return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (json.JSONDecodeError, OSError):
            return {}

    def _save_settings(self) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(CONFIG_DIR, 0o700)
        temporary = SETTINGS_FILE.with_suffix(".tmp")
        try:
            chat_id = (
                self.groups[self.group_combo.get()].chat_id
                if self.group_combo.get() in self.groups
                else self.settings.get("chat_id")
            )
        except tk.TclError:
            chat_id = self.settings.get("chat_id")
        temporary.write_text(
            json.dumps(
                {
                    "api_id": self.api_id.get().strip(),
                    "api_hash": self.api_hash.get().strip(),
                    "phone": self.phone.get().strip(),
                    "chat_id": chat_id,
                    "mount_path": self.mount_path.get().strip(),
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        os.chmod(temporary, 0o600)
        temporary.replace(SETTINGS_FILE)
        self.settings = self._load_settings()

    def _has_credentials(self) -> bool:
        return bool(self.settings.get("api_id") and self.settings.get("api_hash"))

    def _get_session(self, api_id: int, api_hash: str) -> TelegramUserSession:
        if not api_hash:
            raise ValueError("Informe o API hash.")
        with self._session_lock:
            if self.session is None:
                DATA_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
                os.chmod(DATA_DIR, 0o700)
                self.session = TelegramUserSession(api_id, api_hash, SESSION_FILE)
            return self.session

    def _credentials(self) -> tuple[int, str]:
        api_id = int(self.api_id.get().strip())
        api_hash = self.api_hash.get().strip()
        if not api_hash:
            raise ValueError("Informe API ID e API hash.")
        return api_id, api_hash

    def _restore_session(self) -> str:
        session = self._get_session(
            int(self.settings["api_id"]),
            self.settings["api_hash"],
        )
        if session.is_authorized():
            groups = session.forum_groups()
            self._events.put(("groups", groups))
            return f"Sessão Telegram restaurada. {len(groups)} grupo(s) com Fórum encontrado(s)."
        return "Credenciais salvas. Informe seu telefone e solicite um código de login."

    def _request_code(self) -> None:
        phone = self.phone.get().strip()
        if not phone:
            messagebox.showerror(APP_NAME, "Informe o telefone com código do país, por exemplo +5511999999999.")
            return
        try:
            api_id, api_hash = self._credentials()
            self._save_settings()
        except (ValueError, tk.TclError) as error:
            messagebox.showerror(APP_NAME, str(error))
            return

        def task() -> str:
            session = self._get_session(api_id, api_hash)
            session.request_code(phone)
            return "Código enviado pelo Telegram. Digite-o e selecione Verificar código."

        self._run_task("Solicitando código de login…", task)

    def _verify_code(self) -> None:
        phone = self.phone.get().strip()
        code = self.code.get().strip()
        if not phone or not code:
            messagebox.showerror(APP_NAME, "Informe o telefone e o código recebido.")
            return
        try:
            api_id, api_hash = self._credentials()
            self._save_settings()
        except (ValueError, tk.TclError) as error:
            messagebox.showerror(APP_NAME, str(error))
            return

        def task() -> str:
            session = self._get_session(api_id, api_hash)
            result = session.verify_code(phone, code)
            if result == "password_required":
                return "Telegram exige a senha de duas etapas. Informe-a e selecione Verificar senha."
            groups = session.forum_groups()
            self._events.put(("groups", groups))
            return "Conta autenticada. Escolha um supergrupo com Fórum."

        self._run_task("Verificando código de login…", task)

    def _verify_password(self) -> None:
        password = self.password.get()
        if not password:
            messagebox.showerror(APP_NAME, "Informe a senha de duas etapas.")
            return
        try:
            api_id, api_hash = self._credentials()
            self._save_settings()
        except (ValueError, tk.TclError) as error:
            messagebox.showerror(APP_NAME, str(error))
            return

        def task() -> str:
            session = self._get_session(api_id, api_hash)
            session.verify_password(password)
            groups = session.forum_groups()
            self._events.put(("groups", groups))
            return "Conta autenticada. Escolha um supergrupo com Fórum."

        self._run_task("Verificando senha…", task)

    def _refresh_groups(self) -> None:
        try:
            api_id, api_hash = self._credentials()
            self._save_settings()
        except (ValueError, tk.TclError) as error:
            messagebox.showerror(APP_NAME, str(error))
            return

        def task() -> str:
            session = self._get_session(api_id, api_hash)
            if not session.is_authorized():
                raise RuntimeError("Autentique a conta Telegram antes de buscar grupos.")
            groups = session.forum_groups()
            self._events.put(("groups", groups))
            return f"{len(groups)} supergrupo(s) com Fórum encontrado(s)."

        self._run_task("Buscando supergrupos com Fórum…", task)


    def _choose_mount_path(self) -> None:
        directory = filedialog.askdirectory(
            title="Escolha a pasta onde o drive Telegram ficará",
            initialdir=self.mount_path.get() or str(Path.home()),
            mustexist=False,
        )
        if directory:
            self.mount_path.delete(0, "end")
            self.mount_path.insert(0, directory)

    def _mount(self) -> None:
        group_name = self.group_combo.get()
        group = self.groups.get(group_name)
        if group is None:
            messagebox.showerror(APP_NAME, "Selecione um supergrupo com Fórum.")
            return
        if self.session is None:
            messagebox.showerror(APP_NAME, "Autentique sua conta Telegram antes de montar.")
            return
        mount_path = Path(self.mount_path.get()).expanduser()
        if not mount_path.is_absolute():
            messagebox.showerror(APP_NAME, "O caminho de montagem deve ser absoluto.")
            return
        mount_path.mkdir(parents=True, exist_ok=True)
        if any(mount_path.iterdir()):
            messagebox.showerror(
                APP_NAME,
                "A pasta escolhida não está vazia. Escolha outra para evitar ocultar arquivos existentes.",
            )
            return
        self._save_settings()
        cache_path = DATA_DIR / "cache"
        log_path = DATA_DIR / "mount.log"
        DATA_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(DATA_DIR, 0o700)
        self.session.close()
        self.session = None
        self._set_auth_controls(False)
        self.mount_button.configure(state="disabled")
        try:
            log_stream = log_path.open("a", encoding="utf-8")
            self.mount_process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "televault.mount_process",
                    "--settings",
                    str(SETTINGS_FILE),
                    "--session",
                    str(SESSION_FILE),
                    "--chat-id",
                    str(group.chat_id),
                    "--mount-path",
                    str(mount_path),
                    "--cache-path",
                    str(cache_path),
                ],
                stdin=subprocess.DEVNULL,
                stdout=log_stream,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            log_stream.close()
        except (OSError, ValueError) as error:
            self._set_auth_controls(True)
            self.mount_button.configure(state="normal")
            messagebox.showerror(APP_NAME, f"Não foi possível iniciar a montagem: {error}")
            return
        self.root.after(1200, self._confirm_mount)

    def _confirm_mount(self) -> None:
        if self.mount_process is None:
            return
        exit_code = self.mount_process.poll()
        if exit_code is not None:
            log_path = DATA_DIR / "mount.log"
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
            messagebox.showerror(
                APP_NAME,
                f"A montagem terminou com erro ({exit_code}). Log:\n{tail}",
            )
            self.mount_process = None
            self._set_auth_controls(True)
            self.mount_button.configure(state="normal")
            self.unmount_button.configure(state="disabled")
            return
        self.mount_button.configure(state="disabled")
        self.unmount_button.configure(state="normal")
        self.status.set(f"Drive montado em {self.mount_path.get()}.")

    def _unmount(self) -> bool:
        mount_path = Path(self.mount_path.get()).expanduser()
        try:
            subprocess.run(
                ["fusermount3", "-u", str(mount_path)],
                check=True,
                capture_output=True,
                text=True,
                timeout=15,
            )
        except (OSError, subprocess.SubprocessError) as error:
            details = getattr(error, "stderr", "") or str(error)
            messagebox.showerror(APP_NAME, f"Não foi possível desmontar: {details}")
            return False
        process = self.mount_process
        if process is not None:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=5)
        self.mount_process = None
        self._set_auth_controls(True)
        self.mount_button.configure(state="normal")
        self.unmount_button.configure(state="disabled")
        self.status.set("Drive desmontado.")
        return True

    def _set_auth_controls(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        for control in (
            self.request_code_button,
            self.verify_code_button,
            self.verify_password_button,
            self.refresh_groups_button,
        ):
            control.configure(state=state)
        self.group_combo.configure(state="readonly" if enabled else "disabled")

    def _run_task(self, status: str, function) -> None:
        self.status.set(status)
        self._set_auth_controls(False)
        self.mount_button.configure(state="disabled")

        def run() -> None:
            try:
                self._events.put(("result", function(), None))
            except Exception as error:
                self._events.put(("result", None, error))

        threading.Thread(target=run, daemon=True).start()

    def _drain_events(self) -> None:
        while True:
            try:
                event = self._events.get_nowait()
            except queue.Empty:
                break
            if event[0] == "groups":
                self.groups = {str(group): group for group in event[1]}
                self.group_combo.configure(values=list(self.groups))
                saved_chat_id = self.settings.get("chat_id")
                if saved_chat_id is not None:
                    for label, group in self.groups.items():
                        if group.chat_id == int(saved_chat_id):
                            self.group_combo.set(label)
                            break
                elif self.groups:
                    self.group_combo.current(0)
            elif event[0] == "result":
                _, result, error = event
                mounted = self.mount_process is not None and self.mount_process.poll() is None
                self._set_auth_controls(not mounted)
                self.mount_button.configure(state="disabled" if mounted else "normal")
                self.unmount_button.configure(state="normal" if mounted else "disabled")
                if error is not None:
                    self.status.set(f"Erro: {type(error).__name__}: {error}")
                else:
                    self.status.set(result)
        self.root.after(100, self._drain_events)

    def _close(self) -> None:
        if self.mount_process and self.mount_process.poll() is None:
            if not messagebox.askyesno(APP_NAME, "O drive está montado. Desmontar e sair?"):
                return
            if not self._unmount():
                return
        if self.session:
            self.session.close()
        self.root.destroy()


def main() -> int:
    root = tk.Tk()
    TeleVaultDesktop(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
