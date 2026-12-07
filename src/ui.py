"""
SDGS user interface (Role 4) - plain Tkinter / ttk only (Python standard library).

main.py calls:   ui.run(db, engine)

Rules for this file:
  * Only the main thread touches widgets. Background work (scans, cleaning, restoring,
    loading tables) runs in a worker thread and hands its result back through
    SDGSApp.post(), which the main thread drains every 100 ms.
  * Errors are shown to the user, never swallowed silently.
"""
import csv
import os
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import scanner

# ---------------------------------------------------------------- look
BG = "#F3F5F9"
TEXT = "#1F2933"
MUTED = "#6B7785"
SIDEBAR = "#1D4E89"
SIDEBAR_HOVER = "#2B65AE"
SIDEBAR_ACTIVE = "#3C7DD9"
GREEN, GREEN_HOVER = "#2B8A3E", "#237032"
RED, RED_HOVER = "#C0392B", "#A02F23"
GREY, GREY_HOVER = "#E1E6EE", "#D0D7E3"
FONT = ("Segoe UI", 10)
FONT_BOLD = ("Segoe UI", 10, "bold")
TITLE_FONT = ("Segoe UI", 18, "bold")

ALL_FOLDERS = "All monitored folders"
BLOCKED_MSG = ("This location cannot be used because it is a whole drive, "
               "or a system or application folder.")
ACTION_LABELS = {"delete": "Quarantine", "archive": "Archive"}
LOG_LIMIT = 500

TEMPLATES = [   # (menu text, rule name, extension, action, days, size, unit, priority)
    ("Temporary files (.tmp, older than 7 days)", "Clean temporary files", ".tmp", "Quarantine", 7, 0, "MB", 10),
    ("Old installers (.exe, over 10 MB, older than 90 days)", "Quarantine old installers", ".exe", "Quarantine", 90, 10, "MB", 6),
    ("Old zip files (.zip, over 50 MB, older than 90 days)", "Archive old zip files", ".zip", "Archive", 90, 50, "MB", 5),
    ("Large videos (.mp4, over 1 GB, older than 60 days)", "Archive large videos", ".mp4", "Archive", 60, 1, "GB", 8),
    ("Old PDF files (.pdf, older than 180 days)", "Archive old PDFs", ".pdf", "Archive", 180, 0, "MB", 4),
    ("Old Word files (.docx, older than 180 days)", "Archive old Word files", ".docx", "Archive", 180, 0, "MB", 4),
    ("Old Excel files (.xlsx, older than 180 days)", "Archive old Excel files", ".xlsx", "Archive", 180, 0, "MB", 4),
    ("Old PowerPoint files (.pptx, older than 180 days)", "Archive old PowerPoint files", ".pptx", "Archive", 180, 0, "MB", 4),
]
OTHER_EXT = "Other (write it)"
EXTENSIONS = ["ALL", ".tmp", ".log", ".pdf", ".docx", ".xlsx", ".pptx", ".jpg", ".png",
              ".mp4", ".zip", ".exe", OTHER_EXT]


def _find_icon():
    here = Path(__file__).resolve().parent
    candidates = [Path.cwd() / "sdgs.ico", here.parent / "sdgs.ico", here / "sdgs.ico"]
    bundle = getattr(sys, "_MEIPASS", None)          # set when packaged with PyInstaller
    if bundle:
        candidates.insert(0, Path(bundle) / "sdgs.ico")
    for path in candidates:
        if path.exists():
            return str(path)
    return None


def _norm(path):
    return os.path.normcase(os.path.abspath(path))


def format_size(mb):
    mb = mb or 0.0
    if mb < 1:
        return f"{mb * 1024:.0f} KB"
    if mb < 1024:
        return f"{mb:.1f} MB"
    return f"{mb / 1024:.2f} GB"


def drive_kind(path):
    """'removable', 'network' or '' (Windows only; anything unknown counts as normal)."""
    try:
        if path.startswith("\\\\"):
            return "network"
        if os.name != "nt":
            return ""
        import ctypes
        drive = os.path.splitdrive(os.path.abspath(path))[0] + "\\"
        kind = ctypes.windll.kernel32.GetDriveTypeW(drive)
        return {2: "removable", 4: "network"}.get(kind, "")
    except Exception:
        return ""


def folder_warnings(path):
    """Reasons to ask the user twice before monitoring this folder."""
    out = []
    chosen = _norm(path)
    home = _norm(str(Path.home()))
    big = [home] + [_norm(str(Path.home() / n)) for n in
                    ("Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music", "OneDrive")]
    if chosen == home or home.startswith(chosen + os.sep) or chosen in big:
        out.append("This is a large personal folder (it may hold many important files).")
    elif os.path.dirname(chosen.rstrip(os.sep)) == os.path.splitdrive(chosen)[0] + os.sep:
        out.append("This is a top-level folder of a drive. It may contain programs or important data.")
    kind = drive_kind(path)
    if kind == "removable":
        out.append("It is on a removable drive. If the drive is unplugged, the files cannot be restored "
                   "until it is connected again.")
    elif kind == "network":
        out.append("It is on a network location, which can be slow and may disconnect during a scan.")
    return out


class RowTip:
    """Shows a small box with the full text of a table row when the mouse rests on it."""
    DELAY_MS = 500

    def __init__(self, tree, text_for_row):
        self.tree = tree
        self.text_for_row = text_for_row
        self.row = None
        self.job = None
        self.tip = None
        tree.bind("<Motion>", self._motion, add="+")
        for sequence in ("<Leave>", "<ButtonPress>", "<MouseWheel>"):
            tree.bind(sequence, lambda _e: self._reset(), add="+")

    def _motion(self, event):
        row = self.tree.identify_row(event.y)
        if row == self.row:
            return
        self._reset()
        self.row = row
        if row:
            self.job = self.tree.after(self.DELAY_MS, lambda: self._show(row, event.x_root, event.y_root))

    def _show(self, row, x, y):
        self.job = None
        try:
            text = self.text_for_row(row)
        except Exception:
            return
        if not text:
            return
        self.tip = tk.Toplevel(self.tree)
        self.tip.wm_overrideredirect(True)
        tk.Label(self.tip, text=text, justify="left", background="#FFFBE6", foreground=TEXT,
                 relief="solid", borderwidth=1, padx=8, pady=5, wraplength=760,
                 font=FONT).pack()
        self.tip.wm_geometry(f"+{x + 14}+{y + 18}")

    def _reset(self):
        if self.job is not None:
            try:
                self.tree.after_cancel(self.job)
            except Exception:
                pass
            self.job = None
        if self.tip is not None:
            try:
                self.tip.destroy()
            except Exception:
                pass
            self.tip = None
        self.row = None


def clear_tree(tree):
    for item in tree.get_children():
        tree.delete(item)


def make_table(parent, columns, headings, widths, anchors=None, selectmode="extended", hint=""):
    box = ttk.Frame(parent)
    box.pack(fill="both", expand=True, pady=6)
    tree = ttk.Treeview(box, columns=columns, show="headings", selectmode=selectmode)
    for col, head, width in zip(columns, headings, widths):
        tree.heading(col, text=head)
        tree.column(col, width=width, anchor=(anchors or {}).get(col, "w"))
    bar = ttk.Scrollbar(box, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=bar.set)
    tree.pack(side="left", fill="both", expand=True)
    bar.pack(side="right", fill="y")
    tree.hint_label = ttk.Label(box, text=hint, style="Hint.TLabel")
    return tree


def show_empty_hint(tree, empty):
    if empty:
        tree.hint_label.place(in_=tree, relx=0.5, rely=0.3, anchor="center")
    else:
        tree.hint_label.place_forget()


def sort_key_text(text):
    try:
        return (0, float(text))
    except (TypeError, ValueError):
        return (1, str(text).lower())


# ====================================================================== app
class SDGSApp(tk.Tk):
    def __init__(self, db, engine):
        super().__init__()
        self.db = db
        self.engine = engine
        self._queue = queue.Queue()
        self._critical = 0                 # restore / cleanup operations in progress

        self.title("Smart Directory Governance System (SDGS)")
        self.geometry("1150x720")
        self.minsize(980, 620)
        self.configure(bg=BG)
        icon = _find_icon()
        if icon:
            try:
                self.iconbitmap(icon)
            except tk.TclError:
                pass

        self._build_styles()
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        self._build_sidebar()
        self._build_frames()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(100, self._drain_queue)
        self.after(30000, self._periodic_refresh)

    # ------------------------------------------------ styles
    def _build_styles(self):
        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure(".", background=BG, foreground=TEXT, font=FONT)
        for name in ("TFrame", "TLabel", "TCheckbutton", "TLabelframe"):
            st.configure(name, background=BG)
        st.configure("TLabelframe.Label", background=BG, foreground=TEXT, font=FONT_BOLD)
        st.configure("Title.TLabel", font=TITLE_FONT, foreground=SIDEBAR)
        st.configure("Hint.TLabel", foreground=MUTED, font=("Segoe UI", 10, "italic"))
        st.configure("Big.TLabel", font=("Segoe UI", 24, "bold"), foreground=SIDEBAR, background="white")
        st.configure("Sub.TLabel", font=("Segoe UI", 12, "bold"), foreground=TEXT)
        st.configure("Card.TFrame", background="white", relief="solid", borderwidth=1, bordercolor="#DDE3EC")
        st.configure("Inner.TFrame", background="white")
        st.configure("Tile.TFrame", background=BG)
        st.configure("TileNum.TLabel", background=BG, foreground=SIDEBAR, font=("Segoe UI", 18, "bold"))
        st.configure("TileLabel.TLabel", background=BG, foreground=MUTED, font=("Segoe UI", 9))
        st.configure("Card.TLabel", background="white", foreground=TEXT)
        st.configure("CardHead.TLabel", background="white", foreground=MUTED, font=FONT_BOLD)
        st.configure("CardMuted.TLabel", background="white", foreground=MUTED, font=("Segoe UI", 9))
        st.configure("Num.TLabel", background="white", foreground=SIDEBAR, font=("Segoe UI", 18, "bold"))

        def button(style, bg, hover, fg=TEXT, disabled_bg=GREY):
            st.configure(style, background=bg, foreground=fg, font=FONT_BOLD, padding=(16, 8),
                         borderwidth=0, focuscolor=bg, relief="flat")
            st.map(style, background=[("disabled", disabled_bg), ("active", hover)],
                   foreground=[("disabled", "#9AA3B0")])
        button("TButton", GREY, GREY_HOVER)
        button("Primary.TButton", GREEN, GREEN_HOVER, "white", "#B7D4BD")
        button("Danger.TButton", RED, RED_HOVER, "white", "#E6B8B2")

        st.configure("Side.TFrame", background=SIDEBAR)
        st.configure("Side.TLabel", background=SIDEBAR, foreground="white", font=("Segoe UI", 20, "bold"))
        st.configure("SideSub.TLabel", background=SIDEBAR, foreground="#BBD0EE", font=("Segoe UI", 9))
        for style, bg in (("Nav.TButton", SIDEBAR), ("NavActive.TButton", SIDEBAR_ACTIVE)):
            st.configure(style, background=bg, foreground="white", font=("Segoe UI", 11, "bold"),
                         anchor="w", padding=(18, 12), borderwidth=0, focuscolor=bg, relief="flat")
            st.map(style, background=[("active", SIDEBAR_HOVER if bg == SIDEBAR else SIDEBAR_ACTIVE)])

        st.configure("Treeview", background="white", fieldbackground="white", foreground=TEXT,
                     rowheight=28, font=FONT, borderwidth=1)
        st.map("Treeview", background=[("selected", SIDEBAR_ACTIVE)], foreground=[("selected", "white")])
        st.configure("Treeview.Heading", background=GREY, foreground=TEXT, font=FONT_BOLD,
                     padding=(6, 6), relief="flat")
        st.map("Treeview.Heading", background=[("active", GREY_HOVER)])
        st.configure("TEntry", fieldbackground="white", padding=4)
        st.configure("TCombobox", fieldbackground="white", padding=4)
        st.map("TCombobox", fieldbackground=[("readonly", "white")])
        st.map("TEntry", fieldbackground=[("disabled", GREY)], foreground=[("disabled", "#8A94A3")])
        st.configure("Horizontal.TProgressbar", background=GREEN, troughcolor=GREY)

    # ------------------------------------------------ thread hand-off
    def post(self, fn):
        """Thread-safe: run fn() later on the main thread."""
        self._queue.put(fn)

    def _drain_queue(self):
        try:
            while True:
                fn = self._queue.get_nowait()
                try:
                    fn()
                except Exception as exc:
                    messagebox.showerror("Error", f"{type(exc).__name__}: {exc}")
        except queue.Empty:
            pass
        self.after(100, self._drain_queue)

    def run_background(self, work, on_result, on_error=None, critical=False):
        """Run work() in a thread; call on_result(value) or on_error(exc) on the main thread."""
        if critical:
            self._critical += 1

        def finish(callback, arg):
            if critical:
                self._critical -= 1
            callback(arg)

        def default_error(exc):
            messagebox.showerror("Error", f"{type(exc).__name__}: {exc}")

        def runner():
            try:
                value = work()
            except Exception as exc:
                self.post(lambda e=exc: finish(on_error or default_error, e))
                return
            self.post(lambda v=value: finish(on_result, v))

        threading.Thread(target=runner, daemon=True).start()

    # ------------------------------------------------ layout
    def _build_sidebar(self):
        side = ttk.Frame(self, style="Side.TFrame", width=250)
        side.grid(row=0, column=0, sticky="ns")
        side.grid_propagate(False)
        ttk.Label(side, text="SDGS", style="Side.TLabel").pack(anchor="w", padx=22, pady=(26, 0))
        ttk.Frame(side, style="Side.TFrame", height=22).pack()
        self.nav = {}
        for key, text in (("dashboard", "Dashboard"), ("rules", "Lifecycle Rules"),
                          ("folders", "Monitored Folders"), ("protection", "Protected Files"),
                          ("logs", "Activity Logs & Recovery"), ("settings", "Settings")):
            btn = ttk.Button(side, text=text, style="Nav.TButton", command=lambda k=key: self.show_frame(k))
            btn.pack(fill="x", pady=1)
            self.nav[key] = btn

    def _build_frames(self):
        holder = ttk.Frame(self, padding=(24, 18))
        holder.grid(row=0, column=1, sticky="nsew")
        holder.columnconfigure(0, weight=1)
        holder.rowconfigure(0, weight=1)
        self.frames = {
            "dashboard": DashboardView(holder, self),
            "rules": RulesView(holder, self),
            "folders": FoldersView(holder, self),
            "protection": ProtectionView(holder, self),
            "logs": LogsRecoveryView(holder, self),
            "settings": SettingsView(holder, self),
        }
        for frame in self.frames.values():
            frame.grid(row=0, column=0, sticky="nsew")
        self.current = None
        self.show_frame("dashboard")

    def show_frame(self, name):
        if name == self.current and name == "settings":
            return                                  # never reload the form over unsaved edits
        old = self.frames.get(self.current)
        if old is not None and name != self.current and hasattr(old, "confirm_leave") \
                and not old.confirm_leave():
            return
        self.current = name
        for key, btn in self.nav.items():
            btn.configure(style="NavActive.TButton" if key == name else "Nav.TButton")
        frame = self.frames[name]
        frame.tkraise()
        frame.refresh_data()

    def _periodic_refresh(self):
        if self.current == "dashboard":
            self.frames["dashboard"].refresh_data()
        self.after(30000, self._periodic_refresh)

    def on_close(self):
        if self.engine.is_scanning():
            messagebox.showinfo(
                "Scan in progress",
                "A scan is running, so the program cannot be closed until it finishes.\n\n"
                "You can minimize the window and come back later.")
            return
        if self._critical > 0:
            messagebox.showinfo("Please wait", "An operation is still running. Try again in a moment.")
            return
        current = self.frames.get(self.current)
        if hasattr(current, "confirm_leave") and not current.confirm_leave():
            return
        self.destroy()


class ScrollableView(ttk.Frame):
    """A page that gets a vertical scrollbar when the window is too small to show everything."""

    def __init__(self, parent):
        super().__init__(parent)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(self, bg=BG, highlightthickness=0, borderwidth=0)
        self.scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.body = ttk.Frame(self.canvas)
        self._window = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.body.bind("<Configure>", lambda _e: self._update_scroll())
        self.canvas.bind("<Configure>", self._on_canvas_resize)
        self.canvas.bind("<Enter>", lambda _e: self.canvas.bind_all("<MouseWheel>", self._wheel))
        self.canvas.bind("<Leave>", lambda _e: self.canvas.unbind_all("<MouseWheel>"))

    def _on_canvas_resize(self, event):
        self.canvas.itemconfigure(self._window, width=event.width)
        self._update_scroll()

    def _update_scroll(self):
        box = self.canvas.bbox("all")
        if not box:
            return
        self.canvas.configure(scrollregion=box)
        needed = box[3] > self.canvas.winfo_height()
        if needed:
            self.scrollbar.grid(row=0, column=1, sticky="ns")
        else:
            self.scrollbar.grid_remove()
            self.canvas.yview_moveto(0)

    def _wheel(self, event):
        if self.scrollbar.winfo_ismapped():
            self.canvas.yview_scroll(int(-event.delta / 120), "units")


# ====================================================================== Dashboard
class DashboardView(ScrollableView):
    TOTAL_TILES = (("Moved to Quarantine", "Quarantined"), ("Archived", "Archived"),
                   ("Permanent_Deletion", "Permanently Deleted"), ("File Recovered", "Recovered"))
    SCAN_TILES = (("quarantined", "Quarantined"), ("archived", "Archived"), ("protected", "Protected"),
                  ("ignored", "No rule matched"), ("skipped", "Skipped (in use)"), ("errors", "Errors"))

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self._token = 0
        body = self.body
        ttk.Label(body, text="Dashboard", style="Title.TLabel").pack(anchor="w")
        ttk.Label(body, text="Overview of your folders and what the system has done.",
                  style="Hint.TLabel").pack(anchor="w", pady=(0, 14))

        # --- scan panel (the progress bar always has its place, so nothing jumps)
        panel = ttk.Frame(body, style="Card.TFrame", padding=(24, 18))
        panel.pack(fill="x")
        top = ttk.Frame(panel, style="Inner.TFrame")
        top.pack(fill="x")
        text = ttk.Frame(top, style="Inner.TFrame")
        text.pack(side="left")
        ttk.Label(text, text="Scan", style="CardHead.TLabel").pack(anchor="w")
        self.time_var = tk.StringVar(value="Last scan: ...")
        ttk.Label(text, textvariable=self.time_var, style="Card.TLabel").pack(anchor="w", pady=(4, 0))
        self.scan_btn = ttk.Button(top, text="START SCAN", style="Primary.TButton", command=self.trigger_scan)
        self.scan_btn.pack(side="right", padx=(30, 4), pady=2)
        self.bar = ttk.Progressbar(panel, mode="indeterminate")
        self.bar.pack(fill="x", pady=(14, 4))
        self.status_var = tk.StringVar(value="Ready.")
        ttk.Label(panel, textvariable=self.status_var, style="CardMuted.TLabel").pack(anchor="w")

        # --- current contents
        row = ttk.Frame(body)
        row.pack(fill="x", pady=(16, 0))
        row.columnconfigure((0, 1), weight=1, uniform="cur")
        self.q_var, self.a_var = tk.StringVar(value="..."), tk.StringVar(value="...")
        self.q_sub, self.a_sub = tk.StringVar(value=""), tk.StringVar(value="")
        self._content_card(row, 0, "In Quarantine now", self.q_var, self.q_sub, "Open Quarantine Folder",
                           lambda: self.open_folder(self.app.engine.quarantine_dir))
        self._content_card(row, 1, "In Archive now", self.a_var, self.a_sub, "Open Archive Folder",
                           lambda: self.open_folder(self.app.engine.archive_dir))

        # --- statistics: two halves
        halves = ttk.Frame(body)
        halves.pack(fill="x", pady=(16, 0))
        halves.columnconfigure((0, 1), weight=1, uniform="half")
        self.total_vars = {}
        self.result_vars = {}
        self._stats_card(halves, 0, "All time (since the system started)", self.TOTAL_TILES, self.total_vars, 2)
        self._stats_card(halves, 1, "Last scan (this session)", self.SCAN_TILES, self.result_vars, 3)

    def _content_card(self, row, col, title, var, sub, button_text, command):
        card = ttk.Frame(row, style="Card.TFrame", padding=(24, 18))
        card.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 8, 8 if col == 0 else 0))
        ttk.Label(card, text=title, style="CardHead.TLabel").pack(anchor="w")
        ttk.Label(card, textvariable=var, style="Big.TLabel").pack(anchor="w", pady=(8, 0))
        ttk.Label(card, textvariable=sub, style="CardMuted.TLabel").pack(anchor="w", pady=(0, 12))
        ttk.Button(card, text=button_text, command=command).pack(anchor="w")

    def _stats_card(self, parent, col, title, tiles, store, per_row):
        card = ttk.Frame(parent, style="Card.TFrame", padding=(20, 16))
        card.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 8, 8 if col == 0 else 0))
        ttk.Label(card, text=title, style="CardHead.TLabel").pack(anchor="w", pady=(0, 10))
        grid = ttk.Frame(card, style="Inner.TFrame")
        grid.pack(fill="x")
        for index, (key, label) in enumerate(tiles):
            r, c = divmod(index, per_row)
            grid.columnconfigure(c, weight=1, uniform="t")
            var = tk.StringVar(value="-")
            store[key] = var
            tile = ttk.Frame(grid, style="Tile.TFrame", padding=(12, 10))
            tile.grid(row=r, column=c, sticky="nsew", padx=3, pady=3)
            ttk.Label(tile, textvariable=var, style="TileNum.TLabel").pack(anchor="w")
            ttk.Label(tile, text=label, style="TileLabel.TLabel").pack(anchor="w")

    def trigger_scan(self):
        db = self.app.db
        if not [d for d in db.get_monitored_directories() if not d.get("is_excluded")]:
            messagebox.showinfo("Nothing to scan", "Add a monitored folder first (Monitored Folders).")
            return
        if not db.get_all_rules():
            messagebox.showinfo("No rules", "Add at least one rule first (Lifecycle Rules).")
            return
        self.scan_btn.state(["disabled"])
        self.status_var.set("Scanning folders...")
        self.bar.start(12)

        def progress(summary):                       # called from the scan thread
            count = summary.get("scanned", 0)
            self.app.post(lambda: self.status_var.set(f"Scanning... {count} files processed"))

        started = self.app.engine.run_scan_async(
            trigger="manual", progress_cb=progress,
            on_done=lambda stats: self.app.post(lambda: self._scan_done(stats)))
        if not started:
            self._scan_ui_reset("Ready.")
            messagebox.showwarning("Scan", "A scan is already in progress.")

    def _scan_ui_reset(self, message):
        self.bar.stop()
        self.scan_btn.state(["!disabled"])
        self.status_var.set(message)

    def _scan_done(self, stats):
        status = stats.get("status")
        if status == "error":
            self._scan_ui_reset("The last scan failed.")
            self.refresh_data()
            messagebox.showerror("Scan Error", f"The scan failed: {stats.get('error', 'unknown error')}")
            return
        if status == "busy":
            self._scan_ui_reset("Ready.")
            messagebox.showwarning("Scan", "A scan is already in progress.")
            return
        self._scan_ui_reset(f"Finished. {stats.get('scanned', 0)} files scanned.")
        for key, var in self.result_vars.items():
            var.set(str(stats.get(key, 0)))
        text = (f"Scan finished.\n\n"
                f"Scanned: {stats.get('scanned', 0)}\n"
                f"Quarantined: {stats.get('quarantined', 0)}\n"
                f"Archived: {stats.get('archived', 0)}\n"
                f"Protected (skipped): {stats.get('protected', 0)}\n"
                f"No rule matched: {stats.get('ignored', 0)}\n"
                f"Skipped (file in use or missing): {stats.get('skipped', 0)}\n"
                f"Errors: {stats.get('errors', 0)}")
        # Show the dialog only after the numbers behind it are updated (a dialog can pause the
        # screen updates, and the cards would show old numbers until it is closed).
        self.refresh_data(after=lambda: messagebox.showinfo("Scan Results", text))

    def open_folder(self, folder):
        path = Path(folder)
        if not path.exists() or not any(path.iterdir()):
            messagebox.showinfo("Info", "Nothing has been moved there yet.")
            return
        try:
            os.startfile(str(path))
        except Exception as exc:
            messagebox.showerror("Error", f"Could not open the folder: {exc}")

    def refresh_data(self, after=None):
        self._token += 1
        token = self._token
        last = self.app.db.get_setting("last_scan_time")
        self.time_var.set("Last scan: " + (str(last).replace("T", " ")[:19] if last else "never"))

        def work():
            q_count = a_count = 0
            q_mb = a_mb = 0.0
            for e in self.app.engine.list_restorable(with_sizes=True):
                if not e.get("exists"):
                    continue                  # file was removed by hand: do not count it
                if e.get("action_taken") == "Moved to Quarantine":
                    q_count += 1
                    q_mb += e.get("size_mb") or 0.0
                elif e.get("action_taken") == "Archived":
                    a_count += 1
                    a_mb += e.get("size_mb") or 0.0
            totals = {key: 0 for key, _ in self.TOTAL_TILES}
            for r in self.app.db.get_logs():
                if r.get("action_taken") in totals:
                    totals[r["action_taken"]] += 1
            return q_count, format_size(q_mb), a_count, format_size(a_mb), totals

        def show(r):
            if token != self._token:      # a newer refresh was started: ignore this late answer
                if after:
                    after()
                return
            self.q_var.set(f"{r[0]} file{'s' if r[0] != 1 else ''}")
            self.q_sub.set(f"Total size: {r[1]}")
            self.a_var.set(f"{r[2]} file{'s' if r[2] != 1 else ''}")
            self.a_sub.set(f"Total size: {r[3]}")
            for key, count in r[4].items():
                self.total_vars[key].set(str(count))
            if after:
                after()

        def failed(exc):
            self.q_var.set("Could not load")
            self.q_sub.set(f"{type(exc).__name__}: {exc}")
            if after:
                after()

        self.app.run_background(work, show, failed)


# ========================================================================== Rules
class RulesView(ttk.Frame):
    COLS = ("id", "name", "ext", "scope", "action", "size", "age", "prio")
    HEADS = ("ID", "Name", "Extension", "Applies to", "Action", "Min Size", "Older than (days)", "Priority")

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.selected_rule_id = None
        self.rules_by_item = {}
        self.sort_state = None            # (column, reverse)

        ttk.Label(self, text="Lifecycle Rules", style="Title.TLabel").pack(anchor="w", pady=(0, 8))

        form = ttk.LabelFrame(self, text="Rule", padding=10)
        form.pack(fill="x")
        form.columnconfigure((1, 3), weight=1)

        ttk.Label(form, text="Name (optional):").grid(row=0, column=0, sticky="w", padx=6, pady=5)
        self.name_entry = ttk.Entry(form)
        self.name_entry.grid(row=0, column=1, sticky="ew", padx=6, pady=5)

        ttk.Label(form, text="Extension:").grid(row=0, column=2, sticky="w", padx=6, pady=5)
        self.ext_combo = ttk.Combobox(form, values=EXTENSIONS)
        self.ext_combo.grid(row=0, column=3, sticky="ew", padx=6, pady=5)
        self.ext_combo.bind("<<ComboboxSelected>>", self.on_ext_selected)

        ttk.Label(form, text="Action:").grid(row=1, column=0, sticky="w", padx=6, pady=5)
        self.action_combo = ttk.Combobox(form, values=["Quarantine", "Archive"], state="readonly")
        self.action_combo.grid(row=1, column=1, sticky="ew", padx=6, pady=5)

        ttk.Label(form, text="Minimum size:").grid(row=1, column=2, sticky="w", padx=6, pady=5)
        size_box = ttk.Frame(form)
        size_box.grid(row=1, column=3, sticky="ew", padx=6, pady=5)
        self.size_entry = ttk.Entry(size_box, width=10)
        self.size_entry.pack(side="left", padx=(0, 6))
        self.unit_combo = ttk.Combobox(size_box, values=["KB", "MB", "GB"], state="readonly", width=5)
        self.unit_combo.pack(side="left")

        ttk.Label(form, text="Older than (days):").grid(row=2, column=0, sticky="w", padx=6, pady=5)
        self.age_entry = ttk.Entry(form)
        self.age_entry.grid(row=2, column=1, sticky="ew", padx=6, pady=5)

        ttk.Label(form, text="Priority (higher runs first):").grid(row=2, column=2, sticky="w", padx=6, pady=5)
        self.prio_entry = ttk.Entry(form, width=10)
        self.prio_entry.grid(row=2, column=3, sticky="w", padx=6, pady=5)

        ttk.Label(form, text="Applies to:").grid(row=3, column=0, sticky="w", padx=6, pady=5)
        self.scope_combo = ttk.Combobox(form, values=[ALL_FOLDERS], state="readonly")
        self.scope_combo.grid(row=3, column=1, sticky="ew", padx=6, pady=5)

        ttk.Label(form, text="Template:").grid(row=3, column=2, sticky="w", padx=6, pady=5)
        self.template_combo = ttk.Combobox(form, values=[t[0] for t in TEMPLATES], state="readonly")
        self.template_combo.grid(row=3, column=3, sticky="ew", padx=6, pady=5)
        self.template_combo.bind("<<ComboboxSelected>>", self.on_template_selected)

        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=8)
        self.save_btn = ttk.Button(bar, text="Add New Rule", style="Primary.TButton", command=self.save_rule)
        self.save_btn.pack(side="left", padx=(0, 8))
        self.update_btn = ttk.Button(bar, text="Update Selected Rule", command=self.update_rule)
        self.update_btn.pack(side="left", padx=(0, 8))
        self.delete_btn = ttk.Button(bar, text="Delete Selected", style="Danger.TButton", command=self.delete_rule)
        self.delete_btn.pack(side="left", padx=(0, 8))
        ttk.Button(bar, text="Clear Form", command=self.clear_form).pack(side="left")

        self.tree = make_table(
            self, self.COLS, self.HEADS, (45, 170, 90, 200, 100, 90, 120, 70),
            anchors={c: "center" for c in self.COLS if c not in ("name", "scope")},
            hint="No rules yet. Fill in the form above and press Add New Rule.")
        for col in self.COLS:
            self.tree.heading(col, command=lambda c=col: self.sort_column(c))
        self.tree.bind("<<TreeviewSelect>>", self.on_row_select)

        self.clear_form()

    # ---- form helpers
    @staticmethod
    def _set(entry, value):
        entry.delete(0, "end")
        entry.insert(0, str(value))

    def on_ext_selected(self, _event=None):
        if self.ext_combo.get().startswith("Other"):
            self.ext_combo.set("")
            self.ext_combo.focus_set()

    def on_template_selected(self, _event=None):
        text = self.template_combo.get()
        for t in TEMPLATES:
            if t[0] == text:
                self.apply_template(*t[1:])
                return

    def apply_template(self, name, ext, action, age, size, unit, prio):
        self._set(self.name_entry, name)
        self.ext_combo.set(ext)
        self.action_combo.set(action)
        self._set(self.age_entry, age)
        self._set(self.size_entry, size)
        self.unit_combo.set(unit)
        self._set(self.prio_entry, prio)

    def refresh_scopes(self):
        paths = [d["full_path"] for d in self.app.db.get_monitored_directories() if not d.get("is_excluded")]
        self.scope_combo.configure(values=[ALL_FOLDERS] + paths)
        if not self.scope_combo.get():
            self.scope_combo.set(ALL_FOLDERS)

    def clear_form(self):
        self.selected_rule_id = None
        self._set(self.name_entry, "")
        self.ext_combo.set(".tmp")
        self.action_combo.set("Quarantine")
        self._set(self.size_entry, 0)
        self.unit_combo.set("MB")
        self._set(self.age_entry, 7)
        self._set(self.prio_entry, 10)
        self.scope_combo.set(ALL_FOLDERS)
        self.template_combo.set("")
        self.save_btn.state(["!disabled"])
        self.update_btn.state(["disabled"])
        self.delete_btn.state(["disabled"])
        for item in self.tree.selection():
            self.tree.selection_remove(item)

    def read_form(self):
        """Return (ext, size_mb, days, action, priority, name, folder) or None if invalid."""
        ext = self.ext_combo.get().strip()
        if not ext or ext.startswith("Other"):
            messagebox.showerror("Invalid rule", "Type the extension, for example .iso")
            return None
        if ext.upper() in ("ALL", "*", ".ALL"):
            ext = "ALL"
        elif not ext.startswith("."):
            ext = "." + ext
        action = "delete" if self.action_combo.get() == "Quarantine" else "archive"
        try:
            size = float(self.size_entry.get().strip())
            if size < 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid rule", "Minimum size must be a number of 0 or more.")
            return None
        unit = self.unit_combo.get()
        size_mb = size * 1024 if unit == "GB" else size / 1024 if unit == "KB" else size
        try:
            age = int(self.age_entry.get().strip())
            if age < 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid rule", "Days must be a whole number of 0 or more.")
            return None
        try:
            prio = int(self.prio_entry.get().strip())
        except ValueError:
            messagebox.showerror("Invalid rule", "Priority must be a whole number.")
            return None
        scope = self.scope_combo.get()
        folder = None if scope in ("", ALL_FOLDERS) else scope
        if ext == "ALL" and age == 0 and size_mb == 0:
            where = f"in {folder}" if folder else "in all your monitored folders"
            if not messagebox.askyesno(
                    "Safety warning",
                    f"This rule matches ALL files of any age and size {where} and will quarantine "
                    "or archive them. Continue?"):
                return None
        return ext, size_mb, age, action, prio, (self.name_entry.get().strip() or None), folder

    # ---- actions
    def save_rule(self):
        values = self.read_form()
        if values is None:
            return
        try:
            self.app.db.insert_rule(*values)
        except Exception as exc:
            messagebox.showerror("Rule not saved", str(exc))
            return
        self.clear_form()
        self.refresh_data()

    def update_rule(self):
        if self.selected_rule_id is None:
            return
        values = self.read_form()
        if values is None:
            return
        try:
            self.app.db.update_rule(self.selected_rule_id, *values)
        except Exception as exc:
            messagebox.showerror("Rule not saved", str(exc))
            return
        self.clear_form()
        self.refresh_data()

    def delete_rule(self):
        ids = [self.rules_by_item[i]["rule_id"] for i in self.tree.selection() if i in self.rules_by_item]
        if not ids:
            return
        if not messagebox.askyesno(
                "Delete rules", f"Delete {len(ids)} selected rule{'s' if len(ids) != 1 else ''}?\n\n"
                                "Files already moved by these rules are not affected."):
            return
        try:
            for rule_id in ids:
                self.app.db.delete_rule(rule_id)
        except Exception as exc:
            messagebox.showerror("Error", str(exc))
        self.clear_form()
        self.refresh_data()

    def on_row_select(self, _event=None):
        selection = self.tree.selection()
        self.delete_btn.state(["!disabled"] if selection else ["disabled"])
        if len(selection) != 1:
            self.selected_rule_id = None
            self.update_btn.state(["disabled"])
            self.save_btn.state(["!disabled"])
            return
        rule = self.rules_by_item.get(selection[0])
        if not rule:
            return
        self.selected_rule_id = rule["rule_id"]
        self._set(self.name_entry, rule.get("name") or "")
        self.ext_combo.set(rule["extension"])
        self.action_combo.set(ACTION_LABELS.get(rule["action"], "Archive"))
        mb = rule.get("min_size") or 0
        if mb >= 1024 and mb % 1024 == 0:
            self._set(self.size_entry, f"{mb / 1024:g}")
            self.unit_combo.set("GB")
        elif 0 < mb < 1:
            self._set(self.size_entry, f"{mb * 1024:g}")
            self.unit_combo.set("KB")
        else:
            self._set(self.size_entry, f"{mb:g}")
            self.unit_combo.set("MB")
        self._set(self.age_entry, rule["max_age_days"])
        self._set(self.prio_entry, rule["priority"])
        self.scope_combo.set(rule.get("folder_path") or ALL_FOLDERS)
        self.save_btn.state(["disabled"])
        self.update_btn.state(["!disabled"])

    # ---- sorting with an arrow on the sorted column
    def sort_column(self, col):
        reverse = bool(self.sort_state and self.sort_state[0] == col and not self.sort_state[1])
        self.sort_state = (col, reverse)
        self.apply_sort()

    def apply_sort(self):
        for col, head in zip(self.COLS, self.HEADS):
            arrow = ""
            if self.sort_state and self.sort_state[0] == col:
                arrow = "  ▼" if self.sort_state[1] else "  ▲"
            self.tree.heading(col, text=head + arrow)
        if not self.sort_state:
            return
        col, reverse = self.sort_state

        def key(item):
            if col == "size":
                return (0, self.rules_by_item[item].get("min_size") or 0)
            return sort_key_text(self.tree.set(item, col))
        items = sorted(self.tree.get_children(""), key=key, reverse=reverse)
        for index, item in enumerate(items):
            self.tree.move(item, "", index)

    def refresh_data(self):
        self.refresh_scopes()
        clear_tree(self.tree)
        self.rules_by_item = {}
        monitored = {_norm(d["full_path"]) for d in self.app.db.get_monitored_directories()
                     if not d.get("is_excluded")}
        rules = self.app.db.get_all_rules()
        for rule in rules:
            folder = rule.get("folder_path")
            if not folder:
                scope = "All folders"
            elif _norm(folder) in monitored:
                scope = folder
            else:
                scope = f"{folder} (not monitored)"
            item = self.tree.insert("", "end", values=(
                rule["rule_id"], rule.get("name") or "-", rule["extension"], scope,
                ACTION_LABELS.get(rule["action"], rule["action"]), format_size(rule.get("min_size") or 0),
                rule["max_age_days"], rule["priority"]))
            self.rules_by_item[item] = rule
        show_empty_hint(self.tree, not rules)
        self.apply_sort()


# ======================================================================== Folders
class FoldersView(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        ttk.Label(self, text="Monitored Folders", style="Title.TLabel").pack(anchor="w", pady=(0, 8))
        bar = ttk.Frame(self)
        bar.pack(anchor="w", pady=6)
        ttk.Button(bar, text="Add Folder...", style="Primary.TButton", command=self.add_folder).pack(
            side="left", padx=(0, 8))
        ttk.Button(bar, text="Remove Selected", style="Danger.TButton", command=self.remove_folders).pack(side="left")
        self.tree = make_table(self, ("n", "path", "status"), ("#", "Folder", "Status"), (50, 700, 90),
                               {"n": "center", "status": "center"},
                               hint="No folders yet. Press Add Folder... to choose the folders to watch.")
        RowTip(self.tree, lambda row: self.tree.item(row, "values")[1])

    def add_folder(self):
        path = filedialog.askdirectory()
        if not path:
            return
        if scanner.is_blocked_path(path):
            messagebox.showerror("Blocked location", BLOCKED_MSG)
            return
        existing = {_norm(d["full_path"]): d for d in self.app.db.get_monitored_directories()}
        found = existing.get(_norm(path))
        if found and not found.get("is_excluded"):
            messagebox.showinfo("Already added", "This folder is already in the list.")
            return
        if found:
            messagebox.showinfo("Protected folder",
                                "This folder is currently protected (excluded). Remove its protection first "
                                "in the Protected Files screen.")
            return
        warnings = folder_warnings(path)
        if warnings and not messagebox.askyesno(
                "Check this folder", "\n\n".join(warnings) + "\n\nMonitor it anyway?"):
            return
        try:
            self.app.db.add_monitored_directory(path, is_excluded=False)
        except Exception as exc:
            messagebox.showerror("Error", str(exc))
            return
        self.refresh_data()

    def remove_folders(self):
        selection = self.tree.selection()
        if not selection:
            messagebox.showwarning("Remove folders", "Select at least one folder first.")
            return
        paths = [self.tree.item(i, "values")[1] for i in selection]
        if not messagebox.askyesno(
                "Remove folders",
                f"Stop monitoring {len(paths)} folder{'s' if len(paths) != 1 else ''}?\n\n"
                "Your files are not deleted."):
            return
        try:
            for path in paths:
                self.app.db.remove_monitored_directory(path)
        except Exception as exc:
            messagebox.showerror("Error", str(exc))
        self.refresh_data()

    def refresh_data(self):
        clear_tree(self.tree)
        folders = [d for d in self.app.db.get_monitored_directories() if not d.get("is_excluded")]
        for number, d in enumerate(folders, 1):
            status = "OK" if os.path.isdir(d["full_path"]) else "Missing"
            self.tree.insert("", "end", values=(number, d["full_path"], status))
        show_empty_hint(self.tree, not folders)


# ====================================================================== Protection
class ProtectionView(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        ttk.Label(self, text="Protected Files and Folders", style="Title.TLabel").pack(anchor="w", pady=(0, 4))
        ttk.Label(self, text="No rule ever touches the files and folders listed here. "
                             "Files you restore from Quarantine or Archive are added automatically.",
                  style="Hint.TLabel").pack(anchor="w", pady=(0, 6))
        bar = ttk.Frame(self)
        bar.pack(anchor="w", pady=6)
        ttk.Button(bar, text="Protect File...", style="Primary.TButton", command=self.protect_files).pack(
            side="left", padx=(0, 8))
        ttk.Button(bar, text="Protect Folder...", style="Primary.TButton", command=self.protect_folder).pack(
            side="left", padx=(0, 8))
        ttk.Button(bar, text="Remove Protection", style="Danger.TButton", command=self.remove_protection).pack(
            side="left")
        self.tree = make_table(self, ("type", "path", "added", "status"), ("Type", "Path", "Added", "Status"),
                               (80, 640, 130, 80), {"type": "center", "added": "center", "status": "center"},
                               hint="Nothing is protected yet.")
        RowTip(self.tree, lambda row: self.tree.item(row, "values")[1])

    def protect_files(self):
        paths = filedialog.askopenfilenames()
        if not paths:
            return
        added = already = blocked = 0
        for path in paths:
            if scanner.is_blocked_path(path):
                blocked += 1
            elif self.app.db.is_file_protected(path):
                already += 1
            else:
                try:
                    self.app.db.add_protected_file(path)
                    added += 1
                except Exception as exc:
                    messagebox.showerror("Error", str(exc))
                    break
        self.refresh_data()
        if already or blocked:
            lines = [f"Protected {added} file{'s' if added != 1 else ''}."]
            if already:
                lines.append(f"{already} already protected.")
            if blocked:
                lines.append(f"{blocked} not allowed (system or application location).")
            messagebox.showinfo("Protect files", "\n".join(lines))

    def protect_folder(self):
        path = filedialog.askdirectory()
        if not path:
            return
        if scanner.is_blocked_path(path):
            messagebox.showerror("Blocked location", BLOCKED_MSG)
            return
        chosen = _norm(path)
        dirs = self.app.db.get_monitored_directories()
        for d in dirs:
            if d.get("is_excluded") and _norm(d["full_path"]) == chosen:
                messagebox.showinfo("Already protected", "This folder is already protected.")
                return
        monitored_itself = any(not d.get("is_excluded") and _norm(d["full_path"]) == chosen for d in dirs)
        inside = monitored_itself
        for d in dirs:
            if d.get("is_excluded"):
                continue
            mon = _norm(d["full_path"])
            if chosen.startswith(mon + os.sep):
                inside = True
        if monitored_itself:
            if not messagebox.askyesno("Folder is monitored",
                                       "This folder is currently monitored. Protecting it stops monitoring it. "
                                       "Continue?"):
                return
        elif not inside:
            if not messagebox.askyesno(
                    "Folder not monitored",
                    "This folder is not inside any monitored folder, so protecting it has no effect for now. "
                    "Protect it anyway?"):
                return
        try:
            self.app.db.add_monitored_directory(path, is_excluded=True)
        except Exception as exc:
            messagebox.showerror("Error", str(exc))
            return
        self.refresh_data()

    def remove_protection(self):
        selection = self.tree.selection()
        if not selection:
            messagebox.showwarning("Remove protection", "Select at least one row first.")
            return
        rows = [self.tree.item(i, "values")[:2] for i in selection]
        if not messagebox.askyesno(
                "Remove protection",
                f"Remove protection from {len(rows)} item{'s' if len(rows) != 1 else ''}?\n\n"
                "They become eligible for your rules again. Nothing is deleted."):
            return
        try:
            for kind, path in rows:
                if kind == "File":
                    self.app.db.remove_protected_file(path)
                else:
                    self.app.db.remove_monitored_directory(path)
        except Exception as exc:
            messagebox.showerror("Error", str(exc))
        self.refresh_data()

    def refresh_data(self):
        clear_tree(self.tree)
        count = 0
        for pf in self.app.db.get_protected_files():
            added = str(pf.get("date_added") or "")[:16].replace("T", " ") or "-"
            status = "OK" if os.path.isfile(pf["full_path"]) else "Missing"
            self.tree.insert("", "end", values=("File", pf["full_path"], added, status))
            count += 1
        for d in self.app.db.get_monitored_directories():
            if d.get("is_excluded"):
                status = "OK" if os.path.isdir(d["full_path"]) else "Missing"
                self.tree.insert("", "end", values=("Folder", d["full_path"], "-", status))
                count += 1
        show_empty_hint(self.tree, count == 0)


# ============================================================== Logs and recovery
ACTION_NAMES = {"Permanent_Deletion": "Permanently Deleted",
                "Skipped - PermissionError": "Skipped (file in use)"}


def log_tag(action):
    if action == "Moved to Quarantine":
        return "quarantine"
    if action == "Archived":
        return "archive"
    if action in ("File Recovered", "Protected After Recovery"):
        return "recovered"
    if action == "Permanent_Deletion":
        return "deleted"
    if "Skipped" in action:
        return "skipped"
    if "Error" in action or "Failed" in action:
        return "error"
    return ""


class LogsRecoveryView(ttk.Frame):
    FILTERS = ["All Activity Logs", "Restorable Only (Quarantine & Archive)",
               "Quarantined Only", "Archived Only", "Recovered Only"]
    COLS = ("id", "file", "action", "days", "path", "time", "ref")

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.logs = []
        self.restorable = []
        self.active = {}                 # quarantine_id -> entry of every file that can be restored now
        self.shown = []                  # rows after filter + search (the full set, before the 500 limit)
        self.show_all = False
        self.full_ids = {}
        self._token = 0
        self._search_job = None

        ttk.Label(self, text="Activity Logs and File Recovery", style="Title.TLabel").pack(anchor="w", pady=(0, 8))
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=4)
        ttk.Label(bar, text="View:").pack(side="left", padx=(0, 6))
        self.filter_combo = ttk.Combobox(bar, values=self.FILTERS, state="readonly", width=36)
        self.filter_combo.set(self.FILTERS[0])
        self.filter_combo.pack(side="left")
        self.filter_combo.bind("<<ComboboxSelected>>", lambda _e: self.render())
        ttk.Label(bar, text="Search:").pack(side="left", padx=(16, 6))
        self.search_var = tk.StringVar(value="")
        ttk.Entry(bar, textvariable=self.search_var, width=26).pack(side="left")
        self.search_var.trace_add("write", lambda *_a: self._schedule_render())
        ttk.Button(bar, text="Refresh", command=self.refresh_data).pack(side="left", padx=(12, 0))
        ttk.Button(bar, text="Export...", command=self.export_csv).pack(side="left", padx=(8, 0))

        info = ttk.Frame(self)
        info.pack(fill="x", pady=(2, 0))
        self.info_var = tk.StringVar(value="")
        ttk.Label(info, textvariable=self.info_var, style="Hint.TLabel").pack(side="left")
        self.more_btn = ttk.Button(info, text="Show all", command=self.toggle_show_all)
        self.more_btn.pack(side="left", padx=10)

        self.tree = make_table(
            self, self.COLS, ("ID", "File", "Action", "Days Left", "Original Path", "Time", "Ref"),
            (45, 160, 160, 90, 250, 140, 80), {"id": "center", "days": "center", "ref": "center"},
            hint="Nothing to show.")
        for tag, color in (("quarantine", "#E9E1F7"), ("archive", "#D9EAFB"), ("recovered", "#D8F1DE"),
                           ("deleted", "#E3E6EA"), ("skipped", "#FFD9A8"), ("error", "#F4A9A9")):
            self.tree.tag_configure(tag, background=color, foreground="#7A0C0C" if tag == "error" else "black")

        RowTip(self.tree, lambda row: "{}\n{}".format(*[self.tree.item(row, "values")[i] for i in (1, 4)]))
        self.restore_btn = ttk.Button(self, text="Restore Selected File(s)", style="Primary.TButton",
                                      command=self.restore_selected)
        self.restore_btn.pack(anchor="w", pady=6)

    # ---- loading and rendering
    def refresh_data(self):
        self._token += 1
        token = self._token

        def work():
            return self.app.db.get_logs(), self.app.engine.list_restorable(with_sizes=False)

        def show(result):
            if token != self._token:          # ignore answers that arrive late
                return
            self.logs, self.restorable = result
            self.active = {e["quarantine_id"]: e for e in self.restorable if e.get("quarantine_id")}
            self.render()

        def failed(exc):
            if token == self._token:
                messagebox.showerror("Could not load the log", f"{type(exc).__name__}: {exc}")

        self.app.run_background(work, show, failed)

    def _schedule_render(self):
        if self._search_job is not None:
            self.after_cancel(self._search_job)
        self._search_job = self.after(250, self.render)

    def toggle_show_all(self):
        self.show_all = not self.show_all
        self.render()

    def _rows_for_view(self):
        view = self.filter_combo.get()
        if view.startswith("Restorable"):
            rows = list(self.restorable)
        elif view == "Quarantined Only":
            rows = [r for r in self.restorable if r.get("action_taken") == "Moved to Quarantine"]
        elif view == "Archived Only":
            rows = [r for r in self.restorable if r.get("action_taken") == "Archived"]
        elif view == "Recovered Only":
            rows = [r for r in self.logs if r.get("action_taken") == "File Recovered"]
        else:
            rows = list(self.logs)
        rows.sort(key=lambda r: r.get("log_id") or 0, reverse=True)
        query = self.search_var.get().strip().lower()
        if query:
            rows = [r for r in rows if query in str(r.get("file_name", "")).lower()
                    or query in str(r.get("original_path", "")).lower()]
        return rows

    def _days_text(self, row):
        action = row.get("action_taken") or ""
        entry = self.active.get(row.get("quarantine_id") or "")
        if not entry:
            return "-"
        if action == "Moved to Quarantine":
            days = entry.get("days_left")
            if days is None:
                return "-"
            return f"{days} day{'s' if days != 1 else ''}"
        if action == "Archived":
            return "No expiry"
        return "-"

    def display_values(self, row):
        action = row.get("action_taken") or ""
        qid = row.get("quarantine_id") or ""
        stamp = str(row.get("timestamp") or "")[:19].replace("T", " ")
        return (row.get("log_id", ""), row.get("file_name", ""), ACTION_NAMES.get(action, action),
                self._days_text(row), row.get("original_path", ""), stamp, qid[:8] if qid else "-")

    def render(self):
        self._search_job = None
        clear_tree(self.tree)
        self.full_ids = {}
        self.shown = self._rows_for_view()
        rows = self.shown if self.show_all else self.shown[:LOG_LIMIT]
        for row in rows:
            action = row.get("action_taken") or ""
            tag = log_tag(action)
            item = self.tree.insert("", "end", values=self.display_values(row), tags=(tag,) if tag else ())
            if row.get("quarantine_id"):
                self.full_ids[item] = row["quarantine_id"]
        total = len(self.shown)
        if total > LOG_LIMIT:
            self.info_var.set(f"Showing {len(rows)} of {total} rows (newest first).")
            self.more_btn.configure(text="Show newest 500" if self.show_all else "Show all")
            self.more_btn.state(["!disabled"])
        else:
            self.info_var.set(f"{total} row{'s' if total != 1 else ''}.")
            self.more_btn.configure(text="Show all")
            self.more_btn.state(["disabled"])
        show_empty_hint(self.tree, total == 0)

    # ---- export
    def export_csv(self):
        if not self.shown:
            messagebox.showinfo("Export", "There are no rows to export in this view.")
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".csv", filetypes=[("CSV files", "*.csv")], initialfile="sdgs_activity_log.csv")
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as handle:      # utf-8-sig: Excel reads Arabic
                handle.write("sep=,\n")       # tells Excel to split columns by comma in any regional setting
                writer = csv.writer(handle)
                writer.writerow(["ID", "File", "Action", "Days Left", "Original Path", "Time", "Ref ID"])
                for row in self.shown:
                    values = list(self.display_values(row))
                    values[6] = row.get("quarantine_id") or "-"
                    writer.writerow(values)
        except OSError as exc:
            messagebox.showerror("Export failed", str(exc))
            return
        messagebox.showinfo("Export", f"Exported {len(self.shown)} row(s) to:\n{path}")

    # ---- restore
    def restore_selected(self):
        selection = self.tree.selection()
        if not selection:
            messagebox.showwarning("Restore", "Select at least one row.")
            return
        jobs, seen, history = [], set(), 0
        for item in selection:
            qid = self.full_ids.get(item)
            if qid and qid in self.active:
                if qid not in seen:
                    seen.add(qid)
                    jobs.append((qid, self.tree.item(item, "values")[1]))
            else:
                history += 1
        if not jobs:
            messagebox.showinfo(
                "Restore",
                "None of the selected rows can be restored: they are history entries (the file was already "
                "restored or deleted).\n\nUse the 'Restorable Only' view to see the files that can be restored.")
            return
        self.restore_btn.state(["disabled"])

        def work():
            restored, unprotected, failed = [], [], []
            for qid, name in jobs:
                try:
                    res = self.app.engine.restore_file(qid)
                except Exception as exc:
                    failed.append(f"{name} ({type(exc).__name__})")
                    continue
                if res.get("restored"):
                    restored.append((name, res.get("path") or ""))
                    if not res.get("protected"):
                        unprotected.append(name)
                else:
                    failed.append(f"{name} ({res.get('message') or 'not restored'})")
            return restored, unprotected, failed

        def done(result):
            self.restore_btn.state(["!disabled"])
            restored, unprotected, failed = result
            self.refresh_data()
            lines = []
            if restored:
                lines.append(f"Restored {len(restored)} file{'s' if len(restored) != 1 else ''} "
                             "and added them to Protected Files:")
                lines += [f"  {name}  ->  {path}" for name, path in restored[:10]]
                if len(restored) > 10:
                    lines.append(f"  ... and {len(restored) - 10} more")
            if unprotected:
                lines.append("Restored but could not be protected: " + ", ".join(unprotected))
            if failed:
                lines.append("Not restored: " + "; ".join(failed))
            if history:
                lines.append(f"{history} selected row(s) were history entries and were skipped.")
            messagebox.showinfo("Restore", "\n".join(lines))

        def failed_all(exc):
            self.restore_btn.state(["!disabled"])
            messagebox.showerror("Restore", f"{type(exc).__name__}: {exc}")

        self.app.run_background(work, done, failed_all, critical=True)


# ======================================================================== Settings
class SettingsView(ScrollableView):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        body = self.body
        self.saved = (False, "15", "15")
        ttk.Label(body, text="Settings", style="Title.TLabel").pack(anchor="w", pady=(0, 10))

        box = ttk.LabelFrame(body, text="Scanning", padding=14)
        box.pack(fill="x", pady=4)
        self.auto_var = tk.BooleanVar(value=False)
        ttk.Radiobutton(box, text="Manual: scan only when I press START SCAN", variable=self.auto_var,
                        value=False).pack(anchor="w", pady=2)
        ttk.Radiobutton(box, text="Automatic: scan by itself every N days", variable=self.auto_var,
                        value=True).pack(anchor="w", pady=2)
        ttk.Label(box, text="Automatic scanning runs only while the program is open.",
                  style="Hint.TLabel").pack(anchor="w", pady=(2, 10))
        row = ttk.Frame(box)
        row.pack(anchor="w", pady=4)
        ttk.Label(row, text="Scan interval (days):", width=30).pack(side="left")
        self.interval_entry = ttk.Entry(row, width=8)
        self.interval_entry.pack(side="left")
        row = ttk.Frame(box)
        row.pack(anchor="w", pady=4)
        ttk.Label(row, text="Quarantine retention (days):", width=30).pack(side="left")
        self.retention_entry = ttk.Entry(row, width=8)
        self.retention_entry.pack(side="left")
        self.auto_var.trace_add("write", lambda *_a: self._apply_auto_state())

        bar = ttk.Frame(body)
        bar.pack(anchor="w", pady=14)
        ttk.Button(bar, text="Save Settings", style="Primary.TButton", command=self.save_settings).pack(
            side="left", padx=(0, 8))
        self.clean_btn = ttk.Button(bar, text="Clean Expired Quarantine Now", command=self.clean_now)
        self.clean_btn.pack(side="left")
        for line in ("Retention = how many days a file stays in Quarantine before it is deleted for good.",
                     "Clean Expired Quarantine Now deletes only the files that are already older than that number.",
                     "Files that have not reached it yet stay in Quarantine and can still be restored.",
                     "Files in Archive are never deleted automatically."):
            ttk.Label(body, text=line, style="Hint.TLabel").pack(anchor="w", pady=1)
        tips = ttk.LabelFrame(body, text="Tips", padding=14)
        tips.pack(fill="x", pady=(18, 0))
        for line in (
                "To delete or remove several rows at once: click the first row, then hold Shift and click the last "
                "row (a range), or hold Ctrl and click the rows one by one. Then press Delete Selected / "
                "Remove Selected / Remove Protection.",
                "A file you restore from Quarantine or Archive is protected automatically, so no rule moves it again.",
                "If a restored file's name is already taken, it comes back with (recovered N) in its name.",
                "Hover over a row in the log, folders or protection lists to see its full path.",
                "In Activity Logs you can search by file name or path, and Export saves the current view as a CSV "
                "file that opens in Excel.",
                "The program cannot be closed while a scan is running. Minimize the window instead.",
                "Files that are open in another program (for example Word) are skipped and tried again next scan."):
            ttk.Label(tips, text="\u2022  " + line, wraplength=820, justify="left").pack(anchor="w", pady=2)
        self.load_values()

    # ---- values
    def _apply_auto_state(self):
        self.interval_entry.state(["!disabled"] if self.auto_var.get() else ["disabled"])

    def load_values(self):
        db = self.app.db
        mode = (db.get_setting("scan_mode") or "manual") == "auto"
        interval = str(db.get_setting("scan_interval_days") or "15")
        retention = str(db.get_setting("quarantine_retention_days") or "15")
        self.auto_var.set(mode)                     # this also switches the interval box on or off
        self.interval_entry.state(["!disabled"])    # a disabled box ignores typing, so enable it first
        for entry, value in ((self.interval_entry, interval), (self.retention_entry, retention)):
            entry.delete(0, "end")
            entry.insert(0, value)
        self.saved = (mode, interval, retention)
        self._apply_auto_state()

    def has_unsaved(self):
        return (bool(self.auto_var.get()), self.interval_entry.get().strip(),
                self.retention_entry.get().strip()) != self.saved

    def confirm_leave(self):
        if not self.has_unsaved():
            return True
        answer = messagebox.askyesnocancel(
            "Unsaved settings", "You changed the settings but did not save them.\n\nSave them now?")
        if answer is None:
            return False
        if answer:
            return self.save_settings()
        self.load_values()
        return True

    def _read_days(self, entry):
        try:
            value = int(entry.get().strip())
            if value < 1:
                raise ValueError
            return value
        except ValueError:
            return None

    def save_settings(self):
        interval = self._read_days(self.interval_entry)
        retention = self._read_days(self.retention_entry)
        if interval is None or retention is None:
            messagebox.showerror("Settings", "Days must be whole numbers of 1 or more.")
            return False
        auto = bool(self.auto_var.get())
        try:
            self.app.db.set_setting("scan_mode", "auto" if auto else "manual")
            self.app.db.set_setting("scan_interval_days", interval)
            self.app.db.set_setting("quarantine_retention_days", retention)
        except Exception as exc:
            messagebox.showerror("Settings", str(exc))
            return False
        self.saved = (auto, str(interval), str(retention))
        messagebox.showinfo("Settings", "Settings saved.")
        return True

    def clean_now(self):
        retention = self._read_days(self.retention_entry)
        if retention is None:
            messagebox.showerror("Settings", "Retention must be a whole number of 1 or more.")
            return
        try:
            self.app.db.set_setting("quarantine_retention_days", retention)
        except Exception as exc:
            messagebox.showerror("Settings", str(exc))
            return
        self.saved = (self.saved[0], self.saved[1], str(retention))
        self.clean_btn.state(["disabled"])

        def done(count):
            self.clean_btn.state(["!disabled"])
            if count is None:
                messagebox.showwarning("Cleanup", "A scan is running. Try again when it finishes.")
            else:
                messagebox.showinfo("Cleanup", f"Removed {count} expired file(s) "
                                               f"(retention: {retention} days).")

        def failed(exc):
            self.clean_btn.state(["!disabled"])
            messagebox.showerror("Cleanup", f"{type(exc).__name__}: {exc}")

        self.app.run_background(self.app.engine.clean_quarantine, done, failed, critical=True)

    def refresh_data(self):
        self.load_values()


def run(db, engine):
    SDGSApp(db, engine).mainloop()