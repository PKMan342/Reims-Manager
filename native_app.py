#!/usr/bin/env python3
"""Native GTK front end for Reims Manager."""

from __future__ import annotations

import re
import sys
import threading
import time

import gi
gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk

import app as backend
import management


APP_CSS = b"""
* { color: #edf2f7; }
window, window.background, dialog, dialog.background {
  background-color: #101319;
  color: #edf2f7;
}
headerbar, headerbar.titlebar {
  background-color: #171d27;
  color: #f3f6fb;
  border-color: #303947;
}
box, grid, stack {
  background-color: #101319;
  color: #edf2f7;
}
stacksidebar.sidebar { background-color: #151a22; border-right: 1px solid #303947; padding: 12px 8px; }
stacksidebar.sidebar row { color: #aeb9c8; border-radius: 7px; padding: 3px; }
stacksidebar.sidebar row:selected { background-color: #293b55; color: #ffffff; }
stacksidebar.sidebar label { color: inherit; }
frame.app-card { background-color: #191e27; border: 1px solid #303947; border-radius: 10px; }
frame.app-card > border { border: 0; }
popover, menu, menuitem { background-color: #202733; color: #edf2f7; }
separator { background-color: #303947; }
label { color: #edf2f7; background-color: transparent; }
linkbutton, linkbutton label { color: #9fc5ff; background-color: transparent; }
linkbutton:hover, linkbutton:hover label { color: #c6dcff; }
button {
  background-color: #202733;
  color: #edf2f7;
  border: 1px solid #354153;
  border-radius: 7px;
  padding: 6px 11px;
}
button:hover { background-color: #293545; border-color: #6286ba; }
button:checked, button:active { background-color: #293545; }
button:disabled { background-color: #1a2029; color: #6f7b8d; border-color: #2b3441; }
button.suggested-action { background-color: #73a9ff; color: #071628; border-color: #8bb8ff; font-weight: bold; }
button.destructive-action { background-color: #37262d; color: #ffd1d1; border-color: #663d45; }
entry, spinbutton, combobox, combobox button {
  background-color: #121720;
  color: #edf2f7;
  border-color: #354153;
}
treeview.view, textview, list, row, frame, scrolledwindow {
  background-color: #151a22;
  color: #edf2f7;
}
treeview.view cell { background-color: #151a22; color: #edf2f7; }
treeview.view:selected, row:selected { background-color: #293b55; color: #ffffff; }
textview text { background-color: #151a22; color: #edf2f7; }
expander { color: #edf2f7; }
tooltip { background-color: #202733; color: #edf2f7; }
"""


class ReimsManager(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="local.reims.Manager")
        self.vm_rows = []
        self.gpu_rows = []
        self.action_in_progress = False
        self.create_in_progress = False
        self.window_maximized = False
        self.usb_action_in_progress = False
        self.usb_scan_in_progress = False
        self.status_after_refresh = None
        self.set_flags(Gio.ApplicationFlags.NON_UNIQUE)

    def do_activate(self):
        if getattr(self, "window", None):
            self.window.present()
            return

        provider = Gtk.CssProvider()
        provider.load_from_data(APP_CSS)
        screen = Gdk.Screen.get_default()
        if screen:
            Gtk.StyleContext.add_provider_for_screen(
                screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
        self._theme_provider = provider

        self.window = Gtk.ApplicationWindow(application=self, title="Reims Manager")
        self.window.set_icon_name("reims-manager")
        self.window.set_default_size(1080, 720)
        self.window.set_size_request(760, 520)
        self.header = Gtk.HeaderBar()
        self.header.set_title("Reims Manager")
        release_channel = "Pre-release" if backend.APP_PRERELEASE else "Stable"
        self.header.set_subtitle(f"{release_channel} · {backend.APP_VERSION}")
        self.header.set_decoration_layout("menu:minimize,maximize,close")
        self.header.set_show_close_button(True)
        self.window.set_titlebar(self.header)
        self.zoom_button = Gtk.Button(label="Zoom")
        self.zoom_button.set_tooltip_text("Maximize Reims Manager while keeping the Linux window controls visible")
        self.zoom_button.connect("clicked", self.toggle_maximize)
        self.header.pack_end(self.zoom_button)

        root = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.window.add(root)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(120)
        sidebar = Gtk.StackSidebar()
        sidebar.set_stack(self.stack)
        sidebar.set_size_request(185, -1)
        sidebar.get_style_context().add_class("sidebar")
        root.pack_start(sidebar, False, False, 0)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        content.set_border_width(18)
        root.pack_start(content, True, True, 0)

        top = Gtk.Box(spacing=8)
        top.get_style_context().add_class("toolbar")
        content.pack_start(top, False, False, 0)
        vm_label = Gtk.Label(label="Virtual machine")
        top.pack_start(vm_label, False, False, 0)
        self.vm_select = Gtk.ComboBoxText()
        self.vm_select.set_hexpand(True)
        self.vm_select.connect("changed", self.on_vm_changed)
        top.pack_start(self.vm_select, True, True, 0)

        self.refresh_button = Gtk.Button.new_from_icon_name("view-refresh-symbolic", Gtk.IconSize.BUTTON)
        self.refresh_button.set_tooltip_text("Refresh virtual machines")
        self.refresh_button.connect("clicked", lambda *_: self.refresh_vms())
        top.pack_start(self.refresh_button, False, False, 0)
        self.start_button = Gtk.Button(label="Start")
        self.start_button.get_style_context().add_class("suggested-action")
        self.start_button.connect("clicked", lambda *_: self.run_action("start"))
        top.pack_start(self.start_button, False, False, 0)
        self.stop_button = Gtk.Button(label="Stop")
        self.stop_button.get_style_context().add_class("destructive-action")
        self.stop_button.connect("clicked", lambda *_: self.run_action("stop"))
        top.pack_start(self.stop_button, False, False, 0)
        self.delete_button = Gtk.Button(label="Delete VM…")
        self.delete_button.get_style_context().add_class("destructive-action")
        self.delete_button.connect("clicked", self.confirm_delete_vm)
        top.pack_start(self.delete_button, False, False, 0)
        self.start_button.set_sensitive(False)
        self.stop_button.set_sensitive(False)
        self.delete_button.set_sensitive(False)

        status_frame = Gtk.Frame()
        status_frame.get_style_context().add_class("app-card")
        status_frame.set_shadow_type(Gtk.ShadowType.NONE)
        status_inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=9)
        status_inner.set_border_width(10)
        status_frame.add(status_inner)
        status_icon = Gtk.Image.new_from_icon_name("dialog-information-symbolic", Gtk.IconSize.MENU)
        status_inner.pack_start(status_icon, False, False, 0)
        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        self.status.set_hexpand(True)
        status_inner.pack_start(self.status, True, True, 0)
        content.pack_start(status_frame, False, False, 0)

        self.stack.add_titled(self.build_overview_page(), "overview", "Overview")
        self.stack.add_titled(self.build_create_vm_page(), "create-vm", "Create macOS VM")
        self.stack.add_titled(self.build_settings_page(), "settings", "VM settings")
        self.stack.add_titled(self.build_shared_folder_page(), "share", "Shared folder")
        self.stack.add_titled(self.build_packages_page(), "packages", "Packages")
        self.stack.add_titled(self.build_updates_page(), "updates", "Updates")
        self.stack.add_titled(self.build_usb_page(), "usb", "USB devices")
        self.stack.add_titled(self.build_management_page(), "management", "VM tools")
        self.stack.add_titled(self.build_logs_page(), "logs", "Logs")
        content.pack_start(self.stack, True, True, 0)

        self.window.show_all()
        self.refresh_vms()
        self.load_update_preferences()
        GLib.timeout_add_seconds(60, self.automation_tick)

    def automation_tick(self):
        self.background(lambda: (backend.run_due_automation(), backend.apply_usb_profiles()), lambda *_: False, set_status=False)
        return True

    def toggle_maximize(self, *_):
        if self.window_maximized:
            self.window.unmaximize()
            self.zoom_button.set_label("Zoom")
            self.window_maximized = False
        else:
            self.window.maximize()
            self.zoom_button.set_label("Restore")
            self.window_maximized = True

    def build_create_vm_page(self):
        page = Gtk.ScrolledWindow()
        page.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=13)
        form.set_border_width(18)
        page.add(form)

        heading = Gtk.Label()
        heading.set_markup("<big><b>Create a macOS virtual machine</b></big>")
        heading.set_xalign(0)
        form.pack_start(heading, False, False, 0)
        self.create_intro = Gtk.Label(
            label="Answer the basic setup questions, or open Advanced options for display and device settings. Reims downloads Apple's macOS recovery image and creates the VM in your Reims VM folder.",
            xalign=0,
        )
        self.create_intro.set_line_wrap(True)
        form.pack_start(self.create_intro, False, False, 0)

        grid = Gtk.Grid(column_spacing=16, row_spacing=11)
        grid.set_halign(Gtk.Align.START)
        form.pack_start(grid, False, False, 0)
        self.create_controls = []
        profile_bar = Gtk.Box(spacing=8)
        form.pack_start(profile_bar, False, False, 0)
        self.profile_select = Gtk.ComboBoxText()
        self.reload_profiles()
        profile_bar.pack_start(self.profile_select, True, True, 0)
        for label, callback in (("Load profile", self.load_profile), ("Save profile", self.save_profile)):
            button = Gtk.Button(label=label)
            button.connect("clicked", callback)
            profile_bar.pack_start(button, False, False, 0)

        self.create_name = Gtk.Entry()
        self.create_name.set_placeholder_text("e.g. Sequoia")
        self._add_create_row(grid, 0, "VM name", self.create_name)

        self.create_macos = Gtk.ComboBoxText()
        for value, label in (
            ("27", "macOS 27 · ARM64 guest"),
            ("26", "macOS 26 · Tahoe"),
            ("15", "macOS 15 · Sequoia"),
            ("14", "macOS 14 · Sonoma"),
            ("13", "macOS 13 · Ventura"),
            ("12", "macOS 12 · Monterey"),
            ("11", "macOS 11 · Big Sur"),
        ):
            self.create_macos.append(value, label)
        self.create_macos.set_active_id("15")
        self.create_macos.connect("changed", self.on_create_os_changed)
        self._add_create_row(grid, 1, "macOS version", self.create_macos)
        self.create_os_note = Gtk.Label(xalign=0)
        self.create_os_note.set_line_wrap(True)
        self.create_os_note.get_style_context().add_class("dim-label")
        grid.attach(self.create_os_note, 1, 2, 1, 1)

        self.create_cpus = Gtk.ComboBoxText()
        for value in ("1", "2", "4", "6", "8", "12"):
            self.create_cpus.append(value, f"{value} CPU cores")
        self.create_cpus.set_active_id("4")
        self._add_create_row(grid, 3, "CPU cores", self.create_cpus)

        self.create_memory = Gtk.ComboBoxText()
        for value in ("4", "8", "12", "16"):
            self.create_memory.append(value, f"{value} GB RAM")
        self.create_memory.set_active_id("8")
        self._add_create_row(grid, 4, "Memory", self.create_memory)

        self.create_disk = Gtk.ComboBoxText()
        for value in ("64", "128", "256", "512"):
            self.create_disk.append(value, f"{value} GB virtual disk")
        self.create_disk.set_active_id("128")
        self._add_create_row(grid, 5, "Storage", self.create_disk)

        self.create_storage_dir = Gtk.Entry()
        self.create_storage_dir.set_text(backend.host_resources()["default_vm_directory"])
        storage_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=7)
        storage_box.pack_start(self.create_storage_dir, True, True, 0)
        browse_storage = Gtk.Button(label="Browse…")
        browse_storage.connect("clicked", self.choose_storage_directory)
        storage_box.pack_start(browse_storage, False, False, 0)
        self._add_create_row(grid, 6, "VM storage folder", storage_box)

        self.create_gpu = Gtk.ComboBoxText()
        self.create_gpu.append("auto", "Auto select (recommended)")
        self._add_create_row(grid, 7, "Host GPU", self.create_gpu)

        self.create_resources = Gtk.Label(label="Checking host memory and free storage…", xalign=0)
        self.create_resources.set_line_wrap(True)
        self.create_resources.get_style_context().add_class("dim-label")
        form.pack_start(self.create_resources, False, False, 0)

        storage_note = Gtk.Label(
            label="The virtual disk grows as macOS uses it, up to the size you choose. VM files are saved in a folder named after the VM inside this location.",
            xalign=0,
        )
        storage_note.set_line_wrap(True)
        form.pack_start(storage_note, False, False, 0)

        advanced = Gtk.Expander(label="Advanced options")
        self.create_advanced = advanced
        advanced_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        advanced_box.set_border_width(10)
        advanced.add(advanced_box)
        advanced_grid = Gtk.Grid(column_spacing=16, row_spacing=10)
        advanced_box.pack_start(advanced_grid, False, False, 0)

        self.create_graphics = Gtk.ComboBoxText()
        self.create_graphics.append("reims-vgpu", "Reims vGPU (accelerated)")
        self.create_graphics.append("vmware-svga", "VMware SVGA (compatibility)")
        self.create_graphics.set_active_id("reims-vgpu")
        self.create_graphics.connect("changed", self.on_create_graphics_changed)
        self._add_create_row(advanced_grid, 0, "Graphics backend", self.create_graphics)

        self.create_resolution = Gtk.ComboBoxText()
        for value, label in (("host", "Match host screen"), ("1920x1080", "1920 × 1080"),
                             ("1600x900", "1600 × 900"), ("1280x800", "1280 × 800"),
                             ("1280x720", "1280 × 720")):
            self.create_resolution.append(value, label)
        self.create_resolution.set_active_id("host")
        self._add_create_row(advanced_grid, 1, "Resolution", self.create_resolution)

        self.create_refresh = Gtk.ComboBoxText()
        for value, label in (("auto", "Automatic"), ("60", "60 Hz"), ("120", "120 Hz")):
            self.create_refresh.append(value, label)
        self.create_refresh.set_active_id("auto")
        self._add_create_row(advanced_grid, 2, "Refresh rate", self.create_refresh)

        self.create_displays = Gtk.ComboBoxText()
        for value in ("1", "2", "3", "4"):
            self.create_displays.append(value, f"{value} display" if value == "1" else f"{value} displays")
        self.create_displays.set_active_id("1")
        self._add_create_row(advanced_grid, 3, "Displays", self.create_displays)

        self.create_borderless = Gtk.Switch()
        self.create_borderless.set_active(True)
        self._add_create_row(advanced_grid, 4, "Borderless VM windows", self.create_borderless)
        self.create_audio = Gtk.Switch()
        self.create_audio.set_active(True)
        self._add_create_row(advanced_grid, 5, "VM audio", self.create_audio)
        self.create_network = Gtk.Switch()
        self.create_network.set_active(True)
        self._add_create_row(advanced_grid, 6, "VM network", self.create_network)
        self.create_logs = Gtk.Switch()
        self._add_create_row(advanced_grid, 7, "Keep diagnostic logs", self.create_logs)
        self.create_start_after = Gtk.Switch()
        self._add_create_row(advanced_grid, 8, "Start after creation", self.create_start_after)
        form.pack_start(advanced, False, False, 0)

        self.create_progress = Gtk.ProgressBar()
        self.create_progress.set_show_text(True)
        self.create_progress.set_text("Ready")
        form.pack_start(self.create_progress, False, False, 0)
        self.create_button = Gtk.Button(label="Create macOS VM")
        self.create_button.get_style_context().add_class("suggested-action")
        self.create_button.set_halign(Gtk.Align.START)
        self.create_button.connect("clicked", self.on_create_vm)
        form.pack_start(self.create_button, False, False, 0)
        self.on_create_os_changed()
        self._refresh_create_resources()
        self._refresh_create_gpus()
        return page

    def _add_create_row(self, grid, row, title, control):
        label = Gtk.Label(label=title, xalign=0)
        label.set_hexpand(True)
        grid.attach(label, 0, row, 1, 1)
        grid.attach(control, 1, row, 1, 1)
        self.create_controls.append(control)

    def reload_profiles(self):
        self.profile_select.remove_all()
        for name in management.profiles(backend.CONFIG_DIR):
            self.profile_select.append(name, name)
        self.profile_select.set_active(0)

    def save_profile(self, *_):
        name = self.tool_prompt("Save VM profile", "Profile name")
        if not name:
            return
        values = {key: getattr(self, "create_" + key).get_active_id() for key in
                  ("macos", "cpus", "memory", "disk", "graphics", "gpu", "resolution", "refresh", "displays")}
        values["disk_size"] = values.pop("disk")
        values.update({key: getattr(self, "create_" + key).get_active()
                       for key in ("borderless", "audio", "network", "logs")})
        try:
            management.save_profile(backend.CONFIG_DIR, name, values)
            self.reload_profiles()
        except (OSError, ValueError) as exc:
            self.status.set_text(str(exc))

    def load_profile(self, *_):
        values = management.profiles(backend.CONFIG_DIR).get(self.profile_select.get_active_id(), {})
        for key, value in values.items():
            control = getattr(self, "create_" + ("disk" if key == "disk_size" else key), None)
            if control is not None:
                if isinstance(value, bool):
                    control.set_active(value)
                elif hasattr(control, "set_active_id"):
                    control.set_active_id(str(value))

    def choose_storage_directory(self, *_):
        dialog = Gtk.FileChooserDialog(
            title="Choose VM storage folder",
            parent=self.window,
            action=Gtk.FileChooserAction.SELECT_FOLDER,
            buttons=(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, "Choose folder", Gtk.ResponseType.OK),
        )
        try:
            dialog.set_filename(self.create_storage_dir.get_text().strip())
            if dialog.run() == Gtk.ResponseType.OK:
                self.create_storage_dir.set_text(dialog.get_filename())
        finally:
            dialog.destroy()

    def _refresh_create_resources(self):
        def done(resources, error):
            if error:
                self.create_resources.set_text(error)
                return False
            self.create_resources.set_text(
                f"Host: {resources['cpus']} CPU cores · {resources['memory_gb']} GB RAM · "
                f"{resources['free_disk_gb']} GB free where Reims stores VMs."
            )
            allowed = [v for v in (4, 8, 12, 16) if v <= resources["max_vm_memory_gb"]]
            if allowed:
                self.create_memory.remove_all()
                for value in allowed:
                    self.create_memory.append(str(value), f"{value} GB RAM")
                self.create_memory.set_active_id(str(16 if 16 in allowed else allowed[-1]))
            cpus = [v for v in (1, 2, 4, 6, 8, 12) if v <= resources["cpus"]]
            if cpus:
                self.create_cpus.remove_all()
                for value in cpus:
                    self.create_cpus.append(str(value), f"{value} CPU cores")
                self.create_cpus.set_active_id(str(4 if 4 in cpus else cpus[-1]))
            return False

        self.background(backend.host_resources, done, set_status=False)

    def _refresh_create_gpus(self):
        def done(gpus, error):
            if error:
                self.create_resources.set_text(
                    f"Host capacity is available. GPU scan failed: {error}"
                )
                return False
            self.create_gpu.remove_all()
            self.create_gpu.append("auto", "Auto select (recommended)")
            for gpu in gpus:
                self.create_gpu.append(gpu["number"], gpu["label"])
            self.create_gpu.set_active_id("auto")
            return False

        self.background(backend.gpu_list, done, set_status=False)

    def on_create_graphics_changed(self, *_):
        arm_macos = (self.create_macos.get_active_id() or "15") == "27"
        accelerated = (self.create_graphics.get_active_id() or "reims-vgpu") == "reims-vgpu"
        if not accelerated:
            self.create_displays.set_active_id("1")
        self.create_gpu.set_sensitive(accelerated)
        self.create_displays.set_sensitive(accelerated and not arm_macos)

    def on_create_os_changed(self, *_):
        arm_macos = (self.create_macos.get_active_id() or "15") == "27"
        if arm_macos:
            self.create_intro.set_text(
                "Create an ARM64 macOS 27 VM from Apple's current restore image. On Intel or AMD x86-64, QEMU translates ARM instructions while it runs; it does not convert ARM system files into x86-64 binaries."
            )
            self.create_os_note.set_text(
                "macOS 27 is ARM64. On Intel or AMD x86-64, Reims uses QEMU to translate ARM instructions while the VM runs; it does not convert macOS files into x86-64 binaries. CPU-heavy work can be slow even with accelerated graphics. This mode uses Reims vGPU and one display."
            )
            self.create_graphics.set_active_id("reims-vgpu")
            self.create_displays.set_active_id("1")
            self.create_resolution.set_active_id("1920x1080")
            self.create_start_after.set_active(False)
            self.create_advanced.set_label("Advanced options (not available for macOS 27 ARM VMs)")
            self.create_advanced.set_sensitive(False)
        else:
            self.create_intro.set_text(
                "Answer the basic setup questions, or open Advanced options for display and device settings. Reims downloads Apple's macOS recovery image and creates the VM in your Reims VM folder."
            )
            self.create_os_note.set_text("")
            self.create_advanced.set_label("Advanced options")
            self.create_advanced.set_sensitive(True)
        self.on_create_graphics_changed()

    def on_create_vm(self, *_):
        if self.create_in_progress:
            return
        name = self.create_name.get_text().strip()
        if not name:
            self.status.set_text("Enter a name for the new VM.")
            self.create_name.grab_focus()
            return
        payload = {
            "name": name,
            "macos": self.create_macos.get_active_id() or "15",
            "cpus": self.create_cpus.get_active_id() or "4",
            "memory": self.create_memory.get_active_id() or "8",
            "disk_size": self.create_disk.get_active_id() or "128",
            "storage_dir": self.create_storage_dir.get_text().strip(),
            "gpu": self.create_gpu.get_active_id() or "auto",
            "graphics": self.create_graphics.get_active_id() or "reims-vgpu",
            "resolution": self.create_resolution.get_active_id() or "host",
            "refresh": self.create_refresh.get_active_id() or "auto",
            "displays": self.create_displays.get_active_id() or "1",
            "borderless": self.create_borderless.get_active(),
            "audio": self.create_audio.get_active(),
            "network": self.create_network.get_active(),
            "logs": self.create_logs.get_active(),
            "start_after": self.create_start_after.get_active(),
        }
        self.create_in_progress = True
        self.create_button.set_sensitive(False)
        for control in self.create_controls:
            control.set_sensitive(False)
        self.create_progress.set_text("Downloading the macOS image and preparing the VM…")
        self.create_progress.set_fraction(0.0)
        self.create_pulse = GLib.timeout_add(120, self._pulse_create_progress)
        self.status.set_text("Creating VM. Keep Reims Manager open until it finishes.")

        def done(result, error):
            if getattr(self, "create_pulse", None):
                GLib.source_remove(self.create_pulse)
                self.create_pulse = None
            self.create_in_progress = False
            self.create_button.set_sensitive(True)
            for control in self.create_controls:
                control.set_sensitive(True)
            self.on_create_os_changed()
            if error:
                self.create_progress.set_text("Creation failed")
                self.create_progress.set_fraction(0.0)
                self.status.set_text(error)
            else:
                self.create_progress.set_text(f"Created {name}")
                self.create_progress.set_fraction(1.0)
                self.status_after_refresh = result
                self.refresh_vms()
                self.stack.set_visible_child_name("overview")
            return False

        self.background(lambda: backend.create_vm(payload), done, set_status=False)

    def _pulse_create_progress(self):
        if not self.create_in_progress:
            return False
        self.create_progress.pulse()
        return True

    def confirm_delete_vm(self, *_):
        name = self.selected_vm()
        if not name:
            return
        row = next((item for item in self.vm_rows if item["name"] == name), None)
        if not row or row.get("state") not in ("stopped", "broken"):
            self.status.set_text("Only a stopped or broken VM can be deleted.")
            return
        dialog = Gtk.Dialog(
            title="Delete VM and its files?",
            transient_for=self.window,
            flags=Gtk.DialogFlags.MODAL,
        )
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Delete VM and files", Gtk.ResponseType.ACCEPT)
        body = dialog.get_content_area()
        body.set_spacing(10)
        body.set_border_width(16)
        warning = Gtk.Label(
            label=(f"This permanently deletes '{name}' and its Reims VM directory, "
                   "including the macOS disk. This cannot be undone."),
            xalign=0,
        )
        warning.set_line_wrap(True)
        body.pack_start(warning, False, False, 0)
        body.pack_start(Gtk.Label(label=f"Type {name} to confirm:", xalign=0), False, False, 0)
        confirm_entry = Gtk.Entry()
        confirm_entry.set_activates_default(True)
        confirm_entry.set_width_chars(max(20, len(name)))
        body.pack_start(confirm_entry, False, False, 0)
        dialog.set_default_response(Gtk.ResponseType.ACCEPT)
        dialog.show_all()
        response = dialog.run()
        confirmed = response == Gtk.ResponseType.ACCEPT and confirm_entry.get_text().strip() == name
        dialog.destroy()
        if not confirmed:
            if response == Gtk.ResponseType.ACCEPT:
                self.status.set_text("VM was not deleted because the confirmation name did not match.")
            return
        self.delete_button.set_sensitive(False)
        self.status.set_text(f"Deleting {name} and its VM files…")

        def done(result, error):
            self.status_after_refresh = error or result
            self.refresh_vms()
            return False

        self.background(lambda: backend.delete_vm(name), done, set_status=False)

    def build_updates_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        page.set_border_width(18)
        heading = Gtk.Label()
        heading.set_markup("<big><b>Reims Manager updates</b></big>")
        heading.set_xalign(0)
        page.pack_start(heading, False, False, 0)

        explanation = Gtk.Label(
            label="Check GitHub over HTTPS for a newer Reims Manager release. Enabling automatic checks checks now and on app launch, at most once per day. Updates are never installed without your action. Showing releases in Linux distribution update managers requires signed package repositories; this release does not configure them.",
            xalign=0,
        )
        explanation.set_line_wrap(True)
        page.pack_start(explanation, False, False, 0)

        preference_row = Gtk.Box(spacing=12)
        preference_label = Gtk.Label(label="Automatically check for updates", xalign=0)
        preference_label.set_hexpand(True)
        preference_row.pack_start(preference_label, True, True, 0)
        self.auto_update_switch = Gtk.Switch()
        self.auto_update_switch.connect("notify::active", self.on_auto_update_changed)
        preference_row.pack_start(self.auto_update_switch, False, False, 0)
        page.pack_start(preference_row, False, False, 0)

        self.check_updates_button = Gtk.Button(label="Check for Updates")
        self.check_updates_button.set_halign(Gtk.Align.START)
        self.check_updates_button.connect("clicked", lambda *_: self.check_for_updates())
        page.pack_start(self.check_updates_button, False, False, 0)

        self.update_status = Gtk.Label(label=f"Installed version: {backend.APP_VERSION}", xalign=0)
        self.update_status.set_line_wrap(True)
        self.update_status.set_selectable(True)
        page.pack_start(self.update_status, False, False, 0)

        self.update_link = Gtk.LinkButton.new_with_label(
            "https://github.com/phuf2012/Reims-Manager/releases",
            "Open secure GitHub release download",
        )
        self.update_link.set_halign(Gtk.Align.START)
        self.update_link.set_no_show_all(True)
        self.update_link.set_visible(False)
        page.pack_start(self.update_link, False, False, 0)
        return page

    def load_update_preferences(self):
        def done(settings, error):
            if error:
                self.update_status.set_text(error)
                return False
            self.loading_update_preferences = True
            self.auto_update_switch.set_active(settings["auto_check"])
            self.loading_update_preferences = False
            if settings["last_checked"]:
                self.update_status.set_text(
                    f"Installed version: {backend.APP_VERSION}. Last checked: "
                    f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(settings['last_checked']))}."
                )
            if settings["auto_check"] and settings["check_due"]:
                self.check_for_updates()
            return False

        self.background(backend.update_settings_status, done, set_status=False)

    def on_auto_update_changed(self, switch, *_):
        if getattr(self, "loading_update_preferences", False):
            return
        enabled = switch.get_active()
        self.update_status.set_text("Saving update preference…")

        def done(settings, error):
            if error:
                self.update_status.set_text(error)
            else:
                self.update_status.set_text(
                    "Automatic update checks are on." if settings["auto_check"]
                    else "Automatic update checks are off."
                )
                if settings["auto_check"]:
                    self.check_for_updates()
            return False

        self.background(lambda: backend.save_update_settings(enabled), done, set_status=False)

    def check_for_updates(self):
        self.check_updates_button.set_sensitive(False)
        self.update_status.set_text("Checking GitHub releases…")
        self.update_link.set_visible(False)

        def done(result, error):
            self.check_updates_button.set_sensitive(True)
            if error:
                self.update_status.set_text(error)
                return False
            if result["update_available"]:
                self.update_status.set_text(
                    f"Update available: {result['release_name']} (version {result['latest_version']})."
                )
                self.update_link.set_uri(result["download_url"] or result["release_url"])
                self.update_link.set_label(
                    "Download .deb" if result["download_url"] else "Open release page"
                )
                self.update_link.set_visible(True)
            else:
                self.update_status.set_text(
                    f"You're up to date. Installed version: {result['current_version']}; "
                    f"latest release: {result['latest_version']}."
                )
            return False

        self.background(backend.check_for_updates, done, set_status=False)

    def build_overview_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        page.set_border_width(18)
        heading = Gtk.Label()
        heading.set_markup("<big><b>VM overview</b></big>")
        heading.set_xalign(0)
        page.pack_start(heading, False, False, 0)
        intro = Gtk.Label(
            label="Review the selected Reims virtual machine and its current hardware.",
            xalign=0,
        )
        intro.get_style_context().add_class("dim-label")
        page.pack_start(intro, False, False, 0)
        self.overview = Gtk.Label(xalign=0, yalign=0)
        self.overview.set_selectable(True)
        self.overview.set_line_wrap(True)
        summary = Gtk.Frame()
        summary.get_style_context().add_class("app-card")
        summary.set_shadow_type(Gtk.ShadowType.NONE)
        summary_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        summary_box.set_border_width(15)
        summary_box.pack_start(self.overview, False, False, 0)
        summary.add(summary_box)
        page.pack_start(summary, False, False, 0)
        self.arm_firstboot_frame = Gtk.Frame()
        self.arm_firstboot_frame.get_style_context().add_class("app-card")
        self.arm_firstboot_frame.set_shadow_type(Gtk.ShadowType.NONE)
        firstboot_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=9)
        firstboot_box.set_border_width(14)
        self.arm_firstboot_message = Gtk.Label(xalign=0)
        self.arm_firstboot_message.set_line_wrap(True)
        self.arm_firstboot_message.get_style_context().add_class("dim-label")
        firstboot_box.pack_start(self.arm_firstboot_message, False, False, 0)
        self.arm_firstboot_button = Gtk.Button(label="Finish first-boot setup")
        self.arm_firstboot_button.get_style_context().add_class("suggested-action")
        self.arm_firstboot_button.set_halign(Gtk.Align.START)
        self.arm_firstboot_button.connect("clicked", self.on_finish_firstboot)
        firstboot_box.pack_start(self.arm_firstboot_button, False, False, 0)
        self.arm_firstboot_frame.add(firstboot_box)
        self.arm_firstboot_frame.set_no_show_all(True)
        self.arm_firstboot_frame.hide()
        page.pack_start(self.arm_firstboot_frame, False, False, 0)
        guide = Gtk.LinkButton.new_with_label(
            "https://github.com/steelbrain/reims-vgpu",
            "Reims installation and setup guide",
        )
        guide.set_halign(Gtk.Align.START)
        page.pack_start(guide, False, False, 0)
        return page

    def build_settings_page(self):
        page = Gtk.ScrolledWindow()
        page.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        form.set_border_width(18)
        form.set_halign(Gtk.Align.FILL)
        page.add(form)
        hint = Gtk.Label(
            label="These changes apply the next time the VM starts. Stop the VM before saving.",
            xalign=0,
        )
        hint.set_line_wrap(True)
        form.pack_start(hint, False, False, 0)

        grid = Gtk.Grid(column_spacing=18, row_spacing=12)
        grid.set_halign(Gtk.Align.START)
        form.pack_start(grid, False, False, 0)
        self.settings_controls = []

        self.cpu_spin = Gtk.SpinButton.new_with_range(1, 4, 1)
        self.add_setting_row(grid, 0, "CPU cores", self.cpu_spin)

        self.memory_combo = Gtk.ComboBoxText()
        for value in ("4", "8", "12", "16"):
            self.memory_combo.append(value, f"{value} GB")
        self.add_setting_row(grid, 1, "Memory", self.memory_combo)

        self.gpu_combo = Gtk.ComboBoxText()
        self.gpu_combo.append("auto", "Auto select")
        self.add_setting_row(grid, 2, "Graphics device", self.gpu_combo)
        self.graphics_combo = Gtk.ComboBoxText()
        self.graphics_combo.append("reims-vgpu", "Reims vGPU (accelerated)")
        self.graphics_combo.append("vmware-svga", "VMware SVGA (compatibility, no acceleration)")
        self.add_setting_row(grid, 3, "Graphics backend", self.graphics_combo)

        self.resolution_combo = Gtk.ComboBoxText()
        for value, label in (
            ("host", "Host display"),
            ("1920x1080", "1920 × 1080"),
            ("1600x900", "1600 × 900"),
            ("1280x800", "1280 × 800"),
            ("1280x720", "1280 × 720"),
        ):
            self.resolution_combo.append(value, label)
        self.add_setting_row(grid, 4, "Resolution", self.resolution_combo)

        self.refresh_combo = Gtk.ComboBoxText()
        self.refresh_combo.append("host", "Host refresh rate")
        self.refresh_combo.append("60", "60 Hz")
        self.refresh_combo.append("120", "120 Hz")
        self.add_setting_row(grid, 5, "Refresh rate", self.refresh_combo)

        self.borderless_switch = Gtk.Switch()
        self.add_setting_row(grid, 6, "Borderless window", self.borderless_switch)
        self.audio_switch = Gtk.Switch()
        self.add_setting_row(grid, 7, "Audio", self.audio_switch)
        self.network_switch = Gtk.Switch()
        self.add_setting_row(grid, 8, "Network", self.network_switch)
        self.logs_switch = Gtk.Switch()
        self.add_setting_row(grid, 9, "Diagnostic logs", self.logs_switch)
        self.display_count = Gtk.ComboBoxText()
        for value in ("1", "2", "3", "4"):
            self.display_count.append(value, value)
        self.add_setting_row(grid, 10, "Displays", self.display_count)
        self.disk_controller = Gtk.ComboBoxText()
        self.disk_controller.append("keep", "Keep current setting")
        for value in ("ahci", "nvme", "virtio"):
            self.disk_controller.append(value, value.upper())
        self.add_setting_row(grid, 11, "Disk controller", self.disk_controller)
        self.stop_timeout = Gtk.SpinButton.new_with_range(0, 86400, 1)
        self.add_setting_row(grid, 13, "Shutdown timeout (seconds)", self.stop_timeout)
        self.audio_backend = Gtk.ComboBoxText()
        self.audio_backend.append("", "Keep current setting")
        for value in ("auto", "pipewire", "pa", "alsa", "none"):
            self.audio_backend.append(value, value)
        self.add_setting_row(grid, 14, "Audio backend", self.audio_backend)
        self.wireless = Gtk.Switch()
        self.add_setting_row(grid, 15, "Host wireless sharing", self.wireless)
        self.ssh_port = Gtk.Entry()
        self.ssh_port.set_placeholder_text("Leave blank to keep current")
        self.add_setting_row(grid, 16, "SSH port (0 disables)", self.ssh_port)

        self.save_settings_button = Gtk.Button(label="Save settings")
        self.save_settings_button.set_halign(Gtk.Align.START)
        self.save_settings_button.connect("clicked", self.save_settings)
        form.pack_start(self.save_settings_button, False, False, 0)
        self.settings_controls.append(self.save_settings_button)
        self.set_settings_sensitive(False)
        return page

    def build_shared_folder_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        page.set_border_width(18)
        heading = Gtk.Label()
        heading.set_markup("<big><b>Share a Linux folder with macOS</b></big>")
        heading.set_xalign(0)
        page.pack_start(heading, False, False, 0)

        explanation = Gtk.Label(
            label="Choose a folder on this host. Reims Link can browse and transfer it inside macOS. When Samba is installed, Reims Link can also open the SMB share in Finder. Stop the VM before changing the folder.",
            xalign=0,
        )
        explanation.set_line_wrap(True)
        page.pack_start(explanation, False, False, 0)

        self.share_path_label = Gtk.Label(label="No folder selected", xalign=0)
        self.share_path_label.set_selectable(True)
        page.pack_start(self.share_path_label, False, False, 0)

        self.share_status_label = Gtk.Label(xalign=0)
        self.share_status_label.set_line_wrap(True)
        page.pack_start(self.share_status_label, False, False, 0)

        actions = Gtk.Box(spacing=8)
        self.share_choose_button = Gtk.Button(label="Choose folder…")
        self.share_choose_button.connect("clicked", self.choose_shared_folder)
        actions.pack_start(self.share_choose_button, False, False, 0)
        self.share_remove_button = Gtk.Button(label="Remove share")
        self.share_remove_button.connect("clicked", lambda *_: self.set_shared_folder(""))
        actions.pack_start(self.share_remove_button, False, False, 0)
        page.pack_start(actions, False, False, 0)
        self.extra_share_button = Gtk.Button(label="Additional folders…")
        self.extra_share_button.connect("clicked", self.manage_extra_shares)
        actions.pack_start(self.extra_share_button, False, False, 0)
        self.share_controls = [self.share_choose_button, self.share_remove_button, self.extra_share_button]
        for control in self.share_controls:
            control.set_sensitive(False)

        self.share_connect_label = Gtk.Label(
            label="Open Reims Link inside macOS to browse or transfer files. If the host has Samba, its Open in Finder button mounts the share in Finder.",
            xalign=0,
        )
        self.share_connect_label.set_line_wrap(True)
        page.pack_start(self.share_connect_label, False, False, 0)

        companion_info = Gtk.Label(
            label="Reims Link for macOS provides in-VM USB controls and file transfer, so you can work without switching out of a full-screen VM.",
            xalign=0,
        )
        companion_info.set_line_wrap(True)
        page.pack_start(companion_info, False, False, 0)
        companion_link = Gtk.LinkButton.new_with_label(
            "https://github.com/PKMan342/Reims-Manager/releases/tag/1.0.3-4",
            "Reims Link DMG and setup instructions",
        )
        companion_link.set_halign(Gtk.Align.START)
        page.pack_start(companion_link, False, False, 0)
        return page

    def build_packages_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        page.set_border_width(14)
        title = Gtk.Label(label="Packages", xalign=0)
        title.get_style_context().add_class("page-title")
        page.pack_start(title, False, False, 0)
        intro = Gtk.Label(label="See which Linux packages Reims Manager needs and which ones add optional features. This page only checks status; it never installs or removes packages.", xalign=0)
        intro.set_line_wrap(True)
        page.pack_start(intro, False, False, 0)
        self.packages_status_label = Gtk.Label(label="Checking package status…", xalign=0)
        self.packages_status_label.set_selectable(True)
        self.packages_status_label.set_line_wrap(True)
        page.pack_start(self.packages_status_label, False, False, 0)
        refresh = Gtk.Button(label="Refresh package status")
        refresh.set_halign(Gtk.Align.START)
        refresh.connect("clicked", lambda *_: self.refresh_packages())
        page.pack_start(refresh, False, False, 0)
        command = Gtk.Label(label="Optional Samba install command: sudo apt install samba", xalign=0)
        command.set_selectable(True)
        page.pack_start(command, False, False, 0)
        self.refresh_packages()
        return page

    def refresh_packages(self):
        if not hasattr(self, "packages_status_label"):
            return
        try:
            status = backend.packages_status()
            lines = ["Required for Reims Manager:"] + [f"{'✓' if item['installed'] else 'Missing'}  {item['name']}" for item in status["required"]]
            lines += ["", "Reims tools:"] + [f"{'✓' if item['installed'] else 'Missing'}  {item['name']} — {item['description']}" for item in status["tools"]]
            lines += ["", "Optional packages:"] + [f"{'✓ Installed' if item['installed'] else 'Not installed'}  {item['name']} — {item['description']}" for item in status["optional"]]
            self.packages_status_label.set_text("\n".join(lines))
        except Exception as exc:
            self.packages_status_label.set_text(f"Could not read package status: {exc}")

    def manage_extra_shares(self, *_):
        name = self.selected_vm()
        if not name:
            return
        action = self.tool_prompt("Additional folders", "Enter list, add or remove")
        if action == "list":
            self.status.set_text(str(backend.share_locations(name)))
            return
        if action not in ("add", "remove"):
            return
        label = self.tool_prompt("Additional folders", "Folder label")
        if not label:
            return
        path = None
        if action == "add":
            dialog = Gtk.FileChooserDialog(title="Choose shared folder", parent=self.window,
                action=Gtk.FileChooserAction.SELECT_FOLDER,
                buttons=("Cancel", Gtk.ResponseType.CANCEL, "Choose", Gtk.ResponseType.OK))
            path = dialog.get_filename() if dialog.run() == Gtk.ResponseType.OK else None
            dialog.destroy()
            if not path:
                return
        self.background(lambda: backend.set_extra_share(name, label, path),
            lambda result, error: self.status.set_text(error or result or "Done.") or False)

    def choose_shared_folder(self, *_):
        dialog = Gtk.FileChooserDialog(
            title="Choose a folder to share with macOS",
            parent=self.window,
            action=Gtk.FileChooserAction.SELECT_FOLDER,
            buttons=(Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL, "Share folder", Gtk.ResponseType.OK),
        )
        try:
            if dialog.run() == Gtk.ResponseType.OK:
                self.set_shared_folder(dialog.get_filename())
        finally:
            dialog.destroy()

    def set_shared_folder(self, path):
        name = self.selected_vm()
        if not name:
            return

        for control in self.share_controls:
            control.set_sensitive(False)
        self.share_status_label.set_text("Saving shared-folder settings…")

        def done(result, error):
            self.share_status_label.set_text(error or result or "Shared-folder settings saved.")
            self.status_after_refresh = error or result or "Shared folder settings saved."
            self.refresh_vms()
            return False

        self.background(
            lambda: backend.configure_shared_folder(name, path),
            done,
            status="Saving shared folder…",
        )

    def show_shared_folder(self, details):
        try:
            name = self.selected_vm()
            summary = backend.shared_folder_status(name) if name else {"path": "", "message": "Select a VM first."}
        except backend.ManagerError as exc:
            self.share_path_label.set_text("Could not read the saved share setting.")
            self.share_status_label.set_text(str(exc))
            return
        self.share_path_label.set_text(summary["path"] or "No folder selected")
        self.share_status_label.set_text(summary["message"])

    def add_setting_row(self, grid, row, title, control):
        label = Gtk.Label(label=title, xalign=0)
        label.set_hexpand(True)
        grid.attach(label, 0, row, 1, 1)
        grid.attach(control, 1, row, 1, 1)
        self.settings_controls.append(control)

    def set_settings_sensitive(self, sensitive):
        for widget in self.settings_controls:
            widget.set_sensitive(sensitive)

    def build_usb_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        page.set_border_width(14)
        hint = Gtk.Label(
            label="Select a device, then choose Connect to VM. Choose Return to Linux when you are done. Mounted USB drives are safely unmounted from Linux while connecting. Linux cannot use a device while it is connected to the VM. Do not pass through the keyboard or mouse you use to control this computer.",
            xalign=0,
        )
        hint.set_line_wrap(True)
        page.pack_start(hint, False, False, 0)

        self.usb_store = Gtk.ListStore(str, str, str, str, str, bool, bool, str)
        self.usb_view = Gtk.TreeView(model=self.usb_store)
        for title, col in (("Device", 0), ("USB location", 7), ("Status", 3)):
            renderer = Gtk.CellRendererText()
            self.usb_view.append_column(Gtk.TreeViewColumn(title, renderer, text=col))
        self.usb_view.get_selection().connect("changed", self.on_usb_selection)
        scroll = Gtk.ScrolledWindow()
        scroll.set_vexpand(True)
        scroll.add(self.usb_view)
        page.pack_start(scroll, True, True, 0)

        toolbar = Gtk.Box(spacing=8)
        page.pack_start(toolbar, False, False, 0)
        self.usb_capacity_label = Gtk.Label(
            label="Physical device slots: 0 / 4 · virtual keyboard and mouse excluded", xalign=0
        )
        page.pack_start(self.usb_capacity_label, False, False, 0)
        scan = Gtk.Button(label="Scan now")
        scan.connect("clicked", lambda *_: self.refresh_usb())
        toolbar.pack_start(scan, False, False, 0)
        self.usb_scan_button = scan
        self.usb_action_button = Gtk.Button(label="Connect to VM")
        self.usb_action_button.set_sensitive(False)
        self.usb_action_button.connect("clicked", self.on_usb_action)
        toolbar.pack_start(self.usb_action_button, False, False, 0)
        self.usb_device_hint = Gtk.Label(
            label="For iPhone or iPad: unlock it before connecting. If macOS asks, tap Trust and enter the passcode.",
            xalign=0,
        )
        self.usb_device_hint.set_line_wrap(True)
        page.pack_start(self.usb_device_hint, False, False, 0)
        troubleshooting = Gtk.Expander(label="USB troubleshooting")
        advanced = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        diag = Gtk.Button(label="Check guest USB bus")
        diag.set_halign(Gtk.Align.START)
        diag.connect("clicked", lambda *_: self.refresh_diagnostics())
        advanced.pack_start(diag, False, False, 0)
        hint = Gtk.Label(
            label="If connected here but missing in macOS, check System Settings → General → About → System Report → USB. For drives, check Disk Utility → View → Show All Devices. Do not erase a disk unless you intend to wipe it.",
            xalign=0,
        )
        hint.set_line_wrap(True)
        advanced.pack_start(hint, False, False, 0)
        self.diagnostics = self.text_panel()
        advanced.pack_start(self.diagnostics[0], True, True, 0)
        troubleshooting.add(advanced)
        page.pack_start(troubleshooting, True, True, 0)
        return page

    def build_management_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        page.set_border_width(14)
        label = Gtk.Label(label="Snapshots and monitoring", xalign=0)
        page.pack_start(label, False, False, 0)
        self.tool_output = self.text_panel()
        page.pack_start(self.tool_output[0], True, True, 0)
        actions = Gtk.FlowBox()
        actions.set_selection_mode(Gtk.SelectionMode.NONE)
        actions.set_max_children_per_line(6)
        actions.set_column_spacing(6)
        actions.set_row_spacing(6)
        page.pack_start(actions, False, False, 0)
        for title, action in (("Snapshots", "list"), ("Take snapshot…", "take"),
                              ("Restore…", "restore"), ("Delete…", "delete"),
                              ("Monitor", "monitor"), ("Export report…", "report")):
            button = Gtk.Button(label=title)
            button.connect("clicked", lambda _, a=action: self.vm_tool(a))
            actions.add(button)
        backup_bar = Gtk.FlowBox()
        backup_bar.set_selection_mode(Gtk.SelectionMode.NONE)
        backup_bar.set_max_children_per_line(6)
        backup_bar.set_column_spacing(6)
        page.pack_start(backup_bar, False, False, 0)
        for label, action in (("Back up VM…", "backup"), ("Restore backup to folder…", "recover"), ("Clone VM…", "clone")):
            button = Gtk.Button(label=label)
            button.connect("clicked", lambda _, a=action: self.vm_tool(a))
            backup_bar.add(button)
        network = Gtk.Button(label="Network port forwards…")
        network.connect("clicked", lambda *_: self.edit_forwards())
        backup_bar.add(network)
        self.live_monitor = Gtk.ToggleButton(label="Live monitoring")
        self.live_monitor.connect("toggled", self.toggle_live_monitor)
        backup_bar.add(self.live_monitor)
        for label, action in (("History", "history"), ("Schedules…", "schedule"),
                              ("Dashboard", "dashboard"), ("USB history", "usb-history"),
                              ("Display profiles…", "display-profile"), ("Display layout…", "layout"),
                              ("Network details", "network-details"), ("Recovery help", "recovery"),
                              ("Installers", "library"), ("USB profile…", "usb-profile"), ("Host benchmark", "benchmark"),
                              ("Import backup…", "import"), ("Resource alerts…", "alerts")):
            button = Gtk.Button(label=label)
            button.connect("clicked", lambda _, a=action: self.vm_tool(a))
            backup_bar.add(button)
        self.tool_sample = None
        self.monitor_timer = None
        self.monitor_pending = False
        return page

    def toggle_live_monitor(self, button):
        if button.get_active():
            self.monitor_tick()
            self.monitor_timer = GLib.timeout_add_seconds(5, self.monitor_tick)
        elif self.monitor_timer:
            GLib.source_remove(self.monitor_timer)
            self.monitor_timer = None

    def monitor_tick(self):
        if not self.live_monitor.get_active():
            return False
        if self.stack.get_visible_child_name() != "management" or self.monitor_pending:
            return True
        name = self.selected_vm()
        if not name:
            return True
        self.monitor_pending = True
        previous = self.tool_sample
        def finished(result, error):
            self.monitor_pending = False
            if self.selected_vm() == name:
                if error:
                    self.set_text(self.tool_output, error)
                else:
                    sample, self.tool_sample = result
                    self.set_text(self.tool_output, __import__("json").dumps(sample, indent=2))
            return False
        self.background(lambda: backend.vm_monitor(name, previous), finished, set_status=False)
        return True

    def edit_forwards(self):
        name = self.selected_vm()
        if not name:
            self.status.set_text("Select a VM first.")
            return
        dialog = Gtk.MessageDialog(transient_for=self.window, modal=True, message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.OK_CANCEL, text="Replace all port forwards for this stopped VM?")
        dialog.format_secondary_text("Existing forwards will be replaced. Enter rules as tcp 2222 22, one per line. Leave empty to clear. New rules bind to localhost only.")
        entry = Gtk.TextView()
        entry.set_size_request(300, 100)
        dialog.get_content_area().pack_start(entry, False, False, 8)
        dialog.show_all()
        response = dialog.run()
        buf = entry.get_buffer()
        value = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
        dialog.destroy()
        if response == Gtk.ResponseType.OK:
            rules = [line.split() for line in value.splitlines() if line.strip()]
            self.background(lambda: backend.set_port_forwards(name, rules),
                lambda result, error: self.set_text(self.tool_output, error or result or "Network updated.") or False)

    def tool_prompt(self, title, prompt):
        dialog = Gtk.Dialog(title=title, transient_for=self.window, modal=True)
        dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Continue", Gtk.ResponseType.OK)
        entry = Gtk.Entry()
        entry.set_placeholder_text(prompt)
        dialog.get_content_area().pack_start(entry, False, False, 12)
        dialog.show_all()
        response = dialog.run()
        value = entry.get_text().strip() if response == Gtk.ResponseType.OK else None
        dialog.destroy()
        return value

    def vm_tool(self, action):
        if action == "alerts":
            dialog = Gtk.MessageDialog(transient_for=self.window, modal=True, message_type=Gtk.MessageType.INFO,
                buttons=Gtk.ButtonsType.OK_CANCEL, text="Enable host resource alerts?")
            response = dialog.run()
            dialog.destroy()
            if response == Gtk.ResponseType.OK:
                management.save_alerts(backend.CONFIG_DIR, True)
            else:
                management.save_alerts(backend.CONFIG_DIR, False)
            self.set_text(self.tool_output, "Resource alerts updated. Thresholds are 90%.")
            return
        if action == "import":
            dialog = Gtk.FileChooserDialog(title="Choose Reims backup", parent=self.window,
                action=Gtk.FileChooserAction.OPEN, buttons=("Cancel", Gtk.ResponseType.CANCEL, "Choose", Gtk.ResponseType.OK))
            archive = dialog.get_filename() if dialog.run() == Gtk.ResponseType.OK else None
            dialog.destroy()
            if not archive:
                return
            name = self.tool_prompt("Import VM", "New VM name")
            if not name:
                return
            dialog = Gtk.FileChooserDialog(title="Choose VM storage", parent=self.window,
                action=Gtk.FileChooserAction.SELECT_FOLDER, buttons=("Cancel", Gtk.ResponseType.CANCEL, "Choose", Gtk.ResponseType.OK))
            folder = dialog.get_filename() if dialog.run() == Gtk.ResponseType.OK else None
            dialog.destroy()
            if folder:
                self.background(lambda: backend.import_backup(archive, name, folder),
                    lambda result, error: self.set_text(self.tool_output, error or result or "Imported.") or False,
                    "Importing VM…")
            return
        if action == "benchmark":
            self.background(backend.benchmark_host, lambda result, error:
                self.set_text(self.tool_output, error or __import__("json").dumps(result, indent=2)) or False)
            return
        if action == "library":
            self.background(backend.installation_library, lambda result, error:
                self.set_text(self.tool_output, error or result) or False)
            return
        if action in ("network-details", "recovery", "layout", "usb-profile"):
            name = self.selected_vm()
            if not name:
                return
            if action == "layout":
                dialog = Gtk.Dialog(title="Display layout", transient_for=self.window, modal=True)
                dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Apply", Gtk.ResponseType.OK)
                area = dialog.get_content_area()
                area.pack_start(Gtk.Label(label="Arrange up to four displays in left-to-right order."), False, False, 8)
                grid = Gtk.Grid(column_spacing=8, row_spacing=8)
                area.pack_start(grid, False, False, 8)
                count = Gtk.ComboBoxText()
                for n in range(1, 5):
                    count.append(str(n), str(n))
                count.set_active_id("1")
                grid.attach(Gtk.Label(label="Displays"), 0, 0, 1, 1)
                grid.attach(count, 1, 0, 1, 1)
                entries = []
                for n in range(4):
                    entry = Gtk.Entry()
                    entry.set_text("1920x1080")
                    entry.set_sensitive(n == 0)
                    grid.attach(Gtk.Label(label=f"Display {n+1}"), 0, n+1, 1, 1)
                    grid.attach(entry, 1, n+1, 1, 1)
                    entries.append(entry)
                count.connect("changed", lambda c: [e.set_sensitive(i < int(c.get_active_id())) for i, e in enumerate(entries)])
                refresh = Gtk.Entry()
                refresh.set_text("auto")
                grid.attach(Gtk.Label(label="Refresh Hz"), 0, 5, 1, 1)
                grid.attach(refresh, 1, 5, 1, 1)
                borderless = Gtk.CheckButton(label="Borderless windows")
                borderless.set_active(True)
                area.pack_start(borderless, False, False, 8)
                dialog.show_all()
                accepted = dialog.run() == Gtk.ResponseType.OK
                values = [e.get_text().strip() for e in entries[:int(count.get_active_id())]]
                rate, full = refresh.get_text().strip(), borderless.get_active()
                dialog.destroy()
                if not accepted:
                    return
                work = lambda: backend.display_layout(name, values, rate, full)
            elif action == "usb-profile":
                key = self.tool_prompt("USB profile", "Vendor:product from USB history")
                if not key or ":" not in key:
                    return
                dialog = Gtk.MessageDialog(transient_for=self.window, modal=True, message_type=Gtk.MessageType.WARNING,
                    buttons=Gtk.ButtonsType.OK_CANCEL, text="Automatically connect this USB device to the VM?")
                response = dialog.run()
                dialog.destroy()
                def work():
                    management.save_usb_profile(backend.CONFIG_DIR, name, *key.split(":", 1),
                                                enabled=response == Gtk.ResponseType.OK)
                    return "USB profile updated."
            elif action == "network-details":
                work = lambda: backend.network_test(name)
            else:
                work = lambda: backend.recovery_assistance(name)
            self.background(work, lambda result, error: self.set_text(self.tool_output,
                error or (result if isinstance(result, str) else __import__("json").dumps(result, indent=2))) or False)
            return
        if action == "dashboard":
            self.background(backend.dashboard, lambda result, error: self.set_text(self.tool_output,
                error or backend.format_dashboard(result)) or False)
            return
        if action == "usb-history":
            self.set_text(self.tool_output, __import__("json").dumps(
                management.read_json(backend.CONFIG_DIR / "usb-history.json", {}), indent=2))
            return
        if action == "display-profile":
            name = self.selected_vm()
            if not name:
                return
            mode = self.tool_prompt("Display profiles", "Enter save or apply")
            profile = self.tool_prompt("Display profiles", "Profile name") if mode in ("save", "apply") else None
            if not profile:
                return
            values = None
            if mode == "save":
                resolution = self.tool_prompt("Display profile", "Resolution, e.g. 1920x1080 or host")
                if not resolution:
                    return
                values = {"resolution": resolution, "displays": 1, "borderless": True}
            self.background(lambda: backend.display_profile(name, profile, values),
                lambda result, error: self.set_text(self.tool_output, error or result or "Applied.") or False)
            return
        if action == "history":
            import json
            self.set_text(self.tool_output, json.dumps(management.read_json(backend.CONFIG_DIR / "events.json", [])[-50:], indent=2))
            return
        if action == "schedule":
            name = self.selected_vm()
            if not name:
                return
            operation = self.tool_prompt("Schedule VM", "start, stop, backup, restart-on-crash, list or remove")
            if operation == "list":
                self.set_text(self.tool_output, str(management.automation_rules(backend.CONFIG_DIR)))
                return
            if operation == "remove":
                rule_id = self.tool_prompt("Remove schedule", "Schedule ID")
                if rule_id:
                    try:
                        management.remove_rule(backend.CONFIG_DIR, rule_id)
                        self.set_text(self.tool_output, "Schedule removed.")
                    except OSError as exc:
                        self.set_text(self.tool_output, str(exc))
                return
            if operation not in ("start", "stop", "backup", "restart-on-crash"):
                return
            interval = self.tool_prompt("Schedule VM", "Repeat interval in minutes (15–10080)")
            if not interval:
                return
            try:
                destination = self.tool_prompt("Backup schedule", "Existing absolute backup folder") if operation == "backup" else None
                management.save_rule(backend.CONFIG_DIR, name, operation, int(interval), destination)
                self.set_text(self.tool_output, "Schedule enabled while Reims Manager is open.\n" +
                              str(management.automation_rules(backend.CONFIG_DIR)))
            except (ValueError, OSError) as exc:
                self.set_text(self.tool_output, exc)
            return
        if action == "clone":
            name = self.selected_vm()
            if not name:
                return
            new_name = self.tool_prompt("Clone VM", "New VM name")
            if not new_name:
                return
            dialog = Gtk.FileChooserDialog(title="Choose clone storage folder", parent=self.window,
                action=Gtk.FileChooserAction.SELECT_FOLDER,
                buttons=("Cancel", Gtk.ResponseType.CANCEL, "Choose", Gtk.ResponseType.OK))
            root = dialog.get_filename() if dialog.run() == Gtk.ResponseType.OK else None
            dialog.destroy()
            if root:
                self.background(lambda: backend.clone_vm(name, new_name, root),
                    lambda result, error: self.set_text(self.tool_output, error or result or "Clone created.") or False,
                    "Cloning VM…")
            return
        if action in ("backup", "recover"):
            name = self.selected_vm()
            if action == "backup" and not name:
                self.status.set_text("Select a VM first.")
                return
            chooser = Gtk.FileChooserDialog(title="Choose backup destination" if action == "backup" else "Choose backup",
                parent=self.window, action=Gtk.FileChooserAction.SAVE if action == "backup" else Gtk.FileChooserAction.OPEN,
                buttons=("Cancel", Gtk.ResponseType.CANCEL, "Choose", Gtk.ResponseType.OK))
            if action == "backup":
                chooser.set_current_name(name + ".reims-backup.zip")
            path = chooser.get_filename() if chooser.run() == Gtk.ResponseType.OK else None
            chooser.destroy()
            if not path:
                return
            if action == "recover":
                folder = self.tool_prompt("Restore backup", "New absolute destination folder")
                if not folder:
                    return
                work = lambda: management.restore_backup(path, folder)
            else:
                last = [0.0]
                def progress(done, total):
                    if time.monotonic() - last[0] > 0.5:
                        last[0] = time.monotonic()
                        GLib.idle_add(self.set_text, self.tool_output,
                            f"Backing up or verifying… {100 * done / max(total, 1):.0f}%")
                work = lambda: backend.backup_vm(name, path, progress)
            def finished(result, error):
                self.set_text(self.tool_output, error or ("Backup complete." if action == "backup" else
                    "Files restored to a new folder. This copy is not registered with Reims."))
                return False
            self.background(work, finished, "Copying and verifying VM files…")
            return
        name = self.selected_vm()
        if not name:
            self.status.set_text("Select a VM first.")
            return
        def done(result, error):
            if error:
                self.set_text(self.tool_output, error)
            elif action == "list":
                rows, raw = result
                self.set_text(self.tool_output, raw + "".join(
                    "\n" + r["name"] + ": " + r["description"] for r in rows if r["description"]))
            elif action == "monitor":
                sample, self.tool_sample = result
                self.set_text(self.tool_output, __import__("json").dumps(sample, indent=2))
            elif action == "report":
                import json
                dialog = Gtk.FileChooserDialog(title="Save diagnostic report", parent=self.window,
                    action=Gtk.FileChooserAction.SAVE,
                    buttons=("Cancel", Gtk.ResponseType.CANCEL, "Save", Gtk.ResponseType.OK))
                dialog.set_do_overwrite_confirmation(True)
                dialog.set_current_name(name + "-diagnostics.json")
                if dialog.run() == Gtk.ResponseType.OK:
                    try:
                        management.write_json(dialog.get_filename(), result)
                    except OSError as exc:
                        self.status.set_text(str(exc))
                dialog.destroy()
            else:
                self.set_text(self.tool_output, result)
            return False
        if action == "list":
            work = lambda: backend.snapshot_list(name)
        elif action == "monitor":
            previous = self.tool_sample
            work = lambda: backend.vm_monitor(name, previous)
        elif action == "report":
            work = lambda: backend.diagnostic_report(name)
        else:
            title = self.tool_prompt("Snapshot", "Snapshot name")
            if not title:
                return
            desc = ""
            if action == "take":
                desc = self.tool_prompt("Snapshot description", "Optional description") or ""
            else:
                dialog = Gtk.MessageDialog(transient_for=self.window, modal=True,
                    message_type=Gtk.MessageType.WARNING, buttons=Gtk.ButtonsType.OK_CANCEL,
                    text="Restore discards changes since this snapshot." if action == "restore"
                    else "Permanently delete this snapshot?")
                response = dialog.run()
                dialog.destroy()
                if response != Gtk.ResponseType.OK:
                    return
            work = lambda: backend.snapshot_action(name, action, title, desc)
        self.background(work, done)

    def build_logs_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        page.set_border_width(14)
        self.logs = self.text_panel()
        page.pack_start(self.logs[0], True, True, 0)
        refresh = Gtk.Button(label="Refresh logs")
        refresh.set_halign(Gtk.Align.START)
        refresh.connect("clicked", lambda *_: self.refresh_logs())
        page.pack_start(refresh, False, False, 0)
        return page

    @staticmethod
    def text_panel():
        view = Gtk.TextView()
        view.set_editable(False)
        view.set_cursor_visible(False)
        view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        scroll = Gtk.ScrolledWindow()
        scroll.set_min_content_height(130)
        scroll.add(view)
        return scroll, view.get_buffer()

    def selected_vm(self):
        return self.vm_select.get_active_id()

    def set_text(self, panel, value):
        panel[1].set_text(str(value))

    def background(self, work, done, status="Working…", set_status=True):
        if set_status:
            self.status.set_text(status)

        def task():
            try:
                result = work()
                GLib.idle_add(done, result, None)
            except Exception as exc:
                GLib.idle_add(done, None, str(exc))

        threading.Thread(target=task, daemon=True).start()

    def refresh_vms(self):
        previous = self.selected_vm()

        def done(rows, error):
            if error:
                self.status.set_text(error)
                self.vm_rows = []
                self.vm_select.remove_all()
                self.start_button.set_sensitive(False)
                self.stop_button.set_sensitive(False)
                self.delete_button.set_sensitive(False)
                self.arm_firstboot_frame.hide()
                self.set_settings_sensitive(False)
                for control in getattr(self, "share_controls", []):
                    control.set_sensitive(False)
                self.overview.set_text(
                    "Welcome to Reims Manager\n\n"
                    "Install Reims vGPU to create or manage macOS VMs. Open Create macOS VM to set one up.\n\n"
                    f"Setup check: {error}"
                )
                return

            self.vm_rows = rows
            self.vm_select.remove_all()
            for row in rows:
                self.vm_select.append(row["name"], row["name"])
            if rows:
                names = [row["name"] for row in rows]
                self.vm_select.set_active_id(previous if previous in names else names[0])
                if self.status_after_refresh:
                    self.status.set_text(self.status_after_refresh)
                    self.status_after_refresh = None
            else:
                self.status.set_text("No Reims VMs found. Use Create macOS VM to start a setup.")
                self.overview.set_text("No virtual machines found\n\nOpen Create macOS VM to set one up.")
                self.start_button.set_sensitive(False)
                self.stop_button.set_sensitive(False)
                self.delete_button.set_sensitive(False)
                self.arm_firstboot_frame.hide()
                self.set_settings_sensitive(False)
                for control in self.share_controls:
                    control.set_sensitive(False)

        self.background(backend.list_vms, done)

    def on_vm_changed(self, *_):
        name = self.selected_vm()
        row = next((item for item in self.vm_rows if item["name"] == name), None)
        if not row:
            return
        details = row.get("details", {})
        state = row.get("state", "unknown")
        self.tool_sample = None
        self.status.set_text(f"{name}  ·  {state.title()}")
        self.header.set_subtitle(f"{name} · {state.title()}")
        fields = (
            ("Status", state.title()),
            ("CPU cores", details.get("cpus", "Unknown")),
            ("Memory", details.get("memory", "Unknown")),
            ("Graphics", details.get("gpu", "Unknown")),
            ("Display", details.get("displays", "Unknown")),
            ("Audio", details.get("audio", "Unknown")),
            ("Network", details.get("network", "Unknown")),
        )
        self.overview.set_text("\n".join(f"{label}:  {value}" for label, value in fields))
        running = state == "running"
        stopped = state == "stopped"
        deletable = state in ("stopped", "broken") and row.get("pid") is None
        self.start_button.set_sensitive(stopped and not self.action_in_progress)
        self.stop_button.set_sensitive(running and not self.action_in_progress)
        self.delete_button.set_sensitive(deletable and not self.action_in_progress)
        firstboot = row.get("arm_firstboot", {})
        pending_firstboot = bool(firstboot.get("pending"))
        self.arm_firstboot_frame.set_visible(pending_firstboot)
        if pending_firstboot:
            self.arm_firstboot_message.set_text(
                "The first boot reached its APFS handoff. Reims needs to finish preparing macOS's Data volume before Setup Assistant can start."
                if firstboot.get("can_finish") else
                "Start this macOS 27 VM once. After it resets or shows the APFS boot-object error, stop it and finish this step here."
            )
        self.arm_firstboot_button.set_sensitive(
            bool(firstboot.get("can_finish")) and not self.action_in_progress
        )
        self.set_settings_sensitive(stopped and not self.action_in_progress)
        for control in self.share_controls:
            control.set_sensitive(stopped and not self.action_in_progress)
        self.show_shared_folder(details)
        self.refresh_usb()
        self.load_settings(name, details)

    def load_settings(self, name, details):
        self.display_count.set_active_id(str(self.as_number(details.get("display"), 1)) if str(self.as_number(details.get("display"), 1)) in ("1", "2", "3", "4") else "1")
        controller = re.search(r"\b(AHCI|NVMe|virtio)\b", details.get("disk", ""), re.IGNORECASE)
        self.disk_controller.set_active_id("keep")
        self.stop_timeout.set_value(self.as_number(details.get("stop timeout"), 90))
        self.audio_backend.set_active(0)
        self.wireless.set_active(details.get("wireless", "off").lower() in ("on", "true", "enabled"))
        self.ssh_port.set_text("")
        self.cpu_spin.set_value(self.as_number(details.get("cpus"), 4))
        memory = re.search(r"\d+", details.get("memory", ""))
        memory_id = memory.group(0) if memory else "16"
        self.memory_combo.set_active_id(memory_id if memory_id in ("4", "8", "12", "16") else "16")
        display = details.get("displays", "")
        resolution = re.search(r"(?:host|\d+x\d+)", display)
        resolution_id = resolution.group(0) if resolution else "host"
        self.resolution_combo.set_active_id(resolution_id if resolution_id in ("host", "1920x1080", "1600x900", "1280x800", "1280x720") else "host")
        refresh = re.search(r"(\d+)\s*Hz", display, re.IGNORECASE)
        refresh_id = refresh.group(1) if refresh else "host"
        self.refresh_combo.set_active_id(refresh_id if refresh_id in ("60", "120") else "host")
        self.borderless_switch.set_active("borderless" in display.lower())
        graphics = details.get("graphics", "reims-vgpu").lower()
        self.graphics_combo.set_active_id(
            "vmware-svga" if "vmware-svga" in graphics else "reims-vgpu"
        )
        self.audio_switch.set_active(details.get("audio", "off").lower() == "on")
        self.network_switch.set_active(details.get("network", "off").lower() not in ("off", "disabled", "none"))
        self.logs_switch.set_active(details.get("logs", "off").lower() == "on")

        def get_gpus():
            return backend.gpu_list()

        def done(gpus, error):
            if error or self.selected_vm() != name:
                return False
            self.gpu_rows = gpus
            self.gpu_combo.remove_all()
            self.gpu_combo.append("auto", "Auto select")
            active_id = "auto"
            current = details.get("gpu", "").lower()
            for gpu in gpus:
                number = str(gpu["number"])
                label = gpu["label"]
                self.gpu_combo.append(number, label)
                if current and current in label.lower():
                    active_id = number
            self.gpu_combo.set_active_id(active_id)
            return False

        self.background(get_gpus, done)

    @staticmethod
    def as_number(value, fallback):
        match = re.search(r"\d+", str(value or ""))
        return int(match.group(0)) if match else fallback

    def save_settings(self, *_):
        name = self.selected_vm()
        if not name:
            return
        self.set_settings_sensitive(False)
        self.status.set_text("Saving VM settings…")
        payload = {
            "cpus": self.cpu_spin.get_value_as_int(),
            "memory": self.memory_combo.get_active_id() or "16",
            "gpu": self.gpu_combo.get_active_id() or "auto",
            "graphics": self.graphics_combo.get_active_id() or "reims-vgpu",
            "resolution": self.resolution_combo.get_active_id() or "host",
            "refresh": self.refresh_combo.get_active_id() or "host",
            "borderless": self.borderless_switch.get_active(),
            "audio": self.audio_switch.get_active(),
            "network": self.network_switch.get_active(),
            "logs": self.logs_switch.get_active(),
            "displays": self.display_count.get_active_id() or "1",
            "disk_controller": self.disk_controller.get_active_id() or "keep",
            "stop_timeout": self.stop_timeout.get_value_as_int(),
            "audio_backend": self.audio_backend.get_active_id() or "",
            "wireless": self.wireless.get_active(),
        }
        if self.ssh_port.get_text().strip():
            try:
                payload["ssh_port"] = int(self.ssh_port.get_text().strip())
            except ValueError:
                self.status.set_text("Enter a numeric SSH port between 0 and 65535.")
                self.set_settings_sensitive(True)
                return

        def done(result, error):
            self.status_after_refresh = error or result or "Settings saved. They apply the next time the VM starts."
            self.refresh_vms()
            return False

        self.background(lambda: backend.apply_settings(name, payload), done)

    def run_action(self, action):
        name = self.selected_vm()
        if not name or self.action_in_progress:
            return
        self.action_in_progress = True
        self.vm_select.set_sensitive(False)
        self.refresh_button.set_sensitive(False)
        self.start_button.set_sensitive(False)
        self.stop_button.set_sensitive(False)
        self.delete_button.set_sensitive(False)
        self.set_settings_sensitive(False)
        verb = "Starting" if action == "start" else "Stopping"
        self.background(
            lambda: backend.do_action(name, action),
            lambda result, error: self.action_done(result, error),
            status=f"{verb} {name}…",
        )

    def action_done(self, result, error):
        self.action_in_progress = False
        self.vm_select.set_sensitive(True)
        self.refresh_button.set_sensitive(True)
        self.status_after_refresh = error or result or "Done"
        self.refresh_vms()
        return False

    def on_finish_firstboot(self, *_):
        name = self.selected_vm()
        if not name or self.action_in_progress:
            return
        self.action_in_progress = True
        self.vm_select.set_sensitive(False)
        self.refresh_button.set_sensitive(False)
        self.arm_firstboot_button.set_sensitive(False)

        def done(result, error):
            self.action_in_progress = False
            self.vm_select.set_sensitive(True)
            self.refresh_button.set_sensitive(True)
            self.status_after_refresh = error or result or "First-boot setup finished. Start the VM again."
            self.refresh_vms()
            return False

        self.background(
            lambda: backend.finish_arm_firstboot(name),
            done,
            status="Finishing macOS 27 first-boot setup…",
        )

    def refresh_usb(self):
        name = self.selected_vm()
        if not name or self.usb_scan_in_progress:
            return
        self.usb_scan_in_progress = True
        self.usb_scan_button.set_sensitive(False)

        def done(rows, error):
            self.usb_scan_in_progress = False
            self.usb_scan_button.set_sensitive(True)
            self.usb_store.clear()
            if error:
                self.usb_store.append([error, "", "", "", "", False, False, ""])
                return
            rows, capacity = rows
            self.usb_capacity_label.set_text(
                f"Physical device slots: {capacity['used']} / {capacity['limit']} · "
                "virtual keyboard and mouse excluded"
            )
            for device in rows:
                description = device["description"].lower()
                if device["vendor"] == "1d6b" or "keyboard" in description or "mouse" in description:
                    continue
                state = (
                    "Connected to VM" if device.get("attached_to_running_vm") and device.get("available_on_host", True)
                    else "In use by VM" if device.get("attached_to_running_vm")
                    else "Returned to Linux" if device.get("attached")
                    else "Already connected" if device.get("already_represented")
                    else "In use by another app" if not device.get("available_on_host", True)
                    else "Available in Linux"
                )
                self.usb_store.append([
                    f"{device.get('device_type', 'USB device')}: {device['description']}"
                    if device.get("vendor") == "05ac" else device["description"],
                    "",
                    device.get("connection_hint", ""),
                    state,
                    device["id"],
                    bool(device.get("attached")),
                    bool(device.get("already_represented")),
                    (f"Port {device['host_port']} · " if device.get("host_port") else "")
                    + f"USB {int(device['bus']):03d}:{int(device['address']):03d}",
                ])

        self.background(lambda: (backend.list_usb_devices(name), backend.usb_capacity(name)), done)

    def on_usb_selection(self, selection):
        model, itr = selection.get_selected()
        if self.usb_action_in_progress:
            self.usb_action_button.set_sensitive(False)
            return
        running = any(row["name"] == self.selected_vm() and row["state"] == "running" for row in self.vm_rows)
        available = bool(itr) and not model[itr][6] and (model[itr][5] or running)
        self.usb_action_button.set_sensitive(available and not self.usb_action_in_progress)
        self.usb_device_hint.set_text(model[itr][2] if itr and model[itr][2] else
            "For iPhone or iPad: unlock it before connecting. If macOS asks, tap Trust and enter the passcode.")
        if itr:
            self.usb_action_button.set_label("Return to Linux" if model[itr][5] else "Connect to VM")

    def on_usb_action(self, *_):
        if self.usb_action_in_progress:
            return
        model, itr = self.usb_view.get_selection().get_selected()
        if not itr:
            return
        name = self.selected_vm()
        usb_id = model[itr][4]
        if not usb_id:
            self.status.set_text("Rescan USB devices and select a device again.")
            return
        action = "detach" if model[itr][5] else "attach"
        self.usb_action_in_progress = True
        self.usb_action_button.set_sensitive(False)
        self.usb_scan_button.set_sensitive(False)
        self.usb_action_button.set_label("Returning…" if action == "detach" else "Connecting…")
        self.background(
            lambda: backend.usb_action(name, action, usb_id),
            lambda result, error: self.usb_done(result, error),
        )

    def usb_done(self, result, error):
        self.usb_action_in_progress = False
        self.status.set_text(error or result or "Done")
        self.refresh_usb()
        self.refresh_diagnostics()
        return False

    def refresh_diagnostics(self):
        name = self.selected_vm()
        if name:
            self.background(lambda: backend.usb_diagnostics(name), self.diagnostics_done)

    def diagnostics_done(self, result, error):
        value = error or f"Passthrough controller: {result.get('hotplug_bus') or 'not found'}\n\nGuest USB:\n{result['guest_usb']}\n\nQEMU devices:\n{result['passthrough_devices']}"
        self.set_text(self.diagnostics, value)
        return False

    def refresh_logs(self):
        name = self.selected_vm()
        if name:
            self.background(
                lambda: backend.run_reims("logs", name, "-n", "100"),
                lambda result, error: self.logs_done(result, error),
            )

    def logs_done(self, result, error):
        self.set_text(self.logs, error or result)
        return False


if __name__ == "__main__":
    try:
        backend.require_supported_host()
    except backend.ManagerError as exc:
        dialog = Gtk.MessageDialog(message_type=Gtk.MessageType.ERROR, buttons=Gtk.ButtonsType.CLOSE, text=str(exc))
        dialog.run()
        dialog.destroy()
        raise SystemExit(1)
    ReimsManager().run(sys.argv)
