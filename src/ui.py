import tkinter as tk
from tkinter import ttk, messagebox, filedialog

class SDGSApp(tk.Tk):
    def __init__(self, db, engine):
        super().__init__()
        self.title("Smart Directory Governance System (SDGS)")
        self.geometry("1100x700")
        self.minsize(950, 650)

        # Backend objects are created by main.py and passed in
        self.db = db
        self.engine = engine

        self.protocol("WM_DELETE_WINDOW", self.on_closing)

        self.configure(bg="#f4f6f9")
        self.create_sidebar()
        self.create_main_container()

        # Initialize Tabs
        self.init_dashboard_tab()
        self.init_rules_tab()
        self.init_monitored_tab()
        self.init_protection_tab()
        self.init_logs_tab()
        self.init_settings_tab()

        self.show_tab("dashboard")

    def create_sidebar(self):
        sidebar = tk.Frame(self, bg="#1e222d", width=220)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)

        tk.Label(
            sidebar, text="SDGS", bg="#1e222d", fg="white",
            font=("Segoe UI", 14, "bold"), pady=20
        ).pack(fill="x")

        self.nav_buttons = {}
        nav_items = [
            ("Dashboard", "dashboard"),
            ("Lifecycle Rules", "rules"),
            ("Monitored Folders", "monitored"),
            ("Protected Files", "protection"),
            ("Activity Logs", "logs"),
            ("Settings", "settings"),
        ]

        for text, key in nav_items:
            btn = tk.Button(
                sidebar, text=text, anchor="w", padx=20, pady=12,
                bg="#1e222d", fg="#94a3b8", bd=0, activebackground="#334155",
                activeforeground="white", font=("Segoe UI", 10),
                command=lambda k=key: self.show_tab(k)
            )
            btn.pack(fill="x")
            self.nav_buttons[key] = btn

    def create_main_container(self):
        self.content_area = tk.Frame(self, bg="#f4f6f9")
        self.content_area.pack(side="right", expand=True, fill="both", padx=20, pady=20)

        self.tabs = {}
        for key in ["dashboard", "rules", "monitored", "protection", "logs", "settings"]:
            f = tk.Frame(self.content_area, bg="#f4f6f9")
            self.tabs[key] = f

    def show_tab(self, key):
        for k, frame in self.tabs.items():
            frame.pack_forget()
            if k in self.nav_buttons:
                self.nav_buttons[k].config(bg="#1e222d", fg="#94a3b8")

        self.tabs[key].pack(expand=True, fill="both")
        if key in self.nav_buttons:
            self.nav_buttons[key].config(bg="#334155", fg="white")

        # Refresh relevant data views
        if key == "rules":
            self.refresh_rules_list()
        elif key == "monitored":
            self.refresh_monitored_list()
        elif key == "protection":
            self.refresh_protection_list()
        elif key == "logs":
            self.refresh_logs_list()
        elif key == "settings":
            self.load_settings_to_ui()

    # ----------------------------------------------------
    # 1. DASHBOARD TAB
    # ----------------------------------------------------
    def init_dashboard_tab(self):
        f = self.tabs["dashboard"]
        tk.Label(f, text="System Dashboard", font=("Segoe UI", 16, "bold"), bg="#f4f6f9").pack(anchor="w", pady=(0, 20))

        scan_box = ttk.LabelFrame(f, text=" Manual Scan Control ")
        scan_box.pack(fill="x", pady=10, ipady=15, ipadx=15)

        self.btn_scan = tk.Button(
            scan_box, text="Start Scan", bg="#2563eb", fg="white",
            font=("Segoe UI", 11, "bold"), padx=20, pady=8, bd=0,
            command=self.trigger_manual_scan
        )
        self.btn_scan.pack(side="left", padx=10)

        self.lbl_status = tk.Label(scan_box, text="Status: Ready", font=("Segoe UI", 10), bg="#f4f6f9")
        self.lbl_status.pack(side="left", padx=20)

        stats_frame = ttk.Frame(f)
        stats_frame.pack(fill="x", pady=20)

        self.stat_cards = {}
        for title, key in [("Scanned", "scanned"), ("Quarantined", "quarantined"), ("Archived", "archived"), ("Errors", "errors")]:
            card = ttk.LabelFrame(stats_frame, text=f" {title} ")
            card.pack(side="left", expand=True, fill="both", padx=5)
            val_lbl = tk.Label(card, text="0", font=("Segoe UI", 20, "bold"), bg="#f4f6f9", fg="#1e293b")
            val_lbl.pack(pady=20)
            self.stat_cards[key] = val_lbl

    def trigger_manual_scan(self):
        self.lbl_status.config(text="Status: Scan in progress...", fg="#d97706")
        self.btn_scan.config(state="disabled")

        started = self.engine.run_scan_async(trigger="manual", on_done=self.on_scan_completed)
        if not started:
            self.lbl_status.config(text="Status: Scan already running", fg="#dc2626")
            self.btn_scan.config(state="normal")
            messagebox.showwarning("Notice", "A governance scan is already in progress.")

    def on_scan_completed(self, result):
        self.after(0, self._update_ui_after_scan, result)

    def _update_ui_after_scan(self, result):
        self.btn_scan.config(state="normal")
        if result.get("status") == "error":
            self.lbl_status.config(text="Status: Error encountered", fg="#dc2626")
            messagebox.showerror("Scan Error", f"Scan failed with error: {result.get('error')}")
            return

        self.lbl_status.config(text="Status: Completed", fg="#16a34a")
        for key in ["scanned", "quarantined", "archived", "errors"]:
            if key in self.stat_cards and key in result:
                self.stat_cards[key].config(text=str(result[key]))
        
        msg = f"Scan completed successfully.\nScanned: {result.get('scanned', 0)}\nQuarantined: {result.get('quarantined', 0)}\nArchived: {result.get('archived', 0)}"
        if result.get("errors", 0) > 0:
            msg += f"\nErrors encountered: {result.get('errors')}"
        messagebox.showinfo("Scan Results", msg)

    # ----------------------------------------------------
    # 2. LIFECYCLE RULES TAB
    # ----------------------------------------------------
    def init_rules_tab(self):
        f = self.tabs["rules"]
        tk.Label(f, text="Lifecycle Rules Configuration", font=("Segoe UI", 16, "bold"), bg="#f4f6f9").pack(anchor="w", pady=(0, 15))

        tpl_box = ttk.LabelFrame(f, text=" Quick Rule Templates ")
        tpl_box.pack(fill="x", pady=5, ipadx=10, ipady=10)
        tk.Button(tpl_box, text="Archive .pdf > 180 Days", command=lambda: self.fill_rule_form(".pdf", "Archive", "180", "0", "1")).pack(side="left", padx=5)
        tk.Button(tpl_box, text="Quarantine .tmp > 30 Days", command=lambda: self.fill_rule_form(".tmp", "Quarantine", "30", "0", "1")).pack(side="left", padx=5)

        form = ttk.LabelFrame(f, text=" Add New Rule ")
        form.pack(fill="x", pady=10, ipadx=10, ipady=10)

        ttk.Label(form, text="Extension:").grid(row=0, column=0, sticky="w", padx=5, pady=5)
        self.ent_ext = ttk.Entry(form, width=15)
        self.ent_ext.grid(row=0, column=1, padx=5, pady=5)

        ttk.Label(form, text="Action:").grid(row=0, column=2, sticky="w", padx=5, pady=5)
        self.cmb_action = ttk.Combobox(form, values=["Quarantine", "Archive"], state="readonly", width=12)
        self.cmb_action.set("Quarantine")
        self.cmb_action.grid(row=0, column=3, padx=5, pady=5)

        ttk.Label(form, text="Older than (days):").grid(row=1, column=0, sticky="w", padx=5, pady=5)
        self.ent_age = ttk.Entry(form, width=15)
        self.ent_age.insert(0, "30")
        self.ent_age.grid(row=1, column=1, padx=5, pady=5)

        ttk.Label(form, text="Min Size (MB):").grid(row=1, column=2, sticky="w", padx=5, pady=5)
        self.ent_size = ttk.Entry(form, width=15)
        self.ent_size.insert(0, "0")
        self.ent_size.grid(row=1, column=3, padx=5, pady=5)

        ttk.Label(form, text="Priority:").grid(row=2, column=0, sticky="w", padx=5, pady=5)
        self.ent_priority = ttk.Entry(form, width=15)
        self.ent_priority.insert(0, "1")
        self.ent_priority.grid(row=2, column=1, padx=5, pady=5)

        tk.Button(form, text="Save Rule", bg="#2563eb", fg="white", command=self.save_rule).grid(row=2, column=3, sticky="e", padx=5, pady=5)

        self.rules_tree = ttk.Treeview(f, columns=("id", "ext", "action", "age", "size", "priority"), show="headings")
        for c in ("id", "ext", "action", "age", "size", "priority"):
            self.rules_tree.heading(c, text=c.capitalize())
            self.rules_tree.column(c, width=100)
        self.rules_tree.pack(expand=True, fill="both", pady=10)

    def fill_rule_form(self, ext, action, age, size, priority):
        self.ent_ext.delete(0, tk.END); self.ent_ext.insert(0, ext)
        self.cmb_action.set(action)
        self.ent_age.delete(0, tk.END); self.ent_age.insert(0, age)
        self.ent_size.delete(0, tk.END); self.ent_size.insert(0, size)
        self.ent_priority.delete(0, tk.END); self.ent_priority.insert(0, priority)

    def save_rule(self):
        try:
            self.db.insert_rule(
                self.ent_ext.get(),
                float(self.ent_size.get()),
                int(self.ent_age.get()),
                "archive" if self.cmb_action.get() == "Archive" else "delete",
                int(self.ent_priority.get())
            )
            messagebox.showinfo("Success", "Rule saved successfully.")
            self.refresh_rules_list()
        except Exception as e:
            messagebox.showerror("Error", str(e))

    def refresh_rules_list(self):
        for item in self.rules_tree.get_children():
            self.rules_tree.delete(item)
        for r in self.db.get_all_rules():
            self.rules_tree.insert("", "end", values=(
                r.get("rule_id"), r.get("extension"), "Archive" if r.get("action") == "archive" else "Quarantine",
                r.get("max_age_days"), r.get("min_size"), r.get("priority")
            ))

    # ----------------------------------------------------
    # 3. MONITORED DIRECTORIES TAB
    # ----------------------------------------------------
    def init_monitored_tab(self):
        f = self.tabs["monitored"]
        tk.Label(f, text="Monitored Directories", font=("Segoe UI", 16, "bold"), bg="#f4f6f9").pack(anchor="w", pady=(0, 15))

        bar = ttk.Frame(f)
        bar.pack(fill="x", pady=5)
        tk.Button(bar, text="Add Folder...", bg="#2563eb", fg="white", command=self.add_directory).pack(side="left", padx=5)
        tk.Button(bar, text="Remove Selected", command=self.remove_directory).pack(side="left", padx=5)

        self.dir_listbox = tk.Listbox(f, font=("Segoe UI", 10))
        self.dir_listbox.pack(expand=True, fill="both", pady=10)

    def add_directory(self):
        path = filedialog.askdirectory(title="Select Folder to Monitor")
        if path:
            self.db.add_monitored_directory(path)
            self.refresh_monitored_list()

    def remove_directory(self):
        sel = self.dir_listbox.curselection()
        if sel:
            path = self.dir_listbox.get(sel[0])
            self.db.remove_monitored_directory(path)
            self.refresh_monitored_list()

    def refresh_monitored_list(self):
        self.dir_listbox.delete(0, tk.END)
        for d in self.db.get_monitored_directories():
            self.dir_listbox.insert("end", d.get("full_path"))

    # ----------------------------------------------------
    # 4. PROTECTED FILES TAB
    # ----------------------------------------------------
    def init_protection_tab(self):
        f = self.tabs["protection"]
        tk.Label(f, text="Protected Files List", font=("Segoe UI", 16, "bold"), bg="#f4f6f9").pack(anchor="w", pady=(0, 15))

        bar = ttk.Frame(f)
        bar.pack(fill="x", pady=5)
        tk.Button(bar, text="Protect File...", bg="#2563eb", fg="white", command=self.add_protected_file).pack(side="left", padx=5)
        tk.Button(bar, text="Remove Protection", command=self.remove_protected_file).pack(side="left", padx=5)

        self.prot_listbox = tk.Listbox(f, font=("Segoe UI", 10))
        self.prot_listbox.pack(expand=True, fill="both", pady=10)

    def add_protected_file(self):
        path = filedialog.askopenfilename(title="Select File to Protect")
        if path:
            self.db.add_protected_file(path)
            self.refresh_protection_list()

    def remove_protected_file(self):
        sel = self.prot_listbox.curselection()
        if sel:
            path = self.prot_listbox.get(sel[0])
            self.db.remove_protected_file(path)
            self.refresh_protection_list()

    def refresh_protection_list(self):
        self.prot_listbox.delete(0, tk.END)
        for p in self.db.get_protected_files():
            self.prot_listbox.insert("end", p.get("full_path"))

    # ----------------------------------------------------
    # 5. ACTIVITY LOGS & RESTORE TAB
    # ----------------------------------------------------
    def init_logs_tab(self):
        f = self.tabs["logs"]
        tk.Label(f, text="Activity Logs & Quarantine Recovery", font=("Segoe UI", 16, "bold"), bg="#f4f6f9").pack(anchor="w", pady=(0, 15))

        bar = ttk.Frame(f)
        bar.pack(fill="x", pady=5)
        tk.Button(bar, text="Restore Selected File", bg="#16a34a", fg="white", command=self.restore_quarantined_file).pack(side="left", padx=5)
        tk.Button(bar, text="Refresh Logs", command=self.refresh_logs_list).pack(side="left", padx=5)

        cols = ("log_id", "quarantine_id", "action", "path", "time")
        self.logs_tree = ttk.Treeview(f, columns=cols, show="headings")
        for c in cols:
            self.logs_tree.heading(c, text=c.capitalize())
            self.logs_tree.column(c, width=130)
        self.logs_tree.column("path", width=300)
        self.logs_tree.pack(expand=True, fill="both", pady=10)

    def restore_quarantined_file(self):
        sel = self.logs_tree.selection()
        if not sel:
            messagebox.showwarning("Warning", "Please select a log entry to restore.")
            return
        vals = self.logs_tree.item(sel[0])["values"]
        q_id = vals[1]
        if not q_id or str(q_id).lower() == "none":
            messagebox.showwarning("Warning", "Selected entry does not have a valid Quarantine ID.")
            return

        success = self.engine.recover_file(q_id)
        if success:
            messagebox.showinfo("Success", "File restored successfully to original path!")
            self.refresh_logs_list()
        else:
            messagebox.showerror("Error", "Failed to restore file. It might already be recovered or missing.")

    def refresh_logs_list(self):
        for item in self.logs_tree.get_children():
            self.logs_tree.delete(item)
        for l in self.db.get_logs():
            self.logs_tree.insert("", "end", values=(
                l.get("log_id"), l.get("quarantine_id"), l.get("action_taken"),
                l.get("original_path"), l.get("timestamp")
            ))

    # ----------------------------------------------------
    # 6. SETTINGS TAB
    # ----------------------------------------------------
    def init_settings_tab(self):
        f = self.tabs["settings"]
        tk.Label(f, text="Governance Settings", font=("Segoe UI", 16, "bold"), bg="#f4f6f9").pack(anchor="w", pady=(0, 15))

        box = ttk.LabelFrame(f, text=" Configuration Parameters ")
        box.pack(fill="x", pady=10, ipadx=10, ipady=10)

        self.var_auto = tk.BooleanVar(value=False)
        ttk.Checkbutton(box, text="Enable Automatic Background Scan", variable=self.var_auto).grid(row=0, column=0, columnspan=2, sticky="w", padx=5, pady=10)

        ttk.Label(box, text="Scan Interval (Days):").grid(row=1, column=0, sticky="w", padx=5, pady=5)
        self.ent_interval = ttk.Entry(box, width=10)
        self.ent_interval.grid(row=1, column=1, sticky="w", padx=5, pady=5)

        ttk.Label(box, text="Quarantine Retention (Days):").grid(row=2, column=0, sticky="w", padx=5, pady=5)
        self.ent_retention = ttk.Entry(box, width=10)
        self.ent_retention.grid(row=2, column=1, sticky="w", padx=5, pady=5)

        tk.Button(box, text="Save Settings", bg="#2563eb", fg="white", command=self.save_settings).grid(row=3, column=1, sticky="e", padx=5, pady=15)

    def load_settings_to_ui(self):
        mode = self.db.get_setting("scan_mode", "manual")
        interval = self.db.get_setting("scan_interval_days", 15)
        retention = self.db.get_setting("quarantine_retention_days", 15)

        self.var_auto.set(True if mode == "auto" else False)
        self.ent_interval.delete(0, tk.END); self.ent_interval.insert(0, str(interval))
        self.ent_retention.delete(0, tk.END); self.ent_retention.insert(0, str(retention))

    def save_settings(self):
        try:
            mode = "auto" if self.var_auto.get() else "manual"
            self.db.set_setting("scan_mode", mode)
            self.db.set_setting("scan_interval_days", int(self.ent_interval.get()))
            self.db.set_setting("quarantine_retention_days", int(self.ent_retention.get()))
            messagebox.showinfo("Success", "Settings updated successfully!")
        except Exception as e:
            messagebox.showerror("Error", str(e))

    def on_closing(self):
        try:
            self.engine.stop_scheduler()
        except:
            pass
        self.destroy()

def run(db, engine):
    app = SDGSApp(db, engine)
    app.mainloop()