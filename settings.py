"""Lustre desktop workspace — dark, minimal and fully local.

The tray companion remains lightweight. This window is the full workspace for
choosing files, running image tools, tracking progress and previewing results.
"""
from __future__ import annotations

import ctypes
import json
import os
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox
from pathlib import Path

from PIL import Image, ImageTk

import engine

ROOT = Path(__file__).resolve().parent
CONFIG = Path(os.environ.get("APPDATA") or ROOT) / "Lustre" / "config.json"
# Shared with the cursor surfaces: deep graphite, cool blue and mint.
BG = "#090d13"
SIDEBAR = "#0e141d"
PANEL = "#151f2b"
PANEL_HOVER = "#1c2b3a"
BORDER = "#293a4b"
TEXT = "#f4f8fc"
MUTED = "#9aabba"
ACCENT = "#66bef4"
ACCENT_DARK = "#397eae"
GREEN = "#64e1be"
RED = "#ff7e97"
FONT = "Merta Sans"
WM_APP_SETTINGS = 0x8000 + 9


def load_config() -> dict:
    defaults = {
        "wheel_enabled": True,
        "output_mode": "source",
        "output_dir": str(engine.default_output_dir()),
    }
    try:
        data = json.loads(CONFIG.read_text("utf-8-sig"))
        if isinstance(data, dict):
            defaults.update(data)
    except (OSError, ValueError, TypeError):
        pass
    return defaults


def save_config(data: dict) -> None:
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(CONFIG)


def notify_tray() -> None:
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW("LustreWindowClass", "LustreHostWindow")
        if hwnd:
            user32.PostMessageW(hwnd, WM_APP_SETTINGS, 0, 0)
    except (AttributeError, OSError):
        pass


class LustreWorkspace(tk.Tk):
    def __init__(self):
        super().__init__()
        self.cfg = load_config()
        self.files: list[Path] = []
        self.results: list[Path] = []
        self.action = "cutout"
        self.events: queue.Queue = queue.Queue()
        self.busy = False
        self.page = "Home"
        self._thumbs = []
        self.title("Lustre")
        self.geometry("1120x740")
        self.minsize(940, 640)
        self.configure(bg=BG)
        self.option_add("*Font", (FONT, 10))
        self._build_shell()
        self.show_page("Home")
        self.after(100, self._poll_events)

    def _label(self, parent, text, size=10, color=TEXT, weight="normal", **kw):
        return tk.Label(parent, text=text, bg=kw.pop("bg", parent.cget("bg")),
                        fg=color, font=(FONT, size, weight), **kw)

    def _button(self, parent, text, command, primary=False, width=None):
        return tk.Button(
            parent, text=text, command=command, width=width,
            bg=ACCENT_DARK if primary else PANEL_HOVER,
            fg="#ffffff" if primary else TEXT,
            activebackground=ACCENT if primary else "#2a3040",
            activeforeground="#ffffff", relief="flat", bd=0,
            padx=15, pady=10, cursor="hand2",
            font=(FONT, 9, "bold" if primary else "normal"),
            disabledforeground="#687080",
        )

    def _build_shell(self):
        shell = tk.Frame(self, bg=BG)
        shell.pack(fill="both", expand=True)
        self.sidebar = tk.Frame(shell, bg=SIDEBAR, width=224)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)
        brand = tk.Frame(self.sidebar, bg=SIDEBAR)
        brand.pack(fill="x", padx=22, pady=(25, 30))
        self._label(brand, "✦  LUSTRE", 20, TEXT, "bold").pack(anchor="w")
        self._label(brand, "IMAGE WORKSPACE", 8, MUTED, "bold").pack(anchor="w", pady=(5, 0))

        self.nav_buttons = {}
        for name, glyph in [
            ("Home", "⌂"), ("Background", "✧"), ("Convert", "◈"),
            ("Create PDF", "▤"), ("Queue", "☷"), ("Settings", "⚙"),
        ]:
            b = tk.Button(
                self.sidebar, text=f"  {glyph}     {name}", anchor="w",
                command=lambda n=name: self.show_page(n),
                bg=SIDEBAR, fg=MUTED, activebackground=PANEL_HOVER,
                activeforeground=TEXT, relief="flat", bd=0,
                padx=17, pady=12, cursor="hand2", font=(FONT, 10),
            )
            b.pack(fill="x", padx=10, pady=2)
            self.nav_buttons[name] = b

        bottom = tk.Frame(self.sidebar, bg=SIDEBAR)
        bottom.pack(side="bottom", fill="x", padx=18, pady=20)
        tk.Frame(bottom, bg=BORDER, height=1).pack(fill="x", pady=(0, 14))
        self._label(bottom, "LOCAL PROCESSING", 8, GREEN, "bold").pack(anchor="w")
        self._label(bottom, "Your images stay on this device.", 8, MUTED).pack(anchor="w", pady=(5, 0))

        self.main = tk.Frame(shell, bg=BG)
        self.main.pack(side="left", fill="both", expand=True)
        self.topbar = tk.Frame(self.main, bg=BG, height=66)
        self.topbar.pack(fill="x", padx=32, pady=(18, 0))
        self.page_title = self._label(self.topbar, "Workspace", 18, TEXT, "bold")
        self.page_title.pack(side="left", anchor="center")
        self._button(self.topbar, "＋  Add images", self.add_files, True).pack(side="right")
        self.content = tk.Frame(self.main, bg=BG)
        self.content.pack(fill="both", expand=True, padx=32, pady=(20, 28))

    def _clear_content(self):
        for child in self.content.winfo_children():
            child.destroy()
        self._thumbs.clear()

    def _card(self, parent, padx=18, pady=17):
        frame = tk.Frame(parent, bg=PANEL, highlightthickness=1,
                         highlightbackground=BORDER, padx=padx, pady=pady)
        return frame

    def show_page(self, name: str):
        if self.busy and name != self.page:
            return
        self.page = name
        self.page_title.config(text=name)
        for key, button in self.nav_buttons.items():
            button.config(bg=PANEL_HOVER if key == name else SIDEBAR,
                          fg=TEXT if key == name else MUTED)
        self._clear_content()
        if name == "Home":
            self._home()
        elif name == "Background":
            self._tool_page("cutout")
        elif name == "Convert":
            self._tool_page("png")
        elif name == "Create PDF":
            self._tool_page("pdf")
        elif name == "Queue":
            self._queue_page()
        else:
            self._settings_page()

    def _home(self):
        self._label(self.content, "Make more of every image.", 25, TEXT, "bold").pack(anchor="w")
        self._label(self.content, "A focused workspace for clean cutouts, conversions and documents.",
                    10, MUTED).pack(anchor="w", pady=(7, 22))
        cards = tk.Frame(self.content, bg=BG)
        cards.pack(fill="x")
        tools = [
            ("✧", "Background remover", "Create transparent PNG cutouts", "Background"),
            ("◈", "Image converter", "PNG, JPG, WEBP, BMP, TIFF and ICO", "Convert"),
            ("▤", "Image to PDF", "Combine selected images into one PDF", "Create PDF"),
        ]
        for i, (glyph, title, desc, page) in enumerate(tools):
            card = self._card(cards, 16, 17)
            card.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 8, 0 if i == 2 else 8))
            cards.grid_columnconfigure(i, weight=1)
            self._label(card, glyph, 21, ACCENT).pack(anchor="w")
            self._label(card, title, 11, TEXT, "bold").pack(anchor="w", pady=(12, 5))
            self._label(card, desc, 8, MUTED, wraplength=210, justify="left").pack(anchor="w")
            self._button(card, "Open tool  →", lambda p=page: self.show_page(p)).pack(anchor="w", pady=(18, 0))
        lower = tk.Frame(self.content, bg=BG)
        lower.pack(fill="both", expand=True, pady=(20, 0))
        left = self._card(lower)
        left.pack(side="left", fill="both", expand=True, padx=(0, 8))
        self._label(left, "CURRENT SESSION", 8, ACCENT, "bold").pack(anchor="w")
        self._label(left, f"{len(self.files)} files selected", 17, TEXT, "bold").pack(anchor="w", pady=(10, 4))
        self._label(left, f"{len(self.results)} results created in this session", 9, MUTED).pack(anchor="w")
        self._button(left, "Choose images", self.add_files).pack(anchor="w", pady=(18, 0))
        right = self._card(lower)
        right.pack(side="left", fill="both", expand=True, padx=(8, 0))
        self._label(right, "QUICK TIP", 8, ACCENT, "bold").pack(anchor="w")
        self._label(right, "Keep control of your files", 13, TEXT, "bold").pack(anchor="w", pady=(10, 5))
        self._label(right, "Choose whether outputs are saved beside the originals or in one dedicated folder from Settings.",
                    9, MUTED, wraplength=330, justify="left").pack(anchor="w")

    def add_files(self):
        if self.busy:
            return
        names = filedialog.askopenfilenames(
            title="Choose images",
            filetypes=[("Supported images", "*.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff *.gif *.ico *.heic *.heif *.avif"),
                       ("All files", "*.*")],
        )
        if names:
            existing = {str(p).lower() for p in self.files}
            self.files.extend(Path(n) for n in names if str(Path(n)).lower() not in existing)
            self.show_page(self.page if self.page in ("Background", "Convert", "Create PDF", "Queue") else "Home")

    def remove_file(self, path: Path):
        self.files = [p for p in self.files if p != path]
        self.show_page(self.page)

    def clear_files(self):
        self.files.clear()
        self.show_page(self.page)

    def _file_list(self, parent):
        box = self._card(parent, 12, 10)
        box.pack(fill="x", pady=(12, 0))
        head = tk.Frame(box, bg=PANEL)
        head.pack(fill="x")
        self._label(head, f"INPUT FILES  ·  {len(self.files)}", 8, MUTED, "bold").pack(side="left")
        self._button(head, "Clear", self.clear_files).pack(side="right")
        if not self.files:
            self._label(box, "No images added yet. Use “Add images” to get started.", 9, MUTED).pack(anchor="w", pady=18)
        else:
            for path in self.files[:100]:
                row = tk.Frame(box, bg=PANEL)
                row.pack(fill="x", pady=(9, 0))
                self._label(row, "▧", 12, ACCENT).pack(side="left", padx=(0, 10))
                self._label(row, path.name, 9, TEXT, wraplength=560, anchor="w").pack(side="left", fill="x", expand=True)
                self._button(row, "×", lambda p=path: self.remove_file(p)).pack(side="right")

    def _tool_page(self, action):
        self.action = action
        title, desc = {
            "cutout": ("Background remover", "Create transparent PNGs with the installed local AI model."),
            "png": ("Image converter", "Convert images while keeping your originals untouched."),
            "pdf": ("Create PDF", "Combine multiple images into one PDF document."),
        }[action]
        self._label(self.content, title, 22, TEXT, "bold").pack(anchor="w")
        self._label(self.content, desc, 9, MUTED).pack(anchor="w", pady=(6, 15))
        if action == "cutout":
            panel = self._card(self.content)
            panel.pack(fill="x")
            self._label(panel, "✧  AI BACKGROUND REMOVAL", 9, ACCENT, "bold").pack(anchor="w")
            status = "AI model ready" if engine.ai_available() else "AI model setup required"
            color = GREEN if engine.ai_available() else RED
            self._label(panel, status, 12, color, "bold").pack(anchor="w", pady=(10, 3))
            self._label(panel, "The general-purpose IS-Net / U²-Net model runs locally. Install the model and Node worker dependencies if setup is incomplete.",
                        8, MUTED, wraplength=680, justify="left").pack(anchor="w")
        elif action == "png":
            panel = self._card(self.content)
            panel.pack(fill="x")
            self._label(panel, "OUTPUT FORMAT", 8, ACCENT, "bold").pack(anchor="w")
            self.format_var = tk.StringVar(value="png")
            choices = tk.Frame(panel, bg=PANEL)
            choices.pack(anchor="w", pady=(12, 0))
            for fmt in ("png", "jpg", "webp", "bmp", "tiff", "ico"):
                tk.Radiobutton(choices, text=fmt.upper(), value=fmt, variable=self.format_var,
                               bg=PANEL, fg=TEXT, selectcolor=PANEL_HOVER,
                               activebackground=PANEL, activeforeground=TEXT).pack(side="left", padx=(0, 13))
        self._file_list(self.content)
        controls = tk.Frame(self.content, bg=BG)
        controls.pack(fill="x", pady=(18, 0))
        self.run_button = self._button(controls, "Run on selected images  →",
                                       lambda a=action: self.run_action(a), True)
        self.run_button.pack(side="left")
        self.progress = tk.DoubleVar(value=0)
        self.progress_bar = tk.Canvas(controls, height=5, bg=PANEL, highlightthickness=0)
        self.progress_bar.pack(side="left", fill="x", expand=True, padx=(18, 0), pady=15)
        self.status_label = self._label(self.content, "Ready", 8, MUTED)
        self.status_label.pack(anchor="w", pady=(9, 0))
        if self.results:
            self._preview_section(self.content)

    def _queue_page(self):
        self._label(self.content, "Your current work", 22, TEXT, "bold").pack(anchor="w")
        self._label(self.content, "Review the files in this session before running a tool.",
                    9, MUTED).pack(anchor="w", pady=(6, 14))
        self._file_list(self.content)
        self._button(self.content, "＋  Add more images", self.add_files, True).pack(anchor="w", pady=(15, 0))
        if self.results:
            self._preview_section(self.content)

    def _settings_page(self):
        self._label(self.content, "Make Lustre work your way.", 22, TEXT, "bold").pack(anchor="w")
        self._label(self.content, "Workspace preferences and desktop behaviour.", 9, MUTED).pack(anchor="w", pady=(6, 18))
        output = self._card(self.content)
        output.pack(fill="x", pady=(0, 12))
        self._label(output, "OUTPUT LOCATION", 8, ACCENT, "bold").pack(anchor="w")
        self.output_mode = tk.StringVar(value=self.cfg.get("output_mode", "source"))
        for label, value in (("Save beside each original image", "source"),
                             ("Save everything to a custom folder", "custom")):
            tk.Radiobutton(output, text=label, variable=self.output_mode, value=value,
                           bg=PANEL, fg=TEXT, selectcolor=PANEL_HOVER,
                           activebackground=PANEL, activeforeground=TEXT).pack(anchor="w", pady=(10, 0))
        folder_row = tk.Frame(output, bg=PANEL)
        folder_row.pack(fill="x", pady=(12, 0))
        self.output_path = tk.StringVar(value=self.cfg.get("output_dir", str(engine.default_output_dir())))
        tk.Entry(folder_row, textvariable=self.output_path, bg="#10131b", fg=TEXT,
                 insertbackground=TEXT, relief="flat", bd=0).pack(side="left", fill="x", expand=True, ipady=10, padx=(0, 9))
        self._button(folder_row, "Browse", self.browse_output).pack(side="right")
        shortcuts = self._card(self.content)
        shortcuts.pack(fill="x", pady=(0, 12))
        self._label(shortcuts, "DESKTOP SHORTCUT", 8, ACCENT, "bold").pack(anchor="w")
        self.wheel_enabled = tk.BooleanVar(value=bool(self.cfg.get("wheel_enabled", True)))
        tk.Checkbutton(shortcuts, text="Enable Ctrl + Shift + mouse-wheel action selector",
                       variable=self.wheel_enabled, bg=PANEL, fg=TEXT, selectcolor=PANEL_HOVER,
                       activebackground=PANEL, activeforeground=TEXT).pack(anchor="w", pady=(12, 0))
        self._label(shortcuts, "Select files in Explorer, hold Ctrl + Shift and scroll to choose an action.",
                    8, MUTED).pack(anchor="w", pady=(6, 0))
        self._button(self.content, "Save preferences", self.save_settings, True).pack(anchor="w", pady=(8, 0))

    def browse_output(self):
        folder = filedialog.askdirectory(initialdir=self.output_path.get() or str(Path.home()))
        if folder:
            self.output_path.set(folder)

    def save_settings(self):
        try:
            folder = Path(self.output_path.get()).expanduser()
            folder.mkdir(parents=True, exist_ok=True)
            self.cfg.update({
                "output_mode": self.output_mode.get(),
                "output_dir": str(folder),
                "wheel_enabled": bool(self.wheel_enabled.get()),
            })
            save_config(self.cfg)
            notify_tray()
            messagebox.showinfo("Lustre", "Your preferences have been saved.", parent=self)
        except OSError as exc:
            messagebox.showerror("Lustre", str(exc), parent=self)

    def run_action(self, action):
        if self.busy:
            return
        if not self.files:
            messagebox.showinfo("Lustre", "Add at least one image first.", parent=self)
            return
        if action == "pdf" and not self.files:
            return
        if action == "png":
            action = self.format_var.get()
        files = list(self.files)
        self.busy = True
        self.run_button.config(state="disabled", text="Working…")
        for button in self.nav_buttons.values():
            button.config(state="disabled")
        self.status_label.config(text="Preparing files…", fg=ACCENT)
        self.progress.set(0)
        outdir = Path(self.cfg.get("output_dir") or engine.default_output_dir())
        preserve = self.cfg.get("output_mode", "source") == "source"

        def worker():
            try:
                def emit(pct, stage, detail=""):
                    self.events.put(("progress", pct, stage, detail))
                result = engine.process(files, action, outdir, emit, preserve_source_dirs=preserve)
                self.events.put(("done", result))
            except Exception as exc:
                self.events.put(("error", str(exc)))
        threading.Thread(target=worker, daemon=True, name="lustre-workspace-job").start()

    def _poll_events(self):
        try:
            while True:
                event = self.events.get_nowait()
                if event[0] == "progress":
                    _, pct, stage, detail = event
                    self.status_label.config(text=f"{stage}  ·  {detail}".strip(" ·"), fg=ACCENT)
                    self.progress.set(float(pct))
                    self.progress_bar.delete("all")
                    width = max(1, self.progress_bar.winfo_width())
                    self.progress_bar.create_rectangle(0, 0, width * float(pct) / 100, 5,
                                                        fill=ACCENT, outline="")
                elif event[0] == "done":
                    self.results = event[1]
                    self.busy = False
                    self.run_button.config(state="normal", text="Run on selected images  →")
                    for button in self.nav_buttons.values():
                        button.config(state="normal")
                    self.status_label.config(text=f"Complete · {len(self.results)} output file(s) created",
                                              fg=GREEN)
                    self._preview_section(self.content)
                elif event[0] == "error":
                    self.busy = False
                    self.run_button.config(state="normal", text="Run on selected images  →")
                    for button in self.nav_buttons.values():
                        button.config(state="normal")
                    self.status_label.config(text="Couldn't complete this task", fg=RED)
                    messagebox.showerror("Lustre — processing error", event[1], parent=self)
        except queue.Empty:
            pass
        self.after(100, self._poll_events)

    def _preview_section(self, parent):
        if not self.results:
            return
        section = self._card(parent, 12, 12)
        section.pack(fill="x", pady=(16, 0))
        self._label(section, "LATEST OUTPUTS", 8, ACCENT, "bold").pack(anchor="w")
        strip = tk.Frame(section, bg=PANEL)
        strip.pack(fill="x", pady=(10, 0))
        self._thumbs = []
        for path in self.results[:4]:
            item = tk.Frame(strip, bg=PANEL)
            item.pack(side="left", padx=(0, 12))
            try:
                with Image.open(path) as im:
                    im.thumbnail((104, 76))
                    thumb = ImageTk.PhotoImage(im.copy())
                self._thumbs.append(thumb)
                tk.Label(item, image=thumb, bg="#10131b").pack()
            except Exception:
                self._label(item, "▧", 22, MUTED).pack()
            self._label(item, path.name, 8, TEXT, wraplength=120).pack(anchor="w", pady=(5, 0))
        self._button(section, "Open output folder", self.open_output).pack(anchor="e", pady=(8, 0))

    def open_output(self):
        try:
            folder = self.results[0].parent if self.results else Path(
                self.cfg.get("output_dir") or engine.default_output_dir()
            )
            os.startfile(str(folder))
        except (OSError, AttributeError) as exc:
            messagebox.showerror("Lustre", str(exc), parent=self)


if __name__ == "__main__":
    LustreWorkspace().mainloop()
