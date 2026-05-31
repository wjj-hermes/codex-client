#!/usr/bin/env python3
"""Custom tkinter widgets for Codex Desktop."""

import json
import tkinter as tk
from tkinter import ttk
from pathlib import Path
from datetime import datetime

# Color theme — Codex Desktop dark palette
C = {
    "bg": "#0d1117", "bg2": "#161b22", "bg3": "#21262d",
    "sidebar": "#010409", "accent": "#58a6ff", "accent2": "#388bfd",
    "green": "#3fb950", "red": "#f85149", "yellow": "#d29922",
    "text": "#e6edf3", "text2": "#8b949e", "text3": "#484f58",
    "input": "#0d1117", "border": "#30363d", "select": "#1f3a5f",
    "accent_green": "#238636", "user_bubble": "#161b22", "hover": "#1c2128",
}


class ToolCallWidget(tk.Frame):
    """Collapsible widget showing a tool call with arguments and output."""

    def __init__(self, parent, tool_name: str, arguments: str = "", **kw):
        super().__init__(parent, bg=C["bg2"], bd=1, relief=tk.FLAT, **kw)
        self.tool_name = tool_name
        self.arguments = arguments
        self.output = ""
        self.expanded = False

        hdr = tk.Frame(self, bg=C["bg3"], cursor="hand2")
        hdr.pack(fill=tk.X)
        hdr.bind("<Button-1>", lambda e: self._toggle())

        self.status_label = tk.Label(hdr, text="...", font=("Segoe UI", 9),
                                     fg=C["yellow"], bg=C["bg3"], width=2)
        self.status_label.pack(side=tk.LEFT, padx=(6, 2))

        display_args = self._parse_args(arguments)
        self.title_label = tk.Label(
            hdr, text=f"{tool_name}: {display_args}",
            font=("Consolas", 9, "bold"), fg=C["yellow"], bg=C["bg3"],
            anchor="w", cursor="hand2",
        )
        self.title_label.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=4, pady=4)
        self.title_label.bind("<Button-1>", lambda e: self._toggle())

        self.arrow_label = tk.Label(hdr, text="", font=("Segoe UI", 8),
                                    fg=C["text2"], bg=C["bg3"])
        self.arrow_label.pack(side=tk.RIGHT, padx=6)
        self.arrow_label.bind("<Button-1>", lambda e: self._toggle())

        self.body = tk.Frame(self, bg=C["bg2"])

        if arguments:
            arg_text = tk.Text(self.body, bg=C["bg"], fg=C["text"],
                               font=("Consolas", 9), wrap=tk.WORD,
                               height=min(max(arguments.count("\n") + 1, 2), 10),
                               relief=tk.FLAT, insertbackground=C["text"],
                               state=tk.NORMAL)
            arg_text.insert("1.0", arguments)
            arg_text.config(state=tk.DISABLED)
            arg_text.pack(fill=tk.X, padx=8, pady=(4, 0))

        self.output_text = tk.Text(self.body, bg=C["bg"], fg=C["green"],
                                   font=("Consolas", 9), wrap=tk.WORD,
                                   height=3, relief=tk.FLAT,
                                   insertbackground=C["text"], state=tk.DISABLED)
        self.output_text.pack(fill=tk.BOTH, expand=True, padx=8, pady=(4, 8))

    def _parse_args(self, args: str) -> str:
        if not args:
            return ""
        try:
            d = json.loads(args)
            if isinstance(d, dict):
                if "command" in d:
                    return d["command"][:80]
                if "file_path" in d:
                    return d["file_path"]
                if "pattern" in d:
                    return d["pattern"][:80]
                return str(list(d.keys()))[:80]
        except (json.JSONDecodeError, TypeError):
            pass
        return args[:80]

    def _toggle(self):
        if self.expanded:
            self.body.pack_forget()
            self.arrow_label.config(text="")
            self.expanded = False
        else:
            self.body.pack(fill=tk.BOTH, expand=True)
            self.arrow_label.config(text="v")
            self.expanded = True

    def set_output(self, output: str):
        self.output = output
        self.output_text.config(state=tk.NORMAL)
        self.output_text.delete("1.0", tk.END)
        display = output[:5000] + ("..." if len(output) > 5000 else "")
        self.output_text.insert("1.0", display)
        self.output_text.config(state=tk.DISABLED)
        self.status_label.config(text="ok", fg=C["green"])

    def set_running(self):
        self.status_label.config(text="..", fg=C["yellow"])

    def set_error(self, msg: str = ""):
        self.status_label.config(text="!", fg=C["red"])
        if msg:
            self.output_text.config(state=tk.NORMAL)
            self.output_text.insert(tk.END, f"\n[Error] {msg}")
            self.output_text.config(state=tk.DISABLED)


class SessionPickerDialog(tk.Toplevel):
    """Dialog to pick a previous Codex session to resume/fork."""

    def __init__(self, parent, title="Resume Session"):
        super().__init__(parent)
        self.title(title)
        self.geometry("700x400")
        self.configure(bg=C["bg"])
        self.transient(parent)
        self.grab_set()
        self.selected_session_id = None
        self.selected_session_file = None

        tk.Label(self, text=title, font=("Segoe UI", 14, "bold"),
                 fg=C["text"], bg=C["bg"]).pack(padx=16, pady=(16, 8), anchor="w")

        cols = ("date", "session_id", "cwd")
        tree_frame = tk.Frame(self, bg=C["bg"])
        tree_frame.pack(fill=tk.BOTH, expand=True, padx=16)

        self.tree = ttk.Treeview(tree_frame, columns=cols, show="headings", height=12)
        self.tree.heading("date", text="Date")
        self.tree.heading("session_id", text="Session ID")
        self.tree.heading("cwd", text="Working Directory")
        self.tree.column("date", width=160)
        self.tree.column("session_id", width=280)
        self.tree.column("cwd", width=220)

        scroll = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)

        self.tree.bind("<Double-1>", lambda e: self._on_select())

        btn_frame = tk.Frame(self, bg=C["bg"])
        btn_frame.pack(fill=tk.X, padx=16, pady=12)

        tk.Button(btn_frame, text="Refresh", bg=C["bg3"], fg=C["text"],
                  font=("Segoe UI", 9), relief=tk.FLAT,
                  command=self._load_sessions).pack(side=tk.LEFT)
        tk.Button(btn_frame, text="Select", bg=C["accent"], fg="white",
                  font=("Segoe UI", 10), relief=tk.FLAT, width=10,
                  command=self._on_select).pack(side=tk.RIGHT)
        tk.Button(btn_frame, text="Cancel", bg=C["bg3"], fg=C["text"],
                  font=("Segoe UI", 10), relief=tk.FLAT, width=10,
                  command=self.destroy).pack(side=tk.RIGHT, padx=(0, 8))

        self._sessions = {}
        self._load_sessions()

    def _load_sessions(self):
        for item in self.tree.get_children():
            self.tree.delete(item)
        self._sessions.clear()
        sessions_dir = Path.home() / ".codex" / "sessions"
        if not sessions_dir.exists():
            return
        files = sorted(sessions_dir.rglob("*.jsonl"), key=lambda f: f.stat().st_mtime, reverse=True)
        for f in files[:50]:
            try:
                with open(f, "r", encoding="utf-8") as fh:
                    first = fh.readline()
                    if not first:
                        continue
                    meta = json.loads(first)
                    if meta.get("type") == "session_meta":
                        p = meta.get("payload", {})
                        sid = p.get("id", "")
                        ts = p.get("timestamp", "")
                        cwd = p.get("cwd", "")
                        try:
                            dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                            ts = dt.strftime("%Y-%m-%d %H:%M")
                        except Exception:
                            pass
                        iid = self.tree.insert("", tk.END, values=(ts, sid[:36], cwd))
                        self._sessions[iid] = {"id": sid, "file": str(f), "cwd": cwd}
            except Exception:
                continue

    def _on_select(self):
        sel = self.tree.selection()
        if sel:
            info = self._sessions.get(sel[0], {})
            self.selected_session_id = info.get("id", "")
            self.selected_session_file = info.get("file", "")
        self.destroy()


class ReviewDialog(tk.Toplevel):
    """Dialog to select code review type."""

    def __init__(self, parent, cwd: str = "."):
        super().__init__(parent)
        self.title("Code Review")
        self.geometry("450x300")
        self.configure(bg=C["bg"])
        self.transient(parent)
        self.grab_set()
        self.review_type = None
        self.review_param = None

        tk.Label(self, text="Code Review", font=("Segoe UI", 14, "bold"),
                 fg=C["text"], bg=C["bg"]).pack(padx=16, pady=(16, 8), anchor="w")

        self.choice = tk.StringVar(value="uncommitted")

        frame = tk.Frame(self, bg=C["bg"])
        frame.pack(fill=tk.X, padx=16)

        for val, label in [("uncommitted", "Review uncommitted changes"),
                           ("commit", "Review a specific commit"),
                           ("branch", "Review changes against a branch")]:
            tk.Radiobutton(frame, text=label, variable=self.choice, value=val,
                           fg=C["text"], bg=C["bg"], selectcolor=C["bg3"],
                           activebackground=C["bg"], activeforeground=C["text"],
                           font=("Segoe UI", 10)).pack(anchor="w", pady=2)

        param_frame = tk.Frame(self, bg=C["bg"])
        param_frame.pack(fill=tk.X, padx=16, pady=(10, 0))
        tk.Label(param_frame, text="Parameter (SHA or branch name):",
                 fg=C["text2"], bg=C["bg"], font=("Segoe UI", 9)).pack(anchor="w")
        self.param_entry = tk.Entry(param_frame, bg=C["input"], fg=C["text"],
                                    font=("Segoe UI", 10), relief=tk.FLAT,
                                    insertbackground=C["text"])
        self.param_entry.pack(fill=tk.X, pady=4)

        btn_frame = tk.Frame(self, bg=C["bg"])
        btn_frame.pack(fill=tk.X, padx=16, pady=16)

        tk.Button(btn_frame, text="Run Review", bg=C["accent"], fg="white",
                  font=("Segoe UI", 10), relief=tk.FLAT, width=12,
                  command=self._run).pack(side=tk.RIGHT)
        tk.Button(btn_frame, text="Cancel", bg=C["bg3"], fg=C["text"],
                  font=("Segoe UI", 10), relief=tk.FLAT, width=10,
                  command=self.destroy).pack(side=tk.RIGHT, padx=(0, 8))

    def _run(self):
        self.review_type = self.choice.get()
        self.review_param = self.param_entry.get().strip()
        self.destroy()


class SettingsNotebook(tk.Frame):
    """Model configuration panel (embeddable frame)."""

    def __init__(self, parent, config: dict, **kw):
        super().__init__(parent, bg=C["bg"], **kw)
        self.config_data = config
        self._build()

    def _build(self):
        form = tk.Frame(self, bg=C["bg"])
        form.pack(fill=tk.X, padx=16, pady=12)

        tk.Label(form, text="Model:", fg=C["text"], bg=C["bg"],
                 font=("Segoe UI", 10), anchor="w").grid(row=0, column=0, sticky="w", pady=4)
        self.model_entry = tk.Entry(form, bg=C["input"], fg=C["text"],
                                    font=("Segoe UI", 10), relief=tk.FLAT,
                                    insertbackground=C["text"])
        self.model_entry.grid(row=0, column=1, sticky="ew", padx=(10, 0), pady=4)
        self.model_entry.insert(0, self.config_data.get("model", ""))

        tk.Label(form, text="Provider:", fg=C["text"], bg=C["bg"],
                 font=("Segoe UI", 10), anchor="w").grid(row=1, column=0, sticky="w", pady=4)
        self.provider_entry = tk.Entry(form, bg=C["input"], fg=C["text"],
                                       font=("Segoe UI", 10), relief=tk.FLAT,
                                       insertbackground=C["text"])
        self.provider_entry.grid(row=1, column=1, sticky="ew", padx=(10, 0), pady=4)
        self.provider_entry.insert(0, self.config_data.get("model_provider", ""))

        form.columnconfigure(1, weight=1)

        providers = self.config_data.get("model_providers", {})
        if providers:
            prov_frame = tk.LabelFrame(self, text="Model Providers", bg=C["bg"],
                                       fg=C["text2"], font=("Segoe UI", 9))
            prov_frame.pack(fill=tk.X, padx=16, pady=(0, 12))
            for name, vals in providers.items():
                info = f"{name}: {vals.get('base_url', 'N/A')}"
                tk.Label(prov_frame, text=info, fg=C["text3"], bg=C["bg"],
                         font=("Consolas", 9), anchor="w").pack(fill=tk.X, padx=8, pady=2)

    def get_model(self) -> str:
        return self.model_entry.get().strip()

    def get_provider(self) -> str:
        return self.provider_entry.get().strip()


class MCPTab(tk.Frame):
    """MCP server management tab."""

    def __init__(self, parent, **kw):
        super().__init__(parent, bg=C["bg"], **kw)
        self._build()

    def _build(self):
        tk.Label(self, text="MCP Servers", font=("Segoe UI", 12, "bold"),
                 fg=C["text"], bg=C["bg"]).pack(padx=16, pady=(16, 4), anchor="w")
        tk.Label(self, text="Manage external MCP servers connected to Codex.",
                 fg=C["text2"], bg=C["bg"], font=("Segoe UI", 9)).pack(padx=16, anchor="w")

        list_frame = tk.Frame(self, bg=C["bg"])
        list_frame.pack(fill=tk.BOTH, expand=True, padx=16, pady=8)

        self.server_list = tk.Listbox(list_frame, bg=C["bg2"], fg=C["text"],
                                      selectbackground=C["select"],
                                      font=("Consolas", 10), relief=tk.FLAT,
                                      highlightthickness=0)
        scroll = ttk.Scrollbar(list_frame, command=self.server_list.yview)
        self.server_list.configure(yscrollcommand=scroll.set)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.server_list.pack(fill=tk.BOTH, expand=True)

        btn_frame = tk.Frame(self, bg=C["bg"])
        btn_frame.pack(fill=tk.X, padx=16, pady=(0, 12))

        tk.Button(btn_frame, text="Refresh", bg=C["bg3"], fg=C["text"],
                  font=("Segoe UI", 9), relief=tk.FLAT,
                  command=self.refresh).pack(side=tk.LEFT, padx=(0, 4))
        tk.Button(btn_frame, text="Add...", bg=C["accent"], fg="white",
                  font=("Segoe UI", 9), relief=tk.FLAT,
                  command=self._add_server).pack(side=tk.LEFT, padx=(0, 4))
        tk.Button(btn_frame, text="Remove", bg=C["bg2"], fg=C["red"],
                  font=("Segoe UI", 9), relief=tk.FLAT,
                  command=self._remove_server).pack(side=tk.LEFT)

        self.refresh()

    def refresh(self):
        self.server_list.delete(0, tk.END)
        import codex_config
        servers = codex_config.get_mcp_servers()
        for s in servers:
            self.server_list.insert(tk.END, s)
        if not servers:
            self.server_list.insert(tk.END, "(no MCP servers configured)")

    def _add_server(self):
        from tkinter import simpledialog
        name = simpledialog.askstring("Add MCP Server", "Server name:")
        if not name:
            return
        cmd = simpledialog.askstring("Add MCP Server", "Command (e.g. npx -y @some/mcp-server):")
        if not cmd:
            return
        import codex_config
        codex_config.add_mcp_server(name, cmd)
        self.refresh()

    def _remove_server(self):
        sel = self.server_list.curselection()
        if not sel:
            return
        name = self.server_list.get(sel[0])
        if name.startswith("("):
            return
        import codex_config
        codex_config.remove_mcp_server(name)
        self.refresh()


class FeaturesTab(tk.Frame):
    """Feature flags management tab."""

    def __init__(self, parent, **kw):
        super().__init__(parent, bg=C["bg"], **kw)
        self._features = []
        self._checks = {}
        self._build()

    def _build(self):
        tk.Label(self, text="Feature Flags", font=("Segoe UI", 12, "bold"),
                 fg=C["text"], bg=C["bg"]).pack(padx=16, pady=(16, 4), anchor="w")
        tk.Label(self, text="Enable or disable Codex experimental features.",
                 fg=C["text2"], bg=C["bg"], font=("Segoe UI", 9)).pack(padx=16, anchor="w")

        # Scrollable area
        container = tk.Frame(self, bg=C["bg"])
        container.pack(fill=tk.BOTH, expand=True, padx=16, pady=8)

        canvas = tk.Canvas(container, bg=C["bg"], highlightthickness=0)
        scroll = ttk.Scrollbar(container, orient=tk.VERTICAL, command=canvas.yview)
        self.inner = tk.Frame(canvas, bg=C["bg"])

        self.inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=self.inner, anchor="nw")
        canvas.configure(yscrollcommand=scroll.set)

        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        btn_frame = tk.Frame(self, bg=C["bg"])
        btn_frame.pack(fill=tk.X, padx=16, pady=(0, 12))

        tk.Button(btn_frame, text="Refresh", bg=C["bg3"], fg=C["text"],
                  font=("Segoe UI", 9), relief=tk.FLAT,
                  command=self.refresh).pack(side=tk.LEFT, padx=(0, 4))
        tk.Button(btn_frame, text="Apply Changes", bg=C["accent"], fg="white",
                  font=("Segoe UI", 9), relief=tk.FLAT,
                  command=self._apply).pack(side=tk.LEFT)

        self.refresh()

    def refresh(self):
        for w in self.inner.winfo_children():
            w.destroy()
        self._checks.clear()

        import codex_config
        self._features = codex_config.get_features()

        if not self._features:
            tk.Label(self.inner, text="(Could not load features. Is codex in PATH?)",
                     fg=C["text3"], bg=C["bg"], font=("Segoe UI", 9)).pack(padx=8, pady=8)
            return

        # Header
        hdr = tk.Frame(self.inner, bg=C["bg3"])
        hdr.pack(fill=tk.X, pady=(0, 2))
        tk.Label(hdr, text="Feature", font=("Segoe UI", 9, "bold"),
                 fg=C["text2"], bg=C["bg3"], width=30, anchor="w").pack(side=tk.LEFT, padx=8)
        tk.Label(hdr, text="Stage", font=("Segoe UI", 9, "bold"),
                 fg=C["text2"], bg=C["bg3"], width=12, anchor="w").pack(side=tk.LEFT, padx=8)
        tk.Label(hdr, text="Enabled", font=("Segoe UI", 9, "bold"),
                 fg=C["text2"], bg=C["bg3"], width=8).pack(side=tk.LEFT, padx=8)

        for feat in self._features:
            row = tk.Frame(self.inner, bg=C["bg"])
            row.pack(fill=tk.X, pady=1)
            tk.Label(row, text=feat["name"], font=("Consolas", 9),
                     fg=C["text"], bg=C["bg"], width=30, anchor="w").pack(side=tk.LEFT, padx=8)
            tk.Label(row, text=feat["stage"], font=("Segoe UI", 9),
                     fg=C["text3"], bg=C["bg"], width=12, anchor="w").pack(side=tk.LEFT, padx=8)
            var = tk.BooleanVar(value=feat["enabled"])
            tk.Checkbutton(row, variable=var, bg=C["bg"], selectcolor=C["bg3"],
                           activebackground=C["bg"]).pack(side=tk.LEFT, padx=8)
            self._checks[feat["name"]] = var

    def _apply(self):
        import codex_config
        for name, var in self._checks.items():
            feat = next((f for f in self._features if f["name"] == name), None)
            if feat and feat["enabled"] != var.get():
                codex_config.set_feature(name, var.get())
        self.refresh()


class PluginTab(tk.Frame):
    """Plugin management tab."""

    def __init__(self, parent, **kw):
        super().__init__(parent, bg=C["bg"], **kw)
        self._build()

    def _build(self):
        tk.Label(self, text="Plugins", font=("Segoe UI", 12, "bold"),
                 fg=C["text"], bg=C["bg"]).pack(padx=16, pady=(16, 4), anchor="w")
        tk.Label(self, text="Manage Codex plugins.",
                 fg=C["text2"], bg=C["bg"], font=("Segoe UI", 9)).pack(padx=16, anchor="w")

        list_frame = tk.Frame(self, bg=C["bg"])
        list_frame.pack(fill=tk.BOTH, expand=True, padx=16, pady=8)

        self.plugin_list = tk.Listbox(list_frame, bg=C["bg2"], fg=C["text"],
                                       selectbackground=C["select"],
                                       font=("Consolas", 10), relief=tk.FLAT,
                                       highlightthickness=0)
        scroll = ttk.Scrollbar(list_frame, command=self.plugin_list.yview)
        self.plugin_list.configure(yscrollcommand=scroll.set)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.plugin_list.pack(fill=tk.BOTH, expand=True)

        btn_frame = tk.Frame(self, bg=C["bg"])
        btn_frame.pack(fill=tk.X, padx=16, pady=(0, 12))

        tk.Button(btn_frame, text="Refresh", bg=C["bg3"], fg=C["text"],
                  font=("Segoe UI", 9), relief=tk.FLAT,
                  command=self.refresh).pack(side=tk.LEFT, padx=(0, 4))
        tk.Button(btn_frame, text="Install...", bg=C["accent"], fg="white",
                  font=("Segoe UI", 9), relief=tk.FLAT,
                  command=self._install).pack(side=tk.LEFT, padx=(0, 4))
        tk.Button(btn_frame, text="Uninstall", bg=C["bg2"], fg=C["red"],
                  font=("Segoe UI", 9), relief=tk.FLAT,
                  command=self._uninstall).pack(side=tk.LEFT)

        self.refresh()

    def refresh(self):
        self.plugin_list.delete(0, tk.END)
        import codex_config
        plugins = codex_config.get_plugins()
        for p in plugins:
            line = f"{p['name']}"
            if p.get("version"):
                line += f"  v{p['version']}"
            if p.get("description"):
                line += f"  - {p['description']}"
            self.plugin_list.insert(tk.END, line)
        if not plugins:
            self.plugin_list.insert(tk.END, "(no plugins installed)")

    def _install(self):
        from tkinter import simpledialog
        name = simpledialog.askstring("Install Plugin", "Plugin name or URL:")
        if not name:
            return
        import codex_config
        self.config(status="Installing...")
        out, err, rc = codex_config.install_plugin(name)
        if rc == 0:
            self.refresh()
        else:
            from tkinter import messagebox
            messagebox.showerror("Install Failed", err or out or "Unknown error")

    def _uninstall(self):
        sel = self.plugin_list.curselection()
        if not sel:
            return
        name = self.plugin_list.get(sel[0]).split()[0]
        if name.startswith("("):
            return
        import codex_config
        codex_config.uninstall_plugin(name)
        self.refresh()


class VoiceTab(tk.Frame):
    """Voice configuration tab — Tencent Cloud ASR/TTS settings."""

    def __init__(self, parent, app_ref=None, **kw):
        super().__init__(parent, bg=C["bg"], **kw)
        self.app_ref = app_ref
        self._build()

    def _build(self):
        tk.Label(self, text="Voice Settings", font=("Segoe UI", 12, "bold"),
                 fg=C["text"], bg=C["bg"]).pack(padx=16, pady=(16, 4), anchor="w")
        tk.Label(self, text="Configure Tencent Cloud ASR (speech-to-text) and TTS (text-to-speech).\n"
                 "Get credentials: https://console.cloud.tencent.com/cam/capi",
                 fg=C["text2"], bg=C["bg"], font=("Segoe UI", 9)).pack(padx=16, anchor="w")

        form = tk.Frame(self, bg=C["bg"])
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

        try:
            from codex_voice import load_voice_config
            vcfg = load_voice_config()
        except ImportError:
            vcfg = {"tencent_secret_id": "", "tencent_secret_key": "", "tts_voice_type": 0, "auto_tts": False}

        self.secret_id_entry = add_field("SecretId:", vcfg.get("tencent_secret_id", ""), 0)
        self.secret_key_entry = add_field("SecretKey:", vcfg.get("tencent_secret_key", ""), 1, show="*")

        tk.Label(form, text="TTS Voice Type:", fg=C["text"], bg=C["bg"],
                 font=("Segoe UI", 10), anchor="w").grid(row=2, column=0, sticky="w", pady=4)
        self.voice_type_entry = tk.Entry(form, bg=C["input"], fg=C["text"],
                                          font=("Segoe UI", 10), relief=tk.FLAT,
                                          insertbackground=C["text"])
        self.voice_type_entry.grid(row=2, column=1, sticky="ew", padx=(10, 0), pady=4)
        self.voice_type_entry.insert(0, str(vcfg.get("tts_voice_type", 0)))

        self.auto_tts_var = tk.BooleanVar(value=vcfg.get("auto_tts", False))
        tk.Checkbutton(form, text="Auto TTS (read responses aloud)", variable=self.auto_tts_var,
                        fg=C["text"], bg=C["bg"], selectcolor=C["bg3"],
                        activebackground=C["bg"], font=("Segoe UI", 10)
                        ).grid(row=3, column=0, columnspan=2, sticky="w", pady=4)

        btn_frame = tk.Frame(self, bg=C["bg"])
        btn_frame.pack(fill=tk.X, padx=16, pady=(0, 8))

        self.init_btn = tk.Button(btn_frame, text="Initialize Voice", bg=C["accent"], fg="white",
                                   font=("Segoe UI", 9), relief=tk.FLAT,
                                   command=self._init_voice)
        self.init_btn.pack(side=tk.LEFT, padx=(0, 4))

        self.calibrate_btn = tk.Button(btn_frame, text="Calibrate Mic", bg=C["bg3"], fg=C["text"],
                                        font=("Segoe UI", 9), relief=tk.FLAT,
                                        command=self._calibrate)
        self.calibrate_btn.pack(side=tk.LEFT, padx=(0, 4))

        self.test_tts_btn = tk.Button(btn_frame, text="Test TTS", bg=C["bg3"], fg=C["text"],
                                       font=("Segoe UI", 9), relief=tk.FLAT,
                                       command=self._test_tts)
        self.test_tts_btn.pack(side=tk.LEFT)

        # Status
        self.status_label = tk.Label(self, text="", font=("Segoe UI", 9),
                                      fg=C["text2"], bg=C["bg"], anchor="w")
        self.status_label.pack(fill=tk.X, padx=16, pady=(4, 0))

        # Info
        info = tk.Frame(self, bg=C["bg3"], padx=12, pady=8)
        info.pack(fill=tk.X, padx=16, pady=(8, 12))
        tk.Label(info, text="Voice Features", font=("Segoe UI", 9, "bold"),
                 fg=C["text2"], bg=C["bg3"]).pack(anchor="w")
        tk.Label(info, text="- Mic button: click to speak, text goes to input box\n"
                            "- Auto TTS: codex responses are read aloud after streaming\n"
                            "- Requires: sounddevice, numpy, pygame, tencentcloud-sdk-python",
                 font=("Segoe UI", 9), fg=C["text3"], bg=C["bg3"], justify=tk.LEFT).pack(anchor="w")

    def get_config(self) -> dict:
        try:
            vtype = int(self.voice_type_entry.get().strip())
        except ValueError:
            vtype = 0
        return {
            "tencent_secret_id": self.secret_id_entry.get().strip(),
            "tencent_secret_key": self.secret_key_entry.get().strip(),
            "tts_voice_type": vtype,
            "auto_tts": self.auto_tts_var.get(),
        }

    def _init_voice(self):
        cfg = self.get_config()
        if not cfg["tencent_secret_id"] or not cfg["tencent_secret_key"]:
            self.status_label.config(text="Please enter Tencent credentials first.", fg=C["red"])
            return
        if self.app_ref:
            self.app_ref._init_voice(cfg)
            self.status_label.config(text="Voice initialized successfully.", fg=C["green"])
        else:
            self.status_label.config(text="No app reference.", fg=C["red"])

    def _calibrate(self):
        if self.app_ref:
            self.status_label.config(text="Calibrating microphone...", fg=C["yellow"])
            self.app_ref._calibrate_mic()
            self.status_label.config(text=f"Calibrated. Threshold: {self.app_ref.voice_threshold}",
                                     fg=C["green"])
        else:
            self.status_label.config(text="No app reference.", fg=C["red"])

    def _test_tts(self):
        if self.app_ref and self.app_ref.tts_client:
            import threading
            self.status_label.config(text="Testing TTS...", fg=C["yellow"])
            def _do():
                try:
                    from codex_voice import text_to_speech
                    text_to_speech("Hello, this is a TTS test.", self.app_ref.tts_client,
                                   self.app_ref.voice_config.get("tts_voice_type", 0))
                    self.after(0, lambda: self.status_label.config(text="TTS test done.", fg=C["green"]))
                except Exception as e:
                    self.after(0, lambda: self.status_label.config(text=f"TTS error: {e}", fg=C["red"]))
            threading.Thread(target=_do, daemon=True).start()
        else:
            self.status_label.config(text="Voice not initialized.", fg=C["red"])


class DiffViewer(tk.Frame):
    """Inline diff display widget."""

    def __init__(self, parent, diff_text: str = "", **kw):
        super().__init__(parent, bg=C["bg2"], bd=1, relief=tk.FLAT, **kw)
        self._build(diff_text)

    def _build(self, diff_text: str):
        hdr = tk.Frame(self, bg=C["bg3"])
        hdr.pack(fill=tk.X)
        tk.Label(hdr, text="Diff", font=("Segoe UI", 9, "bold"),
                 fg=C["yellow"], bg=C["bg3"]).pack(side=tk.LEFT, padx=6, pady=4)

        self.text = tk.Text(self, bg=C["bg"], fg=C["text"],
                            font=("Consolas", 9), wrap=tk.NONE,
                            relief=tk.FLAT, height=min(max(diff_text.count("\n") + 1, 3), 25),
                            state=tk.NORMAL)
        scroll_y = ttk.Scrollbar(self, orient=tk.VERTICAL, command=self.text.yview)
        scroll_x = ttk.Scrollbar(self, orient=tk.HORIZONTAL, command=self.text.xview)
        self.text.configure(yscrollcommand=scroll_y.set, xscrollcommand=scroll_x.set)

        # Configure diff color tags
        self.text.tag_configure("diff_add", foreground=C["green"])
        self.text.tag_configure("diff_del", foreground=C["red"])
        self.text.tag_configure("diff_hunk", foreground=C["accent"])
        self.text.tag_configure("diff_meta", foreground=C["text2"])

        for line in diff_text.split("\n"):
            if line.startswith("+") and not line.startswith("+++"):
                self.text.insert(tk.END, line + "\n", "diff_add")
            elif line.startswith("-") and not line.startswith("---"):
                self.text.insert(tk.END, line + "\n", "diff_del")
            elif line.startswith("@@"):
                self.text.insert(tk.END, line + "\n", "diff_hunk")
            elif line.startswith("diff") or line.startswith("index") or line.startswith("---") or line.startswith("+++"):
                self.text.insert(tk.END, line + "\n", "diff_meta")
            else:
                self.text.insert(tk.END, line + "\n")
        self.text.config(state=tk.DISABLED)

        scroll_y.pack(side=tk.RIGHT, fill=tk.Y)
        scroll_x.pack(side=tk.BOTTOM, fill=tk.X)
        self.text.pack(fill=tk.BOTH, expand=True)
