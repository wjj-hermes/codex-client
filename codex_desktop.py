#!/usr/bin/env python3
"""
Codex Desktop - Full-featured GUI for Codex CLI
Uses codex app-server WebSocket API for multi-turn chat
with all Codex CLI features: review, sessions, settings, images, etc.
"""

import base64
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog
from datetime import datetime
from pathlib import Path

import codex_config
import codex_app_server
import codex_review
from codex_widgets import (
    C, ToolCallWidget, SessionPickerDialog, ReviewDialog,
    SettingsNotebook, MCPTab, FeaturesTab, PluginTab, VoiceTab, DiffViewer,
)

DB_PATH = Path(__file__).parent / "data" / "conversations.db"
DB_PATH.parent.mkdir(exist_ok=True)

APP_PORT = 8080
APP_URL = f"ws://127.0.0.1:{APP_PORT}"

PROXY_TARGET_PATH = Path.home() / ".codex" / "proxy-target.json"


# ── Database ──────────────────────────────────────────────────────────────────

def get_db():
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    conn = get_db()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS conversations (
            id TEXT PRIMARY KEY, title TEXT NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            session_id TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('user','assistant','system','tool','review')),
            content TEXT NOT NULL, timestamp TEXT NOT NULL,
            FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id, id);
    """)
    # Migrate: add session_id column if missing
    try:
        conn.execute("ALTER TABLE conversations ADD COLUMN session_id TEXT DEFAULT ''")
    except sqlite3.OperationalError:
        pass
    conn.commit()
    conn.close()


init_db()


# ── Main Application ─────────────────────────────────────────────────────────

class CodexDesktop:
    def __init__(self, root):
        self.root = root
        self.root.title("Codex Desktop")
        self.root.geometry("1280x800")
        self.root.minsize(1000, 600)
        self.root.configure(bg=C["bg"])

        # State
        self.current_conv_id = None
        self.is_streaming = False
        self._stream_started = False
        self._pending_tool_calls: dict[str, ToolCallWidget] = {}
        self.attached_images: list[str] = []
        self._input_history: list[str] = []
        self._history_idx = -1
        self._search_var = tk.StringVar()
        self._search_placeholder = False
        self._search_var.trace_add("write", lambda *_: self._filter_conversations())
        self._active_thread_id: str | None = None
        self._active_client = None

        # Proxy state
        self.proxy_proc = None
        self.proxy_running = False
        self.proxy_log_file = None

        # Voice state
        self.voice_enabled = False
        self.tts_enabled = False
        self.voice_threshold = 500
        self.asr_client = None
        self.tts_client = None
        self.voice_config = {}
        self._voice_initialized = False
        self._last_response_text = ""
        self._load_voice_config()

        # Config
        self.config = codex_config.read_config_toml()
        self.model = self.config.get("model", "")
        self.provider = self.config.get("model_provider", "")
        self.working_dir = os.getcwd()
        self.approval_policy = "on-request"
        self.sandbox_mode = "workspace-write"
        self.search_enabled = False

        self._load_proxy_config()
        self.app_server = codex_app_server.AppServerManager(port=APP_PORT)

        self._build_ui()
        self.tts_var.set(self.tts_enabled)
        self._bind_shortcuts()
        self.load_conversations()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(300, self._start_all)

    # ── Keyboard shortcuts ────────────────────────────────────────────────────

    def _bind_shortcuts(self):
        self.root.bind("<Control-n>", lambda e: self.new_conversation())
        self.root.bind("<Control-N>", lambda e: self.new_conversation())
        self.root.bind("<Control-w>", lambda e: self.delete_conversation())
        self.root.bind("<Control-W>", lambda e: self.delete_conversation())
        self.root.bind("<Control-l>", lambda e: self.input_text.focus_set())
        self.root.bind("<Control-L>", lambda e: self.input_text.focus_set())
        self.root.bind("<Control-e>", lambda e: self._export_markdown())
        self.root.bind("<Control-E>", lambda e: self._export_markdown())
        self.root.bind("<Control-r>", lambda e: self._open_review())
        self.root.bind("<Control-R>", lambda e: self._open_review())
        self.root.bind("<Control-comma>", lambda e: self._open_settings())
        self.root.bind("<Escape>", lambda e: self._stop_stream())
        self.root.bind("<Control-f>", lambda e: self.search_entry.focus_set())
        self.root.bind("<Control-F>", lambda e: self.search_entry.focus_set())
        # Input history
        self.input_text.bind("<Up>", self._history_up)
        self.input_text.bind("<Down>", self._history_down)

    # ── UI ────────────────────────────────────────────────────────────────────

    def _build_ui(self):
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("TNotebook", background=C["bg"])
        style.configure("TNotebook.Tab", background=C["bg3"], foreground=C["text"],
                        padding=[16, 6], font=("Segoe UI", 10))
        style.map("TNotebook.Tab", background=[("selected", C["bg2"])],
                  foreground=[("selected", C["text"])])
        style.configure("TFrame", background=C["bg"])
        style.configure("TScrollbar", background=C["bg3"],
                        troughcolor=C["bg"], bordercolor=C["bg"],
                        arrowcolor=C["text3"])
        style.configure("TCombobox", fieldbackground=C["bg2"], background=C["bg3"],
                        foreground=C["text"], bordercolor=C["border"],
                        arrowcolor=C["text2"])
        style.map("TCombobox", fieldbackground=[("readonly", C["bg2"])])
        style.configure("Treeview", background=C["bg2"], foreground=C["text"],
                        fieldbackground=C["bg2"], bordercolor=C["border"],
                        font=("Segoe UI", 10))
        style.configure("Treeview.Heading", background=C["bg3"], foreground=C["text2"],
                        font=("Segoe UI", 9, "bold"))
        style.map("Treeview", background=[("selected", C["select"])],
                  foreground=[("selected", C["text"])])

        paned = tk.PanedWindow(self.root, orient=tk.HORIZONTAL, bg=C["border"],
                               sashwidth=2, sashrelief=tk.FLAT)
        paned.pack(fill=tk.BOTH, expand=True)

        # ── Sidebar ───────────────────────────────────────────────────────
        left = tk.Frame(paned, bg=C["sidebar"], width=280)
        paned.add(left, minsize=240)

        logo_frame = tk.Frame(left, bg=C["sidebar"])
        logo_frame.pack(fill=tk.X, padx=16, pady=(20, 8))
        tk.Label(logo_frame, text="CODEX", font=("Segoe UI", 20, "bold"),
                 fg=C["text"], bg=C["sidebar"]).pack(side=tk.LEFT)
        tk.Label(logo_frame, text=" Desktop", font=("Segoe UI", 20),
                 fg=C["text2"], bg=C["sidebar"]).pack(side=tk.LEFT)
        tk.Frame(left, bg=C["border"], height=1).pack(fill=tk.X, padx=16, pady=(0, 12))

        # Search box (at top)
        search_frame = tk.Frame(left, bg=C["sidebar"])
        search_frame.pack(fill=tk.X, padx=12, pady=(0, 10))
        self.search_entry = tk.Entry(search_frame, textvariable=self._search_var,
                                     bg=C["bg2"], fg=C["text3"], font=("Segoe UI", 10),
                                     relief=tk.FLAT, insertbackground=C["text"])
        self.search_entry.pack(fill=tk.X, ipady=6)
        self.search_entry.insert(0, "Search conversations...")
        self._search_placeholder = True
        self.search_entry.bind("<FocusIn>", self._on_search_focus_in)
        self.search_entry.bind("<FocusOut>", self._on_search_focus_out)
        self.search_entry.bind("<KeyRelease>", lambda e: None)

        # Button area
        btn_frame = tk.Frame(left, bg=C["sidebar"])
        btn_frame.pack(fill=tk.X, padx=12, pady=(0, 8))

        new_chat_btn = tk.Button(btn_frame, text="+ New Chat", font=("Segoe UI", 10, "bold"),
                  bg=C["accent_green"], fg="white", relief=tk.FLAT, cursor="hand2",
                  activebackground="#2ea043",
                  command=self.new_conversation)
        new_chat_btn.pack(fill=tk.X, pady=(0, 6))
        self._bind_hover(new_chat_btn, C["accent_green"], "#2ea043")

        btn_row1 = tk.Frame(btn_frame, bg=C["sidebar"])
        btn_row1.pack(fill=tk.X, pady=(0, 4))
        b_resume = tk.Button(btn_row1, text="Resume", font=("Segoe UI", 9),
                  bg=C["bg2"], fg=C["text"], relief=tk.FLAT,
                  command=self._resume_session)
        b_resume.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 3))
        b_fork = tk.Button(btn_row1, text="Fork", font=("Segoe UI", 9),
                  bg=C["bg2"], fg=C["text"], relief=tk.FLAT,
                  command=self._fork_session)
        b_fork.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(3, 0))
        self._bind_hover(b_resume, C["bg2"], C["bg3"])
        self._bind_hover(b_fork, C["bg2"], C["bg3"])

        btn_row2 = tk.Frame(btn_frame, bg=C["sidebar"])
        btn_row2.pack(fill=tk.X, pady=(0, 4))
        b_review = tk.Button(btn_row2, text="Review", font=("Segoe UI", 9),
                  bg=C["bg2"], fg=C["text"], relief=tk.FLAT,
                  command=self._open_review)
        b_review.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 3))
        b_apply = tk.Button(btn_row2, text="Apply", font=("Segoe UI", 9),
                  bg=C["bg2"], fg=C["text"], relief=tk.FLAT,
                  command=self._apply_diff)
        b_apply.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(3, 0))
        self._bind_hover(b_review, C["bg2"], C["bg3"])
        self._bind_hover(b_apply, C["bg2"], C["bg3"])

        btn_row3 = tk.Frame(btn_frame, bg=C["sidebar"])
        btn_row3.pack(fill=tk.X)
        b_export = tk.Button(btn_row3, text="Export", font=("Segoe UI", 9),
                  bg=C["bg2"], fg=C["text"], relief=tk.FLAT,
                  command=self._export_markdown)
        b_export.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 3))
        b_settings = tk.Button(btn_row3, text="Settings", font=("Segoe UI", 9),
                  bg=C["bg2"], fg=C["text"], relief=tk.FLAT,
                  command=self._open_settings)
        b_settings.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(3, 0))
        self._bind_hover(b_export, C["bg2"], C["bg3"])
        self._bind_hover(b_settings, C["bg2"], C["bg3"])

        self.proxy_btn = tk.Button(btn_frame, text="Start Proxy", font=("Segoe UI", 9),
                                   bg=C["bg2"], fg=C["green"], relief=tk.FLAT,
                                   command=self._toggle_proxy)
        self.proxy_btn.pack(fill=tk.X, pady=(6, 0))
        self._bind_hover(self.proxy_btn, C["bg2"], C["bg3"])

        # Status indicators
        ind_frame = tk.Frame(left, bg=C["sidebar"])
        ind_frame.pack(fill=tk.X, padx=12, pady=(0, 8))

        tk.Label(ind_frame, text="Status", font=("Segoe UI", 8),
                 fg=C["text3"], bg=C["sidebar"]).pack(anchor="w", pady=(0, 4))

        proxy_row = tk.Frame(ind_frame, bg=C["sidebar"])
        proxy_row.pack(fill=tk.X, pady=(0, 2))
        self.proxy_dot = tk.Canvas(proxy_row, width=12, height=12,
                                   bg=C["sidebar"], highlightthickness=0)
        self.proxy_dot.pack(side=tk.LEFT)
        self.proxy_dot.create_oval(2, 2, 11, 11, fill=C["red"], outline="")
        self.proxy_label = tk.Label(proxy_row, text="Proxy: Off",
                                    font=("Segoe UI", 9), fg=C["text2"], bg=C["sidebar"])
        self.proxy_label.pack(side=tk.LEFT, padx=(8, 0))

        server_row = tk.Frame(ind_frame, bg=C["sidebar"])
        server_row.pack(fill=tk.X)
        self.server_dot = tk.Canvas(server_row, width=12, height=12,
                                    bg=C["sidebar"], highlightthickness=0)
        self.server_dot.pack(side=tk.LEFT)
        self.server_dot.create_oval(2, 2, 11, 11, fill=C["red"], outline="")
        self.server_label = tk.Label(server_row, text="Server: Off",
                                     font=("Segoe UI", 9), fg=C["text2"], bg=C["sidebar"])
        self.server_label.pack(side=tk.LEFT, padx=(8, 0))

        # Conversation list
        list_frame = tk.Frame(left, bg=C["sidebar"])
        list_frame.pack(fill=tk.BOTH, expand=True, padx=8, pady=(4, 0))

        self.conv_list = tk.Listbox(list_frame, bg=C["sidebar"], fg=C["text"],
                                    selectbackground=C["accent_green"], selectforeground="white",
                                    font=("Segoe UI", 11), relief=tk.FLAT,
                                    highlightthickness=0, activestyle="none", borderwidth=0)
        self.conv_list.pack(fill=tk.BOTH, expand=True)
        self.conv_list.bind("<<ListboxSelect>>", self._on_conv_select)
        self.conv_list.bind("<Double-1>", self._rename_conversation)

        del_btn = tk.Button(left, text="Delete", font=("Segoe UI", 8),
                  bg=C["bg2"], fg=C["red"], relief=tk.FLAT,
                  command=self.delete_conversation)
        del_btn.pack(fill=tk.X, padx=12, pady=(0, 12))
        self._bind_hover(del_btn, C["bg2"], C["bg3"])

        # ── Right panel ───────────────────────────────────────────────────
        right = tk.Frame(paned, bg=C["bg"])
        paned.add(right, minsize=500)

        # Header bar — title left, model + actions right
        header = tk.Frame(right, bg=C["bg2"], height=48)
        header.pack(fill=tk.X)
        header.pack_propagate(False)

        self.chat_title = tk.Label(header, text="Select or create a conversation",
                                   font=("Segoe UI", 13, "bold"), fg=C["text"], bg=C["bg2"])
        self.chat_title.pack(side=tk.LEFT, padx=(16, 0), pady=8)

        # Right side of header: model, actions
        header_right = tk.Frame(header, bg=C["bg2"])
        header_right.pack(side=tk.RIGHT, padx=12, pady=8)

        self.attach_label = tk.Label(header_right, text="", font=("Segoe UI", 8),
                                     fg=C["yellow"], bg=C["bg2"])
        self.attach_label.pack(side=tk.RIGHT, padx=(0, 4))

        b_attach = tk.Button(header_right, text="Attach", font=("Segoe UI", 8),
                  bg=C["bg3"], fg=C["text2"], relief=tk.FLAT,
                  command=self._attach_image)
        b_attach.pack(side=tk.RIGHT, padx=(0, 4))
        self._bind_hover(b_attach, C["bg3"], C["border"])

        self.search_var = tk.BooleanVar(value=False)
        tk.Checkbutton(header_right, text="Search", variable=self.search_var,
                       fg=C["text2"], bg=C["bg2"], selectcolor=C["bg3"],
                       activebackground=C["bg2"], font=("Segoe UI", 8)
                       ).pack(side=tk.RIGHT, padx=(0, 6))

        model_display = self.model if self.model else "default"
        self.model_label = tk.Label(header_right, text=model_display,
                                    font=("Segoe UI", 9), fg=C["text2"], bg=C["bg3"],
                                    cursor="hand2", padx=8, pady=2)
        self.model_label.pack(side=tk.RIGHT, padx=(0, 8))
        self.model_label.bind("<Button-1>", lambda e: self._toggle_model_bar())

        tk.Label(header_right, text="Model", font=("Segoe UI", 8),
                 fg=C["text3"], bg=C["bg2"]).pack(side=tk.RIGHT, padx=(0, 4))

        # Collapsible controls bar (Approval, Sandbox, CWD, Model selector)
        self._controls_visible = False
        self.controls_bar = tk.Frame(right, bg=C["bg3"])

        ctrl_inner = tk.Frame(self.controls_bar, bg=C["bg3"])
        ctrl_inner.pack(fill=tk.X, padx=12, pady=6)

        tk.Label(ctrl_inner, text="Model:", font=("Segoe UI", 8),
                 fg=C["text3"], bg=C["bg3"]).pack(side=tk.LEFT, padx=(0, 2))
        self.model_var = tk.StringVar(value=self.model)
        self.model_var.trace_add("write", lambda *_: self.model_label.config(
            text=self.model_var.get() or "default"))
        ttk.Combobox(ctrl_inner, textvariable=self.model_var, width=20,
                     font=("Segoe UI", 8)).pack(side=tk.LEFT, padx=(0, 12))

        tk.Label(ctrl_inner, text="Approval:", font=("Segoe UI", 8),
                 fg=C["text3"], bg=C["bg3"]).pack(side=tk.LEFT, padx=(0, 2))
        self.approval_var = tk.StringVar(value=self.approval_policy)
        ttk.Combobox(ctrl_inner, textvariable=self.approval_var, width=10,
                     values=["untrusted", "on-request", "never"],
                     font=("Segoe UI", 8), state="readonly").pack(side=tk.LEFT, padx=(0, 12))

        tk.Label(ctrl_inner, text="Sandbox:", font=("Segoe UI", 8),
                 fg=C["text3"], bg=C["bg3"]).pack(side=tk.LEFT, padx=(0, 2))
        self.sandbox_var = tk.StringVar(value=self.sandbox_mode)
        ttk.Combobox(ctrl_inner, textvariable=self.sandbox_var, width=16,
                     values=["read-only", "workspace-write", "danger-full-access"],
                     font=("Segoe UI", 8), state="readonly").pack(side=tk.LEFT, padx=(0, 12))

        tk.Button(ctrl_inner, text="CWD", font=("Segoe UI", 8),
                  bg=C["bg3"], fg=C["text2"], relief=tk.FLAT,
                  command=self._pick_cwd).pack(side=tk.LEFT, padx=(4, 2))
        self.cwd_label = tk.Label(ctrl_inner, text=self._short_path(self.working_dir),
                                  font=("Segoe UI", 8), fg=C["text3"], bg=C["bg3"],
                                  cursor="hand2")
        self.cwd_label.pack(side=tk.LEFT, padx=(0, 8))
        self.cwd_label.bind("<Button-1>", lambda e: self._pick_cwd())

        self._sep_before_chat = tk.Frame(right, bg=C["border"], height=1)
        self._sep_before_chat.pack(fill=tk.X)

        # Chat area
        chat_frame = tk.Frame(right, bg=C["bg"])
        chat_frame.pack(fill=tk.BOTH, expand=True)

        # Pack from bottom up so input area always gets space
        self.status_bar = tk.Label(chat_frame, text="Initializing...",
                                   font=("Segoe UI", 9), fg=C["text3"], bg=C["bg"],
                                   anchor="w")
        self.status_bar.pack(side=tk.BOTTOM, fill=tk.X, padx=24, pady=(0, 4))

        input_area = tk.Frame(chat_frame, bg=C["bg"])
        input_area.pack(side=tk.BOTTOM, fill=tk.X, padx=24, pady=(0, 16))

        input_border = tk.Frame(input_area, bg=C["border"], padx=1, pady=1)
        input_border.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.input_text = tk.Text(input_border, bg=C["bg2"], fg=C["text"],
                                  font=("Segoe UI", 11), relief=tk.FLAT,
                                  height=4, wrap=tk.WORD, insertbackground=C["text"],
                                  borderwidth=0)
        self.input_text.pack(fill=tk.BOTH, expand=True)
        self.input_text.bind("<Return>", self._on_enter)

        btn_col = tk.Frame(input_area, bg=C["bg"])
        btn_col.pack(side=tk.RIGHT, padx=(10, 0))

        self.send_btn = tk.Button(btn_col, text="Send", font=("Segoe UI", 10, "bold"),
                                  bg=C["accent_green"], fg="white", relief=tk.FLAT,
                                  cursor="hand2", activebackground="#2ea043",
                                  command=self.send_message, width=10)
        self.send_btn.pack()
        self._bind_hover(self.send_btn, C["accent_green"], "#2ea043")

        self.stop_btn = tk.Button(btn_col, text="Stop", font=("Segoe UI", 10),
                                  bg=C["red"], fg="white", relief=tk.FLAT,
                                  cursor="hand2", command=self._stop_stream, width=10)
        self._bind_hover(self.stop_btn, C["red"], "#da3633")

        self.mic_btn = tk.Button(btn_col, text="Mic", font=("Segoe UI", 10),
                                  bg=C["bg3"], fg=C["accent"], relief=tk.FLAT,
                                  cursor="hand2", command=self._on_mic_click, width=10)
        self.mic_btn.pack(pady=(6, 0))
        self._bind_hover(self.mic_btn, C["bg3"], C["border"])

        self.tts_var = tk.BooleanVar(value=False)
        tk.Checkbutton(btn_col, text="TTS", variable=self.tts_var,
                        fg=C["text2"], bg=C["bg"], selectcolor=C["bg3"],
                        activebackground=C["bg"], font=("Segoe UI", 8),
                        command=self._on_tts_toggle).pack(pady=(2, 0))

        tk.Frame(chat_frame, bg=C["border"], height=1).pack(side=tk.BOTTOM, fill=tk.X, padx=24, pady=8)

        msg_area = tk.Frame(chat_frame, bg=C["bg"])
        msg_area.pack(fill=tk.BOTH, expand=True, padx=24)

        self.msg_text = tk.Text(msg_area, bg=C["bg"], fg=C["text"],
                                font=("Segoe UI", 11), relief=tk.FLAT,
                                wrap=tk.WORD, state=tk.DISABLED, spacing3=8,
                                borderwidth=0)
        msg_scroll = ttk.Scrollbar(msg_area, command=self.msg_text.yview)
        self.msg_text.configure(yscrollcommand=msg_scroll.set)
        msg_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.msg_text.pack(fill=tk.BOTH, expand=True)

        self.msg_text.tag_configure("u_name", foreground=C["accent"],
                                    font=("Segoe UI", 11, "bold"))
        self.msg_text.tag_configure("a_name", foreground=C["green"],
                                    font=("Segoe UI", 11, "bold"))
        self.msg_text.tag_configure("u_msg", background=C["user_bubble"],
                                    lmargin1=24, lmargin2=24, rmargin=24,
                                    spacing1=4, spacing3=12)
        self.msg_text.tag_configure("a_msg", lmargin1=24, lmargin2=24, rmargin=24,
                                    spacing1=4, spacing3=12)
        self.msg_text.tag_configure("tool", foreground=C["yellow"],
                                    font=("Consolas", 9))
        self.msg_text.tag_configure("err", foreground=C["red"],
                                    font=("Segoe UI", 10))
        self.msg_text.tag_configure("review", foreground=C["accent"],
                                    lmargin1=24, lmargin2=24, rmargin=24,
                                    spacing1=4, spacing3=12)
        self.msg_text.tag_configure("system", foreground=C["text3"],
                                    font=("Segoe UI", 9, "italic"))

    def _short_path(self, p: str, maxlen: int = 30) -> str:
        if len(p) <= maxlen:
            return p
        return "..." + p[-(maxlen - 3):]

    def _bind_hover(self, widget, normal_bg, hover_bg):
        widget.bind("<Enter>", lambda e: widget.config(bg=hover_bg))
        widget.bind("<Leave>", lambda e: widget.config(bg=normal_bg))

    def _on_search_focus_in(self, event):
        if self._search_placeholder:
            self._search_placeholder = False
            self.search_entry.delete(0, tk.END)
            self.search_entry.config(fg=C["text"])

    def _on_search_focus_out(self, event):
        if not self.search_entry.get().strip():
            self._search_placeholder = True
            self.search_entry.delete(0, tk.END)
            self.search_entry.insert(0, "Search conversations...")
            self.search_entry.config(fg=C["text3"])

    def _toggle_model_bar(self):
        if self._controls_visible:
            self.controls_bar.pack_forget()
            self._controls_visible = False
        else:
            self.controls_bar.pack(fill=tk.X, before=self._sep_before_chat)
            self._controls_visible = True

    def _pick_cwd(self):
        d = filedialog.askdirectory(initialdir=self.working_dir)
        if d:
            self.working_dir = d
            self.cwd_label.config(text=self._short_path(d))

    def _attach_image(self):
        filetypes = [
            ("Image files", "*.png *.jpg *.jpeg *.gif *.webp *.bmp"),
            ("All files", "*.*"),
        ]
        files = filedialog.askopenfilenames(filetypes=filetypes)
        for f in files:
            if f not in self.attached_images:
                self.attached_images.append(f)
        self._update_attach_label()

    def _update_attach_label(self):
        if self.attached_images:
            names = [Path(f).name for f in self.attached_images]
            self.attach_label.config(text=f"📎 {', '.join(names)}")
            self.attach_label.pack(side=tk.RIGHT, padx=(0, 4))
        else:
            self.attach_label.pack_forget()

    # ── Proxy config ───────────────────────────────────────────────────────────

    def _load_proxy_config(self):
        self.proxy_model = self.model
        self.proxy_base_url = ""
        self.proxy_api_key = ""
        if PROXY_TARGET_PATH.exists():
            try:
                d = json.loads(PROXY_TARGET_PATH.read_text("utf-8"))
                self.proxy_model = d.get("model", self.proxy_model)
                self.proxy_base_url = d.get("base_url", "")
                self.proxy_api_key = d.get("api_key", "")
            except Exception:
                pass

    def _save_proxy_config(self):
        PROXY_TARGET_PATH.parent.mkdir(parents=True, exist_ok=True)
        PROXY_TARGET_PATH.write_text(json.dumps({
            "model": self.proxy_model,
            "base_url": self.proxy_base_url.rstrip("/"),
            "api_key": self.proxy_api_key,
        }, indent=2), "utf-8")

    # ── Proxy lifecycle ────────────────────────────────────────────────────────

    def _toggle_proxy(self):
        if self.proxy_running:
            self._stop_proxy()
        else:
            threading.Thread(target=self._start_proxy, daemon=True).start()

    def _start_proxy(self):
        self._log_status("Starting proxy...")
        proxy_script = None
        for candidate in [
            Path("D:/CodexProxy/codex-proxy.py"),
            Path.home() / "CodexProxy" / "codex-proxy.py",
            Path(__file__).parent / "codex-proxy.py",
        ]:
            if candidate.exists():
                proxy_script = candidate
                break

        if not proxy_script:
            self.root.after(0, lambda: self._update_proxy_status(False, "Proxy script not found"))
            return

        self._kill_process("codex-proxy")
        time.sleep(0.3)

        try:
            log_path = os.path.join(os.environ.get("TEMP", "/tmp"), "codex-proxy.log")
            self.proxy_log_file = open(log_path, "w", encoding="utf-8")
            env = os.environ.copy()
            env["PROXY_TARGET_MODEL"] = self.proxy_model
            env["PROXY_TARGET_BASE_URL"] = self.proxy_base_url
            env["PROXY_TARGET_API_KEY"] = self.proxy_api_key
            self.proxy_proc = subprocess.Popen(
                [sys.executable, str(proxy_script)],
                stdout=self.proxy_log_file, stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW,
                env=env,
            )
            # Wait for proxy to be ready (up to 10 seconds)
            proxy_ready = False
            for i in range(20):
                time.sleep(0.5)
                if self.proxy_proc and self.proxy_proc.poll() is not None:
                    break
                try:
                    import urllib.request
                    urllib.request.urlopen("http://127.0.0.1:9777/health", timeout=2)
                    proxy_ready = True
                    break
                except Exception:
                    pass

            if proxy_ready:
                self.proxy_running = True
                self.root.after(0, lambda: self._update_proxy_status(True, "Proxy: On"))
                self.root.after(500, self._start_server)
            else:
                self.root.after(0, lambda: self._update_proxy_status(False, "Proxy failed to start"))
        except Exception as e:
            self.root.after(0, lambda: self._update_proxy_status(False, f"Proxy error: {e}"))

    def _stop_proxy(self):
        if self.proxy_proc:
            try:
                self.proxy_proc.terminate()
                self.proxy_proc.wait(timeout=5)
            except Exception:
                try:
                    self.proxy_proc.kill()
                except Exception:
                    pass
            self.proxy_proc = None
        if self.proxy_log_file:
            try:
                self.proxy_log_file.close()
            except Exception:
                pass
            self.proxy_log_file = None
        self.proxy_running = False
        self._update_proxy_status(False, "Proxy: Off")

    def _update_proxy_status(self, running: bool, text: str = ""):
        if running:
            self.proxy_dot.create_oval(2, 2, 11, 11, fill=C["green"], outline="")
            self.proxy_label.config(text=text or "Proxy: On", fg=C["green"])
            self.proxy_btn.config(text="Stop Proxy", fg=C["red"])
        else:
            self.proxy_dot.create_oval(2, 2, 11, 11, fill=C["red"], outline="")
            self.proxy_label.config(text=text or "Proxy: Off", fg=C["text2"])
            self.proxy_btn.config(text="Start Proxy", fg=C["green"])

    def _kill_process(self, name: str):
        try:
            ps = (f"Get-CimInstance Win32_Process | "
                  f"Where-Object {{ $_.CommandLine -like '*{name}*' }} | "
                  f"ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force }}")
            subprocess.run(["powershell", "-Command", ps],
                           capture_output=True, timeout=10)
        except Exception:
            pass

    # ── Voice ──────────────────────────────────────────────────────────────────

    def _load_voice_config(self):
        try:
            from codex_voice import load_voice_config
            self.voice_config = load_voice_config()
            self.tts_enabled = self.voice_config.get("auto_tts", False)
            print(f"[DEBUG] voice_config loaded: {self.voice_config}")
        except Exception as e:
            print(f"[DEBUG] _load_voice_config failed: {e}")
            self.voice_config = {}

    def _save_voice_config(self):
        try:
            from codex_voice import save_voice_config
            save_voice_config(self.voice_config)
        except ImportError:
            pass

    def _init_voice(self, cfg: dict = None):
        """Initialize voice subsystem (ASR + TTS clients, pygame mixer)."""
        print("[DEBUG] _init_voice called")
        if cfg:
            self.voice_config.update(cfg)
            self._save_voice_config()

        try:
            import pygame
            if not pygame.mixer.get_init():
                pygame.mixer.init()
            print("[DEBUG] pygame mixer initialized")
        except Exception as e:
            print(f"[DEBUG] pygame init failed: {e}")
            self._log_status(f"pygame init failed: {e}")
            return False

        try:
            from codex_voice import make_tencent_clients
            self.asr_client, self.tts_client = make_tencent_clients(self.voice_config)
            self.voice_enabled = True
            self._voice_initialized = True
            print(f"[DEBUG] Voice initialized, asr={self.asr_client}, tts={self.tts_client}")
            self._log_status("Voice initialized")
            return True
        except Exception as e:
            print(f"[DEBUG] Voice init failed: {e}")
            self._log_status(f"Voice init failed: {e}")
            return False

    def _auto_init_voice(self):
        """Auto-initialize voice in background thread with GUI feedback."""
        def _do():
            self._log_status("正在初始化语音系统...")
            print("[DEBUG] _auto_init_voice thread started")
            ok = self._init_voice()
            print(f"[DEBUG] _auto_init_voice result: {ok}")
            if ok:
                self._log_status("语音系统就绪 - 点击 Mic 按钮说话")
            else:
                self._log_status("语音初始化失败，请检查 Settings -> Voice 配置")
        threading.Thread(target=_do, daemon=True).start()

    def _calibrate_mic(self):
        """Calibrate microphone threshold in background."""
        def _do():
            try:
                from codex_voice import calibrate_microphone
                self.voice_threshold = calibrate_microphone(
                    status_callback=lambda msg: self._log_status(msg)
                )
            except Exception as e:
                self._log_status(f"Calibration failed: {e}")
        threading.Thread(target=_do, daemon=True).start()

    def _on_mic_click(self):
        """Handle mic button click — start voice input in background."""
        if not self.voice_enabled:
            if not self._voice_initialized:
                self._log_status("Voice not configured. Open Settings -> Voice tab.")
                return
            self._log_status("Voice not available")
            return
        if self.is_streaming:
            return

        self.mic_btn.config(state=tk.DISABLED, fg=C["text3"])
        self._log_status("Listening...")
        threading.Thread(target=self._voice_input_thread, daemon=True).start()

    def _voice_input_thread(self):
        """Background thread: record audio -> ASR -> insert text into input."""
        try:
            from codex_voice import record_audio, speech_to_text
            np_audio = record_audio(self.voice_threshold,
                                     status_callback=lambda msg: self._log_status(msg))
            if np_audio is None:
                self.root.after(0, lambda: self.mic_btn.config(state=tk.NORMAL, fg=C["accent"]))
                return

            self.root.after(0, lambda: self._log_status("Recognizing..."))
            text = speech_to_text(np_audio, self.asr_client)
            if text:
                self.root.after(0, lambda: self._insert_voice_text(text))
            else:
                self.root.after(0, lambda: self._log_status("No text recognized"))
        except Exception as e:
            self.root.after(0, lambda: self._log_status(f"Voice error: {e}"))
        finally:
            self.root.after(0, lambda: self.mic_btn.config(state=tk.NORMAL, fg=C["accent"]))

    def _insert_voice_text(self, text: str):
        """Insert recognized text into input box and auto-send."""
        self.input_text.delete("1.0", tk.END)
        self.input_text.insert("1.0", text)
        self.send_message()

    def _on_tts_toggle(self):
        self.tts_enabled = self.tts_var.get()
        self.voice_config["auto_tts"] = self.tts_enabled
        self._save_voice_config()

    def _voice_tts(self, text: str):
        """Play TTS for response text in background thread."""
        print(f"[DEBUG] _voice_tts called, tts_client={self.tts_client}, text_len={len(text) if text else 0}")
        if not self.tts_client or not text:
            return
        def _do():
            try:
                from codex_voice import text_to_speech
                print(f"[DEBUG] Calling text_to_speech with voice_type={self.voice_config.get('tts_voice_type', 0)}")
                text_to_speech(text, self.tts_client,
                               self.voice_config.get("tts_voice_type", 0))
                print("[DEBUG] TTS playback finished")
            except Exception as e:
                print(f"[DEBUG] TTS error: {e}")
        threading.Thread(target=_do, daemon=True).start()

    # ── Server lifecycle ──────────────────────────────────────────────────────

    def _start_all(self):
        # Check if proxy is already running on port 9777
        proxy_already_running = False
        try:
            import urllib.request
            urllib.request.urlopen("http://127.0.0.1:9777/health", timeout=2)
            proxy_already_running = True
        except Exception:
            pass

        if self.provider == "proxy":
            if proxy_already_running:
                self.proxy_running = True
                self._update_proxy_status(True, "Proxy: On")
                self._start_server()
            else:
                threading.Thread(target=self._start_proxy, daemon=True).start()
        else:
            self._start_server()

    def _start_server(self):
        def _do():
            ok = self.app_server.start()
            self.root.after(0, lambda: self._update_server_status(ok))
        threading.Thread(target=_do, daemon=True).start()

    def _update_server_status(self, running: bool):
        if running:
            self.server_dot.create_oval(2, 2, 11, 11, fill=C["green"], outline="")
            self.server_label.config(text="Server: On", fg=C["green"])
            self.status_bar.config(text="Ready")
            # Auto-init voice if credentials configured
            print(f"[DEBUG] voice_config: {self.voice_config}")
            if self.voice_config.get("tencent_secret_id") and self.voice_config.get("tencent_secret_key"):
                print("[DEBUG] Auto-init voice in 500ms...")
                self.root.after(500, lambda: self._auto_init_voice())
        else:
            self.server_dot.create_oval(2, 2, 11, 11, fill=C["red"], outline="")
            self.server_label.config(text="Server: Off", fg=C["red"])
            self.status_bar.config(text="Failed to start app-server")

    def _log_status(self, msg: str):
        self.root.after(0, lambda: self.status_bar.config(text=msg))

    # ── Conversations ─────────────────────────────────────────────────────────

    def load_conversations(self):
        self.conv_list.delete(0, tk.END)
        conn = get_db()
        rows = conn.execute("SELECT id, title FROM conversations ORDER BY updated_at DESC").fetchall()
        conn.close()
        self.conversations = {r["id"]: r["title"] for r in rows}
        for r in rows:
            self.conv_list.insert(tk.END, r["title"])

    def new_conversation(self):
        cid = str(uuid.uuid4())
        now = datetime.now().isoformat()
        conn = get_db()
        conn.execute("INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?,?,?,?)",
                     (cid, "New Chat", now, now))
        conn.commit()
        conn.close()
        self.load_conversations()
        self._select(cid)
        self.input_text.focus_set()

    def _on_conv_select(self, event):
        sel = self.conv_list.curselection()
        if not sel:
            return
        title = self.conv_list.get(sel[0])
        for cid, t in self.conversations.items():
            if t == title:
                self._select(cid)
                break

    def _filter_conversations(self):
        if not hasattr(self, 'conv_list'):
            return
        if self._search_placeholder:
            query = ""
        else:
            query = self._search_var.get().lower().strip()
        self.conv_list.delete(0, tk.END)
        for cid, title in self.conversations.items():
            if not query or query in title.lower():
                self.conv_list.insert(tk.END, title)

    def _history_up(self, event):
        if not self._input_history:
            return "break"
        if self._history_idx < len(self._input_history) - 1:
            self._history_idx += 1
        self.input_text.delete("1.0", tk.END)
        self.input_text.insert("1.0", self._input_history[-(self._history_idx + 1)])
        return "break"

    def _history_down(self, event):
        if not self._input_history:
            return "break"
        if self._history_idx > 0:
            self._history_idx -= 1
            self.input_text.delete("1.0", tk.END)
            self.input_text.insert("1.0", self._input_history[-(self._history_idx + 1)])
        else:
            self._history_idx = -1
            self.input_text.delete("1.0", tk.END)
        return "break"

    def _select(self, cid):
        self.current_conv_id = cid
        self._close_client()
        self.chat_title.config(text=self.conversations.get(cid, "Chat"))
        self._load_msgs()

    def _rename_conversation(self, event):
        sel = self.conv_list.curselection()
        if not sel or not self.current_conv_id:
            return
        new_title = simpledialog.askstring("Rename", "New title:",
                                           initialvalue=self.conversations.get(self.current_conv_id, ""))
        if new_title:
            conn = get_db()
            conn.execute("UPDATE conversations SET title=? WHERE id=?",
                         (new_title, self.current_conv_id))
            conn.commit()
            conn.close()
            self.conversations[self.current_conv_id] = new_title
            self.load_conversations()

    def delete_conversation(self):
        if not self.current_conv_id:
            return
        conn = get_db()
        conn.execute("DELETE FROM messages WHERE conversation_id=?", (self.current_conv_id,))
        conn.execute("DELETE FROM conversations WHERE id=?", (self.current_conv_id,))
        conn.commit()
        conn.close()
        self.current_conv_id = None
        self.chat_title.config(text="Select or create a conversation")
        self.msg_text.config(state=tk.NORMAL)
        self.msg_text.delete("1.0", tk.END)
        self.msg_text.config(state=tk.DISABLED)
        self.load_conversations()

    def _load_msgs(self):
        if not self.current_conv_id:
            return
        self.msg_text.config(state=tk.NORMAL)
        self.msg_text.delete("1.0", tk.END)
        conn = get_db()
        rows = conn.execute(
            "SELECT role, content FROM messages WHERE conversation_id=? ORDER BY id",
            (self.current_conv_id,)
        ).fetchall()
        conn.close()
        for r in rows:
            self._show_msg(r["role"], r["content"])
        self.msg_text.config(state=tk.DISABLED)
        self.msg_text.see(tk.END)

    def _show_msg(self, role, content):
        if role == "user":
            self.msg_text.insert(tk.END, "You\n", "u_name")
            self.msg_text.insert(tk.END, content + "\n\n", "u_msg")
        elif role == "assistant":
            self.msg_text.insert(tk.END, "Codex\n", "a_name")
            self.msg_text.insert(tk.END, content + "\n\n", "a_msg")
        elif role == "tool":
            self.msg_text.insert(tk.END, "[Tool] " + content + "\n\n", "tool")
        elif role == "review":
            self.msg_text.insert(tk.END, "Code Review\n", "a_name")
            self.msg_text.insert(tk.END, content + "\n\n", "review")
        elif role == "system":
            self.msg_text.insert(tk.END, content + "\n", "system")

    # ── Send message ──────────────────────────────────────────────────────────

    def _on_enter(self, event):
        if not (event.state & 0x1):
            self.send_message()
            return "break"

    def _handle_slash_command(self, prompt: str):
        parts = prompt.split(None, 1)
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd == "/diff":
            self._show_diff()
        elif cmd == "/apply":
            self._apply_diff()
        elif cmd == "/model":
            if arg:
                self.model_var.set(arg)
                self._show_system_msg(f"Model set to: {arg}")
            else:
                self._show_system_msg(f"Current model: {self.model_var.get()}")
        elif cmd == "/approval":
            if arg and arg in ("untrusted", "on-request", "never"):
                self.approval_var.set(arg)
                self._show_system_msg(f"Approval policy set to: {arg}")
            else:
                self._show_system_msg(f"Current approval: {self.approval_var.get()}")
        elif cmd == "/sandbox":
            if arg and arg in ("read-only", "workspace-write", "danger-full-access"):
                self.sandbox_var.set(arg)
                self._show_system_msg(f"Sandbox mode set to: {arg}")
            else:
                self._show_system_msg(f"Current sandbox: {self.sandbox_var.get()}")
        elif cmd == "/review":
            self._open_review()
        elif cmd == "/export":
            self._export_markdown()
        elif cmd == "/clear":
            if self.current_conv_id:
                conn = get_db()
                conn.execute("DELETE FROM messages WHERE conversation_id=?", (self.current_conv_id,))
                conn.commit()
                conn.close()
                self._load_msgs()
                self._show_system_msg("Conversation cleared.")
        elif cmd == "/help":
            help_text = (
                "Available commands:\n"
                "  /diff          - Show current diff\n"
                "  /apply         - Apply latest diff\n"
                "  /model [name]  - Show/set model\n"
                "  /approval [p]  - Show/set approval (untrusted/on-request/never)\n"
                "  /sandbox [m]   - Show/set sandbox (read-only/workspace-write/danger-full-access)\n"
                "  /review        - Open code review dialog\n"
                "  /export        - Export conversation to markdown\n"
                "  /clear         - Clear current conversation\n"
                "  /help          - Show this help"
            )
            self._show_system_msg(help_text)
        else:
            self._show_system_msg(f"Unknown command: {cmd}. Type /help for available commands.")

    def _show_diff(self):
        threading.Thread(target=self._run_diff, daemon=True).start()

    def _run_diff(self):
        out, err, rc = codex_config.get_diff()
        if rc == 0 and out.strip():
            self.root.after(0, lambda: self._display_diff(out))
        else:
            msg = err.strip() or out.strip() or "No diff available."
            self.root.after(0, lambda: self._show_system_msg(msg))

    def _display_diff(self, diff_text: str):
        self.msg_text.config(state=tk.NORMAL)
        widget = DiffViewer(self.msg_text, diff_text)
        self.msg_text.window_create(tk.END, window=widget)
        self.msg_text.insert(tk.END, "\n")
        self.msg_text.config(state=tk.DISABLED)
        self.msg_text.see(tk.END)

    def send_message(self):
        if self.is_streaming or not self.current_conv_id:
            return
        prompt = self.input_text.get("1.0", tk.END).strip()
        if not prompt:
            return
        self.input_text.delete("1.0", tk.END)

        # Save to input history
        if prompt not in self._input_history:
            self._input_history.append(prompt)
        self._history_idx = -1

        # Handle slash commands
        if prompt.startswith("/"):
            self._handle_slash_command(prompt)
            return

        # Save user message
        conn = get_db()
        conn.execute("INSERT INTO messages (conversation_id, role, content, timestamp) VALUES (?,?,?,?)",
                     (self.current_conv_id, "user", prompt, datetime.now().isoformat()))
        cnt = conn.execute("SELECT COUNT(*) as c FROM messages WHERE conversation_id=?",
                           (self.current_conv_id,)).fetchone()["c"]
        if cnt == 1:
            title = prompt[:40] + ("..." if len(prompt) > 40 else "")
            conn.execute("UPDATE conversations SET title=? WHERE id=?",
                         (title, self.current_conv_id))
            self.conversations[self.current_conv_id] = title
            self.load_conversations()
        conn.execute("UPDATE conversations SET updated_at=? WHERE id=?",
                     (datetime.now().isoformat(), self.current_conv_id))
        conn.commit()
        conn.close()

        self.msg_text.config(state=tk.NORMAL)
        self._show_msg("user", prompt)
        self.msg_text.config(state=tk.DISABLED)
        self.msg_text.see(tk.END)

        self.is_streaming = True
        self._stream_started = False
        self._pending_tool_calls.clear()
        self.send_btn.pack_forget()
        self.stop_btn.pack()
        self.status_bar.config(text="Thinking...")

        model = self.model_var.get()
        approval = self.approval_var.get()
        sandbox = self.sandbox_var.get()
        cwd = self.working_dir
        search = self.search_var.get()

        threading.Thread(
            target=self._stream_response,
            args=(prompt, model, approval, sandbox, cwd, search),
            daemon=True,
        ).start()

    def _stop_stream(self):
        self.is_streaming = False

    def _ensure_client(self, model, provider, approval, sandbox, cwd, search):
        """Ensure we have an active WebSocket client and thread."""
        if self._active_client is not None and self._active_thread_id is not None:
            # Verify the connection is still alive
            ws = self._active_client.ws
            if ws and ws.connected:
                return self._active_client, self._active_thread_id
            # Connection is dead, clean up and reconnect
            self._close_client()

        client = codex_app_server.AppServerClient(url=APP_URL)
        if not client.connect():
            return None, None

        thread_id = client.start_thread(
            model=model, provider=provider,
            approval_policy=approval, sandbox=sandbox,
            cwd=cwd, search=search,
        )
        if not thread_id:
            client.close()
            return None, None

        self._active_client = client
        self._active_thread_id = thread_id
        return client, thread_id

    def _close_client(self):
        if self._active_client:
            try:
                self._active_client.close()
            except Exception:
                pass
        self._active_client = None
        self._active_thread_id = None

    def _stream_response(self, prompt, model, approval, sandbox, cwd, search):
        full = ""
        tool_calls = []
        try:
            client, thread_id = self._ensure_client(model, self.provider, approval, sandbox, cwd, search)
            if not client:
                self.root.after(0, lambda: self._s_err("Failed to connect to app-server. Is the server running?"))
                return

            input_items = [{"type": "text", "text": prompt}]

            # Add images
            for img_path in self.attached_images:
                try:
                    with open(img_path, "rb") as f:
                        img_data = base64.b64encode(f.read()).decode()
                    ext = Path(img_path).suffix.lower().lstrip(".")
                    mime = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
                            "gif": "image/gif", "webp": "image/webp"}.get(ext, "image/png")
                    input_items.append({
                        "type": "image",
                        "image_url": f"data:{mime};base64,{img_data}",
                    })
                except Exception as e:
                    self.root.after(0, lambda e=e: self._s_err(f"Image error: {e}"))
            self.root.after(0, self._clear_attachments)

            self.root.after(0, lambda: self.status_bar.config(text="Generating..."))
            client.start_turn(thread_id, input_items)

            while self.is_streaming:
                event = client.read_event(timeout=60)
                if event is None:
                    if not self.is_streaming:
                        break
                    continue

                method = event.get("method", "")
                params = event.get("params", {})

                # Skip responses to our own requests
                if "id" in event and "method" not in event:
                    if "error" in event:
                        self.root.after(0, lambda e=event: self._s_err(f"Error: {e.get('error')}"))
                    continue

                if method == "item/agentMessage/delta":
                    delta = params.get("delta", "")
                    if delta:
                        full += delta
                        self.root.after(0, lambda d=delta: self._s_text(d))

                elif method == "item/completed":
                    item = params.get("item", {})
                    item_type = item.get("type", "")

                    if item_type == "functionCall":
                        name = item.get("name", "")
                        args = item.get("arguments", "")
                        call_id = item.get("callId", "")
                        tool_calls.append({"name": name, "arguments": args, "callId": call_id})
                        self.root.after(0, lambda n=name, a=args, cid=call_id: self._s_tool(n, a, cid))

                    elif item_type == "functionCallOutput":
                        output = item.get("output", "")
                        call_id = item.get("callId", "")
                        self.root.after(0, lambda cid=call_id, o=output: self._s_tool_result(cid, o))

                    elif item_type == "agentMessage":
                        content = item.get("content", [])
                        text = "".join(c.get("text", "") for c in content if c.get("type") == "text")
                        if text and not full:
                            full = text
                            self.root.after(0, lambda t=text: self._s_text(t))

                elif method == "warning":
                    msg = params.get("message", "")
                    if msg:
                        self.root.after(0, lambda m=msg: self._log_status(f"Warning: {m}"))

                elif method in ("turn/completed", "turn/failed"):
                    if method == "turn/failed":
                        err = params.get("error", {})
                        self.root.after(0, lambda e=err: self._s_err(f"Turn failed: {e}"))
                    break

        except Exception as e:
            self.root.after(0, lambda: self._s_err(str(e)))
            self._close_client()

        if full:
            conn = get_db()
            conn.execute("INSERT INTO messages (conversation_id, role, content, timestamp) VALUES (?,?,?,?)",
                         (self.current_conv_id, "assistant", full, datetime.now().isoformat()))
            conn.commit()
            conn.close()
            self._last_response_text = full

        self.root.after(0, self._s_done)

    def _clear_attachments(self):
        self.attached_images.clear()
        self._update_attach_label()

    # ── Stream UI callbacks ───────────────────────────────────────────────────

    def _s_text(self, t):
        self.msg_text.config(state=tk.NORMAL)
        if not self._stream_started:
            self._stream_started = True
            self.msg_text.insert(tk.END, "Codex\n", "a_name")
        self.msg_text.insert(tk.END, t)
        self.msg_text.config(state=tk.DISABLED)
        self.msg_text.see(tk.END)

    def _s_tool(self, name, arguments, call_id):
        self.msg_text.config(state=tk.NORMAL)
        self.msg_text.insert(tk.END, "\n")
        widget = ToolCallWidget(self.msg_text, tool_name=name, arguments=arguments)
        widget.set_running()
        self._pending_tool_calls[call_id] = widget
        self.msg_text.window_create(tk.END, window=widget)
        self.msg_text.insert(tk.END, "\n")
        self.msg_text.config(state=tk.DISABLED)
        self.msg_text.see(tk.END)

    def _s_tool_result(self, call_id, output):
        widget = self._pending_tool_calls.get(call_id)
        if widget:
            widget.set_output(output)
        else:
            self.msg_text.config(state=tk.NORMAL)
            self.msg_text.insert(tk.END, f"[Result] {output[:500]}\n", "tool")
            self.msg_text.config(state=tk.DISABLED)
        self.msg_text.see(tk.END)

    def _s_err(self, e):
        self.msg_text.config(state=tk.NORMAL)
        self.msg_text.insert(tk.END, f"\n[Error] {e}\n", "err")
        self.msg_text.config(state=tk.DISABLED)

    def _s_done(self):
        self.msg_text.config(state=tk.NORMAL)
        self.msg_text.insert(tk.END, "\n\n")
        self.msg_text.config(state=tk.DISABLED)
        self._stream_started = False
        self.is_streaming = False
        self._pending_tool_calls.clear()
        self.stop_btn.pack_forget()
        self.send_btn.pack()
        self.status_bar.config(text="Ready")

        # Auto TTS: read response aloud
        print(f"[DEBUG] _s_done: tts_enabled={self.tts_enabled}, has_text={bool(self._last_response_text)}, tts_client={self.tts_client}")
        if self.tts_enabled and self._last_response_text and self.tts_client:
            import re
            clean = re.sub(r"<thinking>.*?</thinking>", "", self._last_response_text, flags=re.DOTALL).strip()
            if clean:
                print(f"[DEBUG] Triggering TTS for {len(clean)} chars")
                self._voice_tts(clean)
        self._last_response_text = ""

    # ── Session resume / fork ─────────────────────────────────────────────────

    def _resume_session(self):
        dialog = SessionPickerDialog(self.root, "Resume Session")
        self.root.wait_window(dialog)
        if dialog.selected_session_id:
            self._do_session_action(dialog.selected_session_id, dialog.selected_session_file, "resume")

    def _fork_session(self):
        dialog = SessionPickerDialog(self.root, "Fork Session")
        self.root.wait_window(dialog)
        if dialog.selected_session_id:
            self._do_session_action(dialog.selected_session_id, dialog.selected_session_file, "fork")

    def _do_session_action(self, session_id: str, session_file: str, action: str):
        """Resume or fork a session by loading its history and creating a new conversation."""
        cid = str(uuid.uuid4())
        now = datetime.now().isoformat()
        prefix = "Resumed" if action == "resume" else "Forked"
        title = f"{prefix}: {session_id[:12]}..."

        conn = get_db()
        conn.execute(
            "INSERT INTO conversations (id, title, created_at, updated_at, session_id) VALUES (?,?,?,?,?)",
            (cid, title, now, now, session_id)
        )
        conn.commit()
        conn.close()

        self.load_conversations()
        self._select(cid)

        # Load session history from the JSONL file
        if session_file and Path(session_file).exists():
            history = self._parse_session_history(session_file)
            if history:
                conn = get_db()
                for role, content in history:
                    conn.execute(
                        "INSERT INTO messages (conversation_id, role, content, timestamp) VALUES (?,?,?,?)",
                        (cid, role, content, now)
                    )
                conn.commit()
                conn.close()
                self._load_msgs()
                self.msg_text.config(state=tk.NORMAL)
                self.msg_text.insert(tk.END, f"\n[{prefix} from session {session_id[:16]}...]\n\n", "system")
                self.msg_text.config(state=tk.DISABLED)
                self.msg_text.see(tk.END)
                return

        # Fallback: just show a system message
        self.msg_text.config(state=tk.NORMAL)
        self.msg_text.insert(tk.END, f"[{prefix} session {session_id[:16]}...]\n"
                             "Type a message to continue this session.\n\n", "system")
        self.msg_text.config(state=tk.DISABLED)

    def _parse_session_history(self, session_file: str) -> list[tuple[str, str]]:
        """Parse a Codex session JSONL file and extract user/assistant messages."""
        history = []
        try:
            with open(session_file, "r", encoding="utf-8") as f:
                for line in f:
                    try:
                        entry = json.loads(line)
                        etype = entry.get("type", "")
                        payload = entry.get("payload", {})

                        if etype == "user_message":
                            text = payload.get("text", "")
                            if text:
                                history.append(("user", text))

                        elif etype == "agent_message":
                            content = payload.get("content", [])
                            if isinstance(content, list):
                                text = "".join(c.get("text", "") for c in content if c.get("type") == "text")
                            elif isinstance(content, str):
                                text = content
                            else:
                                text = ""
                            if text:
                                history.append(("assistant", text))

                        elif etype == "message":
                            role = payload.get("role", "")
                            content = payload.get("content", "")
                            if isinstance(content, list):
                                text = "".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
                            elif isinstance(content, str):
                                text = content
                            else:
                                text = ""
                            if text and role in ("user", "assistant"):
                                history.append((role, text))
                    except (json.JSONDecodeError, KeyError):
                        continue
        except Exception:
            pass
        return history[-50:]  # Last 50 messages to avoid overload

    # ── Apply diff ────────────────────────────────────────────────────────────

    def _apply_diff(self):
        """Apply the latest Codex diff via codex apply."""
        cwd = self.working_dir
        self.status_bar.config(text="Applying diff...")
        threading.Thread(target=self._run_apply, args=(cwd,), daemon=True).start()

    def _run_apply(self, cwd: str):
        out, err, rc = codex_config.run_codex_cmd(["apply"], timeout=60)
        if rc == 0:
            result = out.strip() or "Diff applied successfully."
        else:
            result = f"[Apply Error] {err or out or 'Unknown error'}"

        if self.current_conv_id:
            conn = get_db()
            conn.execute("INSERT INTO messages (conversation_id, role, content, timestamp) VALUES (?,?,?,?)",
                         (self.current_conv_id, "system", result, datetime.now().isoformat()))
            conn.commit()
            conn.close()

        self.root.after(0, lambda: self._show_system_msg(result))

    def _show_system_msg(self, msg: str):
        self.msg_text.config(state=tk.NORMAL)
        self.msg_text.insert(tk.END, msg + "\n\n", "system")
        self.msg_text.config(state=tk.DISABLED)
        self.msg_text.see(tk.END)
        self.status_bar.config(text="Ready")

    # ── Export to Markdown ────────────────────────────────────────────────────

    def _export_markdown(self):
        """Export current conversation to a Markdown file."""
        if not self.current_conv_id:
            return
        conn = get_db()
        rows = conn.execute(
            "SELECT role, content, timestamp FROM messages WHERE conversation_id=? ORDER BY id",
            (self.current_conv_id,)
        ).fetchall()
        conn.close()

        if not rows:
            return

        title = self.conversations.get(self.current_conv_id, "conversation")
        safe_title = "".join(c for c in title if c.isalnum() or c in " _-").strip()[:50]

        filepath = filedialog.asksaveasfilename(
            defaultextension=".md",
            filetypes=[("Markdown", "*.md"), ("All files", "*.*")],
            initialfile=f"{safe_title}.md",
        )
        if not filepath:
            return

        lines = [f"# {title}\n"]
        for r in rows:
            role = r["role"]
            ts = r["timestamp"][:19] if r["timestamp"] else ""
            if role == "user":
                lines.append(f"\n## You ({ts})\n\n{r['content']}\n")
            elif role == "assistant":
                lines.append(f"\n## Codex ({ts})\n\n{r['content']}\n")
            elif role == "tool":
                lines.append(f"\n### Tool Output\n\n```\n{r['content']}\n```\n")
            elif role == "review":
                lines.append(f"\n## Code Review ({ts})\n\n{r['content']}\n")
            elif role == "system":
                lines.append(f"\n> {r['content']}\n")

        Path(filepath).write_text("\n".join(lines), "utf-8")
        self.status_bar.config(text=f"Exported to {filepath}")

    # ── Code review ───────────────────────────────────────────────────────────

    def _open_review(self):
        dialog = ReviewDialog(self.root, self.working_dir)
        self.root.wait_window(dialog)
        if dialog.review_type:
            self.is_streaming = True
            self.send_btn.config(state=tk.DISABLED)
            self.status_bar.config(text="Running review...")
            threading.Thread(
                target=self._run_review,
                args=(dialog.review_type, dialog.review_param),
                daemon=True,
            ).start()

    def _run_review(self, review_type, param):
        cwd = self.working_dir
        if review_type == "uncommitted":
            result = codex_review.review_uncommitted(cwd)
        elif review_type == "commit" and param:
            result = codex_review.review_commit(cwd, param)
        elif review_type == "branch" and param:
            result = codex_review.review_branch(cwd, param)
        else:
            result = "[Error] Invalid review parameters"

        if self.current_conv_id:
            conn = get_db()
            conn.execute("INSERT INTO messages (conversation_id, role, content, timestamp) VALUES (?,?,?,?)",
                         (self.current_conv_id, "review", result, datetime.now().isoformat()))
            conn.commit()
            conn.close()

        self.root.after(0, lambda: self._display_review(result))

    def _display_review(self, result):
        self.msg_text.config(state=tk.NORMAL)
        self.msg_text.insert(tk.END, "Code Review\n", "a_name")
        self.msg_text.insert(tk.END, result + "\n\n", "review")
        self.msg_text.config(state=tk.DISABLED)
        self.msg_text.see(tk.END)
        self.is_streaming = False
        self.send_btn.config(state=tk.NORMAL)
        self.status_bar.config(text="Ready")

    # ── Settings ──────────────────────────────────────────────────────────────

    def _open_settings(self):
        win = tk.Toplevel(self.root)
        win.title("Settings")
        win.geometry("700x580")
        win.configure(bg=C["bg"])
        win.transient(self.root)
        win.grab_set()

        notebook = ttk.Notebook(win)
        notebook.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

        # Tab 1: Model
        model_tab = SettingsNotebook(notebook, self.config)
        notebook.add(model_tab, text="Model")

        # Tab 2: Proxy
        proxy_tab = tk.Frame(notebook, bg=C["bg"])
        notebook.add(proxy_tab, text="Proxy")
        self._build_proxy_settings(proxy_tab)

        # Tab 3: MCP
        mcp_tab = MCPTab(notebook)
        notebook.add(mcp_tab, text="MCP")

        # Tab 4: Features
        features_tab = FeaturesTab(notebook)
        notebook.add(features_tab, text="Features")

        # Tab 5: Plugins
        plugin_tab = PluginTab(notebook)
        notebook.add(plugin_tab, text="Plugins")

        # Tab 6: Voice
        voice_tab = VoiceTab(notebook, app_ref=self)
        notebook.add(voice_tab, text="Voice")

        # Tab 7: config.toml
        config_tab = tk.Frame(notebook, bg=C["bg"])
        notebook.add(config_tab, text="config.toml")
        config_text = tk.Text(config_tab, bg=C["bg"], fg=C["text"],
                              font=("Consolas", 10), wrap=tk.NONE,
                              relief=tk.FLAT, insertbackground=C["text"])
        scroll_y = ttk.Scrollbar(config_tab, orient=tk.VERTICAL, command=config_text.yview)
        config_text.configure(yscrollcommand=scroll_y.set)
        scroll_y.pack(side=tk.RIGHT, fill=tk.Y)
        config_text.pack(fill=tk.BOTH, expand=True, padx=(8, 0), pady=8)
        config_path = Path.home() / ".codex" / "config.toml"
        if config_path.exists():
            config_text.insert("1.0", config_path.read_text("utf-8"))

        btn_frame = tk.Frame(win, bg=C["bg"])
        btn_frame.pack(fill=tk.X, padx=8, pady=(0, 8))

        def save():
            self.model = model_tab.get_model()
            self.provider = model_tab.get_provider()
            self.model_var.set(self.model)
            self.proxy_model = self._proxy_model_entry.get().strip()
            self.proxy_base_url = self._proxy_url_entry.get().strip()
            self.proxy_api_key = self._proxy_key_entry.get().strip()
            self._save_proxy_config()
            cfg_text = config_text.get("1.0", tk.END).strip()
            config_path.write_text(cfg_text, "utf-8")
            self.config = codex_config.read_config_toml()
            self.status_bar.config(text="Settings saved")
            win.destroy()

        tk.Button(btn_frame, text="Save", bg=C["accent_green"], fg="white",
                  font=("Segoe UI", 10), relief=tk.FLAT, width=10,
                  command=save).pack(side=tk.RIGHT)
        tk.Button(btn_frame, text="Cancel", bg=C["bg2"], fg=C["text"],
                  font=("Segoe UI", 10), relief=tk.FLAT, width=10,
                  command=win.destroy).pack(side=tk.RIGHT, padx=(0, 8))

    def _build_proxy_settings(self, parent):
        tk.Label(parent, text="Local Proxy Configuration", font=("Segoe UI", 12, "bold"),
                 fg=C["text"], bg=C["bg"]).pack(padx=16, pady=(16, 4), anchor="w")
        tk.Label(parent, text="Configure the upstream API that the proxy forwards to.\n"
                 "The proxy must be running before starting the app-server.",
                 fg=C["text2"], bg=C["bg"], font=("Segoe UI", 9)).pack(padx=16, anchor="w")

        form = tk.Frame(parent, bg=C["bg"])
        form.pack(fill=tk.X, padx=16, pady=12)

        def add_field(label, value, row, show=None):
            tk.Label(form, text=label, fg=C["text"], bg=C["bg"],
                     font=("Segoe UI", 10), anchor="w").grid(row=row, column=0, sticky="w", pady=4)
            e = tk.Entry(form, bg=C["input"], fg=C["text"], font=("Segoe UI", 10),
                         relief=tk.FLAT, insertbackground=C["text"])
            if show:
                e.config(show=show)
            e.grid(row=row, column=1, sticky="ew", padx=(10, 0), pady=4)
            e.insert(0, value)
            return e

        form.columnconfigure(1, weight=1)
        self._proxy_model_entry = add_field("Model:", self.proxy_model, 0)
        self._proxy_url_entry = add_field("Base URL:", self.proxy_base_url, 1)
        self._proxy_key_entry = add_field("API Key:", self.proxy_api_key, 2, show="*")

        status_frame = tk.Frame(parent, bg=C["bg3"], padx=12, pady=8)
        status_frame.pack(fill=tk.X, padx=16, pady=(10, 0))
        tk.Label(status_frame, text="Proxy Status", font=("Segoe UI", 9, "bold"),
                 fg=C["text2"], bg=C["bg3"]).pack(anchor="w")
        status_text = "Running" if self.proxy_running else "Stopped"
        status_color = C["green"] if self.proxy_running else C["red"]
        tk.Label(status_frame, text=f"Status: {status_text}", font=("Segoe UI", 9),
                 fg=status_color, bg=C["bg3"]).pack(anchor="w", pady=2)
        tk.Label(status_frame, text="Ports: Proxy=9777 | App=8080",
                 font=("Consolas", 9), fg=C["text3"], bg=C["bg3"]).pack(anchor="w", pady=2)

    # ── Close ─────────────────────────────────────────────────────────────────

    def _on_close(self):
        self.is_streaming = False
        self._close_client()
        self.app_server.stop()
        self._stop_proxy()
        try:
            import pygame
            if pygame.mixer.get_init():
                pygame.mixer.quit()
        except Exception:
            pass
        self.root.destroy()


def main():
    if sys.platform == "win32":
        os.environ["PYTHONIOENCODING"] = "utf-8"
    root = tk.Tk()
    CodexDesktop(root)
    root.mainloop()


if __name__ == "__main__":
    main()
