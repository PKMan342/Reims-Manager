#!/usr/bin/env python3
"""Windows 10/11 desktop interface for Reims Manager."""

from __future__ import annotations

import platform
import re
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import app as backend
import management
import json


BG = "#101319"
PANEL = "#191e27"
PANEL_ALT = "#202733"
STROKE = "#303947"
TEXT = "#edf2f7"
MUTED = "#a5b0c0"
BLUE = "#73a9ff"
GREEN = "#62d6a4"


class ReimsManagerWindow(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"Reims Manager {backend.APP_VERSION}")
        self.geometry("1180x780")
        self.minsize(900, 620)
        self.configure(bg=BG)
        self.vms = []
        self.selected = None
        self.gpus = []
        self.busy = False
        self.result_queue = queue.Queue()
        self._configure_style()
        self._build_shell()
        self.after(150, self._drain_queue)
        self.after(60000, self.automation_tick)
        self.refresh()

    def automation_tick(self):
        if not self.busy:
            self._run_async(lambda: (backend.run_due_automation(), backend.apply_usb_profiles()), busy_text="Checking schedules…")
        self.after(60000, self.automation_tick)

    def _configure_style(self):
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("TFrame", background=BG)
        style.configure("Panel.TFrame", background=PANEL)
        style.configure("TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 10))
        style.configure("Muted.TLabel", background=BG, foreground=MUTED)
        style.configure("Panel.TLabel", background=PANEL, foreground=TEXT)
        style.configure("Title.TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 22, "bold"))
        style.configure("Heading.TLabel", background=PANEL, foreground=TEXT, font=("Segoe UI", 13, "bold"))
        style.configure("TButton", background=PANEL_ALT, foreground=TEXT, bordercolor=STROKE, padding=(12, 8), font=("Segoe UI", 10))
        style.map("TButton", background=[("active", "#2b3748"), ("disabled", "#20242c")], foreground=[("disabled", "#728093")])
        style.configure("Primary.TButton", background="#6f52ed", foreground="#ffffff", bordercolor="#8165ff", padding=(14, 9), font=("Segoe UI", 10, "bold"))
        style.map("Primary.TButton", background=[("active", "#8165ff"), ("disabled", "#3d365a")])
        style.configure("Danger.TButton", background="#37262d", foreground="#ffd1d1", bordercolor="#663d45", padding=(12, 8))
        style.configure("TEntry", fieldbackground="#121720", foreground=TEXT, insertcolor=TEXT, bordercolor=STROKE, padding=7)
        style.configure("TCombobox", fieldbackground="#121720", foreground=TEXT, background=PANEL_ALT, arrowcolor=TEXT, padding=6)
        style.map("TCombobox", fieldbackground=[("readonly", "#121720")], foreground=[("readonly", TEXT)])
        style.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT, rowheight=34, bordercolor=STROKE)
        style.configure("Treeview.Heading", background=PANEL_ALT, foreground=TEXT, relief="flat", font=("Segoe UI", 9, "bold"))
        style.map("Treeview", background=[("selected", "#5e47bf")], foreground=[("selected", "white")])

    def _build_shell(self):
        shell = ttk.Frame(self)
        shell.pack(fill="both", expand=True)
        self.sidebar = tk.Frame(shell, bg=PANEL, width=250, highlightbackground=STROKE, highlightthickness=1)
        self.sidebar.pack(side="left", fill="y", padx=(14, 8), pady=14)
        self.sidebar.pack_propagate(False)
        tk.Label(self.sidebar, text="▣  Reims Manager", bg=PANEL, fg=TEXT, font=("Segoe UI", 16, "bold"), anchor="w").pack(fill="x", padx=18, pady=(20, 24))
        tk.Label(self.sidebar, text="VIRTUAL MACHINES", bg=PANEL, fg=MUTED, font=("Segoe UI", 9, "bold"), anchor="w").pack(fill="x", padx=18, pady=(0, 8))
        self.vm_list = tk.Listbox(self.sidebar, bg=PANEL, fg=TEXT, selectbackground="#6f52ed", selectforeground="white", activestyle="none", relief="flat", highlightthickness=0, font=("Segoe UI", 11), exportselection=False)
        self.vm_list.pack(fill="x", padx=10)
        self.vm_list.bind("<<ListboxSelect>>", self._select_vm)
        ttk.Button(self.sidebar, text="＋  New macOS VM", style="Primary.TButton", command=self.show_create).pack(fill="x", padx=12, pady=(14, 16))
        tk.Frame(self.sidebar, bg=STROKE, height=1).pack(fill="x", padx=12, pady=5)
        for label, command in (("⌂  Overview", self.show_vm), ("VM tools", self.show_tools), ("▤  Shared folder", self.show_share), ("⚙  Settings", self.show_settings), ("⌁  Host", self.show_host)):
            ttk.Button(self.sidebar, text=label, command=command).pack(fill="x", padx=12, pady=4)
        tk.Label(self.sidebar, text="Windows 10 / 11 · x64", bg=PANEL, fg=MUTED, font=("Segoe UI", 9), anchor="w").pack(side="bottom", fill="x", padx=18, pady=16)

        body = ttk.Frame(shell)
        body.pack(side="left", fill="both", expand=True, padx=(8, 14), pady=14)
        self.top = tk.Frame(body, bg=PANEL, height=52, highlightbackground=STROKE, highlightthickness=1)
        self.top.pack(fill="x")
        self.page_title = tk.Label(self.top, text="Virtual machines", bg=PANEL, fg=TEXT, font=("Segoe UI", 15, "bold"), anchor="w")
        self.page_title.pack(side="left", padx=18, pady=12)
        ttk.Button(self.top, text="Refresh", command=self.refresh).pack(side="right", padx=12, pady=8)
        self.page_host = ttk.Frame(body)
        self.page_host.pack(fill="both", expand=True, pady=(12, 0))
        self.status = tk.Label(body, text="Ready", bg=BG, fg=MUTED, anchor="w", font=("Segoe UI", 9))
        self.status.pack(fill="x", pady=(8, 0))
        self.show_vm()

    def _clear_page(self, title):
        self.page_title.configure(text=title)
        for child in self.page_host.winfo_children():
            child.destroy()

    def _card(self, parent, title=None):
        frame = tk.Frame(parent, bg=PANEL, highlightbackground=STROKE, highlightthickness=1)
        if title:
            tk.Label(frame, text=title, bg=PANEL, fg=TEXT, font=("Segoe UI", 13, "bold"), anchor="w").pack(fill="x", padx=18, pady=(16, 10))
        return frame

    def _selected_vm(self):
        return next((vm for vm in self.vms if vm["name"] == self.selected), None)

    def _select_vm(self, *_):
        selected = self.vm_list.curselection()
        if selected:
            index = selected[0]
            if index < len(self.vms):
                self.selected = self.vms[index]["name"]
                self.show_vm()

    def _run_async(self, work, on_success=None, busy_text="Working…"):
        if self.busy:
            return
        self.busy = True
        self.status.configure(text=busy_text, fg=BLUE)

        def run():
            try:
                result = work()
                self.result_queue.put((True, result, on_success))
            except Exception as exc:
                self.result_queue.put((False, str(exc), None))

        threading.Thread(target=run, daemon=True).start()

    def _drain_queue(self):
        try:
            while True:
                success, result, callback = self.result_queue.get_nowait()
                if success == "progress":
                    self.status.configure(text=result, fg=BLUE)
                    continue
                self.busy = False
                if success:
                    self.status.configure(text=str(result or "Done."), fg=GREEN)
                    if callback:
                        callback(result)
                else:
                    self.status.configure(text=result, fg="#ff8585")
                    messagebox.showerror("Reims Manager", result, parent=self)
        except queue.Empty:
            pass
        self.after(150, self._drain_queue)

    def refresh(self):
        def loaded(data):
            self.vms = data
            self.vm_list.delete(0, "end")
            for vm in data:
                state = "●" if vm.get("state") == "running" else "○"
                self.vm_list.insert("end", f"{state}  {vm['name']}")
            if self.selected and any(vm["name"] == self.selected for vm in data):
                index = next(i for i, vm in enumerate(data) if vm["name"] == self.selected)
                self.vm_list.selection_set(index)
            elif data:
                self.selected = data[0]["name"]
                self.vm_list.selection_set(0)
            else:
                self.selected = None
            self.show_vm()
        self._run_async(backend.list_vms, loaded, "Refreshing VM list…")

    def show_vm(self):
        self._clear_page("Virtual machines")
        vm = self._selected_vm()
        if not vm:
            card = self._card(self.page_host, "Create your first macOS VM")
            tk.Label(card, text="Choose VM settings, graphics, and a storage folder to get started.", bg=PANEL, fg=MUTED, font=("Segoe UI", 11), anchor="w").pack(fill="x", padx=18, pady=(4, 12))
            ttk.Button(card, text="Create macOS VM", style="Primary.TButton", command=self.show_create).pack(anchor="w", padx=18, pady=(0, 18))
            card.pack(fill="x")
            return
        details = vm.get("details", {})
        hero = self._card(self.page_host)
        hero.pack(fill="x")
        row = tk.Frame(hero, bg=PANEL)
        row.pack(fill="x", padx=20, pady=20)
        tk.Label(row, text=vm["name"], bg=PANEL, fg=TEXT, font=("Segoe UI", 24, "bold")).pack(side="left")
        state = vm.get("state", "unknown").title()
        tk.Label(row, text=f"  ●  {state}", bg=PANEL, fg=GREEN if state == "Running" else MUTED, font=("Segoe UI", 11, "bold")).pack(side="left", padx=16)
        if vm.get("state") == "running":
            ttk.Button(row, text="Shut down", command=lambda: self._action("stop")).pack(side="right", padx=(8, 0))
        else:
            ttk.Button(row, text="Start", style="Primary.TButton", command=lambda: self._action("start")).pack(side="right", padx=(8, 0))
        ttk.Button(row, text="Delete…", style="Danger.TButton", command=self.delete_vm).pack(side="right", padx=8)
        ttk.Button(row, text="Settings", command=self.show_settings).pack(side="right", padx=8)
        if vm.get("state") == "running":
            ttk.Button(row, text="Force off…", style="Danger.TButton", command=lambda: self._action("force-stop")).pack(side="right", padx=8)

        summary = self._card(self.page_host, "Virtual machine")
        summary.pack(fill="x", pady=(12, 0))
        vals = [
            ("macOS", details.get("macos", details.get("kind", "—"))),
            ("Processor", details.get("cpus", "—")),
            ("Memory", details.get("memory", "—")),
            ("Graphics", details.get("graphics", "—")),
            ("Resolution", details.get("resolution", "—")),
            ("Storage folder", vm.get("dir", "—")),
        ]
        for label, value in vals:
            line = tk.Frame(summary, bg=PANEL)
            line.pack(fill="x", padx=18, pady=5)
            tk.Label(line, text=label, width=18, bg=PANEL, fg=MUTED, anchor="w").pack(side="left")
            tk.Label(line, text=str(value), bg=PANEL, fg=TEXT, anchor="w", wraplength=650, justify="left").pack(side="left", fill="x", expand=True)
        ttk.Button(summary, text="Open VM folder", command=lambda: self._open_folder(vm.get("dir", ""))).pack(anchor="w", padx=18, pady=14)
        tools = tk.Frame(summary, bg=PANEL)
        tools.pack(anchor="w", padx=18, pady=(0, 16))
        ttk.Button(tools, text="Attach installer…", command=self.insert_installer).pack(side="left", padx=(0, 8))
        ttk.Button(tools, text="Eject installer", command=lambda: self._vm_command("eject")).pack(side="left", padx=8)
        ttk.Button(tools, text="View logs", command=self.show_logs).pack(side="left", padx=8)
        note = self._card(self.page_host, "macOS connection")
        note.pack(fill="x", pady=(12, 0))
        tk.Label(note, text="Install Reims Link inside the macOS VM for direct Linux file transfer. Windows host USB passthrough is not available in this release.", bg=PANEL, fg=MUTED, anchor="w", wraplength=820, justify="left").pack(fill="x", padx=18, pady=(4, 16))

    def _action(self, action):
        if not self.selected:
            return
        def done(_):
            self.refresh()
        self._run_async(lambda: backend.do_action(self.selected, action), done, f"{action.title()}ing VM…")

    def delete_vm(self):
        if not self.selected:
            return
        name = self.selected
        confirmation = simpledialog.askstring("Confirm deletion", f"Type {name} to permanently delete this VM and its files:", parent=self)
        if confirmation != name:
            return
        self._run_async(lambda: backend.delete_vm(name), lambda _: self.refresh(), "Deleting VM…")

    def show_tools(self):
        self._clear_page("VM tools")
        card = self._card(self.page_host, "Snapshots and monitoring")
        card.pack(fill="both", expand=True)
        bar = tk.Frame(card, bg=PANEL)
        bar.pack(fill="x", padx=16, pady=10)
        for index, (action, title) in enumerate((("list", "Snapshots"), ("take", "Take…"), ("restore", "Restore…"),
                              ("delete", "Delete…"), ("monitor", "Monitor"), ("report", "Export report…"))):
            ttk.Button(bar, text=title, command=lambda a=action: self.vm_tool(a)).grid(row=index // 4, column=index % 4, padx=3, pady=3, sticky="ew")
        self.tool_text = tk.Text(card, bg=BG, fg=TEXT, wrap="word", relief="flat", height=20)
        self.tool_text.pack(fill="both", expand=True, padx=16, pady=12)
        extra = tk.Frame(card, bg=PANEL)
        extra.pack(fill="x", padx=16, pady=5)
        for index, (action, label) in enumerate((("backup", "Back up VM…"), ("recover", "Restore backup to folder…"), ("clone", "Clone VM…"))):
            ttk.Button(extra, text=label, command=lambda a=action: self.vm_tool(a)).grid(row=0, column=index, padx=3)
        ttk.Button(extra, text="Network port forwards…", command=self.edit_forwards).grid(row=1, column=0, padx=3)
        for index, (action, label) in enumerate((("history", "History"), ("schedule", "Schedules…")), 1):
            ttk.Button(extra, text=label, command=lambda a=action: self.vm_tool(a)).grid(row=1, column=index, padx=3)
        for index, (action, label) in enumerate((("dashboard", "Dashboard"), ("usb-history", "USB history"),
                                                 ("display-profile", "Display profiles…"), ("layout", "Display layout…"),
                                                 ("network-details", "Network details"), ("recovery", "Recovery help"),
                                                 ("library", "Installers"), ("usb-profile", "USB profile…"), ("benchmark", "Host benchmark"),
                                                 ("import", "Import backup…"), ("alerts", "Resource alerts…"))):
            ttk.Button(extra, text=label, command=lambda a=action: self.vm_tool(a)).grid(row=2 + index // 3, column=index % 3 + 1, padx=3)
        self.live = tk.BooleanVar(value=False)
        ttk.Checkbutton(extra, text="Live monitoring", variable=self.live, command=self.toggle_live).grid(row=2, column=0, padx=6)
        self.tool_sample = None

    def toggle_live(self):
        if self.live.get():
            self.live_tick()

    def live_tick(self):
        if not hasattr(self, "live") or not self.live.get() or not hasattr(self, "tool_text") or not self.tool_text.winfo_exists():
            return
        if not self.busy and self.selected:
            name, previous = self.selected, self.tool_sample
            def finished(result):
                sample, self.tool_sample = result
                if self.selected == name and self.tool_text.winfo_exists():
                    self.tool_text.delete("1.0", "end")
                    self.tool_text.insert("end", json.dumps(sample, indent=2))
            self._run_async(lambda: backend.vm_monitor(name, previous), finished, "Sampling VM…")
        self.after(5000, self.live_tick)

    def edit_forwards(self):
        name = self.selected
        if not name:
            return
        if not messagebox.askokcancel("Network", "Replace all existing port forwards? New rules bind to localhost only.", parent=self):
            return
        text = simpledialog.askstring("Network", "Enter rules separated by commas, e.g. tcp 2222 22, udp 5353 53. Empty clears all.", parent=self)
        if text is None:
            return
        rules = [part.split() for part in text.split(",") if part.strip()]
        self._run_async(lambda: backend.set_port_forwards(name, rules),
            lambda _: messagebox.showinfo("Network", "Network settings updated.", parent=self), "Updating network…")

    def _tool_result(self, result):
        if hasattr(self, "tool_text") and self.tool_text.winfo_exists():
            self.tool_text.delete("1.0", "end")
            self.tool_text.insert("end", result if isinstance(result, str) else json.dumps(result, indent=2))

    def vm_tool(self, action):
        if action == "alerts":
            enabled = messagebox.askyesno("Resource alerts", "Enable host CPU and RAM alerts at 90%? No disables them.", parent=self)
            try:
                management.save_alerts(backend.CONFIG_DIR, enabled)
            except OSError as exc:
                messagebox.showerror("Resource alerts", str(exc), parent=self)
            return
        if action == "import":
            archive = filedialog.askopenfilename(parent=self, filetypes=[("Reims backup", "*.zip")])
            if not archive:
                return
            name = simpledialog.askstring("Import VM", "New VM name", parent=self)
            folder = filedialog.askdirectory(parent=self, title="Choose VM storage") if name else None
            if folder:
                self._run_async(lambda: backend.import_backup(archive, name, folder),
                    lambda _: self.refresh(), "Importing VM…")
            return
        if action == "benchmark":
            self._run_async(backend.benchmark_host, self._tool_result, "Benchmarking host…")
            return
        if action == "library":
            self._run_async(backend.installation_library, lambda result: self._tool_result(result), "Loading installers…")
            return
        if action in ("network-details", "recovery", "layout", "usb-profile"):
            name = self.selected
            if not name:
                return
            if action == "layout":
                count = simpledialog.askinteger("Display layout", "Number of displays", minvalue=1, maxvalue=4, parent=self)
                if not count:
                    return
                values = []
                for index in range(count):
                    value = simpledialog.askstring("Display layout", f"Display {index+1} resolution", initialvalue="1920x1080", parent=self)
                    if not value:
                        return
                    values.append(value.strip())
                refresh = simpledialog.askstring("Display layout", "Refresh Hz or auto", initialvalue="auto", parent=self) or "auto"
                full = messagebox.askyesno("Display layout", "Use borderless windows?", parent=self)
                work = lambda: backend.display_layout(name, values, refresh, full)
            elif action == "usb-profile":
                key = simpledialog.askstring("USB profile", "Vendor:product from USB history", parent=self)
                if not key or ":" not in key:
                    return
                enabled = messagebox.askyesno("USB profile", "Automatically connect this device to the VM?", parent=self)
                def work():
                    management.save_usb_profile(backend.CONFIG_DIR, name, *key.split(":", 1), enabled=enabled)
                    return "USB profile updated."
            elif action == "network-details":
                work = lambda: backend.network_test(name)
            else:
                work = lambda: backend.recovery_assistance(name)
            self._run_async(work, self._tool_result, "Loading…")
            return
        if action == "dashboard":
            def show(result):
                self.tool_text.delete("1.0", "end")
                self.tool_text.insert("end", backend.format_dashboard(result))
            self._run_async(backend.dashboard, show, "Loading dashboard…")
            return
        if action == "usb-history":
            self.tool_text.delete("1.0", "end")
            self.tool_text.insert("end", json.dumps(management.read_json(backend.CONFIG_DIR / "usb-history.json", {}), indent=2))
            return
        if action == "display-profile":
            name = self.selected
            if not name:
                return
            mode = simpledialog.askstring("Display profiles", "Enter save or apply", parent=self)
            if mode not in ("save", "apply"):
                return
            profile = simpledialog.askstring("Display profiles", "Profile name", parent=self)
            if not profile:
                return
            values = None
            if mode == "save":
                resolution = simpledialog.askstring("Display profile", "Resolution, e.g. 1920x1080 or host", parent=self)
                if not resolution:
                    return
                values = {"resolution": resolution, "displays": 1, "borderless": True}
            self._run_async(lambda: backend.display_profile(name, profile, values),
                lambda _: messagebox.showinfo("Display profiles", "Done.", parent=self), "Updating display profile…")
            return
        if action == "history":
            self.tool_text.delete("1.0", "end")
            self.tool_text.insert("end", json.dumps(management.read_json(backend.CONFIG_DIR / "events.json", [])[-50:], indent=2))
            return
        if action == "schedule":
            if not self.selected:
                return
            operation = simpledialog.askstring("Schedule VM", "Enter start, stop, backup, restart-on-crash, list or remove", parent=self)
            if operation == "list":
                self.tool_text.delete("1.0", "end")
                self.tool_text.insert("end", json.dumps(management.automation_rules(backend.CONFIG_DIR), indent=2))
                return
            if operation == "remove":
                rule_id = simpledialog.askstring("Remove schedule", "Schedule ID", parent=self)
                if rule_id:
                    try:
                        management.remove_rule(backend.CONFIG_DIR, rule_id)
                    except OSError as exc:
                        messagebox.showerror("Schedule", str(exc), parent=self)
                return
            if operation not in ("start", "stop", "backup", "restart-on-crash"):
                return
            interval = simpledialog.askinteger("Schedule VM", "Repeat interval in minutes", minvalue=15, maxvalue=10080, parent=self)
            if interval:
                try:
                    destination = filedialog.askdirectory(parent=self, title="Choose backup folder") if operation == "backup" else None
                    management.save_rule(backend.CONFIG_DIR, self.selected, operation, interval, destination)
                    messagebox.showinfo("Schedule", "Enabled while Reims Manager is open.", parent=self)
                except (ValueError, OSError) as exc:
                    messagebox.showerror("Schedule", str(exc), parent=self)
            return
        if action == "clone":
            name = self.selected
            if not name:
                return
            new_name = simpledialog.askstring("Clone VM", "New VM name", parent=self)
            if not new_name:
                return
            root = filedialog.askdirectory(parent=self, title="Choose clone storage folder")
            if root:
                self._run_async(lambda: backend.clone_vm(name, new_name, root),
                    lambda _: self.refresh(), "Cloning VM…")
            return
        if action in ("backup", "recover"):
            name = self.selected
            if action == "backup":
                if not name:
                    return
                path = filedialog.asksaveasfilename(parent=self, initialfile=name + ".reims-backup.zip",
                    defaultextension=".zip", confirmoverwrite=False)
                def progress(done, total):
                    import time
                    now = time.monotonic()
                    if now - last[0] > 0.5:
                        last[0] = now
                        self.result_queue.put(("progress", f"Backing up or verifying… {100 * done / max(total, 1):.0f}%", None))
                last = [0.0]
                work = lambda: backend.backup_vm(name, path, progress)
            else:
                path = filedialog.askopenfilename(parent=self, filetypes=[("Reims backups", "*.zip")])
                if not path:
                    return
                folder = simpledialog.askstring("Restore backup", "New absolute destination folder", parent=self)
                if not folder:
                    return
                work = lambda: management.restore_backup(path, folder)
            if path:
                self._run_async(work, lambda _: messagebox.showinfo("VM tools",
                    "Backup complete." if action == "backup" else
                    "Files restored to a new folder. This copy is not registered with Reims.", parent=self),
                    "Copying and verifying VM files…")
            return
        name = self.selected
        if not name:
            messagebox.showinfo("VM tools", "Select a VM first.", parent=self)
            return
        if action == "list":
            work = lambda: backend.snapshot_list(name)
        elif action == "monitor":
            previous = self.tool_sample
            work = lambda: backend.vm_monitor(name, previous)
        elif action == "report":
            work = lambda: backend.diagnostic_report(name)
        else:
            title = simpledialog.askstring("Snapshot", "Snapshot name", parent=self)
            if not title:
                return
            desc = ""
            if action == "take":
                desc = simpledialog.askstring("Snapshot", "Optional description", parent=self) or ""
            elif not messagebox.askokcancel("Confirm snapshot operation",
                    "Restore discards changes since this snapshot." if action == "restore"
                    else "Permanently delete this snapshot?", parent=self):
                return
            work = lambda: backend.snapshot_action(name, action, title, desc)
        def done(result):
            if action == "report":
                path = filedialog.asksaveasfilename(parent=self, defaultextension=".json",
                    initialfile=name + "-diagnostics.json")
                if path:
                    try:
                        management.write_json(path, result)
                    except OSError as exc:
                        messagebox.showerror("Save report", str(exc), parent=self)
                return
            if action == "monitor":
                result, self.tool_sample = result
            elif action == "list":
                rows, raw = result
                result = raw + "".join("\n" + r["name"] + ": " + r["description"]
                                       for r in rows if r["description"])
            if hasattr(self, "tool_text") and self.tool_text.winfo_exists():
                self.tool_text.delete("1.0", "end")
                self.tool_text.insert("end", result if isinstance(result, str) else json.dumps(result, indent=2))
        self._run_async(work, done, "Working…")

    def show_create(self):
        self._clear_page("Create macOS VM")
        card = self._card(self.page_host, "Basic setup")
        card.pack(fill="both", expand=True)
        form = tk.Frame(card, bg=PANEL)
        form.pack(fill="both", expand=True, padx=18, pady=8)
        self.create_vars = {}
        self.create_advanced = tk.BooleanVar(value=False)
        fields = [
            ("VM name", "name", "entry", ""),
            ("macOS version", "macos", "combo", ("26", "15", "14", "13", "12", "11")),
            ("CPU cores", "cpus", "combo", tuple(str(n) for n in range(1, min(16, backend.host_resources()["cpus"]) + 1))),
            ("Memory (GB)", "memory", "combo", tuple(str(n) for n in (4, 8, 12, 16) if n <= backend.host_resources()["max_vm_memory_gb"])),
            ("Virtual disk (GB)", "disk_size", "combo", ("64", "128", "256", "512")),
        ]
        for row, (label, key, kind, values) in enumerate(fields):
            self._field(form, row, label, key, kind, values)
        default_storage = backend.host_resources()["default_vm_directory"]
        self._field(form, len(fields), "VM storage folder", "storage_dir", "path", default_storage)
        try:
            self.gpus = backend.gpu_list()
        except Exception:
            self.gpus = []
        gpu_labels = ("Auto select (recommended)",) + tuple(gpu["label"] for gpu in self.gpus)
        self.gpu_display_to_id = {"Auto select (recommended)": "auto", **{gpu["label"]: gpu["number"] for gpu in self.gpus}}
        self._field(form, len(fields) + 1, "Host GPU", "gpu", "combo", gpu_labels)
        self.create_vars["name"].set("mac")
        self.create_vars["macos"].set("26")
        self.create_vars["cpus"].set("4")
        mem_values = fields[3][3]
        self.create_vars["memory"].set("8" if "8" in mem_values else mem_values[-1])
        self.create_vars["disk_size"].set("128")
        self.create_vars["gpu"].set("Auto select (recommended)")
        for index, (label, key, default) in enumerate((("Graphics backend", "graphics", "reims-vgpu"), ("Resolution", "resolution", "1920x1080"), ("Refresh rate", "refresh", "auto"), ("Displays", "displays", "1"))):
            values = {"graphics": ("reims-vgpu", "vmware-svga"), "resolution": ("host", "1920x1080", "1600x900", "1280x800", "1280x720"), "refresh": ("auto", "60", "120"), "displays": ("1", "2", "3", "4")}[key]
            self._field(form, len(fields) + 2 + index, label, key, "combo", values)
            self.create_vars[key].set(default)
        checks = tk.Frame(form, bg=PANEL)
        checks.grid(row=11, column=1, sticky="w", pady=8)
        for index, (label, key, default) in enumerate((("Borderless windows", "borderless", True), ("Audio", "audio", True), ("Network", "network", True), ("Keep diagnostic logs", "logs", False), ("Start after creation", "start_after", False))):
            variable = tk.BooleanVar(value=default)
            self.create_vars[key] = variable
            tk.Checkbutton(checks, text=label, variable=variable, bg=PANEL, fg=TEXT, activebackground=PANEL, selectcolor=PANEL_ALT).grid(row=index // 2, column=index % 2, sticky="w", padx=(0, 18), pady=3)
        ttk.Button(form, text="Create macOS VM", style="Primary.TButton", command=self.create_vm).grid(row=12, column=1, sticky="w", pady=(14, 10))
        profile_bar = tk.Frame(card, bg=PANEL)
        profile_bar.pack(fill="x", padx=18, pady=8)
        self.profile_var = tk.StringVar()
        self.profile_select = ttk.Combobox(profile_bar, textvariable=self.profile_var,
            values=list(management.profiles(backend.CONFIG_DIR)), state="readonly")
        self.profile_select.pack(side="left", padx=4)
        ttk.Button(profile_bar, text="Load profile", command=self.load_profile).pack(side="left", padx=4)
        ttk.Button(profile_bar, text="Save profile", command=self.save_profile).pack(side="left", padx=4)
        form.grid_columnconfigure(1, weight=1)

    def save_profile(self):
        name = simpledialog.askstring("Save VM profile", "Profile name", parent=self)
        if not name:
            return
        values = {k: v.get() for k, v in self.create_vars.items() if hasattr(v, "get")}
        values["gpu"] = self.gpu_display_to_id.get(values.get("gpu"), "auto")
        try:
            management.save_profile(backend.CONFIG_DIR, name, values)
            self.profile_select.configure(values=list(management.profiles(backend.CONFIG_DIR)))
        except (OSError, ValueError) as exc:
            messagebox.showerror("Save profile", str(exc), parent=self)

    def load_profile(self):
        values = management.profiles(backend.CONFIG_DIR).get(self.profile_var.get(), {})
        for key, value in values.items():
            if key == "gpu":
                value = next((label for label, ident in self.gpu_display_to_id.items() if ident == value), "Auto select (recommended)")
            if key in self.create_vars:
                self.create_vars[key].set(value)

    def _field(self, parent, row, label, key, kind, values):
        tk.Label(parent, text=label, bg=PANEL, fg=TEXT, anchor="w", width=22).grid(row=row, column=0, sticky="w", pady=5, padx=(0, 16))
        if kind == "entry":
            var = tk.StringVar()
            ttk.Entry(parent, textvariable=var).grid(row=row, column=1, sticky="ew", pady=5)
        elif kind == "path":
            var = tk.StringVar(value=values)
            frame = tk.Frame(parent, bg=PANEL)
            frame.grid(row=row, column=1, sticky="ew", pady=5)
            ttk.Entry(frame, textvariable=var).pack(side="left", fill="x", expand=True)
            ttk.Button(frame, text="Browse…", command=lambda: self._browse_folder(var)).pack(side="left", padx=(8, 0))
        else:
            var = tk.StringVar()
            ttk.Combobox(parent, textvariable=var, values=values, state="readonly").grid(row=row, column=1, sticky="ew", pady=5)
        self.create_vars[key] = var

    def _browse_folder(self, variable):
        value = filedialog.askdirectory(parent=self, title="Choose VM storage folder", initialdir=variable.get() or None)
        if value:
            variable.set(value)

    def create_vm(self):
        if not self.create_vars["name"].get().strip():
            messagebox.showerror("Create VM", "Enter a VM name.", parent=self)
            return
        payload = {key: (var.get() if hasattr(var, "get") else var) for key, var in self.create_vars.items()}
        payload["gpu"] = self.gpu_display_to_id.get(payload.get("gpu"), "auto")
        self._run_async(lambda: backend.create_vm(payload), lambda _: self.refresh(), "Creating VM and downloading macOS recovery…")

    def show_settings(self):
        vm = self._selected_vm()
        if not vm:
            return
        details = vm.get("details", {})
        self._clear_page(f"Settings · {vm['name']}")
        card = self._card(self.page_host, "Performance and display")
        card.pack(fill="x")
        form = tk.Frame(card, bg=PANEL)
        form.pack(fill="x", padx=18, pady=8)
        self.settings_vars = {}
        settings = [
            ("CPU cores", "cpus", tuple(str(n) for n in range(1, min(16, backend.host_resources()["cpus"]) + 1)), details.get("cpus", "4")),
            ("Memory (GB)", "memory", ("4", "8", "12", "16"), str(details.get("memory", "8")).rstrip("Gg")),
            ("Graphics backend", "graphics", ("reims-vgpu", "vmware-svga"), details.get("graphics", "reims-vgpu")),
            ("Resolution", "resolution", ("host", "1920x1080", "1600x900", "1280x800", "1280x720"), details.get("resolution", "host")),
            ("Refresh rate", "refresh", ("host", "60", "120"), details.get("refresh-rate", "host")),
        ]
        for row, (label, key, values, current) in enumerate(settings):
            var = tk.StringVar(value=current)
            self.settings_vars[key] = var
            tk.Label(form, text=label, bg=PANEL, fg=TEXT, width=22, anchor="w").grid(row=row, column=0, sticky="w", pady=5)
            ttk.Combobox(form, textvariable=var, values=values, state="readonly").grid(row=row, column=1, sticky="ew", pady=5)
        try:
            gpu_rows = backend.gpu_list()
        except Exception:
            gpu_rows = []
        gpu_map = {"Auto select (recommended)": "auto", **{gpu["label"]: gpu["number"] for gpu in gpu_rows}}
        current_gpu = str(details.get("gpu", "auto"))
        gpu_display = next((label for label, value in gpu_map.items() if value == current_gpu), "Auto select (recommended)")
        gpu_var = tk.StringVar(value=gpu_display)
        self.settings_vars["gpu"] = gpu_var
        tk.Label(form, text="Host GPU", bg=PANEL, fg=TEXT, width=22, anchor="w").grid(row=5, column=0, sticky="w", pady=5)
        ttk.Combobox(form, textvariable=gpu_var, values=tuple(gpu_map), state="readonly").grid(row=5, column=1, sticky="ew", pady=5)
        for index, key in enumerate(("borderless", "audio", "network", "logs")):
            current = details.get(key, "false").lower() in ("true", "yes", "on")
            var = tk.BooleanVar(value=current)
            self.settings_vars[key] = var
            tk.Checkbutton(form, text=key.replace("_", " ").title(), variable=var, bg=PANEL, fg=TEXT, activebackground=PANEL, selectcolor=PANEL_ALT).grid(row=6 + index // 2, column=index % 2, sticky="w", pady=4)
        extras = (("Displays", "displays", ("1", "2", "3", "4"), "1"),
                  ("Disk controller", "disk_controller", ("ahci", "nvme", "virtio"), ""),
                  ("Audio backend", "audio_backend", ("auto", "pipewire", "pa", "alsa", "none"), ""))
        for row, (label, key, choices, default) in enumerate(extras, 8):
            var = tk.StringVar(value=default)
            self.settings_vars[key] = var
            tk.Label(form, text=label, bg=PANEL, fg=TEXT, anchor="w").grid(row=row, column=0, sticky="w", pady=4)
            ttk.Combobox(form, textvariable=var, values=choices, state="readonly").grid(row=row, column=1, sticky="ew", pady=4)
        timeout_match = re.search(r"\d+", details.get("stop timeout", ""))
        timeout = tk.StringVar(value=timeout_match.group() if timeout_match else "90")
        self.settings_vars["stop_timeout"] = timeout
        tk.Label(form, text="Shutdown timeout (seconds)", bg=PANEL, fg=TEXT, anchor="w").grid(row=11, column=0, sticky="w", pady=4)
        ttk.Spinbox(form, from_=0, to=86400, textvariable=timeout).grid(row=11, column=1, sticky="ew", pady=4)
        self.settings_gpu_map = gpu_map
        form.grid_columnconfigure(1, weight=1)
        ttk.Button(form, text="Save settings", style="Primary.TButton", command=self.save_settings).grid(row=12, column=0, sticky="w", pady=14)
        if vm.get("state") != "stopped":
            tk.Label(card, text="Stop the VM before changing settings.", bg=PANEL, fg="#e5bd70").pack(anchor="w", padx=18, pady=(0, 14))

    def save_settings(self):
        if not self.selected:
            return
        payload = {key: var.get() for key, var in self.settings_vars.items()}
        payload = {key: value for key, value in payload.items() if value != ""}
        payload["gpu"] = self.settings_gpu_map.get(payload.get("gpu"), "auto")
        self._run_async(lambda: backend.apply_settings(self.selected, payload), lambda _: self.refresh(), "Saving settings…")

    def show_share(self):
        if not self.selected:
            messagebox.showinfo("Shared folder", "Choose or create a VM first.", parent=self)
            return
        self._clear_page("Shared folder")
        vm = self._selected_vm()
        card = self._card(self.page_host, "Share a Windows folder with macOS")
        card.pack(fill="x")
        tk.Label(card, text="Choose a folder here, then open Reims Link inside macOS to browse and transfer files. Windows host sharing does not require Samba.", bg=PANEL, fg=MUTED, wraplength=800, justify="left").pack(fill="x", padx=18, pady=(0, 12))
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", padx=18, pady=6)
        self.share_path = tk.StringVar()
        try:
            self.share_path.set(backend.shared_folder_status(self.selected).get("path", ""))
        except Exception:
            pass
        ttk.Entry(row, textvariable=self.share_path).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Browse…", command=lambda: self._browse_folder(self.share_path)).pack(side="left", padx=(8, 0))
        buttons = tk.Frame(card, bg=PANEL)
        buttons.pack(anchor="w", padx=18, pady=14)
        ttk.Button(buttons, text="Save folder", style="Primary.TButton", command=lambda: self._save_share(self.share_path.get())).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="Remove", command=lambda: self._save_share("")).pack(side="left")
        ttk.Button(buttons, text="Additional folders…", command=self.extra_shares).pack(side="left", padx=8)
        tk.Label(card, text="Finder mounting requires the optional Samba package on Linux. On Windows, Reims Link provides file browsing and transfer inside macOS.", bg=PANEL, fg=MUTED, wraplength=800, justify="left").pack(fill="x", padx=18, pady=(0, 16))

    def extra_shares(self):
        name = self.selected
        if not name:
            return
        action = simpledialog.askstring("Additional folders", "Enter list, add or remove", parent=self)
        if action == "list":
            messagebox.showinfo("Shared folders", str(backend.share_locations(name)), parent=self)
            return
        if action not in ("add", "remove"):
            return
        label = simpledialog.askstring("Additional folders", "Folder label", parent=self)
        if not label:
            return
        path = filedialog.askdirectory(parent=self) if action == "add" else None
        if action == "add" and not path:
            return
        self._run_async(lambda: backend.set_extra_share(name, label, path),
            lambda _: messagebox.showinfo("Shared folders", "Updated.", parent=self), "Updating folders…")

    def _save_share(self, path):
        if not self.selected:
            return
        self._run_async(lambda: backend.configure_shared_folder(self.selected, path), lambda _: self.show_share(), "Saving folder…")

    def insert_installer(self):
        if not self.selected:
            return
        path = filedialog.askopenfilename(parent=self, title="Choose a macOS installer image", filetypes=(("Installer images", "*.dmg *.img *.iso *.raw"), ("All files", "*.*")))
        if path:
            self._run_async(lambda: backend.run_reims("insert", self.selected, path, timeout=300), lambda _: self.refresh(), "Attaching installer…")

    def _vm_command(self, command):
        if not self.selected:
            return
        self._run_async(lambda: backend.run_reims(command, self.selected), lambda _: self.refresh(), f"{command.title()}ing installer…")

    def show_logs(self):
        if not self.selected:
            return
        name = self.selected
        self._run_async(lambda: backend.run_reims("logs", name, "-n", "100", timeout=30), self._show_doctor, "Loading VM logs…")

    def show_host(self):
        self._clear_page("Host and Reims tools")
        card = self._card(self.page_host, "Windows 10 / 11 host")
        card.pack(fill="x")
        tk.Label(card, text="Reims Manager uses the Reims vGPU tools already installed on this PC. Install Reims vGPU first and enable Windows Hypervisor Platform when its installer asks.", bg=PANEL, fg=MUTED, wraplength=820, justify="left").pack(fill="x", padx=18, pady=(0, 12))
        ttk.Button(card, text="Check Reims host", command=lambda: self._run_async(lambda: backend.run_reims("doctor", timeout=90), self._show_doctor, "Checking host and Reims tools…")).pack(anchor="w", padx=18, pady=(0, 14))
        ttk.Button(card, text="Check for Reims Manager updates", command=self.check_updates).pack(anchor="w", padx=18, pady=(0, 14))

    def check_updates(self):
        def checked(result):
            if result.get("update_available"):
                messagebox.showinfo("Update available", f"{result.get('release_name')} is available.\n\n{result.get('download_url') or result.get('release_url')}", parent=self)
            else:
                messagebox.showinfo("Reims Manager", f"You are up to date ({backend.APP_VERSION}).", parent=self)
        self._run_async(backend.check_for_updates, checked, "Checking GitHub for updates…")

    def _show_doctor(self, text):
        self._clear_page("Host and Reims tools")
        card = self._card(self.page_host, "Host check")
        card.pack(fill="both", expand=True)
        box = tk.Text(card, bg="#121720", fg=TEXT, insertbackground=TEXT, relief="flat", wrap="word", font=("Consolas", 10), height=20)
        box.pack(fill="both", expand=True, padx=14, pady=14)
        box.insert("1.0", text)
        box.configure(state="disabled")

    def _open_folder(self, path):
        if not path:
            return
        try:
            import os
            os.startfile(path)
        except Exception as exc:
            messagebox.showerror("Open VM folder", str(exc), parent=self)


def main():
    version = getattr(__import__("sys").getwindowsversion(), "major", 0)
    build = __import__("sys").getwindowsversion().build
    if version != 10 or build < 10240:
        messagebox.showerror("Windows version not supported", "Reims Manager supports Windows 10 and Windows 11 only.")
        return 1
    if not __import__("pathlib").Path(backend.REIMS).is_file():
        messagebox.showerror("Reims vGPU not found", "Install Reims vGPU first, then reopen Reims Manager.")
        return 1
    try:
        backend.require_supported_host()
    except backend.ManagerError as exc:
        messagebox.showerror("Minimum requirements", str(exc))
        return 1
    ReimsManagerWindow().mainloop()
    return 0


if __name__ == "__main__":
    import sys
    if len(sys.argv) == 3 and sys.argv[1] == "--guest-link":
        raise SystemExit(backend.guest_link_main(sys.argv[2]))
    raise SystemExit(main())
