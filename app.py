#!/usr/bin/env python3
"""A small local desktop-style manager for Reims vGPU VMs.

Uses only Python's standard library and the installed reims-ctl / QEMU tools.
The HTTP server binds to loopback and requires a per-run random URL token.
"""

from __future__ import annotations

import json
import os
import platform
import re
import secrets
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
import management
import base64
import tempfile
import urllib.error
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse


APP_DIR = Path(__file__).resolve().parent
WEB_DIR = APP_DIR / "web"
HOME = Path.home()
WINDOWS_HOST = platform.system() == "Windows"
CONFIG_DIR = (
    Path(os.environ.get("APPDATA", str(HOME / "AppData" / "Roaming"))) / "ReimsManager"
    if WINDOWS_HOST else HOME / ".config" / "reims-manager"
)
USB_STATE_FILE = CONFIG_DIR / "usb-devices.json"
USB_HOST_STATE_FILE = CONFIG_DIR / "usb-host-state.json"
UPDATE_SETTINGS_FILE = CONFIG_DIR / "update-settings.json"
SHARED_FOLDERS_FILE = CONFIG_DIR / "shared-folders.json"
REIMS = shutil.which("reims-ctl") or str(HOME / ".cargo" / "bin" / ("reims-ctl.exe" if WINDOWS_HOST else "reims-ctl"))
APP_VERSION = "2.0.0-2"
APP_PRERELEASE = True
APP_PACKAGE_FORMAT = "zip" if WINDOWS_HOST else "deb"
GITHUB_RELEASES_URL = "https://api.github.com/repos/PKMan342/Reims-Manager/releases?per_page=100"
UPDATE_CHECK_INTERVAL = 24 * 60 * 60
USB_PASSTHROUGH_LIMIT = 4
NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
USB_DEVICE_ID_RE = re.compile(r"usb-\d{3}-\d{3}")
LSUSB_RE = re.compile(
    r"^Bus\s+(\d+)\s+Device\s+(\d+):\s+ID\s+([0-9a-fA-F]{4}):([0-9a-fA-F]{4})\s*(.*)$"
)
SHARE_NET_ID = "reims_manager_share_net"
SHARE_DEVICE_ID = "reims_manager_share_nic"
SHARE_URL = "smb://10.0.3.4/qemu"
USB_ACTION_LOCK = threading.Lock()
SET_HELP_CACHE = None
VM_CREATE_LOCK = threading.Lock()
ARM_FIRSTBOOT_MARKER = ".reims-manager-arm-firstboot-attempted"
GUEST_LINK_NET_ID = "reims_manager_link_net"
GUEST_LINK_DEVICE_ID = "reims_manager_link_nic"
GUEST_LINK_MAC = "52:54:00:52:4c:4b"
GUEST_LINK_IP = "10.0.4.100"
GUEST_LINK_PORT = 45871


class ManagerError(Exception):
    pass


def load_update_settings() -> dict:
    try:
        saved = json.loads(UPDATE_SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    return {
        "auto_check": saved.get("auto_check") is True,
        "last_checked": saved.get("last_checked") if isinstance(saved.get("last_checked"), (int, float)) else None,
    }


def write_update_settings(settings: dict) -> None:
    CONFIG_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = UPDATE_SETTINGS_FILE.with_name(f".update-settings-{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
        os.chmod(temporary, 0o600)
        os.replace(temporary, UPDATE_SETTINGS_FILE)
    finally:
        temporary.unlink(missing_ok=True)


def save_update_settings(auto_check: bool) -> dict:
    if not isinstance(auto_check, bool):
        raise ManagerError("Automatic update checking must be enabled or disabled.")
    current = load_update_settings()
    current["auto_check"] = auto_check
    write_update_settings(current)
    return current


def update_settings_status() -> dict:
    settings = load_update_settings()
    last_checked = settings["last_checked"]
    settings.update({
        "current_version": APP_VERSION,
        "check_due": last_checked is None or time.time() - last_checked >= UPDATE_CHECK_INTERVAL,
    })
    return settings


def version_key(tag: str, prerelease: bool = False) -> tuple[tuple[int, ...], int, int] | None:
    normalized = tag.removeprefix("v")
    if normalized.startswith("Reims-Manager "):
        normalized = normalized.removeprefix("Reims-Manager ")
    normalized = normalized.removesuffix(" Pre-Release")
    match = re.fullmatch(r"(\d+(?:\.\d+)*)(?:-(\d+))?", normalized)
    if not match:
        return None
    base = [int(part) for part in match.group(1).split(".")]
    while len(base) > 1 and base[-1] == 0:
        base.pop()
    return tuple(base), 0 if prerelease else 1, int(match.group(2) or 0)


def check_for_updates() -> dict:
    request = urllib.request.Request(
        GITHUB_RELEASES_URL,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "Reims-Manager"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            releases = json.loads(response.read(2_000_001))
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ManagerError(f"Could not check GitHub releases: {exc}") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ManagerError("GitHub returned an unreadable update list.") from exc
    if not isinstance(releases, list):
        raise ManagerError("GitHub returned an unexpected update response.")

    current_key = version_key(APP_VERSION, prerelease=APP_PRERELEASE)
    candidates = []
    for release in releases:
        if not isinstance(release, dict) or release.get("draft"):
            continue
        # Stable installations should never be offered an explicitly marked
        # prerelease. Prerelease builds can follow prerelease or stable releases.
        if not APP_PRERELEASE and release.get("prerelease") is True:
            continue
        key = version_key(str(release.get("tag_name", "")), prerelease=release.get("prerelease") is True)
        if key is not None:
            candidates.append((key, release))
    if not candidates:
        raise ManagerError("No published Reims Manager releases with readable version tags were found.")
    latest_key, latest = max(candidates, key=lambda item: item[0])
    assets = latest.get("assets", [])
    if not isinstance(assets, list):
        assets = []
    asset_suffix = {"deb": ".deb", "rpm": ".rpm", "appimage": ".appimage", "zip": ".zip"}.get(APP_PACKAGE_FORMAT)
    package_asset = next(
        (asset for asset in assets if asset_suffix and isinstance(asset, dict)
         and str(asset.get("name", "")).lower().endswith(asset_suffix)),
        None,
    )
    download_url = package_asset.get("browser_download_url") if package_asset else None
    release_url = latest.get("html_url")
    if not isinstance(release_url, str) or not release_url.startswith("https://github.com/PKMan342/Reims-Manager/releases/"):
        release_url = "https://github.com/PKMan342/Reims-Manager/releases"
    if not isinstance(download_url, str) or not download_url.startswith("https://github.com/PKMan342/Reims-Manager/releases/download/"):
        download_url = None

    settings = load_update_settings()
    settings["last_checked"] = time.time()
    write_update_settings(settings)
    return {
        "current_version": APP_VERSION,
        "latest_version": str(latest.get("tag_name", "Unknown")),
        "release_name": str(latest.get("name") or latest.get("tag_name") or "Reims Manager update"),
        "package_format": APP_PACKAGE_FORMAT,
        "package_name": package_asset.get("name") if package_asset else None,
        "update_available": latest_key > (current_key or ((), 0, 0)),
        "release_url": release_url,
        "download_url": download_url,
        "published_at": latest.get("published_at"),
    }


def check_host_requirements():
    return management.requirements(host_resources())


def require_supported_host():
    report = check_host_requirements()
    if not report["supported"]:
        raise ManagerError("This computer is below the minimum requirements.\n" + "\n".join(report["reasons"]))


def snapshot_list(name):
    name = valid_name(name)
    output = run_reims("snapshot", "list", name, timeout=60)
    rows = management.parse_snapshots(output)
    for row in rows:
        row["description"] = management.description(CONFIG_DIR, name, row["name"])
    return rows, output


def snapshot_action(name, action, title, description=""):
    name = valid_name(name)
    try:
        title = management.snapshot_name(title)
    except ValueError as exc:
        raise ManagerError(str(exc)) from exc
    if action not in ("take", "restore", "delete"):
        raise ManagerError("Unknown snapshot action.")
    if len(description) > 500:
        raise ManagerError("Descriptions may contain up to 500 characters.")
    if get_vm(name)["state"] != "stopped":
        raise ManagerError("Stop the VM before changing snapshots.")
    args = ["snapshot", action, name, title]
    if action in ("restore", "delete"):
        args.append("--yes")
    try:
        result = run_reims(*args, timeout=86400)
    except ManagerError as exc:
        log_operation(action, name, False, str(exc))
        raise
    log_operation(action, name, True)
    if action == "take" and description:
        management.description(CONFIG_DIR, name, title, description)
    return result


def log_operation(operation, name, success, message=""):
    try:
        management.record_event(CONFIG_DIR, operation, name, success, message)
    except OSError:
        pass  # A history write must never turn a successful VM operation into a failure.


def read_vm_config(directory):
    path = Path(directory) / "vm.toml"
    try:
        text = path.read_text(encoding="utf-8")
        try:
            import tomllib
        except ImportError:
            # Python 3.10 on older Mint releases. Read only the simple root
            # fields used by these operations and reject unfamiliar values.
            import ast
            root = {}
            section = root
            for line in text.splitlines():
                line = line.strip()
                if line.startswith("[["):
                    if line == "[[host_disk]]":
                        root["host_disk"] = True
                    section = {}
                    continue
                if line.startswith("["):
                    section = root.setdefault(line.strip("[]"), {})
                    continue
                match = re.fullmatch(r"([a-z_]+)\s*=\s*(.+)", line)
                if match and match[1] in ("disk", "cpus", "memory_mib", "graphics", "profile", "opencore",
                                         "firmware_code", "firmware_vars", "installer", "enabled",
                                         "aux", "auxiliary", "firmware", "ipsw"):
                    try:
                        section[match[1]] = ast.literal_eval(match[2])
                    except (ValueError, SyntaxError):
                        if match[2] in ("true", "false"):
                            section[match[1]] = match[2] == "true"
                        else:
                            raise
            return root
        return tomllib.loads(text)
    except (OSError, ValueError, SyntaxError) as exc:
        raise ManagerError("Could not read the VM configuration.") from exc


def clone_vm(name, new_name, storage):
    name, new_name = valid_name(name), valid_name(new_name)
    vm = get_vm(name)
    if vm["state"] != "stopped":
        raise ManagerError("Stop the source VM before cloning.")
    details = vm["details"]
    if "arm64" in str(details.get("kind", "")).lower():
        raise ManagerError("ARM VM cloning is not supported by the Reims disk import workflow.")
    directory = Path(vm["dir"]).expanduser()
    # Reims creates a fresh OpenCore identity and network MAC when importing a disk.
    config = read_vm_config(directory)
    if not all(key in config for key in ("disk", "cpus", "memory_mib")):
        raise ManagerError("The source VM configuration is incomplete.")
    disk = Path(config["disk"]).expanduser()
    if not disk.is_absolute():
        disk = directory / disk
    if not disk.is_file():
        raise ManagerError("The source disk is missing.")
    root = Path(storage).expanduser().resolve()
    destination = root / new_name
    if not root.is_dir() or destination.exists():
        raise ManagerError("Choose an existing storage folder with no VM of that name.")
    if any(row["name"] == new_name for row in list_vms()):
        raise ManagerError("A VM with that name already exists.")
    graphics = config.get("graphics") or "reims-vgpu"
    if graphics not in ("reims-vgpu", "vmware-svga"):
        raise ManagerError("This graphics configuration cannot be cloned.")
    args = ["create", "--name", new_name, "--dir", str(destination), "--disk", str(disk),
            "--disk-mode", "copy", "--cpus", str(config["cpus"]),
            "--memory", str(config["memory_mib"]) + "M", "--graphics", graphics]
    result = run_reims(*args, timeout=86400)
    log_operation("clone", new_name, True)
    return result


def import_backup(archive, new_name, storage, progress=lambda *args: None):
    """Import a backup's system disk through Reims, generating a new VM identity."""
    new_name = valid_name(new_name)
    root = Path(storage).expanduser().resolve()
    if not root.is_dir() or (root / new_name).exists():
        raise ManagerError("Choose an existing folder without a VM of that name.")
    if any(vm["name"] == new_name for vm in list_vms()):
        raise ManagerError("A VM with this name already exists.")
    import tempfile
    with tempfile.TemporaryDirectory(prefix=".reims-import-", dir=root) as temporary:
        folder = Path(temporary) / "vm"
        management.restore_backup(archive, folder, progress)
        config = read_vm_config(folder)
        if "arm" in str(config.get("profile", "")).lower() or "vmapple" in config:
            raise ManagerError("ARM backup registration requires Reims restore support. The archive is unchanged.")
        disk = Path(str(config.get("disk", "")))
        if not str(config.get("disk", "")) or disk.is_absolute() or ".." in disk.parts:
            raise ManagerError("The backup does not contain a local system disk.")
        disk = folder / disk
        if not disk.is_file():
            raise ManagerError("The backup system disk is missing.")
        result = run_reims("create", "--name", new_name, "--dir", str(root / new_name),
            "--disk", str(disk), "--disk-mode", "copy", "--cpus", str(config["cpus"]),
            "--memory", str(config["memory_mib"]) + "M", "--graphics", config.get("graphics") or "reims-vgpu",
            timeout=86400)
    log_operation("import", new_name, True)
    return result


def export_vm(name, destination, progress=lambda *args: None):
    return backup_vm(name, destination, progress)


def backup_vm(name, destination, progress=lambda *args: None):
    vm = get_vm(name)
    if vm["state"] != "stopped":
        raise ManagerError("Stop the VM before backing it up.")
    directory = Path(vm["dir"]).expanduser()
    config = read_vm_config(directory)
    disk = Path(str(config.get("disk", "")))
    if not config.get("disk") or config.get("host_disk") or disk.is_absolute() or ".." in disk.parts:
        raise ManagerError("This VM uses external storage. Back up its external disks separately.")
    for section, keys in (("q35", ("opencore", "firmware_code", "firmware_vars", "installer")),
                          ("vmapple", ("aux", "auxiliary", "firmware", "ipsw"))):
        values = config.get(section, {})
        if isinstance(values, dict):
            for key in keys:
                value = values.get(key)
                if isinstance(value, str) and value and (Path(value).is_absolute() or ".." in Path(value).parts):
                    raise ManagerError("This VM references external files. Back them up separately first.")
    # Recheck state while copying so a concurrent start cancels the backup.
    last_check = [time.monotonic()]
    def checked_progress(done, total):
        if time.monotonic() - last_check[0] > 5:
            if get_vm(name)["state"] != "stopped":
                raise ManagerError("VM started during backup. Backup cancelled.")
            last_check[0] = time.monotonic()
        progress(done, total)
    management.backup_vm(directory, destination, checked_progress)
    log_operation("backup", name, True)


def vm_monitor(name, previous=None):
    vm = get_vm(name)
    sample, state = management.process_sample(vm.get("pid"), previous)
    sample.update({"name": name, "state": vm["state"], "directory": vm["dir"]})
    rates, io_state = management.process_rates(sample, previous[4] if previous and len(previous) > 4 else None)
    sample.update(rates)
    if state:
        state = (*state, io_state)
    if previous and state and previous[0] == state[0] and previous[1] == state[1] and state[2] > previous[2]:
        sample["cpu_sample_seconds"] = state[2] - previous[2]
    if previous and state and previous[0:2] == state[0:2] and state[2] > previous[2]:
        sample["sample_interval_seconds"] = round(state[2] - previous[2], 2)
    try:
        usage = shutil.disk_usage(Path(vm["dir"]).expanduser())
        sample.update({"storage_free": usage.free, "storage_total": usage.total})
    except OSError:
        pass
    return sample, state


def diagnostic_report(name):
    vm = get_vm(name)
    details = vm.get("details", {})
    return {"version": APP_VERSION, "host": platform.system(), "architecture": platform.machine(),
            "requirements": check_host_requirements(), "resources": host_resources(),
            "vm": {"name": name, "state": vm["state"],
                   "settings": {key: details.get(key) for key in
                                ("kind", "cpus", "memory", "disk", "graphics", "gpu", "display", "audio", "network")}},
            "events": [e for e in management.read_json(CONFIG_DIR / "events.json", [])
                       if isinstance(e, dict) and e.get("vm") == name][-50:]}


def run_reims(*args: str, timeout: int = 120) -> str:
    if not Path(REIMS).is_file():
        raise ManagerError("reims-ctl was not found. Install Reims first, then reopen this app.")
    env = os.environ.copy()
    cargo_bin = str(HOME / ".cargo" / "bin")
    env["PATH"] = os.pathsep.join(part for part in (cargo_bin, env.get("PATH", "")) if part)
    try:
        result = subprocess.run(
            [REIMS, *args],
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            creationflags=subprocess.CREATE_NO_WINDOW if WINDOWS_HOST else 0,
        )
    except subprocess.TimeoutExpired as exc:
        raise ManagerError(f"Reims command timed out after {timeout} seconds.") from exc
    except OSError as exc:
        raise ManagerError(f"Could not run reims-ctl: {exc}") from exc
    output = (result.stdout or "").strip()
    error = (result.stderr or "").strip()
    if result.returncode:
        raise ManagerError(error or output or f"reims-ctl exited with status {result.returncode}")
    return output


def valid_name(name: str) -> str:
    if not NAME_RE.fullmatch(name):
        raise ManagerError("Invalid VM name.")
    return name


def parse_show(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in text.splitlines()[1:]:
        parts = line.strip().split(None, 1)
        if len(parts) == 2:
            result[parts[0]] = parts[1]
    return result


def arm_firstboot_state(vm: dict) -> dict:
    """Describe Reims' required post-first-boot step for an ARM macOS VM."""
    details = vm.get("details", {})
    is_arm_macos = str(details.get("kind", "")).lower().startswith("arm64 macos guest")
    directory = Path(str(vm.get("dir", ""))).expanduser()
    if not is_arm_macos or not directory.is_dir():
        return {"pending": False, "attempted": False, "can_finish": False}
    pending = any((directory / filename).is_file() for filename in ("disk.pre-eacs", "aux.pre-eacs"))
    marker = directory / ARM_FIRSTBOOT_MARKER
    attempted = marker.is_file()
    return {
        "pending": pending,
        "attempted": attempted,
        "can_finish": pending and attempted and vm.get("state") == "stopped",
    }


def mark_arm_firstboot_attempt(vm: dict) -> None:
    state = arm_firstboot_state(vm)
    if not state["pending"]:
        return
    directory = Path(str(vm.get("dir", ""))).expanduser()
    marker = directory / ARM_FIRSTBOOT_MARKER
    try:
        fd = os.open(marker, os.O_WRONLY | os.O_CREAT, 0o600)
        os.close(fd)
    except OSError as exc:
        raise ManagerError(f"Could not record the macOS 27 first-boot attempt: {exc}") from exc


def list_vms() -> list[dict]:
    try:
        rows = json.loads(run_reims("list", "--json", timeout=30))
    except json.JSONDecodeError as exc:
        raise ManagerError("Reims returned an unreadable VM list.") from exc
    result = []
    for row in rows:
        name = valid_name(str(row.get("name", "")))
        try:
            details = parse_show(run_reims("show", name, timeout=30))
        except ManagerError as exc:
            details = {"details_error": str(exc)}
        vm = {
            "name": name,
            "state": row.get("state", "unknown"),
            "pid": row.get("pid"),
            "dir": row.get("dir", ""),
            "details": details,
        }
        vm["arm_firstboot"] = arm_firstboot_state(vm)
        result.append(vm)
    return result


def host_resources(storage_dir: str | None = None) -> dict:
    """Return safe defaults and host capacity for the VM creation form."""
    try:
        page_size = os.sysconf("SC_PAGE_SIZE")
        pages = os.sysconf("SC_PHYS_PAGES")
        total_memory = max(1, int(page_size * pages / (1024 ** 3)))
    except (OSError, ValueError, AttributeError):
        total_memory = 16
        if WINDOWS_HOST:
            try:
                import ctypes

                class MemoryStatus(ctypes.Structure):
                    _fields_ = [
                        ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                    ]

                status = MemoryStatus()
                status.dwLength = ctypes.sizeof(status)
                if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                    total_memory = max(1, int(status.ullTotalPhys / (1024 ** 3)))
            except (AttributeError, OSError):
                pass
    cpu_count = max(1, os.cpu_count() or 4)
    max_memory = min(16, max(4, total_memory - 4))
    data_home = Path(os.environ.get("XDG_DATA_HOME", str(HOME / ".local" / "share")))
    default_vm_root = data_home / "reims-ctl" / "vms"
    vm_root = Path(storage_dir).expanduser() if storage_dir else default_vm_root
    disk_path = vm_root
    while not disk_path.exists() and disk_path != disk_path.parent:
        disk_path = disk_path.parent
    try:
        free_disk = int(shutil.disk_usage(disk_path).free / (1024 ** 3))
    except OSError:
        free_disk = 0
    return {
        "cpus": cpu_count,
        "total_memory_gb": total_memory,
        "memory_gb": total_memory,
        "max_vm_memory_gb": max_memory,
        "free_disk_gb": free_disk,
        "vm_directory": str(vm_root),
        "default_vm_directory": str(default_vm_root),
    }


def create_vm(payload: dict) -> str:
    """Create an x86 macOS VM or an ARM macOS 27 VM through Reims."""
    require_supported_host()
    if not isinstance(payload, dict):
        raise ManagerError("Invalid VM setup details.")
    name = valid_name(str(payload.get("name", "")))
    macos = str(payload.get("macos", "26"))
    supported_macos = {"11", "12", "13", "14", "15", "26", "27"}
    if macos not in supported_macos:
        raise ManagerError("Choose a supported macOS version from 11 through 15, or macOS 26 or 27.")
    try:
        cpus = int(payload.get("cpus", 4))
        memory = int(payload.get("memory", 8))
        disk_size = int(payload.get("disk_size", 128))
        displays = int(payload.get("displays", 1))
    except (TypeError, ValueError) as exc:
        raise ManagerError("CPU, memory, display, and disk values must be numbers.") from exc
    requested_storage = str(payload.get("storage_dir", "")).strip()
    default_root = Path(host_resources()["default_vm_directory"])
    try:
        storage_root = Path(requested_storage).expanduser().resolve() if requested_storage else default_root.resolve()
    except OSError as exc:
        raise ManagerError("Choose a storage folder that exists or whose parent folder exists.") from exc
    if any(ord(character) < 32 for character in str(storage_root)):
        raise ManagerError("Storage folder paths cannot contain control characters.")
    if storage_root.exists() and not storage_root.is_dir():
        raise ManagerError("Choose a folder for VM storage, not a file.")
    writable_parent = storage_root
    while not writable_parent.exists() and writable_parent != writable_parent.parent:
        writable_parent = writable_parent.parent
    if not writable_parent.exists() or not writable_parent.is_dir() or not os.access(writable_parent, os.W_OK | os.X_OK):
        raise ManagerError("The VM storage folder or its parent must exist and be writable by your account.")
    vm_directory = storage_root / name
    if vm_directory.exists():
        raise ManagerError(f"A VM folder already exists at {vm_directory}. Choose another name or storage folder.")
    resources = host_resources(str(storage_root))
    if cpus < 1 or cpus > resources["cpus"]:
        raise ManagerError(f"Choose between 1 and {resources['cpus']} CPU cores.")
    if memory not in (4, 8, 12, 16) or memory > resources["max_vm_memory_gb"]:
        raise ManagerError(
            f"Choose 4, 8, 12, or 16 GB of RAM, up to {resources['max_vm_memory_gb']} GB for this host."
        )
    if disk_size not in (64, 128, 256, 512):
        raise ManagerError("Choose a virtual disk size of 64, 128, 256, or 512 GB.")
    graphics = str(payload.get("graphics", "reims-vgpu"))
    if graphics not in ("reims-vgpu", "vmware-svga"):
        raise ManagerError("Choose Reims vGPU or VMware SVGA graphics.")
    if displays not in (1, 2, 3, 4) or (graphics == "vmware-svga" and displays != 1):
        raise ManagerError("Choose 1–4 displays for Reims vGPU, or one display for VMware SVGA.")
    resolution = str(payload.get("resolution", "host"))
    if resolution not in ("host", "1920x1080", "1600x900", "1280x800", "1280x720"):
        raise ManagerError("Choose a supported display size.")
    refresh = str(payload.get("refresh", "auto"))
    if refresh not in ("auto", "60", "120"):
        raise ManagerError("Choose automatic refresh, 60 Hz, or 120 Hz.")
    gpu = str(payload.get("gpu", "auto"))
    if gpu != "auto":
        available_gpus = {item["number"] for item in gpu_list()}
        if gpu not in available_gpus:
            raise ManagerError("That host GPU is no longer available. Refresh the GPU list and choose again.")
    for key in ("borderless", "audio", "network", "logs", "start_after"):
        if key in payload and not isinstance(payload[key], bool):
            raise ManagerError(f"{key.replace('_', ' ').title()} must be enabled or disabled.")
    arm_macos = macos == "27"
    minimum_free_disk = 40 if arm_macos else 8
    if resources["free_disk_gb"] < minimum_free_disk:
        if arm_macos:
            raise ManagerError(
                "At least 40 GB of free host storage is recommended for the macOS 27 IPSW and restored VM image."
            )
        raise ManagerError("At least 8 GB of free host storage is needed for macOS recovery and VM files.")

    if arm_macos:
        if platform.system() != "Linux":
            raise ManagerError("macOS 27 ARM VM creation is currently supported only on Linux hosts.")
        if platform.machine().lower() not in ("x86_64", "amd64", "aarch64", "arm64"):
            raise ManagerError("macOS 27 ARM VMs are supported on x86-64 or ARM64 Linux hosts only.")
        create_help = run_reims("create", "--help", timeout=30)
        if "--ipsw" not in create_help:
            raise ManagerError(
                "This Reims installation cannot create ARM macOS VMs yet. Update Reims vGPU and try again."
            )
        restore_tool = shutil.which("reims-restore") or str(HOME / ".cargo" / "bin" / "reims-restore")
        if not Path(restore_tool).is_file():
            raise ManagerError(
                "macOS 27 needs reims-restore to finish its first boot. Update the Reims installation and try again."
            )
        if graphics != "reims-vgpu" or displays != 1:
            raise ManagerError("macOS 27 uses Reims vGPU with one display in this release.")

    args = ["create", "--name", name]
    args.extend(["--dir", str(vm_directory)])
    if arm_macos:
        # macOS 27 is Apple-silicon ARM64. Reims restores an ARM guest from an
        # IPSW; on x86-64 Linux QEMU TCG translates the guest instructions at
        # runtime. This is not a conversion of ARM system files to x86 binaries.
        args.extend(["--ipsw", "latest"])
    else:
        args.extend(["--macos", macos])
    args.extend([
        "--cpus", str(cpus),
        "--memory", f"{memory}G",
        "--disk-size", f"{disk_size}G",
    ])
    if arm_macos:
        # The ARM profile deliberately sticks to the options supported by the
        # vmapple restore path. Reims supplies its ARM graphics and one display.
        args.extend(["--gpu", gpu, "--resolution", resolution])
    else:
        args.extend([
            "--graphics", graphics,
            "--displays", str(displays),
            "--resolution", resolution,
            "--refresh-rate", refresh,
            "--borderless", "true" if payload.get("borderless", True) else "false",
            "--audio", "true" if payload.get("audio", True) else "false",
            "--network", "true" if payload.get("network", True) else "false",
            "--logs", "true" if payload.get("logs", False) else "false",
            "--gpu", gpu if graphics == "reims-vgpu" else "auto",
        ])
    if payload.get("start_after", False):
        args.append("--start")

    with VM_CREATE_LOCK:
        existing = {vm["name"].casefold() for vm in list_vms()}
        if name.casefold() in existing:
            raise ManagerError(f"A VM named '{name}' already exists. Choose another name.")
        storage_root.mkdir(parents=True, exist_ok=True)
        output = run_reims(*args, timeout=3600)
    if arm_macos:
        return (output + "\n" if output else "") + (
            "Start this macOS 27 VM once. After it resets or shows the APFS boot-object error, "
            "stop it and choose Finish first-boot setup in Reims Manager, then start it again."
        )
    return output or f"Created '{name}'. The macOS installer may need internet during Setup Assistant."


def delete_vm(name: str) -> str:
    name = valid_name(name)
    vm = get_vm(name)
    if vm["state"] not in ("stopped", "broken") or vm.get("pid") is not None:
        raise ManagerError("Shut down the VM before deleting it.")
    run_reims("delete", name, "--yes", timeout=120)
    release_vm_usb_state(name)
    return f"Deleted '{name}' and its VM files."


def finish_arm_firstboot(name: str) -> str:
    vm = get_vm(name)
    state = arm_firstboot_state(vm)
    if not state["pending"]:
        raise ManagerError("This VM has no pending macOS ARM first-boot restore step.")
    if vm["state"] != "stopped" or vm.get("pid") is not None:
        raise ManagerError("Stop the VM before finishing its first-boot restore step.")
    if not state["attempted"]:
        raise ManagerError("Start this macOS 27 VM once first. After it resets or shows the APFS boot-object error, stop it and finish the restore here.")
    restore = shutil.which("reims-restore") or str(HOME / ".cargo" / "bin" / "reims-restore")
    if not Path(restore).is_file():
        raise ManagerError("reims-restore was not found. Update Reims vGPU and try again.")
    env = os.environ.copy()
    env["PATH"] = f"{HOME / '.cargo' / 'bin'}:{env.get('PATH', '')}"
    try:
        result = subprocess.run(
            [restore, "finish-eacs", str(Path(vm["dir"]).expanduser())],
            check=False,
            capture_output=True,
            text=True,
            timeout=1800,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise ManagerError("Finishing macOS 27's first boot timed out. Check the Reims restore log before retrying.") from exc
    except OSError as exc:
        raise ManagerError(f"Could not run reims-restore: {exc}") from exc
    output = (result.stdout or "").strip()
    error = (result.stderr or "").strip()
    if result.returncode:
        raise ManagerError(error or output or f"reims-restore exited with status {result.returncode}")
    if not arm_firstboot_state(vm)["pending"]:
        try:
            (Path(vm["dir"]).expanduser() / ARM_FIRSTBOOT_MARKER).unlink(missing_ok=True)
        except OSError:
            pass
    return (output + "\n" if output else "") + "Now start the VM again. If Reims asks for one more first boot, stop it and use Finish first-boot setup here again."


def get_vm(name: str) -> dict:
    name = valid_name(name)
    for vm in list_vms():
        if vm["name"] == name:
            return vm
    raise ManagerError(f"VM '{name}' was not found in Reims.")


def smbd_path() -> str | None:
    """Return Samba's daemon path when it is installed for QEMU's SMB helper."""
    return shutil.which("smbd") or ("/usr/sbin/smbd" if Path("/usr/sbin/smbd").is_file() else None)


def qemu_option_fields(value: str) -> list[str]:
    """Split a QEMU comma-separated option string, treating doubled commas as literals."""
    fields: list[str] = []
    current: list[str] = []
    index = 0
    while index < len(value):
        if value[index] == ",":
            if index + 1 < len(value) and value[index + 1] == ",":
                current.append(",")
                index += 2
            else:
                fields.append("".join(current))
                current.clear()
                index += 1
        else:
            current.append(value[index])
            index += 1
    fields.append("".join(current))
    return fields


def qemu_extra_args(details: dict[str, str]) -> list[str]:
    try:
        return shlex.split(details.get("extra args", ""))
    except ValueError as exc:
        raise ManagerError("This VM has malformed extra QEMU arguments. Fix them in Reims before sharing a folder.") from exc


def shared_folder_path(details: dict[str, str]) -> str | None:
    args = qemu_extra_args(details)
    for index, option in enumerate(args[:-1]):
        if option != "-netdev":
            continue
        fields = qemu_option_fields(args[index + 1])
        if f"id={SHARE_NET_ID}" not in fields:
            continue
        for field in fields:
            if field.startswith("smb="):
                return field[4:]
    return None


def strip_shared_folder_args(args: list[str]) -> list[str]:
    cleaned = []
    index = 0
    while index < len(args):
        if args[index] in ("-netdev", "-device") and index + 1 < len(args):
            fields = qemu_option_fields(args[index + 1])
            managed = (
                args[index] == "-netdev" and f"id={SHARE_NET_ID}" in fields
            ) or (
                args[index] == "-device" and f"id={SHARE_DEVICE_ID}" in fields
            )
            if managed:
                index += 2
                continue
        cleaned.append(args[index])
        index += 1
    return cleaned


def strip_guest_link_args(args: list[str]) -> list[str]:
    cleaned = []
    index = 0
    while index < len(args):
        if args[index] in ("-netdev", "-device") and index + 1 < len(args):
            fields = qemu_option_fields(args[index + 1])
            managed = (
                args[index] == "-netdev" and f"id={GUEST_LINK_NET_ID}" in fields
            ) or (
                args[index] == "-device" and f"id={GUEST_LINK_DEVICE_ID}" in fields
            )
            if managed:
                index += 2
                continue
        cleaned.append(args[index])
        index += 1
    return cleaned


def ensure_guest_link_args(name: str) -> None:
    vm = get_vm(name)
    if vm["state"] == "running":
        raise ManagerError("Stop the VM before enabling Reims Link for the first time.")
    args = strip_guest_link_args(qemu_extra_args(vm["details"]))
    helper_args = (
        [str(Path(sys.executable).with_name("ReimsManagerLink.exe")), "--guest-link", valid_name(name)]
        if WINDOWS_HOST and getattr(sys, "frozen", False) and Path(sys.executable).with_name("ReimsManagerLink.exe").is_file()
        else [sys.executable, "--guest-link", valid_name(name)]
        if getattr(sys, "frozen", False)
        else [sys.executable, str(Path(__file__).resolve()), "--guest-link", valid_name(name)]
    )
    if WINDOWS_HOST:
        helper_args[0] = helper_args[0].replace("\\", "/")
        helper = subprocess.list2cmdline(helper_args)
    else:
        helper = shlex.join(helper_args)
    helper = helper.replace(",", ",,")
    # QEMU starts this restricted helper only for connections from this VM's
    # user-mode network. It is not a host TCP service and opens no LAN port.
    args.extend([
        "-netdev",
        f"user,id={GUEST_LINK_NET_ID},ipv6=off,net=10.0.4.0/24,guestfwd=tcp:{GUEST_LINK_IP}:{GUEST_LINK_PORT}-cmd:{helper}",
        "-device",
        f"virtio-net-pci,id={GUEST_LINK_DEVICE_ID},netdev={GUEST_LINK_NET_ID},mac={GUEST_LINK_MAC}",
    ])
    run_reims("set", name, "--extra-args", shlex.join(args))


def guest_link_configured(details: dict[str, str]) -> bool:
    args = qemu_extra_args(details)
    return any(
        option == "-device" and f"id={GUEST_LINK_DEVICE_ID}" in qemu_option_fields(args[index + 1])
        and args[index + 1].startswith("virtio-net-pci,")
        for index, option in enumerate(args[:-1])
    )


def checked_shared_folder(path: str) -> Path:
    folder = Path(path).expanduser()
    if any(ord(character) < 32 for character in str(folder)):
        raise ManagerError("Folder paths with control characters cannot be shared.")
    try:
        folder = folder.resolve(strict=True)
    except OSError as exc:
        raise ManagerError("The selected shared folder no longer exists.") from exc
    if not folder.is_dir():
        raise ManagerError("Choose a folder, not a file.")
    if not os.access(folder, os.R_OK | os.W_OK | os.X_OK):
        raise ManagerError("The selected folder must be readable and writable by your Linux account.")
    return folder


def shared_folder_status(name: str) -> dict:
    vm = get_vm(name)
    path = load_shared_folders().get(name, "") or shared_folder_path(vm["details"]) or ""
    folder_available = False
    message = "Choose a host folder to enable Reims Link file transfer."
    if path:
        try:
            checked_shared_folder(path)
            folder_available = True
            message = (
                "Ready. Open the share from Reims Link in macOS Finder."
                if smbd_path() else
                "Ready. Browse and transfer files in Reims Link inside macOS."
            )
        except ManagerError as exc:
            message = str(exc)
    return {
        "path": path,
        "folder_available": folder_available,
        "message": message,
        "smbd_available": bool(smbd_path()),
        "share_url": SHARE_URL if folder_available and smbd_path() else None,
    }


def packages_status() -> dict:
    required = ["python3", "python3-gi", "gir1.2-gtk-3.0", "usbutils", "acl", "policykit-1", "udisks2"]
    optional = {"samba": "Optional legacy SMB share support for VMs configured by older releases. Reims Link file transfer does not require it."}
    def installed(package: str) -> bool:
        try:
            result = subprocess.run(["dpkg-query", "-W", "-f=${Status}", package], capture_output=True, text=True, timeout=5)
            return result.returncode == 0 and result.stdout.strip() == "install ok installed"
        except (OSError, subprocess.TimeoutExpired):
            return False
    tools = [{"name": "reims-ctl", "installed": Path(REIMS).is_file(), "description": "Required to manage VMs."}]
    restore = shutil.which("reims-restore") or str(HOME / ".cargo" / "bin" / "reims-restore")
    tools.append({"name": "reims-restore", "installed": Path(restore).is_file(), "description": "Needed only for the macOS 27 first-boot repair action."})
    return {"required": [{"name": name, "installed": installed(name)} for name in required], "tools": tools, "optional": [{"name": name, "description": description, "installed": installed(name)} for name, description in optional.items()]}


def load_shared_folders() -> dict[str, str]:
    try:
        saved = json.loads(SHARED_FOLDERS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return {key: value for key, value in saved.items() if isinstance(key, str) and isinstance(value, str)} if isinstance(saved, dict) else {}


def save_shared_folders(saved: dict[str, str]) -> None:
    CONFIG_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = SHARED_FOLDERS_FILE.with_name(f".{SHARED_FOLDERS_FILE.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(json.dumps(saved, indent=2) + "\n", encoding="utf-8")
        os.chmod(temp, 0o600)
        os.replace(temp, SHARED_FOLDERS_FILE)
    finally:
        temp.unlink(missing_ok=True)


def share_locations(name):
    name = valid_name(name)
    primary = load_shared_folders().get(name, "")
    if not primary:
        vm = get_vm(name)
        primary = shared_folder_path(vm["details"]) or ""
    extra = management.read_json(CONFIG_DIR / "shared-locations.json", {})
    locations = {"main": primary} if primary else {}
    locations.update(extra.get(name, {}) if isinstance(extra, dict) else {})
    return locations


def set_extra_share(name, label, path=None):
    name = valid_name(name)
    label = valid_name(label)
    if label == "main":
        raise ManagerError("Use the primary folder setting for main.")
    if get_vm(name)["state"] != "stopped":
        raise ManagerError("Stop the VM before changing shared folders.")
    with management._lock:
        file = CONFIG_DIR / "shared-locations.json"
        data = management.read_json(file, {})
        folders = data.setdefault(name, {})
        if path is None:
            folders.pop(label, None)
        else:
            folders[label] = str(checked_shared_folder(path))
        management.write_json(file, data)
    return "Shared folders updated."


def share_root(name, location="main"):
    if not isinstance(location, str) or not NAME_RE.fullmatch(location):
        raise ManagerError("Choose a valid shared folder.")
    path = share_locations(name).get(location, "")
    if not path:
        raise ManagerError("Choose a host folder in Reims Manager first.")
    return checked_shared_folder(path)


def share_member(root: Path, relative: str, *, allow_missing: bool = False) -> Path:
    root = root.resolve()
    if not isinstance(relative, str) or len(relative) > 1024 or "\\x00" in relative:
        raise ManagerError("Invalid file path.")
    rel = Path(relative)
    if rel.is_absolute() or any(part in ("", ".", "..") for part in rel.parts):
        raise ManagerError("File path must stay inside the shared folder.")
    candidate = root.joinpath(rel)
    try:
        resolved = candidate.resolve(strict=not allow_missing)
    except OSError as exc:
        raise ManagerError("That shared-folder item no longer exists.") from exc
    if not resolved.is_relative_to(root):
        raise ManagerError("File path must stay inside the shared folder.")
    return resolved


def configure_shared_folder(name: str, path: str) -> str:
    name = valid_name(name)
    vm = get_vm(name)
    if vm["state"] == "running":
        raise ManagerError("Stop the VM before changing its shared folder.")
    args = strip_shared_folder_args(qemu_extra_args(vm["details"]))
    if path.strip():
        folder = checked_shared_folder(path)
        saved = load_shared_folders()
        if smbd_path():
            qemu_path = str(folder).replace(",", ",,")
            args.extend([
                "-netdev",
                f"user,id={SHARE_NET_ID},ipv6=off,net=10.0.3.0/24,smb={qemu_path},smbserver=10.0.3.4",
                "-device",
                f"virtio-net-pci,id={SHARE_DEVICE_ID},netdev={SHARE_NET_ID},mac=52:54:00:52:4d:53",
            ])
        run_reims("set", name, "--extra-args", shlex.join(args))
        saved[name] = str(folder)
        save_shared_folders(saved)
        if smbd_path():
            return f"Shared folder saved. Start the VM, then open {SHARE_URL} from Reims Link to mount it in Finder."
        return "Shared folder saved. Browse and transfer its files in Reims Link inside macOS."
    saved = load_shared_folders()
    run_reims("set", name, "--extra-args", shlex.join(args))
    saved.pop(name, None)
    save_shared_folders(saved)
    return "Shared folder removed from this VM."


def read_usb_state() -> dict[str, dict]:
    try:
        data = json.loads(USB_STATE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def write_usb_state(data: dict[str, dict]) -> None:
    CONFIG_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = USB_STATE_FILE.with_name(f".usb-devices-{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.chmod(temporary, 0o600)
        os.replace(temporary, USB_STATE_FILE)
    finally:
        temporary.unlink(missing_ok=True)


def read_usb_host_state() -> dict:
    try:
        value = json.loads(USB_HOST_STATE_FILE.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def write_usb_host_state(data: dict) -> None:
    CONFIG_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = USB_HOST_STATE_FILE.with_name(f".usb-host-state-{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.chmod(temporary, 0o600)
        os.replace(temporary, USB_HOST_STATE_FILE)
    finally:
        temporary.unlink(missing_ok=True)


def set_usbmuxd(action: str) -> None:
    systemctl = shutil.which("systemctl")
    if not systemctl:
        raise ManagerError("Cannot manage Mint's Apple USB service: systemctl is missing.")
    try:
        result = subprocess.run(
            [systemctl, action, "usbmuxd.service"],
            check=False, capture_output=True, text=True, timeout=45,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ManagerError(f"Could not {action} usbmuxd.service: {exc}") from exc
    if result.returncode:
        pkexec = shutil.which("pkexec")
        if pkexec:
            try:
                result = subprocess.run(
                    [pkexec, systemctl, action, "usbmuxd.service"],
                    check=False, capture_output=True, text=True, timeout=45,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise ManagerError(f"Could not {action} usbmuxd.service: {exc}") from exc
    if result.returncode:
        detail = (result.stderr or result.stdout or "Authorization was canceled.").strip()
        raise ManagerError(f"Could not {action} usbmuxd.service: {detail}")


def usbmuxd_active() -> bool:
    systemctl = shutil.which("systemctl")
    if not systemctl:
        return False
    result = subprocess.run([systemctl, "is-active", "--quiet", "usbmuxd.service"], check=False)
    return result.returncode == 0


def suspend_usbmuxd_for_apple() -> bool:
    was_active = usbmuxd_active()
    if was_active:
        set_usbmuxd("stop")
    return was_active


def restore_usbmuxd_if_needed(name: str, attached: dict) -> bool:
    if not any(device.get("vendor") == "05ac" for device in attached.values()):
        host_state = read_usb_host_state()
        pending = host_state.pop(name, False)
        if pending:
            set_usbmuxd("start")
        write_usb_host_state(host_state)
        return True
    return False


def list_usb_devices(name: str) -> list[dict]:
    if WINDOWS_HOST:
        return []
    vm = get_vm(name)
    state = read_usb_state().get(name, {})
    if vm["state"] != "running" and state:
        # QEMU releases host devices when the VM exits; clear the app's remembered hotplugs.
        restore_usbmuxd_if_needed(name, state)
        all_state = read_usb_state()
        all_state.pop(name, None)
        write_usb_state(all_state)
        state = {}
    elif vm["state"] == "running" and state:
        # QMP can accept device_add while libusb later drops a busy host device.
        # Reconcile remembered rows against QEMU's live tree before offering Detach.
        try:
            with QMP(str(qmp_path(vm))) as qmp:
                tree = qmp_hmp(qmp, "info qtree")
            live = {
                device_id: saved for device_id, saved in state.items()
                if saved.get("managed_by_reims") or (saved.get("qemu_id") and saved["qemu_id"] in tree)
            }
            if len(live) != len(state):
                all_state = read_usb_state()
                all_state[name] = live
                write_usb_state(all_state)
                state = live
                restore_usbmuxd_if_needed(name, state)
        except ManagerError:
            pass  # Keep the saved rows if the VM monitor is briefly unavailable.
    elif vm["state"] == "running" and read_usb_host_state().get(name):
        # Recover a stale iPhone-service hold after an interrupted attach/detach.
        # Do not restart usbmuxd if QEMU still has any manager-owned USB device.
        try:
            with QMP(str(qmp_path(vm))) as qmp:
                tree = qmp_hmp(qmp, "info qtree")
            if "reims_usb_" not in tree:
                restore_usbmuxd_if_needed(name, {})
        except ManagerError:
            pass
    try:
        result = subprocess.run(
            ["lsusb"], check=False, capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ManagerError(f"Could not list USB devices: {exc}") from exc
    if result.returncode:
        raise ManagerError((result.stderr or "lsusb failed").strip())
    devices_by_id = {}
    for line in result.stdout.splitlines():
        match = LSUSB_RE.match(line)
        if not match:
            continue
        bus, address, vendor, product, description = match.groups()
        device_id = f"usb-{int(bus):03d}-{int(address):03d}"
        saved = state.get(device_id)
        attached = saved and (
            saved.get("vendor", "").lower() == vendor.lower()
            and saved.get("product", "").lower() == product.lower()
        )
        devices_by_id[device_id] = {
            "id": device_id,
            "bus": int(bus),
            "address": int(address),
            "vendor": vendor.lower(),
            "product": product.lower(),
            "description": description.strip() or "USB device",
            "host_port": usb_host_port({
                "bus": int(bus), "address": int(address),
                "vendor": vendor.lower(), "product": product.lower(),
            }),
            "attached": bool(attached),
            "attached_to_running_vm": bool(attached and vm["state"] == "running"),
        }
    # Keep a remembered attached row visible even if host enumeration changes while
    # QEMU owns the device. Detach uses QEMU's saved id, not the transient host address.
    for device_id, saved in state.items():
        present = devices_by_id.get(device_id)
        same_device = present and present["vendor"] == saved.get("vendor") and present["product"] == saved.get("product")
        if not same_device:
            # Bus/address pairs are reused by Linux. Keep the old VM-owned device
            # separately so Detach can never accidentally target a newly plugged-in
            # device that inherited the same address.
            row_id = f"attached-{saved['qemu_id']}" if present and saved.get("qemu_id") else device_id
            if present:
                present["available_on_host"] = False
            devices_by_id[row_id] = {
                **saved,
                "id": row_id,
                "attached": True,
                "attached_to_running_vm": vm["state"] == "running",
                "available_on_host": False,
            }
        else:
            present["available_on_host"] = True
    for device in devices_by_id.values():
        device.setdefault("available_on_host", True)
        description = device.get("description", "")
        if device.get("vendor") == "05ac" and re.search(
            r"iphone|ipad|mobile device|\bdfu\b|recovery mode", description, re.IGNORECASE
        ):
            device["device_type"] = "Apple iPhone/iPad"
            device["connection_hint"] = (
                "Unlock the iPhone or iPad before connecting. If macOS asks, tap Trust and "
                "enter the passcode; keep it unlocked while it first appears."
            )
        elif device.get("vendor") == "05ac":
            device["device_type"] = "Apple USB device"
            device["connection_hint"] = (
                "If this is an iPhone or iPad, unlock it before connecting and tap Trust in macOS if prompted."
            )
        else:
            device["device_type"] = "USB device"
            device["connection_hint"] = ""
    attached_apple_ports = {
        (saved.get("bus"), saved.get("host_port")): saved
        for saved in state.values() if saved.get("vendor") == "05ac" and saved.get("host_port")
    }
    for device in devices_by_id.values():
        previous = attached_apple_ports.get((device.get("bus"), device.get("host_port")))
        if device.get("vendor") == "05ac" and not device.get("attached") and previous:
            device["connection_hint"] = (
                "This iPhone or iPad reappeared after its USB mode changed. Connect this entry "
                "to replace the earlier connection and finish the handoff."
            )
    try:
        management.remember_usb(CONFIG_DIR, devices_by_id.values())
    except OSError:
        pass
    return list(devices_by_id.values())


def usb_capacity(name: str) -> dict:
    """Count manager-owned physical devices; QEMU's virtual inputs are not recorded here."""
    attached = read_usb_state().get(valid_name(name), {})
    used = sum(
        1 for device in attached.values()
        if (device.get("qemu_id") or device.get("managed_by_reims")) and not device.get("virtual_input")
    )
    return {"used": used, "limit": USB_PASSTHROUGH_LIMIT, "virtual_inputs_counted": False}


class QMP:
    def __init__(self, socket_path: str):
        self.socket_path = socket_path
        self.sock: socket.socket | None = None
        self.stream = None
        self.sequence = 0

    def __enter__(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(5)
        try:
            self.sock.connect(self.socket_path)
            self.stream = self.sock.makefile("rwb", buffering=0)
            self._read_message()  # QMP greeting
            self.call("qmp_capabilities")
            return self
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            self.__exit__(None, None, None)
            raise ManagerError(f"Could not connect to the running VM's QMP socket: {exc}") from exc

    def __exit__(self, *_):
        if self.stream:
            self.stream.close()
        if self.sock:
            self.sock.close()

    def _read_message(self) -> dict:
        assert self.stream is not None
        line = self.stream.readline()
        if not line:
            raise ManagerError("QEMU closed the monitor connection.")
        return json.loads(line.decode("utf-8"))

    def call(self, command: str, arguments: dict | None = None):
        assert self.stream is not None
        self.sequence += 1
        request = {"execute": command, "id": self.sequence}
        if arguments is not None:
            request["arguments"] = arguments
        self.stream.write((json.dumps(request) + "\r\n").encode("utf-8"))
        while True:
            response = self._read_message()
            if response.get("id") != self.sequence:
                continue  # Ignore asynchronous QMP events.
            if "error" in response:
                description = response["error"].get("desc", "QEMU rejected the request")
                raise ManagerError(description)
            return response.get("return", {})


def qmp_hmp(qmp: QMP, command: str) -> str:
    """Run a read-only HMP inspection command through QMP."""
    result = qmp.call("human-monitor-command", {"command-line": command})
    return result if isinstance(result, str) else str(result)


def usb_diagnostics(name: str) -> dict:
    if WINDOWS_HOST:
        raise ManagerError("USB diagnostics are available on Linux hosts only in this release.")
    vm = get_vm(name)
    if vm["state"] != "running":
        raise ManagerError("Start the VM before checking its USB bus.")
    state = read_usb_state().get(name, {})
    with QMP(str(qmp_path(vm))) as qmp:
        guest_usb = qmp_hmp(qmp, "info usb")
        tree = qmp_hmp(qmp, "info qtree")
    active = []
    for device in state.values():
        qemu_id = device.get("qemu_id")
        if not qemu_id:
            continue
        matches = [
            index for index, line in enumerate(tree.splitlines())
            if qemu_id in line
        ]
        if matches:
            lines = tree.splitlines()
            for index in matches:
                active.extend(lines[max(0, index - 1): min(len(lines), index + 12)])
        else:
            active.append(f"{qemu_id}: not present in QEMU's device tree")
    return {
        "guest_usb": guest_usb.strip() or "QEMU reports no guest USB devices.",
        "hotplug_bus": next(
            (bus for bus in ("hostpass.0", "xhci.0", "usb-bus.0")
             if re.search(rf"(?m)^\s*bus:\s*{re.escape(bus)}\s*$", tree)),
            None,
        ),
        "passthrough_devices": "\n".join(dict.fromkeys(active)) or "No USB passthrough devices are recorded.",
    }


def qmp_path(vm: dict) -> Path:
    directory = Path(vm["dir"]).expanduser()
    if not directory.is_absolute() or not directory.is_dir():
        raise ManagerError("Reims did not report a usable VM directory.")
    return directory / "qmp.sock"


def unmount_matching_usb_mount(device: dict) -> list[str]:
    """Unmount matching GVFS MTP/GPhoto2 mounts for this exact USB address."""
    gio = shutil.which("gio")
    if not gio:
        return []
    try:
        result = subprocess.run(
            [gio, "mount", "-l"], check=False, capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ManagerError(f"Could not check Mint's phone mounts: {exc}") from exc
    if result.returncode:
        raise ManagerError((result.stderr or "Could not check Mint's phone mounts.").strip())

    bus = int(device["bus"])
    address = int(device["address"])
    # GVFS encodes USB locations in MTP and GPhoto2 URIs as [usb:BBB,DDD].
    expected = re.compile(rf"^(?:mtp|gphoto2)://\[usb:0*{bus},0*{address}\]/?$", re.IGNORECASE)
    serial = ""
    node = usb_sysfs_node(device)
    if node:
        try:
            serial = (node / "serial").read_text().strip().lower().replace("-", "")
        except OSError:
            pass
    mounts = []
    for line in result.stdout.splitlines():
        for uri in re.findall(r"(?:afc|mtp|gphoto2)://[^\s]+", line, re.IGNORECASE):
            normalized = uri.lower().replace("-", "")
            if expected.fullmatch(uri) or (serial and serial in normalized):
                mounts.append(uri)
    for uri in dict.fromkeys(mounts):
        # GVFS lists a mount more than once. Unmounting one URI can also
        # remove its shadow mount before the next URI is processed.
        current = subprocess.run([gio, "mount", "-l"], capture_output=True, text=True, timeout=10)
        if uri not in current.stdout:
            continue
        try:
            unmounted = subprocess.run(
                [gio, "mount", "-u", uri],
                check=False,
                capture_output=True,
                text=True,
                timeout=20,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ManagerError(f"Could not unmount this phone from Mint: {exc}") from exc
        if unmounted.returncode:
            detail = (unmounted.stderr or unmounted.stdout or "Mount is busy.").strip()
            raise ManagerError(
                f"Mint still has this phone mounted ({detail}). Close its file window or "
                "finish any transfer, then try Attach again."
            )
    return list(dict.fromkeys(mounts))


def prepare_apple_usb(name: str, device: dict) -> list[str]:
    """Suspend the host Apple service and release this phone's GVFS mounts."""
    stopped = False
    if usbmuxd_active():
        set_usbmuxd("stop")
        host_state = read_usb_host_state()
        host_state[name] = True
        write_usb_host_state(host_state)
        stopped = True
    try:
        return unmount_matching_usb_mount(device)
    except Exception:
        if stopped:
            restore_usbmuxd_if_needed(name, {})
        raise


def usb_node_path(device: dict) -> Path:
    return Path("/dev/bus/usb") / f"{int(device['bus']):03d}" / f"{int(device['address']):03d}"


def usb_node_matches(device: dict) -> bool:
    """Confirm the transient USB address still belongs to the selected device."""
    return usb_sysfs_node(device) is not None


def usb_sysfs_node(device: dict) -> Path | None:
    for node in Path("/sys/bus/usb/devices").glob("*"):
        try:
            bus = int((node / "busnum").read_text().strip())
            address = int((node / "devnum").read_text().strip())
            vendor = (node / "idVendor").read_text().strip().lower()
            product = (node / "idProduct").read_text().strip().lower()
        except (OSError, ValueError):
            continue
        if (bus, address, vendor, product) == (
            int(device["bus"]), int(device["address"]),
            str(device["vendor"]).lower(), str(device["product"]).lower(),
        ):
            return node.resolve()
    return None


def usb_host_port(device: dict) -> str | None:
    """Return the physical USB port path, which can survive a USB address change."""
    node = usb_sysfs_node(device)
    if node is None:
        return None
    try:
        port = (node / "devpath").read_text(encoding="ascii").strip()
    except OSError:
        return None
    return port or None


def usb_storage_mounts(device: dict) -> list[tuple[str, str]]:
    """Find mounted volumes belonging to this USB disk without changing host state."""
    usb_root = usb_sysfs_node(device)
    if usb_root is None:
        raise ManagerError("That USB device disconnected or changed identity. Scan and retry.")
    lsblk = shutil.which("lsblk")
    if not lsblk:
        raise ManagerError("Cannot safely prepare USB storage because lsblk is missing.")
    try:
        result = subprocess.run(
            [lsblk, "--json", "--tree", "--paths", "--output", "PATH,TYPE,MOUNTPOINTS"],
            check=False, capture_output=True, text=True, timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ManagerError(f"Could not check whether this USB drive is mounted: {exc}") from exc
    if result.returncode:
        raise ManagerError((result.stderr or "Could not inspect mounted drives.").strip())
    try:
        block_devices = json.loads(result.stdout).get("blockdevices", [])
    except (json.JSONDecodeError, AttributeError) as exc:
        raise ManagerError("Linux returned an unreadable list of mounted drives.") from exc

    def is_selected_usb(path: str) -> bool:
        block_name = Path(path).name
        try:
            block_sysfs = (Path("/sys/class/block") / block_name / "device").resolve(strict=True)
            return block_sysfs.is_relative_to(usb_root)
        except (OSError, ValueError):
            return False

    def mounted_paths(tree: list[dict], on_selected_disk: bool = False) -> list[tuple[str, str]]:
        found = []
        for item in tree:
            if not isinstance(item, dict):
                continue
            path = item.get("path")
            children = item.get("children") or []
            selected_disk = on_selected_disk or bool(path and is_selected_usb(path))
            if selected_disk:
                found.extend(mounted_paths(children, True))
                points = item.get("mountpoints") or []
                if isinstance(points, str):
                    points = [points]
                for mountpoint in points:
                    if mountpoint:
                        found.append((path, str(mountpoint)))
            else:
                found.extend(mounted_paths(children, False))
        return found

    return mounted_paths(block_devices)


def unmount_usb_storage(device: dict) -> list[str]:
    """Safely unmount mounted partitions on this USB disk before QEMU opens it."""
    mounts = usb_storage_mounts(device)
    if not mounts:
        return []
    udisksctl = shutil.which("udisksctl")
    if not udisksctl:
        mountpoint = mounts[0][1]
        raise ManagerError(
            f"Linux has this drive mounted at {mountpoint}, but udisksctl is missing. "
            "Safely eject it in Linux Files, then reconnect it to the VM."
        )
    released = []
    for block_path, mountpoint in mounts:
        try:
            result = subprocess.run(
                [udisksctl, "unmount", "--block-device", block_path],
                check=False, capture_output=True, text=True, timeout=45,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ManagerError(f"Could not safely unmount {mountpoint}: {exc}") from exc
        if result.returncode:
            detail = (result.stderr or result.stdout or "The volume is busy.").strip()
            raise ManagerError(
                f"Linux could not safely release {mountpoint} ({detail}). Close files using "
                "the drive, wait for transfers to finish, then connect it again."
            )
        released.append(mountpoint)
    return released


def usb_hotplug_bus(tree: str) -> str:
    """Select an existing USB bus, preferring a dedicated passthrough controller."""
    available = set(re.findall(r"(?m)^\s*bus:\s*([A-Za-z0-9_.-]+)\s*$", tree))
    for bus in ("hostpass.0", "xhci.0", "usb-bus.0"):
        if bus in available:
            return bus
    raise ManagerError(
        "This running VM has no USB controller bus available for passthrough. "
        "Stop it, add a USB controller in Reims, and start it again."
    )


def grant_temporary_usb_access(device: dict, path: Path) -> None:
    """Use the desktop authorization prompt to grant this user access to one USB node."""
    if os.access(path, os.R_OK | os.W_OK):
        return
    if not path.exists():
        raise ManagerError("The USB device disconnected or changed address. Rescan and retry.")
    pkexec = shutil.which("pkexec")
    setfacl = shutil.which("setfacl")
    if not pkexec or not setfacl:
        raise ManagerError(
            f"Your account cannot access {path}, and this system lacks pkexec or setfacl "
            "for a temporary permission prompt. No changes were made."
        )
    try:
        result = subprocess.run(
            [pkexec, setfacl, "-m", f"u:{os.getuid()}:rw", str(path)],
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except subprocess.TimeoutExpired as exc:
        raise ManagerError("The USB permission prompt timed out; no system rule was created.") from exc
    except OSError as exc:
        raise ManagerError(f"Could not request temporary USB access: {exc}") from exc
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()
        if result.returncode in (126, 127) or not detail:
            detail = "Authorization was canceled or denied."
        raise ManagerError(f"Temporary access was not granted: {detail}")
    if not path.exists():
        raise ManagerError("The device changed address during authorization. Rescan and retry.")
    if not os.access(path, os.R_OK | os.W_OK):
        raise ManagerError("Mint did not grant access to this device; no persistent rule was created.")


def usb_action(name: str, action: str, device_id: str) -> str:
    if WINDOWS_HOST:
        raise ManagerError("USB passthrough is not available in the Windows host build yet. VM keyboard and mouse work normally.")
    # QMP hotplug and the on-disk attachment record must be updated as one
    # operation. Serializing clicks avoids two requests attaching the same node.
    if not USB_ACTION_LOCK.acquire(blocking=False):
        raise ManagerError("A USB action is already in progress. Wait for it to finish, then try again.")
    try:
        return _usb_action_locked(name, action, device_id)
    finally:
        USB_ACTION_LOCK.release()


def _usb_action_locked(name: str, action: str, device_id: str) -> str:
    name = valid_name(name)
    if not isinstance(device_id, str) or not (
        USB_DEVICE_ID_RE.fullmatch(device_id)
        or re.fullmatch(r"attached-reims_usb_[a-f0-9]{12}", device_id)
    ):
        raise ManagerError("Invalid USB device selection.")
    vm = get_vm(name)
    if vm["state"] != "running":
        raise ManagerError("Start the VM before changing its USB devices.")
    devices = {device["id"]: device for device in list_usb_devices(name)}
    state = read_usb_state()
    attached = state.setdefault(name, {})
    if action == "detach":
        saved = attached.get(device_id)
        if saved and saved.get("managed_by_reims"):
            # The original product may now be absent after an iOS mode change.
            # Reims also lists saved devices that are currently unplugged by ID.
            original_id = f"{saved['vendor']}:{saved['product']}"
            output = run_reims("usb", name, "--remove", original_id, timeout=90)
            del attached[device_id]
            write_usb_state(state)
            return output or "Apple device returned to the host."
    with QMP(str(qmp_path(vm))) as qmp:
        if action == "attach":
            device = devices.get(device_id)
            if device is None:
                raise ManagerError("That USB device is no longer connected to the host.")
            if device.get("already_represented"):
                raise ManagerError(device.get("connection_hint") or "This USB device is already connected to the VM.")
            if device_id in attached:
                raise ManagerError("That device is already attached to this VM.")
            previous = []
            if device.get("vendor") == "05ac" and device.get("host_port"):
                previous = [(key, saved) for key, saved in attached.items()
                            if saved.get("vendor") == "05ac" and saved.get("bus") == device.get("bus")
                            and saved.get("host_port") == device.get("host_port")]
                for key, saved in previous:
                    if saved.get("qemu_id"):
                        try:
                            qmp.call("device_del", {"id": saved["qemu_id"]})
                        except ManagerError as exc:
                            if "not found" not in str(exc).lower():
                                raise
                    elif saved.get("managed_by_reims"):
                        run_reims("usb", name, "--remove", f"{saved['vendor']}:{saved['product']}", timeout=90)
                    del attached[key]
                if previous:
                    write_usb_state(state)
            capacity = usb_capacity(name)
            if capacity["used"] >= capacity["limit"]:
                raise ManagerError(
                    f"All {capacity['limit']} physical USB passthrough slots are in use. "
                    "Return a device to Linux first. The VM's virtual keyboard and mouse do not count."
                )
            hotplug_bus = usb_hotplug_bus(qmp_hmp(qmp, "info qtree"))
            usb_node = usb_node_path(device)
            if not usb_node.exists() or not usb_node_matches(device):
                raise ManagerError(
                    "That USB device disconnected or changed identity. Reconnect it, scan again, and retry."
                )
            storage_mounts = unmount_usb_storage(device)
            try:
                grant_temporary_usb_access(device, usb_node)
            except ManagerError as exc:
                if storage_mounts:
                    raise ManagerError(
                        f"{exc} The drive volume was safely unmounted from Linux; open it again "
                        "in Files if you cancel the connection."
                    ) from exc
                raise
            host_mounts = prepare_apple_usb(name, device) if device["vendor"] == "05ac" else unmount_matching_usb_mount(device)
            if not usb_node.exists() or not usb_node_matches(device):
                if device["vendor"] == "05ac":
                    restore_usbmuxd_if_needed(name, read_usb_state().get(name, {}))
                raise ManagerError("The USB device changed while connecting. Reconnect it and scan again.")
            qemu_id = f"reims_usb_{uuid.uuid4().hex[:12]}"
            qemu_device = {
                "driver": "usb-host",
                "id": qemu_id,
                "bus": hotplug_bus,
            }
            if device["vendor"] == "05ac" and device.get("host_port"):
                # iOS can re-enumerate at a new bus address on the same physical
                # port. Match that port and identity instead of a stale address.
                qemu_device.update({
                    "hostbus": device["bus"],
                    "hostport": device["host_port"],
                    "vendorid": int(device["vendor"], 16),
                })
            else:
                qemu_device["hostbus"] = device["bus"]
                qemu_device["hostaddr"] = device["address"]
            # iOS devices can be reset into their deactivated USB configuration
            # by the guest. Keep the default reset behavior for other USB devices.
            if device["vendor"] == "05ac":
                qemu_device["guest-reset"] = False
                qemu_device["reset-on-close"] = False
            try:
                qmp.call("device_add", qemu_device)
            except ManagerError as exc:
                detail = str(exc)
                if "permission" in detail.lower() or "access denied" in detail.lower():
                    detail += (
                        " Mint's USB permissions do not allow QEMU to open this device. "
                        "This manager will not change system permissions."
                    )
                if storage_mounts:
                    detail += (
                        f" Linux safely unmounted {', '.join(storage_mounts)} before this attempt; "
                        "open the drive in Files to return it to Linux."
                    )
                elif host_mounts:
                    detail += " Its matching Mint mounts were released. Reconnect the phone to restore host access."
                else:
                    detail += (
                        " Close any host app using the device. If it still fails, disconnect it, "
                        "reconnect it, scan again, and retry."
                    )
                if device["vendor"] == "05ac":
                    state_for_vm = read_usb_state().get(name, {})
                    restore_usbmuxd_if_needed(name, state_for_vm)
                raise ManagerError(detail) from exc
            attached[device_id] = {**device, "qemu_id": qemu_id, "virtual_input": False}
            write_usb_state(state)
            released = [*storage_mounts, *host_mounts]
            suffix = f" Linux released {', '.join(released)}." if released else ""
            return (
                f"{device['description']} was assigned to the VM."
                f"{suffix} If an iPhone reappears as another USB entry, connect that entry once. "
                "Unlock it and accept Trust in macOS if prompted."
            )
        if action == "detach":
            state_key = device_id if device_id in attached else next(
                (key for key, value in attached.items() if f"attached-{value.get('qemu_id')}" == device_id),
                None,
            )
            saved = attached.get(state_key) if state_key else None
            if saved is None:
                raise ManagerError("That device is not recorded as attached to this VM.")
            qmp.call("device_del", {"id": saved["qemu_id"]})
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if saved["qemu_id"] not in qmp_hmp(qmp, "info qtree"):
                    break
                time.sleep(0.2)
            else:
                raise ManagerError(
                    "QEMU has not finished removing this USB device yet. It remains marked "
                    "as attached; wait a few seconds and press Detach again."
                )
            del attached[state_key]
            write_usb_state(state)
            if saved.get("vendor") == "05ac":
                restore_usbmuxd_if_needed(name, attached)
            return "Device returned to Linux. You can use or mount it in Mint again."
    raise ManagerError("Unknown USB action.")


def apply_settings(name: str, payload: dict) -> str:
    name = valid_name(name)
    vm = get_vm(name)
    if vm["state"] != "stopped":
        raise ManagerError("The VM must be stopped and healthy before changing its saved settings.")
    try:
        cpus = int(payload.get("cpus", 4))
        memory = int(payload.get("memory", 16))
    except (TypeError, ValueError) as exc:
        raise ManagerError("CPU and memory values must be numbers.") from exc
    resources = host_resources()
    if cpus < 1 or cpus > resources["cpus"]:
        raise ManagerError(f"Choose between 1 and {resources['cpus']} CPU cores.")
    if memory not in (4, 8, 12, 16) or memory > resources["max_vm_memory_gb"]:
        raise ManagerError(f"Choose 4, 8, 12, or 16 GB of RAM, up to {resources['max_vm_memory_gb']} GB for this host.")
    resolution = payload.get("resolution", "host")
    if resolution not in ("host", "1920x1080", "1600x900", "1280x800", "1280x720"):
        raise ManagerError("Choose a supported resolution.")
    refresh = payload.get("refresh")
    if refresh is not None:
        refresh = str(refresh)
        if refresh not in ("host", "60", "120"):
            raise ManagerError("Choose host refresh, 60 Hz, or 120 Hz.")
    gpu = str(payload.get("gpu", "auto"))
    if not re.fullmatch(r"(?:auto|[1-9][0-9]*|[A-Za-z0-9 _().:-]+|/[^\s]+\.json)", gpu):
        raise ManagerError("Invalid GPU selection.")
    borderless = bool(payload.get("borderless", True))
    audio = bool(payload.get("audio", True))
    network = bool(payload.get("network", True))
    logs = bool(payload.get("logs", False))
    graphics = payload.get("graphics", "reims-vgpu")
    if graphics not in ("reims-vgpu", "vmware-svga"):
        raise ManagerError("Choose Reims vGPU or QEMU VMware SVGA graphics.")
    args = [
        "set", name,
        "--cpus", str(cpus),
        "--memory", f"{memory}G",
        "--graphics", graphics,
        "--resolution", resolution,
        "--borderless", "true" if borderless else "false",
        "--audio", "true" if audio else "false",
        "--network", "true" if network else "false",
        "--logs", "true" if logs else "false",
        "--gpu", gpu,
    ]
    if refresh is not None:
        args.extend(["--refresh-rate", "auto" if refresh == "host" else refresh])
    if "displays" in payload and graphics == "reims-vgpu" and "displays" in supported_settings():
        displays = int(payload["displays"])
        if displays not in (1, 2, 3, 4):
            raise ManagerError("Choose between 1 and 4 displays.")
        args.extend(["--displays", str(displays)])
    if payload.get("disk_controller") not in (None, "", "keep") and "disk-controller" in supported_settings():
        controller = payload["disk_controller"]
        if controller not in ("ahci", "nvme", "virtio"):
            raise ManagerError("Choose a supported disk controller.")
        args.extend(["--disk-controller", controller])
    for key, flag, maximum in (("stop_timeout", "--stop-timeout", 86400),):
        if key in payload and flag.removeprefix("--") in supported_settings():
            value = int(payload[key])
            if not 0 <= value <= maximum:
                raise ManagerError(f"{key.replace('_', ' ').title()} must be between 0 and {maximum}.")
            args.extend([flag, str(value)])
    if "ssh_port" in payload and "ssh-port" in supported_settings():
        port = int(payload["ssh_port"])
        if not 0 <= port <= 65535:
            raise ManagerError("SSH port must be between 0 and 65535.")
        args.extend(["--ssh-port", str(port)])
    for key, flag, choices in (
        ("audio_backend", "--audio-backend", ("auto", "pipewire", "pa", "alsa", "none")),
        ("audio_input", "--audio-input", ("default", "off")),
        ("audio_output", "--audio-output", ("default", "off")),
        ("webcam", "--webcam", ("off", "default")),
    ):
        if payload.get(key) and flag.removeprefix("--") in supported_settings():
            if payload[key] not in choices:
                raise ManagerError(f"Choose a supported {key.replace('_', ' ')}.")
            args.extend([flag, payload[key]])
    if "wireless" in payload:
        if "wireless" in supported_settings():
            args.extend(["--wireless", "true" if payload["wireless"] else "false"])
    return run_reims(*args)


def _do_action(name: str, action: str) -> str:
    name = valid_name(name)
    if action == "start":
        require_supported_host()
        vm = get_vm(name)
        if vm["state"] == "running":
            if not guest_link_configured(vm["details"]):
                raise ManagerError("Stop this VM and start it from Reims Manager once to enable Reims Link.")
            return "Reims Link is ready in the running VM."
        folder = load_shared_folders().get(name) or shared_folder_path(vm["details"])
        if folder:
            checked_shared_folder(folder)
            saved_folders = load_shared_folders()
            if name not in saved_folders:
                saved_folders[name] = str(Path(folder).resolve())
                save_shared_folders(saved_folders)
            if smbd_path() and not shared_folder_path(vm["details"]):
                configure_shared_folder(name, folder)
        ensure_guest_link_args(name)
        output = run_reims("start", name, timeout=180)
        firstboot = arm_firstboot_state(vm)
        mark_arm_firstboot_attempt(vm)
        if firstboot["pending"]:
            return (output + "\n" if output else "") + (
                "macOS 27 first boot: after the VM resets or shows the APFS boot-object error, "
                "stop it and choose Finish first-boot setup in Reims Manager, then start it again. "
                f"Reims Link is available in macOS at {GUEST_LINK_IP}:{GUEST_LINK_PORT}."
            )
        return (output + "\n" if output else "") + (
            f"Reims Link is available in macOS at {GUEST_LINK_IP}:{GUEST_LINK_PORT}."
        )
    if action == "stop":
        result = run_reims("stop", name, timeout=120)
        release_vm_usb_state(name)
        return result
    if action == "force-stop":
        result = run_reims("stop", name, "--force", timeout=30)
        release_vm_usb_state(name)
        return result
    raise ManagerError("Unknown VM action.")


def do_action(name: str, action: str) -> str:
    try:
        result = _do_action(name, action)
    except ManagerError as exc:
        log_operation(action, name, False, str(exc))
        raise
    log_operation(action, name, True)
    return result


def dashboard():
    rows = list_vms()
    resources = host_resources()
    try:
        gpus = gpu_list()
    except ManagerError:
        gpus = []
    host_counters, _ = management.host_sample()
    return {"host": resources, "host_counters": host_counters, "requirements": check_host_requirements(), "gpus": gpus,
            "vms": [{"name": v["name"], "state": v["state"], "pid": v.get("pid"),
                     "cpus": v["details"].get("cpus"), "memory": v["details"].get("memory"),
                     "graphics": v["details"].get("graphics")} for v in rows],
            "warnings": (["Host VM storage has less than 10 GiB free."]
                         if resources["free_disk_gb"] < 10 else [])}


def format_dashboard(data):
    host = data["host"]
    lines = ["HOST", f"Logical CPUs: {host['cpus']}  •  RAM: {host['memory_gb']} GiB",
             f"Free VM storage: {host['free_disk_gb']} GiB", "", "VIRTUAL MACHINES"]
    for vm in data["vms"]:
        lines.append(f"{vm['name']}  •  {vm['state'].upper()}  •  {vm.get('cpus') or '?'} CPUs  •  {vm.get('memory') or '?'} RAM")
    if not data["vms"]:
        lines.append("No registered VMs.")
    lines.extend(["", "GPUs"])
    lines.extend(g["label"] for g in data["gpus"])
    if not data["gpus"]:
        lines.append("GPU information unavailable.")
    lines.extend(data["warnings"])
    return "\n".join(lines)


def display_profile(name, profile_name, values=None):
    """Save display preferences locally, or apply them through the installed Reims CLI."""
    name = valid_name(name)
    profile_name = management.snapshot_name(profile_name)
    path = CONFIG_DIR / "display-profiles.json"
    if values is not None:
        resolution = str(values.get("resolution", "host"))
        if resolution not in ("host", "1920x1080", "1600x900", "1280x800", "1280x720"):
            raise ManagerError("Unsupported display resolution.")
        displays = int(values.get("displays", 1))
        if displays not in (1, 2, 3, 4):
            raise ManagerError("Choose 1–4 displays.")
        with management._lock:
            profiles = management.read_json(path, {})
            profiles[profile_name] = {"resolution": resolution, "displays": displays,
                "borderless": bool(values.get("borderless", True)), "refresh": str(values.get("refresh", "host"))}
            management.write_json(path, profiles)
        return "Display profile saved."
    profiles = management.read_json(path, {})
    if profile_name not in profiles:
        raise ManagerError("Display profile not found.")
    if get_vm(name)["state"] != "stopped":
        raise ManagerError("Stop the VM before applying a display profile.")
    values = profiles[profile_name]
    supported = supported_settings()
    args = ["set", name, "--resolution", values["resolution"], "--borderless",
            "true" if values["borderless"] else "false"]
    if "displays" in supported:
        args.extend(["--displays", str(values["displays"])])
    if "refresh-rate" in supported:
        args.extend(["--refresh-rate", "auto" if values["refresh"] == "host" else values["refresh"]])
    result = run_reims(*args)
    log_operation("display profile", name, True)
    return result


_previous_vm_states = {}
_automation_lock = threading.Lock()
_host_sample = None
_last_alerts = set()


def run_due_automation():
    """Optional schedules run only while Manager is open. Never overwrite backups."""
    global _host_sample, _last_alerts
    if not _automation_lock.acquire(blocking=False):
        return
    try:
        counters, _host_sample = management.host_sample(_host_sample)
        alerts = set(management.resource_alerts(CONFIG_DIR, counters))
        for alert in alerts - _last_alerts:
            log_operation("resource alert", "host", False, alert)
        _last_alerts = alerts
        rules = management.automation_rules(CONFIG_DIR)
        restart_vms = {r.get("vm") for r in rules if r.get("action") == "restart-on-crash"}
        if restart_vms:
            states = {v["name"]: v["state"] for v in list_vms()}
            for name in restart_vms:
                # Only restart a VM reported broken after it was running.
                if _previous_vm_states.get(name) == "running" and states.get(name) == "broken":
                    try:
                        do_action(name, "start")
                    except ManagerError as exc:
                        log_operation("restart", name, False, str(exc))
            _previous_vm_states.update(states)
        for rule in management.claim_due_rules(CONFIG_DIR):
            try:
                vm = get_vm(rule["vm"])
                if rule["action"] == "backup" and vm["state"] == "stopped":
                    folder = Path(rule["destination"]).expanduser()
                    filename = f"{valid_name(rule['vm'])}-{uuid.uuid4().hex}.reims-backup.zip"
                    backup_vm(rule["vm"], folder / filename)
                elif (rule["action"] == "start" and vm["state"] == "stopped") or (
                        rule["action"] == "stop" and vm["state"] == "running"):
                    do_action(rule["vm"], rule["action"])
            except (ManagerError, OSError, ValueError, KeyError) as exc:
                log_operation("automation", rule.get("vm", ""), False, str(exc))
    finally:
        _automation_lock.release()


def apply_usb_profiles():
    """Attach only explicitly opted-in, unambiguous devices to running VMs."""
    if WINDOWS_HOST:
        return
    for vm in list_vms():
        if vm["state"] != "running":
            continue
        profiles = management.usb_profiles(CONFIG_DIR, vm["name"])
        if not any(profiles.values()):
            continue
        try:
            devices = list_usb_devices(vm["name"])
            for key, enabled in profiles.items():
                matches = [d for d in devices if f"{d.get('vendor')}:{d.get('product')}" == key
                           and d.get("available_on_host", True) and not d.get("attached")]
                if enabled and len(matches) == 1 and not any(d.get("attached") and
                        f"{d.get('vendor')}:{d.get('product')}" == key for d in devices):
                    usb_action(vm["name"], "attach", matches[0]["id"])
        except (ManagerError, OSError) as exc:
            log_operation("automatic USB", vm["name"], False, str(exc))


def network_overview(name):
    vm = get_vm(name)
    details = vm["details"]
    config = read_vm_config(Path(vm["dir"]).expanduser())
    network = config.get("network", {})
    return {"enabled": network.get("enabled", True), "mode": "QEMU user networking (NAT)",
            "forwards": network.get("forwards", []), "guest_ip": None,
            "compatibility": "Bridged networking is not exposed by the installed Reims CLI.",
            "summary": details.get("network", "Unknown")}


def test_guest_link(name):
    vm = get_vm(name)
    if vm["state"] != "running":
        return {"connected": False, "message": "Start the VM to test its Link connection."}
    return {"connected": guest_link_configured(vm["details"]),
            "message": "Private Link adapter configuration checked. Guest reports appear after Reims Link connects."}


def display_layout(name, resolutions, refresh="auto", borderless=True):
    vm = get_vm(name)
    if vm["state"] != "stopped":
        raise ManagerError("Stop the VM before changing its display layout.")
    if not isinstance(resolutions, list) or not 1 <= len(resolutions) <= 4:
        raise ManagerError("Choose one to four display resolutions.")
    for value in resolutions:
        if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{2,3}x[1-9][0-9]{2,3}", value):
            raise ManagerError("Use WIDTHxHEIGHT for each display.")
    if refresh != "auto" and not re.fullmatch(r"[0-9]{2,3}(?:\.[0-9]{1,2})?", str(refresh)):
        raise ManagerError("Use auto or a numeric refresh rate.")
    if vm["details"].get("graphics", "").startswith("vmware") and len(resolutions) != 1:
        raise ManagerError("VMware SVGA supports one display.")
    args = ["set", name, "--resolution", ",".join(resolutions), "--displays", str(len(resolutions)),
            "--borderless", str(bool(borderless)).lower()]
    if "refresh-rate" in supported_settings():
        args += ["--refresh-rate", str(refresh)]
    result = run_reims(*args)
    log_operation("display layout", name, True)
    return result


def benchmark_host():
    """A short host CPU throughput sample, without touching VM disks."""
    import hashlib
    start = time.monotonic()
    block = bytes(1024 * 1024)
    count = 0
    while time.monotonic() - start < 0.5:
        hashlib.sha256(block).digest()
        count += 1
    elapsed = time.monotonic() - start
    return {"test": "Host SHA-256 throughput", "MiB_per_second": round(count / elapsed, 1),
            "note": "Measures the host CPU only. Guest performance requires an in-guest benchmark."}


def network_test(name):
    overview = network_overview(name)
    vm = get_vm(name)
    guest = management.read_json(CONFIG_DIR / "guest-network.json", {}).get(name, {})
    return {"network": overview, "link_configuration": test_guest_link(name), "vm_state": vm["state"],
            "guest_network": guest, "note": "Guest addresses are reported when Reims Link connects."}


def installation_library():
    return run_reims("downloads", timeout=60)


def recovery_assistance(name):
    vm = get_vm(name)
    first = arm_firstboot_state(vm)
    return {"vm": name, "state": vm["state"], "installer": vm["details"].get("installer", "none"),
            "first_boot": first, "guidance": "In macOS Recovery, use Disk Utility to inspect the VM disk. "
            "Erasing a disk deletes its contents. Attach or eject an installer from the VM overview."}


def set_port_forwards(name, rules):
    name = valid_name(name)
    if get_vm(name)["state"] != "stopped":
        raise ManagerError("Stop the VM before changing networking.")
    if "forward" not in supported_settings():
        raise ManagerError("This Reims version does not support port forwarding.")
    if not isinstance(rules, list) or len(rules) > 32:
        raise ManagerError("Use at most 32 port forwarding rules.")
    args = []
    used = set()
    for rule in rules:
        try:
            protocol, host, guest = rule
            host, guest = int(host), int(guest)
        except (TypeError, ValueError) as exc:
            raise ManagerError("Enter a protocol and two numeric ports per rule.") from exc
        if protocol not in ("tcp", "udp") or not 1 <= host <= 65535 or not 1 <= guest <= 65535:
            raise ManagerError("Use TCP or UDP and ports between 1 and 65535.")
        if (protocol, host) in used:
            raise ManagerError("Duplicate host port.")
        used.add((protocol, host))
        args.extend(["--forward", f"{protocol}:127.0.0.1:{host}-:{guest}"])
    result = run_reims("set", name, *(args or ["--forward", "none"]))
    log_operation("network", name, True)
    return result


def release_vm_usb_state(name: str) -> None:
    state = read_usb_state()
    attached = state.pop(name, {})
    if not WINDOWS_HOST:
        restore_usbmuxd_if_needed(name, attached)
    write_usb_state(state)


def gpu_list() -> list[dict]:
    output = run_reims("gpus", timeout=30)
    items = []
    for line in output.splitlines():
        match = re.match(r"\s*(\d+)\.\s+(.+?)\s+\[([0-9a-fA-F:]+)\]\s*(.*)$", line)
        if match:
            number, label, device_id, detail = match.groups()
            items.append({"number": number, "label": f"{label} [{device_id}]", "detail": detail.strip()})
    return items


def supported_settings() -> set[str]:
    global SET_HELP_CACHE
    if SET_HELP_CACHE is None:
        help_text = run_reims("help", "set", timeout=30)
        SET_HELP_CACHE = set(re.findall(r"(?m)^\s*--([a-z][a-z-]*)", help_text))
    return SET_HELP_CACHE


def host_clipboard(text=None):
    if WINDOWS_HOST:
        import tkinter
        root = tkinter.Tk()
        root.withdraw()
        try:
            if text is None:
                return root.clipboard_get()
            root.clipboard_clear()
            root.clipboard_append(text)
            root.update()
            return ""
        finally:
            root.destroy()
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy") and shutil.which("wl-paste"):
        command = ["wl-paste", "--no-newline"] if text is None else ["wl-copy"]
    elif shutil.which("xclip"):
        command = ["xclip", "-selection", "clipboard", "-o"] if text is None else ["xclip", "-selection", "clipboard"]
    else:
        raise ManagerError("Clipboard transfer needs wl-clipboard or xclip on Linux.")
    try:
        result = subprocess.run(command, input=text, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ManagerError("The host clipboard is unavailable.") from exc
    if result.returncode:
        raise ManagerError("The host clipboard is unavailable.")
    return result.stdout[:65536] if text is None else ""


def guest_link_dispatch(name: str, request: dict) -> dict:
    """Handle the small, explicit request set exposed to the macOS companion."""
    action = request.get("action")
    vm = get_vm(name)
    if vm["state"] != "running":
        raise ManagerError("This VM is not running.")
    if action == "status":
        addresses = request.get("addresses")
        if isinstance(addresses, list):
            import ipaddress
            clean = []
            for address in addresses[:16]:
                try:
                    clean.append(str(ipaddress.ip_address(address)))
                except ValueError:
                    continue
            with management._lock:
                path = CONFIG_DIR / "guest-network.json"
                records = management.read_json(path, {})
                records[name] = {"addresses": clean, "reported_at": time.time()}
                management.write_json(path, records)
        share = shared_folder_status(name)
        try:
            devices = list_usb_devices(name)
            usb_error = None
        except (ManagerError, OSError) as exc:
            devices, usb_error = [], str(exc)
        return {
            "ok": True,
            "protocol_version": 2,
            "host_version": APP_VERSION,
            "vm": name,
            "state": vm["state"],
            "share_url": share.get("share_url"),
            "share_available": bool(share_locations(name)),
            "share_message": share["message"],
            "locations": [{"id": key, "name": Path(path).name or key}
                          for key, path in share_locations(name).items() if Path(path).is_dir()],
            "devices": devices,
            "usb_error": usb_error,
            "capacity": usb_capacity(name),
        }
    if action == "clipboard.send":
        text = request.get("text")
        if not isinstance(text, str) or len(text.encode("utf-8")) > 65536:
            raise ManagerError("Clipboard text must be at most 64 KiB.")
        host_clipboard(text)
        return {"ok": True, "message": "Clipboard sent to Linux."}
    if action == "clipboard.read":
        return {"ok": True, "message": host_clipboard()}
    if action in ("usb.attach", "usb.detach"):
        device_id = request.get("id")
        if not isinstance(device_id, str):
            raise ManagerError("Choose a USB device first.")
        message = usb_action(name, action.split(".", 1)[1], device_id)
        return {
            "ok": True,
            "message": message,
            "devices": list_usb_devices(name),
            "capacity": usb_capacity(name),
        }
    if action == "file.list":
        root = share_root(name, request.get("location", "main"))
        relative = request.get("path", "")
        folder = root if not relative else share_member(root, relative)
        if not folder.is_dir():
            raise ManagerError("Choose a folder to browse.")
        entries = []
        for item in sorted(folder.iterdir(), key=lambda value: (not value.is_dir(), value.name.casefold()))[:500]:
            if item.is_symlink() or re.fullmatch(r"\.reims-upload-[a-f0-9]{32}\.part", item.name):
                continue
            entries.append({"name": item.name, "path": item.relative_to(root).as_posix(), "is_directory": item.is_dir(), "size": item.stat().st_size if item.is_file() else 0})
        return {"ok": True, "entries": entries, "path": relative}
    if action == "file.begin_upload":
        root = share_root(name, request.get("location", "main"))
        relative = request.get("path", "")
        target = share_member(root, relative, allow_missing=True)
        if target.exists() or not target.parent.is_dir():
            raise ManagerError("Destination already exists or its parent folder is missing.")
        upload_id = uuid.uuid4().hex
        temp_path = target.parent / f".reims-upload-{upload_id}.part"
        with temp_path.open("xb"):
            pass
        return {"ok": True, "upload_id": upload_id, "temp_path": temp_path.relative_to(root.resolve()).as_posix()}
    if action == "file.upload_status":
        root = share_root(name, request.get("location", "main"))
        temp_path = share_member(root, request.get("temp_path", ""))
        upload_id = request.get("upload_id", "")
        if not isinstance(upload_id, str) or not re.fullmatch(r"[a-f0-9]{32}", upload_id) or temp_path.name != f".reims-upload-{upload_id}.part":
            raise ManagerError("Invalid upload handle.")
        return {"ok": True, "size": temp_path.stat().st_size}
    if action == "file.upload_chunk":
        root = share_root(name, request.get("location", "main"))
        temp_path = share_member(root, request.get("temp_path", ""))
        upload_id = request.get("upload_id", "")
        if not isinstance(upload_id, str) or not re.fullmatch(r"[a-f0-9]{32}", upload_id) or temp_path.name != f".reims-upload-{upload_id}.part":
            raise ManagerError("Invalid upload handle.")
        encoded = request.get("data", "")
        if not isinstance(encoded, str) or len(encoded) > 5_600_000:
            raise ManagerError("Upload chunk is too large.")
        try:
            chunk = base64.b64decode(encoded, validate=True)
        except (ValueError, base64.binascii.Error) as exc:
            raise ManagerError("Upload data is invalid.") from exc
        if len(chunk) > 4 * 1024 * 1024:
            raise ManagerError("Upload chunk is too large.")
        offset = request.get("offset")
        if offset is None:  # Compatibility with older Link versions.
            offset = temp_path.stat().st_size
        if not isinstance(offset, int) or offset < 0:
            raise ManagerError("Invalid upload offset.")
        with temp_path.open("r+b") as stream:
            size = stream.seek(0, os.SEEK_END)
            if offset > size:
                raise ManagerError("Upload offset is ahead of the saved data.")
            stream.seek(offset)
            if offset < size:
                if stream.read(len(chunk)) != chunk:
                    raise ManagerError("Upload data differs from the saved data.")
            else:
                stream.write(chunk)
        return {"ok": True, "size": temp_path.stat().st_size}
    if action == "file.finish_upload":
        root = share_root(name, request.get("location", "main"))
        temp_path = share_member(root, request.get("temp_path", ""))
        relative = request.get("path", "")
        target = share_member(root, relative, allow_missing=True)
        upload_id = request.get("upload_id", "")
        if not isinstance(upload_id, str) or not re.fullmatch(r"[a-f0-9]{32}", upload_id) or temp_path.name != f".reims-upload-{upload_id}.part":
            raise ManagerError("Invalid upload handle.")
        if target.exists() or not temp_path.is_file() or temp_path.parent != target.parent:
            raise ManagerError("Upload destination changed or already exists.")
        os.link(temp_path, target)
        temp_path.unlink()
        return {"ok": True, "message": "File transferred to Linux."}
    if action == "file.abort_upload":
        root = share_root(name, request.get("location", "main"))
        temp_path = share_member(root, request.get("temp_path", ""))
        upload_id = request.get("upload_id", "")
        if isinstance(upload_id, str) and re.fullmatch(r"[a-f0-9]{32}", upload_id) and temp_path.name == f".reims-upload-{upload_id}.part":
            temp_path.unlink(missing_ok=True)
        return {"ok": True}
    if action == "file.read_chunk":
        root = share_root(name, request.get("location", "main"))
        file_path = share_member(root, request.get("path", ""))
        offset = request.get("offset", 0)
        if not file_path.is_file() or not isinstance(offset, int) or offset < 0:
            raise ManagerError("Choose a valid file to download.")
        with file_path.open("rb") as stream:
            stream.seek(offset)
            chunk = stream.read(4 * 1024 * 1024)
        return {"ok": True, "data": base64.b64encode(chunk).decode("ascii"), "offset": offset, "size": file_path.stat().st_size, "done": offset + len(chunk) >= file_path.stat().st_size}
    raise ManagerError("That Reims Link action is not supported.")


class AppServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler, token: str):
        self.token = token
        super().__init__(address, handler)


class Handler(BaseHTTPRequestHandler):
    server: AppServer

    def log_message(self, fmt, *args):
        # Avoid leaking the random UI token from request paths to the console.
        clean_path = self.path.split("?", 1)[0]
        print(f"[reims-manager] {self.command} {clean_path}")

    def _send(self, status: int, payload, content_type: str = "application/json; charset=utf-8"):
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
            "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def _authorized_path(self) -> str | None:
        parsed = urlparse(self.path)
        prefix = f"/{self.server.token}"
        if parsed.path == prefix or parsed.path == prefix + "/":
            return "/"
        if parsed.path.startswith(prefix + "/"):
            route = parsed.path[len(prefix):]
            return route + (f"?{parsed.query}" if parsed.query else "")
        return None

    def _check_origin(self):
        expected_host = f"127.0.0.1:{self.server.server_port}"
        if self.headers.get("Host", "") != expected_host:
            raise ManagerError("This local manager only accepts requests from its own browser tab.")
        origin = self.headers.get("Origin")
        if origin and origin != f"http://{expected_host}":
            raise ManagerError("Cross-origin requests are not allowed.")

    def _json_body(self) -> dict:
        raw_length = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise ManagerError("Invalid request size.") from exc
        if length < 0 or length > 65536:
            raise ManagerError("Request is too large.")
        try:
            return json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError as exc:
            raise ManagerError("Invalid JSON request.") from exc

    def do_GET(self):
        route = self._authorized_path()
        if route is None:
            self._send(404, {"error": "Not found"})
            return
        if route == "/":
            try:
                body = (WEB_DIR / "index.html").read_bytes()
            except OSError:
                self._send(500, {"error": "App UI files are missing."})
                return
            self._send(200, body, "text/html; charset=utf-8")
            return
        parsed = urlparse(route)
        query = parse_qs(parsed.query)
        try:
            if parsed.path == "/api/state":
                self._send(200, {"vms": list_vms(), "gpus": gpu_list(), "resources": host_resources()})
            elif parsed.path == "/api/updates/settings":
                self._send(200, update_settings_status())
            elif parsed.path == "/api/updates/check":
                self._send(200, check_for_updates())
            elif parsed.path == "/api/shared-folder":
                self._send(200, shared_folder_status(query.get("name", [""])[0]))
            elif parsed.path == "/api/packages":
                self._send(200, packages_status())
            elif parsed.path == "/api/usb":
                name = query.get("name", [""])[0]
                self._send(200, {"devices": list_usb_devices(name), "capacity": usb_capacity(name)})
            elif parsed.path == "/api/usb/diagnostics":
                self._send(200, usb_diagnostics(query.get("name", [""])[0]))
            elif parsed.path == "/api/logs":
                name = valid_name(query.get("name", [""])[0])
                output = run_reims("logs", name, "-n", "100", timeout=30)
                self._send(200, {"logs": output or "No recent log output."})
            else:
                self._send(404, {"error": "Not found"})
        except ManagerError as exc:
            self._send(400, {"error": str(exc)})

    def do_POST(self):
        route = self._authorized_path()
        if route is None:
            self._send(404, {"error": "Not found"})
            return
        try:
            self._check_origin()
            body = self._json_body()
            if route == "/api/vm/create":
                message = create_vm(body)
                self._send(200, {"message": message or "VM created."})
            elif route == "/api/vm/delete":
                message = delete_vm(body.get("name", ""))
                self._send(200, {"message": message})
            elif route == "/api/vm/finish-firstboot":
                message = finish_arm_firstboot(body.get("name", ""))
                self._send(200, {"message": message})
            elif route == "/api/vm/action":
                message = do_action(body.get("name", ""), body.get("action", ""))
                self._send(200, {"message": message or "Done."})
            elif route == "/api/vm/settings":
                message = apply_settings(body.get("name", ""), body)
                self._send(200, {"message": message or "Settings saved. They apply on the next start."})
            elif route == "/api/shared-folder":
                message = configure_shared_folder(body.get("name", ""), str(body.get("path", "")))
                self._send(200, {"message": message})
            elif route == "/api/updates/settings":
                settings = save_update_settings(body.get("auto_check"))
                settings.update({"current_version": APP_VERSION, "check_due": settings["last_checked"] is None or time.time() - settings["last_checked"] >= UPDATE_CHECK_INTERVAL})
                self._send(200, settings)
            elif route == "/api/usb":
                message = usb_action(body.get("name", ""), body.get("action", ""), body.get("id", ""))
                self._send(200, {"message": message})
            elif route == "/api/quit":
                self._send(200, {"message": "Manager stopped. You can close this browser tab."})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
            else:
                self._send(404, {"error": "Not found"})
        except ManagerError as exc:
            self._send(400, {"error": str(exc)})
        except Exception as exc:  # Surface unexpected local tool failures to the UI.
            self._send(500, {"error": f"Unexpected error: {exc}"})


def main() -> int:
    try:
        require_supported_host()
    except ManagerError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if not Path(REIMS).is_file():
        print(f"reims-ctl not found at {REIMS}. Install Reims first.", file=sys.stderr)
        return 1
    token = secrets.token_urlsafe(24)
    server = AppServer(("127.0.0.1", 0), Handler, token)
    port = server.server_port
    url = f"http://127.0.0.1:{port}/{token}/"
    print("Reims Manager is running locally. Close this terminal to stop it.")
    print(url)
    threading.Timer(0.35, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def guest_link_main(name: str) -> int:
    """QEMU guestfwd process entry point; supports only the guest link RPCs."""
    try:
        line = sys.stdin.buffer.readline(8 * 1024 * 1024)
        if not line or len(line) >= 8 * 1024 * 1024:
            raise ManagerError("Request is missing or too large.")
        request = json.loads(line.decode("utf-8"))
        if not isinstance(request, dict):
            raise ManagerError("Invalid request.")
        reply = guest_link_dispatch(name, request)
    except Exception as exc:
        reply = {"ok": False, "error": str(exc) or "Could not complete the request."}
    sys.stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--guest-link":
        raise SystemExit(guest_link_main(sys.argv[2]))
    raise SystemExit(main())
