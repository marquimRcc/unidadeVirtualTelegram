from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import tkinter as tk
import time
import webbrowser
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .control import send_control_request
from .icon import create_app_icon
from .service import CONTROL_SOCKET
from .tray import TrayController
from .user_telegram import ForumGroup, TelegramGroupCandidate, TelegramUserSession


APP_NAME = "TeleVault"
COLORS = {
    "canvas": "#f4f6fb",
    "nav": "#18243a",
    "nav_active": "#293752",
    "white": "#ffffff",
    "text": "#18243a",
    "muted": "#798397",
    "border": "#e4e8f0",
    "accent": "#675de0",
    "accent_hover": "#554acb",
    "accent_soft": "#eeedff",
}
CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", "~/.config")).expanduser() / "televault"
DATA_DIR = Path(os.environ.get("XDG_DATA_HOME", "~/.local/share")).expanduser() / "televault"
SETTINGS_FILE = CONFIG_DIR / "desktop.json"
SESSION_FILE = DATA_DIR / "telegram-user"


class TeleVaultDesktop:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("TeleVault — Telegram Drive")
        self._events: queue.Queue = queue.Queue()
        self._session_lock = threading.Lock()
        self.session: TelegramUserSession | None = None
        self.drive_mounted = False
        self.service_active = False
        self.tray: TrayController | None = None
        self.groups: dict[str, ForumGroup] = {}
        self.current_step = 1
        self.current_view = "setup"
        self._upload_snapshot_pending = False
        self.authenticated = False
        self.selected_group: ForumGroup | None = None
        self.settings = self._load_settings()
        self._build()
        self.root.after(100, self._drain_events)
        self.root.after(500, self._refresh_service_status)
        self.root.after(1000, self._poll_upload_dashboard)
        self.root.protocol("WM_DELETE_WINDOW", self._close)
        try:
            self.tray = TrayController(
                self.root,
                self._tray_feedback,
                self._quit_from_tray,
                self._show_uploads_from_tray,
            )
            self.tray.start()
        except Exception as error:
            self.tray = None
            self.status.set(f"Systray indisponível: {type(error).__name__}: {error}")

        if self._has_credentials():
            self._run_task("Verificando a sessão Telegram salva…", self._restore_session)

    def _build(self) -> None:
        style = ttk.Style()
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure(
            ".",
            font=("Inter", 10),
            background=COLORS["canvas"],
            foreground=COLORS["text"],
        )
        style.configure("TFrame", background=COLORS["canvas"])
        style.configure("Card.TFrame", background=COLORS["white"])
        style.configure("TLabel", background=COLORS["canvas"], foreground=COLORS["text"])
        style.configure("Card.TLabel", background=COLORS["white"], foreground=COLORS["text"])
        style.configure(
            "Title.TLabel",
            font=("Inter", 22, "bold"),
            background=COLORS["canvas"],
            foreground=COLORS["text"],
        )
        style.configure(
            "Subtitle.TLabel",
            font=("Inter", 10),
            background=COLORS["canvas"],
            foreground=COLORS["muted"],
        )
        style.configure(
            "CardTitle.TLabel",
            font=("Inter", 14, "bold"),
            background=COLORS["white"],
            foreground=COLORS["text"],
        )
        style.configure(
            "Hint.TLabel",
            font=("Inter", 9),
            background=COLORS["white"],
            foreground=COLORS["muted"],
        )
        style.configure("TEntry", padding=(10, 9), fieldbackground=COLORS["white"])
        style.configure("TCombobox", padding=(9, 8), fieldbackground=COLORS["white"])
        style.configure(
            "Upload.Horizontal.TProgressbar",
            troughcolor="#e8eaf2",
            background=COLORS["accent"],
            bordercolor="#e8eaf2",
            lightcolor=COLORS["accent"],
            darkcolor=COLORS["accent"],
        )
        style.configure(
            "Primary.TButton",
            font=("Inter", 10, "bold"),
            background=COLORS["accent"],
            foreground=COLORS["white"],
            padding=(16, 10),
            borderwidth=0,
        )
        style.map(
            "Primary.TButton",
            background=[
                ("disabled", "#c5c6e8"),
                ("active", COLORS["accent_hover"]),
                ("!disabled", COLORS["accent"]),
            ],
            foreground=[("disabled", "#f7f7ff"), ("!disabled", COLORS["white"])],
        )
        style.configure(
            "Secondary.TButton",
            font=("Inter", 9, "bold"),
            background=COLORS["white"],
            foreground=COLORS["text"],
            padding=(12, 9),
            borderwidth=1,
        )
        style.map("Secondary.TButton", background=[("active", "#f0f2f8")])

        self.root.configure(background=COLORS["canvas"])
        self.root.title("TeleVault — Telegram Drive")
        self.root.geometry("980x700")
        self.root.minsize(800, 600)
        from PIL import ImageTk

        self._window_icons = [
            ImageTk.PhotoImage(create_app_icon(size), master=self.root)
            for size in (16, 32, 48, 64, 128)
        ]
        self.root.iconphoto(True, *self._window_icons)

        shell = tk.Frame(self.root, bg=COLORS["canvas"])
        shell.pack(fill="both", expand=True)
        sidebar = tk.Frame(shell, bg=COLORS["nav"], width=238)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)
        self._build_sidebar(sidebar)

        main = tk.Frame(shell, bg=COLORS["canvas"], padx=44, pady=34)
        main.pack(side="left", fill="both", expand=True)
        self.section_label = ttk.Label(
            main,
            text="CONFIGURAÇÃO INICIAL",
            style="Subtitle.TLabel",
        )
        self.section_label.pack(anchor="w")
        self.page_title = ttk.Label(main, text="", style="Title.TLabel")
        self.page_title.pack(anchor="w", pady=(7, 4))
        self.page_subtitle = ttk.Label(main, text="", style="Subtitle.TLabel", wraplength=650)
        self.page_subtitle.pack(anchor="w", pady=(0, 22))

        self.step_host = tk.Frame(main, bg=COLORS["canvas"])
        self.step_host.pack(fill="both", expand=True)
        self._build_account_step()
        self._build_group_step()
        self._build_mount_step()
        self._build_upload_dashboard()

        self.status = tk.StringVar(value="Vamos conectar sua conta Telegram.")
        status_bar = tk.Frame(
            main,
            bg=COLORS["white"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
        )
        status_bar.pack(fill="x", pady=(16, 0))
        tk.Label(
            status_bar,
            text="●",
            bg=COLORS["white"],
            fg=COLORS["accent"],
            font=("Inter", 10, "bold"),
        ).pack(side="left", padx=(14, 8), pady=11)
        ttk.Label(
            status_bar,
            textvariable=self.status,
            style="Card.TLabel",
            wraplength=650,
        ).pack(side="left", fill="x", expand=True, pady=11, padx=(0, 12))
        ttk.Label(
            main,
            text="Suas credenciais e a sessão ficam somente neste usuário do Linux.",
            style="Subtitle.TLabel",
        ).pack(anchor="w", pady=(12, 0))
        self._show_step(1)

    def _build_sidebar(self, sidebar: tk.Frame) -> None:
        brand = tk.Frame(sidebar, bg=COLORS["nav"])
        brand.pack(fill="x", padx=20, pady=(28, 38))
        tk.Label(
            brand,
            text="T",
            bg=COLORS["accent"],
            fg=COLORS["white"],
            font=("Inter", 17, "bold"),
            width=2,
            height=1,
        ).pack(side="left", padx=(0, 11), ipady=5)
        title = tk.Frame(brand, bg=COLORS["nav"])
        title.pack(side="left")
        tk.Label(
            title,
            text="TeleVault",
            bg=COLORS["nav"],
            fg="#ffffff",
            font=("Inter", 15, "bold"),
        ).pack(anchor="w")
        tk.Label(
            title,
            text="SEU DRIVE PESSOAL",
            bg=COLORS["nav"],
            fg="#a6b2c7",
            font=("Inter", 8, "bold"),
        ).pack(anchor="w", pady=(3, 0))
        tk.Label(
            sidebar,
            text="CONFIGURAÇÃO",
            bg=COLORS["nav"],
            fg="#8291aa",
            font=("Inter", 8, "bold"),
        ).pack(anchor="w", padx=22, pady=(0, 15))

        self.step_rail = []
        labels = [
            ("Conta Telegram", "Entre com seu número"),
            ("Grupo com Fórum", "Escolha onde estão os arquivos"),
            ("Pasta do drive", "Defina onde abrir no Linux"),
        ]
        for index, (label, detail) in enumerate(labels, start=1):
            row = tk.Frame(sidebar, bg=COLORS["nav"], padx=20, pady=11)
            row.pack(fill="x")
            icon = tk.Label(
                row,
                text=str(index),
                bg=COLORS["nav"],
                fg="#aab6cb",
                font=("Inter", 9, "bold"),
                width=3,
                height=1,
            )
            icon.pack(side="left", anchor="n", padx=(0, 11))
            copy = tk.Frame(row, bg=COLORS["nav"])
            copy.pack(side="left", fill="x")
            name = tk.Label(
                copy,
                text=label,
                bg=COLORS["nav"],
                fg="#c5cfdf",
                font=("Inter", 9, "bold"),
            )
            name.pack(anchor="w")
            hint = tk.Label(
                copy,
                text=detail,
                bg=COLORS["nav"],
                fg="#8291aa",
                font=("Inter", 8),
                wraplength=145,
                justify="left",
            )
            hint.pack(anchor="w", pady=(3, 0))
            self.step_rail.append((row, icon, name, hint))

        tk.Label(
            sidebar,
            text="ATIVIDADE",
            bg=COLORS["nav"],
            fg="#8291aa",
            font=("Inter", 8, "bold"),
        ).pack(anchor="w", padx=22, pady=(22, 7))
        self.uploads_nav_button = tk.Button(
            sidebar,
            text="↥  Uploads e sincronização",
            command=self._show_uploads,
            bg=COLORS["nav"],
            fg="#c5cfdf",
            activebackground=COLORS["nav_active"],
            activeforeground=COLORS["white"],
            anchor="w",
            relief="flat",
            borderwidth=0,
            padx=20,
            pady=11,
            font=("Inter", 9, "bold"),
            cursor="hand2",
        )
        self.uploads_nav_button.pack(fill="x")

        help_box = tk.Frame(sidebar, bg="#24334d", padx=14, pady=13)
        help_box.pack(side="bottom", fill="x", padx=15, pady=17)
        tk.Label(
            help_box,
            text="PRÉ-REQUISITO",
            bg="#24334d",
            fg="#b7c0d0",
            font=("Inter", 8, "bold"),
        ).pack(anchor="w")
        tk.Label(
            help_box,
            text="Um supergrupo privado do Telegram com o modo Fórum ativado.",
            bg="#24334d",
            fg="#dce3ed",
            font=("Inter", 8),
            wraplength=175,
            justify="left",
        ).pack(anchor="w", pady=(6, 0))

    def _card(self, parent: tk.Widget) -> ttk.Frame:
        border = tk.Frame(
            parent,
            bg=COLORS["white"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
        )
        border.pack(fill="x", anchor="n")
        card = ttk.Frame(border, style="Card.TFrame", padding=24)
        card.pack(fill="both", expand=True)
        return card

    @staticmethod
    def _labeled_entry(
        parent: ttk.Widget,
        label: str,
        value: str = "",
        show: str | None = None,
    ) -> ttk.Entry:
        ttk.Label(
            parent,
            text=label,
            style="Card.TLabel",
            font=("Inter", 9, "bold"),
        ).pack(anchor="w", pady=(2, 6))
        entry = ttk.Entry(parent, show=show or "")
        entry.insert(0, value)
        entry.pack(fill="x")
        return entry

    def _build_account_step(self) -> None:
        page = tk.Frame(self.step_host, bg=COLORS["canvas"])
        self.step_frames = {1: page}
        card = self._card(page)
        ttk.Label(card, text="Entre com sua conta Telegram", style="CardTitle.TLabel").pack(anchor="w")
        ttk.Label(
            card,
            text="Entre com sua própria conta Telegram. Não é necessário criar nem adicionar um bot.",
            style="Hint.TLabel",
            wraplength=620,
        ).pack(anchor="w", pady=(6, 20))
        credentials = ttk.Frame(card, style="Card.TFrame")
        credentials.pack(fill="x")
        credentials.columnconfigure(0, weight=1)
        credentials.columnconfigure(1, weight=1)
        api_id_box = ttk.Frame(credentials, style="Card.TFrame")
        api_id_box.grid(row=0, column=0, sticky="ew", padx=(0, 10))
        api_hash_box = ttk.Frame(credentials, style="Card.TFrame")
        api_hash_box.grid(row=0, column=1, sticky="ew", padx=(10, 0))
        self.api_id = self._labeled_entry(api_id_box, "API ID", str(self.settings.get("api_id", "")))
        self.api_hash = self._labeled_entry(
            api_hash_box,
            "API hash",
            self.settings.get("api_hash", ""),
            show="•",
        )
        phone_box = ttk.Frame(card, style="Card.TFrame")
        phone_box.pack(fill="x", pady=(16, 0))
        self.phone = self._labeled_entry(
            phone_box,
            "Número de telefone com código do país",
            self.settings.get("phone", ""),
        )

        note = tk.Frame(card, bg=COLORS["accent_soft"], padx=13, pady=11)
        note.pack(fill="x", pady=(17, 0))
        tk.Label(
            note,
            text="i",
            bg=COLORS["accent_soft"],
            fg=COLORS["accent"],
            font=("Inter", 12, "bold"),
        ).pack(side="left", anchor="n", padx=(0, 9))
        note_text = tk.Frame(note, bg=COLORS["accent_soft"])
        note_text.pack(side="left", fill="x", expand=True)
        tk.Label(
            note_text,
            text="Onde encontro esses dados?",
            bg=COLORS["accent_soft"],
            fg=COLORS["text"],
            font=("Inter", 9, "bold"),
        ).pack(anchor="w")
        link = tk.Label(
            note_text,
            text="Crie uma aplicação em my.telegram.org",
            bg=COLORS["accent_soft"],
            fg=COLORS["accent"],
            cursor="hand2",
            font=("Inter", 9, "underline"),
        )
        link.pack(anchor="w", pady=(3, 0))
        link.bind("<Button-1>", lambda _event: webbrowser.open("https://my.telegram.org"))

        self.code_panel = ttk.Frame(card, style="Card.TFrame")
        code_row = ttk.Frame(self.code_panel, style="Card.TFrame")
        code_row.pack(fill="x", pady=(0, 12))
        code_fields = ttk.Frame(code_row, style="Card.TFrame")
        code_fields.pack(side="left", fill="x", expand=True, padx=(0, 12))
        self.code = self._labeled_entry(code_fields, "Código enviado pelo Telegram")
        self.verify_code_button = ttk.Button(
            code_row,
            text="Confirmar código",
            style="Secondary.TButton",
            command=self._verify_code,
        )
        self.verify_code_button.pack(side="right", anchor="s")

        self.password_panel = ttk.Frame(card, style="Card.TFrame")
        password_row = ttk.Frame(self.password_panel, style="Card.TFrame")
        password_row.pack(fill="x")
        password_fields = ttk.Frame(password_row, style="Card.TFrame")
        password_fields.pack(side="left", fill="x", expand=True, padx=(0, 12))
        self.password = self._labeled_entry(
            password_fields,
            "Senha de verificação em duas etapas",
            show="•",
        )
        self.verify_password_button = ttk.Button(
            password_row,
            text="Confirmar senha",
            style="Secondary.TButton",
            command=self._verify_password,
        )
        self.verify_password_button.pack(side="right", anchor="s")

        actions = ttk.Frame(card, style="Card.TFrame")
        actions.pack(fill="x", pady=(22, 0))
        self.request_code_button = ttk.Button(
            actions,
            text="Enviar código de login",
            style="Primary.TButton",
            command=self._request_code,
        )
        self.request_code_button.pack(side="right")

    def _build_group_step(self) -> None:
        page = tk.Frame(self.step_host, bg=COLORS["canvas"])
        self.step_frames[2] = page
        card = self._card(page)
        ttk.Label(card, text="Escolha o grupo do seu drive", style="CardTitle.TLabel").pack(anchor="w")
        ttk.Label(
            card,
            text="O TeleVault vai mostrar os tópicos desse grupo como pastas no Linux.",
            style="Hint.TLabel",
            wraplength=620,
        ).pack(anchor="w", pady=(6, 20))
        info = tk.Frame(card, bg="#f7f8fc", padx=14, pady=13)
        info.pack(fill="x", pady=(0, 18))
        tk.Label(
            info,
            text="F",
            bg=COLORS["accent_soft"],
            fg=COLORS["accent"],
            font=("Inter", 14, "bold"),
        ).pack(side="left", padx=(0, 10))
        tk.Label(
            info,
            text="Somente supergrupos privados com Fórum ativado aparecem aqui.",
            bg="#f7f8fc",
            fg=COLORS["muted"],
            font=("Inter", 9),
            wraplength=560,
            justify="left",
        ).pack(side="left", fill="x", expand=True)
        ttk.Label(
            card,
            text="Supergrupo",
            style="Card.TLabel",
            font=("Inter", 9, "bold"),
        ).pack(anchor="w", pady=(0, 6))
        selection = ttk.Frame(card, style="Card.TFrame")
        selection.pack(fill="x")
        self.group_combo = ttk.Combobox(selection, state="readonly")
        self.group_combo.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self.group_combo.bind("<<ComboboxSelected>>", self._on_group_selected)
        self.refresh_groups_button = ttk.Button(
            selection,
            text="Atualizar lista",
            style="Secondary.TButton",
            command=self._refresh_groups,
        )
        self.refresh_groups_button.pack(side="right")
        ttk.Label(
            card,
            text="Configure o grupo no Telegram e depois clique em Atualizar lista.",
            style="Hint.TLabel",
            wraplength=620,
        ).pack(anchor="w", pady=(12, 0))
        self.group_diagnostics_panel = tk.Frame(
            card,
            bg="#fff6e8",
            padx=13,
            pady=11,
        )
        self.group_diagnostics_text = tk.StringVar()
        tk.Label(
            self.group_diagnostics_panel,
            textvariable=self.group_diagnostics_text,
            bg="#fff6e8",
            fg="#765a35",
            font=("Inter", 9),
            wraplength=550,
            justify="left",
        ).pack(anchor="w")
        self.group_diagnostics_panel.pack_forget()
        self.group_actions = ttk.Frame(card, style="Card.TFrame")
        self.group_actions.pack(fill="x", pady=(26, 0))
        ttk.Button(
            self.group_actions,
            text="Voltar",
            style="Secondary.TButton",
            command=lambda: self._show_step(1),
        ).pack(side="left")
        self.group_next_button = ttk.Button(
            self.group_actions,
            text="Continuar",
            style="Primary.TButton",
            command=self._continue_to_mount,
            state="disabled",
        )
        self.group_next_button.pack(side="right")

    def _build_mount_step(self) -> None:
        page = tk.Frame(self.step_host, bg=COLORS["canvas"])
        self.step_frames[3] = page
        card = self._card(page)
        ttk.Label(card, text="Onde o drive vai aparecer?", style="CardTitle.TLabel").pack(anchor="w")
        ttk.Label(
            card,
            text="Escolha uma pasta local para abrir os arquivos do Telegram pelo gerenciador de arquivos.",
            style="Hint.TLabel",
            wraplength=620,
        ).pack(anchor="w", pady=(6, 20))
        selected = tk.Frame(card, bg="#f7f8fc", padx=14, pady=12)
        selected.pack(fill="x", pady=(0, 19))
        tk.Label(
            selected,
            text="TELEGRAM",
            bg="#f7f8fc",
            fg=COLORS["muted"],
            font=("Inter", 8, "bold"),
        ).pack(anchor="w")
        self.selected_group_label = tk.Label(
            selected,
            text="Nenhum grupo selecionado",
            bg="#f7f8fc",
            fg=COLORS["text"],
            font=("Inter", 10, "bold"),
        )
        self.selected_group_label.pack(anchor="w", pady=(4, 0))
        ttk.Label(
            card,
            text="Pasta de montagem",
            style="Card.TLabel",
            font=("Inter", 9, "bold"),
        ).pack(anchor="w", pady=(0, 6))
        path_row = ttk.Frame(card, style="Card.TFrame")
        path_row.pack(fill="x")
        self.mount_path = ttk.Entry(path_row)
        self.mount_path.insert(0, self.settings.get("mount_path", str(Path.home() / "TelegramDrive")))
        self.mount_path.pack(side="left", fill="x", expand=True, padx=(0, 10))
        ttk.Button(
            path_row,
            text="Escolher pasta…",
            style="Secondary.TButton",
            command=self._choose_mount_path,
        ).pack(side="right")
        note = tk.Frame(card, bg="#fff6e8", padx=13, pady=11)
        note.pack(fill="x", pady=(16, 0))
        tk.Label(
            note,
            text="!",
            bg="#fff6e8",
            fg="#b56a12",
            font=("Inter", 11, "bold"),
        ).pack(side="left", padx=(0, 9))
        tk.Label(
            note,
            text="Use uma pasta vazia. O TeleVault não oculta nem sobrescreve arquivos existentes.",
            bg="#fff6e8",
            fg="#765a35",
            font=("Inter", 9),
            wraplength=570,
            justify="left",
        ).pack(side="left", fill="x", expand=True)
        actions = ttk.Frame(card, style="Card.TFrame")
        actions.pack(fill="x", pady=(26, 0))
        ttk.Button(
            actions,
            text="Voltar",
            style="Secondary.TButton",
            command=lambda: self._show_step(2),
        ).pack(side="left")
        self.mount_button = ttk.Button(
            actions,
            text="Montar meu Telegram Drive",
            style="Primary.TButton",
            command=self._mount,
        )
        self.mount_button.pack(side="right")
        self.unmount_button = ttk.Button(
            actions,
            text="Desmontar",
            style="Secondary.TButton",
            command=self._unmount,
            state="disabled",
        )
        self.unmount_button.pack(side="right", padx=(0, 8))

    def _build_upload_dashboard(self) -> None:
        page = tk.Frame(self.step_host, bg=COLORS["canvas"])
        self.upload_dashboard = page

        toolbar = ttk.Frame(page)
        toolbar.pack(fill="x", pady=(0, 12))
        self.upload_dashboard_status = tk.StringVar(value="Carregando atividade…")
        ttk.Label(
            toolbar,
            textvariable=self.upload_dashboard_status,
            style="Subtitle.TLabel",
        ).pack(side="left", fill="x", expand=True)
        ttk.Button(
            toolbar,
            text="Atualizar",
            style="Secondary.TButton",
            command=self._request_upload_snapshot,
        ).pack(side="right")
        ttk.Button(
            toolbar,
            text="Configuração",
            style="Secondary.TButton",
            command=lambda: self._show_step(self.current_step),
        ).pack(side="right", padx=(0, 8))

        current_card = self._card(page)
        ttk.Label(current_card, text="UPLOAD EM ANDAMENTO", style="Hint.TLabel").pack(anchor="w")
        self.current_upload_name = tk.StringVar(value="Nenhum arquivo sendo enviado")
        ttk.Label(
            current_card,
            textvariable=self.current_upload_name,
            style="CardTitle.TLabel",
        ).pack(anchor="w", pady=(5, 10))
        self.upload_progressbar = ttk.Progressbar(
            current_card,
            mode="determinate",
            maximum=100,
            style="Upload.Horizontal.TProgressbar",
        )
        self.upload_progressbar.pack(fill="x")
        self.upload_progress_detail = tk.StringVar(value="Aguardando uploads")
        ttk.Label(
            current_card,
            textvariable=self.upload_progress_detail,
            style="Hint.TLabel",
        ).pack(anchor="w", pady=(7, 0))

        ttk.Label(page, text="Na fila e em envio", style="CardTitle.TLabel").pack(
            anchor="w",
            pady=(14, 6),
        )
        active_frame = ttk.Frame(page)
        active_frame.pack(fill="both", expand=True)
        self.active_uploads_tree = ttk.Treeview(
            active_frame,
            columns=("file", "state", "progress", "rate", "size"),
            show="headings",
            height=4,
        )
        for column, heading, width in (
            ("file", "Arquivo", 225),
            ("state", "Estado", 115),
            ("progress", "Progresso", 85),
            ("rate", "Taxa", 95),
            ("size", "Tamanho", 85),
        ):
            self.active_uploads_tree.heading(column, text=heading)
            self.active_uploads_tree.column(column, width=width, anchor="w")
        active_scrollbar = ttk.Scrollbar(
            active_frame,
            orient="vertical",
            command=self.active_uploads_tree.yview,
        )
        self.active_uploads_tree.configure(yscrollcommand=active_scrollbar.set)
        self.active_uploads_tree.pack(side="left", fill="both", expand=True)
        active_scrollbar.pack(side="right", fill="y")

        ttk.Label(page, text="Sincronizados recentemente", style="CardTitle.TLabel").pack(
            anchor="w",
            pady=(13, 6),
        )
        history_frame = ttk.Frame(page)
        history_frame.pack(fill="both", expand=True)
        self.upload_history_tree = ttk.Treeview(
            history_frame,
            columns=("file", "path", "size", "date"),
            show="headings",
            height=4,
        )
        for column, heading, width in (
            ("file", "Arquivo", 160),
            ("path", "Local no drive", 275),
            ("size", "Tamanho", 85),
            ("date", "Enviado em", 115),
        ):
            self.upload_history_tree.heading(column, text=heading)
            self.upload_history_tree.column(column, width=width, anchor="w")
        history_scrollbar = ttk.Scrollbar(
            history_frame,
            orient="vertical",
            command=self.upload_history_tree.yview,
        )
        self.upload_history_tree.configure(yscrollcommand=history_scrollbar.set)
        self.upload_history_tree.pack(side="left", fill="both", expand=True)
        history_scrollbar.pack(side="right", fill="y")

    def _show_step(self, step: int) -> None:
        self.current_step = step
        self.current_view = "setup"
        self.section_label.configure(text="CONFIGURAÇÃO INICIAL")
        self.uploads_nav_button.configure(
            bg=COLORS["nav"],
            fg="#c5cfdf",
        )
        titles = {
            1: (
                "Conecte sua conta",
                "Use seu telefone do Telegram. O código de confirmação só aparece depois que você solicitar.",
            ),
            2: (
                "Selecione um supergrupo",
                "Escolha o grupo privado com Fórum que será usado como drive.",
            ),
            3: (
                "Escolha sua pasta local",
                "Defina onde a unidade Telegram será montada no seu computador.",
            ),
        }
        title, subtitle = titles[step]
        self.page_title.configure(text=title)
        self.page_subtitle.configure(text=subtitle)
        for frame in self.step_frames.values():
            frame.pack_forget()
        self.upload_dashboard.pack_forget()
        self.step_frames[step].pack(fill="both", expand=True)
        self._update_step_rail()

    def _show_uploads(self) -> None:
        self.current_view = "uploads"
        self.section_label.configure(text="ATIVIDADE DO DRIVE")
        self.page_title.configure(text="Uploads e sincronização")
        self.page_subtitle.configure(
            text="Acompanhe os arquivos na fila, o envio em tempo real e os itens sincronizados."
        )
        for frame in self.step_frames.values():
            frame.pack_forget()
        self.upload_dashboard.pack(fill="both", expand=True)
        self.uploads_nav_button.configure(
            bg=COLORS["nav_active"],
            fg=COLORS["white"],
        )
        self._request_upload_snapshot()

    def _update_step_rail(self) -> None:
        for index, (row, icon, name, hint) in enumerate(self.step_rail, start=1):
            completed = (index == 1 and self.authenticated) or (
                index == 2 and self.selected_group is not None
            )
            active = index == self.current_step
            background = COLORS["nav_active"] if active else COLORS["nav"]
            foreground = "#ffffff" if active else "#c5cfdf" if completed else "#aab6cb"
            row.configure(background=background)
            icon.configure(
                text="✓" if completed else str(index),
                background=COLORS["accent"] if active else background,
                foreground="#ffffff" if active else "#a6b2c7",
            )
            name.configure(background=background, foreground=foreground)
            hint.configure(background=background)

    def _load_settings(self) -> dict:
        try:
            return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (json.JSONDecodeError, OSError):
            return {}

    def _save_settings(self, *, auto_mount: bool | None = None) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(CONFIG_DIR, 0o700)
        temporary = SETTINGS_FILE.with_suffix(".tmp")
        disk_settings = self._load_settings()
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
                    "auto_mount": (
                        disk_settings.get("auto_mount", self.settings.get("auto_mount", False))
                        if auto_mount is None
                        else auto_mount
                    ),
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
        try:
            response = send_control_request(CONTROL_SOCKET, "groups", timeout=30)
        except (FileNotFoundError, ConnectionRefusedError):
            response = None
        if response is not None:
            if not response.get("ok"):
                raise RuntimeError(response.get("error", "Não foi possível carregar os grupos"))
            self.service_active = True
            candidates = [
                TelegramGroupCandidate(
                    chat_id=int(group["chat_id"]),
                    title=str(group["title"]),
                    forum_enabled=bool(group["forum_enabled"]),
                    is_private=bool(group["is_private"]),
                )
                for group in response.get("groups", [])
            ]
            self._events.put(("authorized",))
            groups = self._publish_groups(candidates)
            return f"Sessão Telegram restaurada pelo serviço. {len(groups)} grupo(s) com Fórum encontrado(s)."

        session = self._get_session(
            int(self.settings["api_id"]),
            self.settings["api_hash"],
        )
        if session.is_authorized():
            groups = self._discover_groups(session)
            self._events.put(("authorized",))
            return f"Sessão Telegram restaurada. {len(groups)} grupo(s) com Fórum encontrado(s)."
        return "Credenciais salvas. Informe seu telefone e solicite um código de login."

    def _discover_groups(self, session: TelegramUserSession) -> list[ForumGroup]:
        candidates = session.group_candidates()
        return self._publish_groups(candidates)

    def _publish_groups(self, candidates: list[TelegramGroupCandidate]) -> list[ForumGroup]:
        groups = [
            ForumGroup(candidate.chat_id, candidate.title)
            for candidate in candidates
            if candidate.forum_enabled and candidate.is_private
        ]
        self._events.put(("group_diagnostics", candidates))
        self._events.put(("groups", groups))
        return groups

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
            self._events.put(("auth_stage", "code"))
            return "Código enviado pelo Telegram. Informe-o para continuar."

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
                self._events.put(("auth_stage", "password"))
                return "Telegram solicitou a senha de verificação em duas etapas."
            groups = self._discover_groups(session)
            self._events.put(("authorized",))
            return "Conta autenticada. Agora escolha um supergrupo."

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
            groups = self._discover_groups(session)
            self._events.put(("authorized",))
            return "Conta autenticada. Agora escolha um supergrupo."

        self._run_task("Verificando senha…", task)

    def _refresh_groups(self) -> None:
        try:
            credentials = self._credentials() if not self.service_active else None
            self._save_settings()
        except (ValueError, tk.TclError) as error:
            messagebox.showerror(APP_NAME, str(error))
            return
        self.group_diagnostics_panel.pack_forget()

        def task() -> str:
            if self.service_active:
                response = send_control_request(CONTROL_SOCKET, "groups", timeout=30)
                if not response.get("ok"):
                    raise RuntimeError(response.get("error", "Não foi possível buscar os grupos"))
                candidates = [
                    TelegramGroupCandidate(
                        chat_id=int(group["chat_id"]),
                        title=str(group["title"]),
                        forum_enabled=bool(group["forum_enabled"]),
                        is_private=bool(group["is_private"]),
                    )
                    for group in response.get("groups", [])
                ]
                groups = self._publish_groups(candidates)
            else:
                if credentials is None:
                    raise RuntimeError("Informe as credenciais da conta Telegram.")
                api_id, api_hash = credentials
                session = self._get_session(api_id, api_hash)
                if not session.is_authorized():
                    raise RuntimeError("Autentique a conta Telegram antes de buscar grupos.")
                groups = self._discover_groups(session)
            return f"{len(groups)} supergrupo(s) com Fórum encontrado(s)."

        self._run_task("Buscando supergrupos com Fórum…", task)


    def _choose_mount_path(self) -> None:
        initial_dir = Path(self.mount_path.get()).expanduser()
        if not initial_dir.is_dir():
            initial_dir = initial_dir.parent
        if not initial_dir.is_dir():
            initial_dir = Path.home()
        directory = filedialog.askdirectory(
            title="Escolha a pasta onde o drive Telegram ficará",
            initialdir=str(initial_dir),
            mustexist=False,
        )
        if directory:
            self.mount_path.delete(0, "end")
            self.mount_path.insert(0, directory)

    def _on_group_selected(self, _event=None) -> None:
        self.selected_group = self.groups.get(self.group_combo.get())
        self.group_next_button.configure(
            state="normal" if self.selected_group is not None else "disabled"
        )
        self._update_step_rail()

    def _continue_to_mount(self) -> None:
        self._on_group_selected()
        if self.selected_group is None:
            return
        self.selected_group_label.configure(text=str(self.selected_group))
        self._save_settings()
        self._show_step(3)

    @staticmethod
    def _group_setup_message(candidates: list[TelegramGroupCandidate]) -> str:
        if not candidates:
            return (
                "Não encontrei supergrupos nesta conta. Confira se o app entrou na mesma "
                "conta Telegram que participa do grupo. Não precisa criar ou adicionar bot."
            )
        if any(candidate.forum_enabled and candidate.is_private for candidate in candidates):
            return ""

        blockers = []
        for candidate in candidates:
            reasons = []
            if not candidate.is_private:
                reasons.append("está público")
            if not candidate.forum_enabled:
                reasons.append("Tópicos está desativado")
            if reasons:
                blockers.append(f"• {candidate.title}: {', '.join(reasons)}.")

        if not blockers:
            return ""

        message = (
            "O grupo ainda não está pronto:\n"
            + "\n".join(blockers[:5])
            + "\n\nNo Telegram:\n"
            "1. Editar grupo → Tipo de grupo → Privado.\n"
            "2. Ative Tópicos e salve.\n"
            "3. Volte aqui e clique Atualizar lista.\n"
            "O app usa sua conta pessoal; não precisa de bot."
        )
        if len(blockers) > 5:
            message += f"\n(Exibindo 5 de {len(blockers)} grupos.)"
        return message

    def _mount(self) -> None:
        group_name = self.group_combo.get()
        group = self.groups.get(group_name)
        if group is None:
            messagebox.showerror(APP_NAME, "Selecione um supergrupo com Fórum.")
            return
        if self.session is None and not self.authenticated:
            messagebox.showerror(APP_NAME, "Autentique sua conta Telegram antes de montar.")
            return
        mount_path = Path(self.mount_path.get()).expanduser()
        if not mount_path.is_absolute():
            messagebox.showerror(APP_NAME, "O caminho de montagem deve ser absoluto.")
            return
        mount_path.mkdir(parents=True, exist_ok=True)
        if not self.drive_mounted and not os.path.ismount(mount_path) and any(mount_path.iterdir()):
            messagebox.showerror(
                APP_NAME,
                "A pasta escolhida não está vazia. Escolha outra para evitar ocultar arquivos existentes.",
            )
            return
        self._save_settings(auto_mount=True)
        DATA_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(DATA_DIR, 0o700)
        if self.session:
            self.session.close()
            self.session = None
        self._run_task("Iniciando o serviço persistente do TeleVault…", self._start_service)

    def _start_service(self) -> str:
        subprocess.run(
            ["systemctl", "--user", "enable", "--now", "televault.service"],
            check=True,
            capture_output=True,
            text=True,
            timeout=45,
        )
        poll_wait = threading.Event()
        end_time = time.monotonic() + 40
        while time.monotonic() < end_time:
            try:
                status = send_control_request(CONTROL_SOCKET, "status", timeout=2)
            except OSError:
                poll_wait.wait(0.5)
                continue
            if status.get("mounted"):
                self.drive_mounted = True
                self.service_active = True
                return f"Drive montado em {status.get('mount_path')}."
            if status.get("last_error"):
                raise RuntimeError(status["last_error"])
            poll_wait.wait(0.5)
        raise TimeoutError("O serviço não montou o drive dentro do tempo esperado")

    def _unmount(self) -> bool:
        if not self.drive_mounted:
            return True
        self._run_task("Desmontando o drive…", self._unmount_service)
        return True

    def _unmount_service(self) -> str:
        response = send_control_request(CONTROL_SOCKET, "unmount", timeout=35)
        if not response.get("ok"):
            raise RuntimeError(response.get("error", "Não foi possível desmontar o drive"))
        self.drive_mounted = False
        self.settings["auto_mount"] = False
        return "Drive desmontado; a fila local foi preservada."

    def _refresh_service_status(self) -> None:
        try:
            response = send_control_request(CONTROL_SOCKET, "status", timeout=1)
            service_active = bool(response.get("service_active", True))
            mounted = bool(response.get("mounted"))
        except OSError:
            service_active = False
            mounted = False
        changed = (
            mounted != self.drive_mounted
            or service_active != self.service_active
        )
        self.drive_mounted = mounted
        self.service_active = service_active
        if changed:
            self._set_auth_controls(not service_active)
            self.mount_button.configure(state="disabled" if mounted else "normal")
            self.unmount_button.configure(state="normal" if mounted else "disabled")
            if mounted:
                self.status.set(f"Drive montado em {self.mount_path.get()}.")
            else:
                self.status.set("Drive desmontado.")
        self.root.after(3000, self._refresh_service_status)

    def _poll_upload_dashboard(self) -> None:
        if self.current_view == "uploads":
            self._request_upload_snapshot()
        self.root.after(1000, self._poll_upload_dashboard)

    def _request_upload_snapshot(self) -> None:
        if self._upload_snapshot_pending:
            return
        self._upload_snapshot_pending = True

        def fetch() -> None:
            try:
                response = send_control_request(
                    CONTROL_SOCKET,
                    "uploads",
                    timeout=5,
                )
                if not response.get("ok"):
                    raise RuntimeError(response.get("error", "Não foi possível ler a fila"))
                self._events.put(("upload_snapshot", response, None))
            except Exception as error:
                self._events.put(("upload_snapshot", None, error))

        threading.Thread(
            target=fetch,
            name="televault-upload-dashboard",
            daemon=True,
        ).start()

    @staticmethod
    def _format_size(size: int | float) -> str:
        value = float(size)
        for unit in ("B", "KB", "MB", "GB", "TB"):
            if value < 1000 or unit == "TB":
                return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
            value /= 1000
        return f"{value:.1f} TB"

    def _render_upload_dashboard(self, data: dict | None, error: Exception | None) -> None:
        if error is not None:
            self.upload_dashboard_status.set(
                f"Serviço indisponível: {type(error).__name__}: {error}"
            )
            return
        if data is None:
            return

        jobs = data.get("jobs", [])
        history = data.get("history", [])
        progress = data.get("progress")
        for item in self.active_uploads_tree.get_children():
            self.active_uploads_tree.delete(item)
        for job in jobs:
            state = job["state"]
            state_label = {
                "writing": "Gravando local",
                "staged": "Aguardando arquivo",
                "pending": "Na fila",
                "uploading": "Enviando",
                "failed": "Falhou",
            }.get(state, state)
            job_progress = ""
            rate_label = ""
            if progress and progress.get("job_id") == job["job_id"]:
                total = int(progress.get("total_bytes") or job["size_bytes"])
                sent = int(progress.get("bytes_sent") or 0)
                percentage = min(100.0, sent * 100 / total) if total else 0
                job_progress = f"{percentage:.1f}%"
                rate_label = f"{self._format_size(progress.get('bytes_per_second', 0))}/s"
                if total:
                    state_label = f"Enviando · {self._format_size(sent)}"
            elif state == "failed" and job.get("error"):
                state_label = f"Falhou: {job['error'][:48]}"
            self.active_uploads_tree.insert(
                "",
                "end",
                iid=job["job_id"],
                values=(
                    job["mount_path"],
                    state_label,
                    job_progress,
                    rate_label,
                    self._format_size(job["size_bytes"]),
                ),
            )

        for item in self.upload_history_tree.get_children():
            self.upload_history_tree.delete(item)
        for uploaded in history:
            uploaded_at = datetime.fromtimestamp(
                float(uploaded["uploaded_at"])
            ).strftime("%d/%m/%Y %H:%M:%S")
            self.upload_history_tree.insert(
                "",
                "end",
                iid=uploaded["job_id"],
                values=(
                    uploaded["filename"],
                    uploaded["mount_path"],
                    self._format_size(uploaded["size_bytes"]),
                    uploaded_at,
                ),
            )

        if progress:
            sent = int(progress.get("bytes_sent") or 0)
            total = int(progress.get("total_bytes") or 0)
            percentage = min(100.0, sent * 100 / total) if total else 0
            rate = self._format_size(progress.get("bytes_per_second", 0))
            self.current_upload_name.set(
                f"{progress.get('filename', 'Arquivo')} — {progress.get('mount_path', '')}"
            )
            self.upload_progressbar.configure(value=percentage)
            self.upload_progress_detail.set(
                f"{percentage:.1f}% · {self._format_size(sent)} / "
                f"{self._format_size(total)} · {rate}/s"
            )
        else:
            self.current_upload_name.set("Nenhum arquivo sendo enviado")
            self.upload_progressbar.configure(value=0)
            if data.get("paused"):
                detail = "Uploads pausados"
            elif jobs:
                detail = "Aguardando o próximo arquivo da fila"
            else:
                detail = "Fila vazia"
            self.upload_progress_detail.set(detail)

        uploaded_count = len(history)
        self.upload_dashboard_status.set(
            f"Atualizado às {datetime.now().strftime('%H:%M:%S')} · "
            f"{len(jobs)} na fila/em envio · {uploaded_count} sincronizados recentes"
        )

    def _tray_feedback(self, message: str) -> None:
        self.status.set(message)

    def _show_uploads_from_tray(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self._show_uploads()

    def _quit_from_tray(self) -> None:
        if self.session:
            self.session.close()
            self.session = None
        self.root.destroy()

    def _set_auth_controls(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        for control in (
            self.request_code_button,
            self.verify_code_button,
            self.verify_password_button,
        ):
            control.configure(state=state)
        service_groups_enabled = enabled or self.service_active
        self.refresh_groups_button.configure(
            state="normal" if service_groups_enabled else "disabled"
        )
        self.group_combo.configure(
            state="readonly" if service_groups_enabled else "disabled"
        )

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
            if event[0] == "auth_stage":
                if event[1] == "code":
                    self.code_panel.pack(fill="x", pady=(17, 0))
                    self.code.focus_set()
                elif event[1] == "password":
                    self.code_panel.pack(fill="x", pady=(17, 0))
                    self.password_panel.pack(fill="x", pady=(17, 0))
                    self.password.focus_set()
            elif event[0] == "group_diagnostics":
                message = self._group_setup_message(event[1])
                if message:
                    self.group_diagnostics_text.set(message)
                    self.group_diagnostics_panel.pack(
                        fill="x",
                        pady=(14, 0),
                        before=self.group_actions,
                    )
                else:
                    self.group_diagnostics_panel.pack_forget()
            elif event[0] == "authorized":
                self.authenticated = True
                self.code_panel.pack_forget()
                self.password_panel.pack_forget()
                self._show_step(2)
            elif event[0] == "groups":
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
                self._on_group_selected()
            elif event[0] == "upload_snapshot":
                _, data, error = event
                self._upload_snapshot_pending = False
                self._render_upload_dashboard(data, error)
            elif event[0] == "result":
                _, result, error = event
                mounted = self.drive_mounted
                self._set_auth_controls(not self.service_active)
                self.mount_button.configure(state="disabled" if mounted else "normal")
                self.unmount_button.configure(state="normal" if mounted else "disabled")
                if error is not None:
                    self.status.set(f"Erro: {type(error).__name__}: {error}")
                elif self.current_step == 2 and not self.groups:
                    self.status.set(
                        "Nenhum grupo pronto. Siga o aviso abaixo e atualize a lista."
                    )
                else:
                    self.status.set(result)
        self.root.after(100, self._drain_events)

    def _close(self) -> None:
        if self.tray:
            self.root.withdraw()
            self.status.set("TeleVault continua no systray; o drive permanece ativo.")
            return
        if self.session:
            self.session.close()
            self.session = None
        self.root.destroy()


def main() -> int:
    root = tk.Tk()
    TeleVaultDesktop(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
