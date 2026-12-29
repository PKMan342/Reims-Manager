"""Local management helpers. VM state changes are delegated to Reims."""
import json
import os
import platform
import shutil
import tempfile
import threading
import time
from pathlib import Path

_lock = threading.Lock()


def read_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".manager-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def requirements(resources):
    """Deliberately modest baseline for the manager, independent of guest sizing."""
    machine = platform.machine().lower()
    system = platform.system()
    reasons = []
    if system == "Windows" and machine not in ("amd64", "x86_64"):
        reasons.append("Windows requires an x86-64 processor.")
    elif system == "Linux" and machine not in ("amd64", "x86_64", "aarch64", "arm64"):
        reasons.append("Linux requires an x86-64 or ARM64 processor.")
    elif system not in ("Linux", "Windows"):
        reasons.append("The manager requires Linux or Windows.")
    if resources["cpus"] < 2:
        reasons.append("At least 2 logical CPU cores are required.")
    if resources["total_memory_gb"] < 8:
        reasons.append("At least 8 GiB of host RAM is required.")
    return {"supported": not reasons, "reasons": reasons, "architecture": machine}


def parse_snapshots(output):
    import re
    rows = []
    for line in output.splitlines():
        match = re.match(r"^(.+?)\s{2,}(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\s{2,}(.*)$", line)
        if match:
            rows.append({"name": match[1].strip(), "taken": match[2], "space": match[3]})
    return rows


def snapshot_name(value):
    value = str(value).strip()
    if not 1 <= len(value) <= 64 or any(ord(c) < 32 or ord(c) == 127 for c in value) or value.startswith("-"):
        raise ValueError("Use 1–64 printable characters for a snapshot name, without a leading dash.")
    return value


def record_event(directory, operation, vm, success, message=""):
    with _lock:
        path = Path(directory) / "events.json"
        events = read_json(path, [])
        if not isinstance(events, list):
            events = []
        events.append({"time": time.time(), "operation": operation, "vm": vm,
                       "success": bool(success), "message": str(message)[:500]})
        write_json(path, events[-500:])


def process_sample(pid, previous=None):
    """Linux process counters. Unsupported hosts return an explicit unavailable result."""
    if platform.system() == "Windows" and pid:
        return windows_process_sample(pid, previous)
    if platform.system() != "Linux" or not pid:
        return {"available": False}, None
    try:
        pid = int(pid)
        stat = Path(f"/proc/{pid}/stat").read_text()
        fields = stat[stat.rfind(")") + 2:].split()
        ticks = int(fields[11]) + int(fields[12])
        start = int(fields[19])
        hz = os.sysconf("SC_CLK_TCK")
        now = time.monotonic()
        rss = int(fields[21]) * os.sysconf("SC_PAGE_SIZE")
        uptime = float(Path("/proc/uptime").read_text().split()[0]) - start / hz
        cpu = None
        if previous and previous[0] == pid and previous[1] == start and now > previous[2]:
            cpu = max(0, (ticks - previous[3]) / hz / (now - previous[2]) * 100)
        io = {}
        try:
            for line in Path(f"/proc/{pid}/io").read_text().splitlines():
                key, value = line.split(":")
                io[key] = int(value.strip())
        except (OSError, ValueError):
            pass
        return {"available": True, "pid": pid, "cpu_percent": cpu, "rss_bytes": rss,
                "uptime_seconds": max(0, int(uptime)), "read_bytes": io.get("read_bytes"),
                "write_bytes": io.get("write_bytes")}, (pid, start, now, ticks)
    except (OSError, ValueError, IndexError, TypeError):
        return {"available": False}, None


def profile_values(values):
    """Keep only reusable creation preferences, never names or local paths."""
    keys = ("macos", "cpus", "memory", "disk_size", "graphics", "gpu", "resolution",
            "refresh", "displays", "borderless", "audio", "network", "logs")
    return {key: values[key] for key in keys if key in values}


def save_profile(directory, name, values):
    name = snapshot_name(name)
    with _lock:
        path = Path(directory) / "profiles.json"
        profiles = read_json(path, {})
        if not isinstance(profiles, dict):
            raise ValueError("The profile file is unreadable.")
        if name in profiles:
            raise ValueError("A profile with that name already exists.")
        profiles[name] = profile_values(values)
        write_json(path, profiles)
    return name


def delete_profile(directory, name):
    with _lock:
        path = Path(directory) / "profiles.json"
        profiles = read_json(path, {})
        if name not in profiles:
            raise ValueError("Profile not found.")
        del profiles[name]
        write_json(path, profiles)


def profiles(directory):
    value = read_json(Path(directory) / "profiles.json", {})
    return value if isinstance(value, dict) else {}


def description(directory, vm, name, value=None):
    key = json.dumps([vm, name], ensure_ascii=False)
    path = Path(directory) / "snapshot-descriptions.json"
    with _lock:
        data = read_json(path, {})
        if not isinstance(data, dict):
            raise ValueError("Snapshot descriptions are unreadable.")
        if value is not None:
            if len(value) > 500:
                raise ValueError("Descriptions may contain up to 500 characters.")
            data[key] = value
            write_json(path, data)
        return data.get(key, "")


def backup_vm(source, destination, progress=lambda *args: None):
    """Archive a stopped VM directory without replacing an existing archive."""
    import hashlib
    import zipfile
    source = Path(source).expanduser().resolve()
    destination = Path(destination).expanduser().absolute()
    if not source.is_dir() or source == destination.resolve() or source in destination.resolve().parents:
        raise ValueError("Choose a destination outside the VM directory.")
    files = []
    for root, dirs, names in os.walk(source, followlinks=False):
        for name in dirs + names:
            p = Path(root) / name
            if p.is_symlink():
                raise ValueError("VM contains symbolic links. Back up external files separately.")
        for name in names:
            p = Path(root) / name
            if not p.is_file():
                raise ValueError("VM contains a non-regular file. Stop the VM first.")
            files.append(p)
    if not files or not (source / "vm.toml").is_file():
        raise ValueError("This does not appear to be a Reims VM directory.")
    total = sum(p.stat().st_size for p in files)
    if shutil.disk_usage(destination.parent).free < total + 1024 * 1024:
        raise ValueError("Not enough free space for the backup.")
    manifest = {}
    written = 0
    fd, tmp = tempfile.mkstemp(dir=destination.parent, prefix=".reims-backup-")
    os.close(fd)
    try:
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
            for p in files:
                rel = p.relative_to(source).as_posix()
                if rel == ".reims-backup-manifest.json":
                    raise ValueError("VM contains a reserved backup filename.")
                digest = hashlib.sha256()
                before = p.stat()
                with p.open("rb") as src, archive.open(rel, "w", force_zip64=True) as dst:
                    while chunk := src.read(4 * 1024 * 1024):
                        digest.update(chunk)
                        dst.write(chunk)
                        written += len(chunk)
                        progress(written, total)
                after = p.stat()
                if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                    raise ValueError("A VM file changed during backup. Stop the VM and retry.")
                manifest[rel] = digest.hexdigest()
            archive.writestr(".reims-backup-manifest.json", json.dumps({"version": 1, "files": manifest}))
        verify_backup(tmp, progress)
        # Hard-link creation is atomic and refuses to overwrite. On file systems
        # without hard links use an exclusive copy to preserve the same guarantee.
        try:
            os.link(tmp, destination)
        except FileExistsError:
            raise ValueError("The backup destination already exists.")
        except OSError:
            with open(destination, "xb") as dst, open(tmp, "rb") as src:
                try:
                    shutil.copyfileobj(src, dst, 4 * 1024 * 1024)
                except BaseException:
                    dst.close()
                    destination.unlink(missing_ok=True)
                    raise
    finally:
        Path(tmp).unlink(missing_ok=True)


def verify_backup(path, progress=lambda *args: None):
    import hashlib
    import zipfile
    from pathlib import PurePosixPath
    with zipfile.ZipFile(path) as archive:
        infos = archive.infolist()
        names = [i.filename for i in infos]
        marker = ".reims-backup-manifest.json"
        if len(names) != len(set(names)) or marker not in names:
            raise ValueError("Invalid backup manifest.")
        manifest = json.loads(archive.read(marker))
        files = manifest.get("files", {})
        if manifest.get("version") != 1 or not isinstance(files, dict) or set(names) != set(files) | {marker}:
            raise ValueError("Backup contents do not match the manifest.")
        for info in infos:
            n = info.filename
            p = PurePosixPath(n)
            if p.is_absolute() or ".." in p.parts or "\\" in n or ":" in n or not p.parts:
                raise ValueError("Invalid backup path.")
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError("Symbolic links are not supported in backups.")
        total = sum(i.file_size for i in infos if i.filename != marker)
        done = 0
        for name, expected in files.items():
            digest = hashlib.sha256()
            with archive.open(name) as src:
                while chunk := src.read(4 * 1024 * 1024):
                    digest.update(chunk)
                    done += len(chunk)
                    progress(done, total)
            if digest.hexdigest() != expected:
                raise ValueError("Backup checksum mismatch: " + name)
        return files


def restore_backup(path, destination, progress=lambda *args: None):
    """Restore to a new directory. Registration is deliberately left to Reims."""
    import zipfile
    files = verify_backup(path)
    if "vm.toml" not in files:
        raise ValueError("Backup has no VM configuration.")
    destination = Path(destination).expanduser().absolute()
    with zipfile.ZipFile(path) as archive:
        total = sum(archive.getinfo(n).file_size for n in files)
        if shutil.disk_usage(destination.parent).free < total:
            raise ValueError("Not enough free space to restore the backup.")
        destination.mkdir()  # Never replace an existing VM.
        try:
            done = 0
            for name in files:
                target = destination / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(name) as src, target.open("xb") as dst:
                    while chunk := src.read(4 * 1024 * 1024):
                        dst.write(chunk)
                        done += len(chunk)
                        progress(done, total)
        except BaseException:
            shutil.rmtree(destination)
            raise


def windows_process_sample(pid, previous=None):
    """Read Windows process counters without installing a polling service."""
    import ctypes
    from ctypes import wintypes
    try:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
                (n, ctypes.c_size_t) for n in ("PeakWorkingSetSize", "WorkingSetSize",
                "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
                "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        handle = kernel.OpenProcess(0x1000 | 0x10, False, int(pid))
        if not handle:
            return {"available": False}, None
        try:
            created, exited, kt, ut = (wintypes.FILETIME() for _ in range(4))
            if not kernel.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited),
                                          ctypes.byref(kt), ctypes.byref(ut)):
                return {"available": False}, None
            number = lambda f: (f.dwHighDateTime << 32) | f.dwLowDateTime
            start = number(created)
            ticks = number(kt) + number(ut)
            now = time.monotonic()
            cpu = None
            if previous and previous[0] == int(pid) and previous[1] == start and now > previous[2]:
                cpu = max(0, (ticks - previous[3]) / 10_000_000 / (now - previous[2]) * 100)
            counters = Counters()
            counters.cb = ctypes.sizeof(counters)
            rss = counters.WorkingSetSize if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb) else None
            uptime = max(0, int(time.time() - (start / 10_000_000 - 11644473600)))
            return {"available": True, "pid": int(pid), "cpu_percent": cpu, "rss_bytes": rss,
                    "uptime_seconds": uptime}, (int(pid), start, now, ticks)
        finally:
            kernel.CloseHandle(handle)
    except (OSError, AttributeError, ValueError, TypeError):
        return {"available": False}, None


def remember_usb(directory, devices):
    """Remember identification only. Never attach a device automatically."""
    with _lock:
        path = Path(directory) / "usb-history.json"
        history = read_json(path, {})
        if not isinstance(history, dict):
            history = {}
        for device in devices:
            vendor, product = device.get("vendor"), device.get("product")
            if vendor and product:
                key = f"{vendor}:{product}"
                history[key] = {"description": device.get("description", "USB device"),
                                "last_seen": time.time()}
        write_json(path, history)
    return history


def automation_rules(directory):
    value = read_json(Path(directory) / "automation.json", [])
    return value if isinstance(value, list) else []


def save_rule(directory, vm, action, interval_minutes, destination=None):
    if action not in ("start", "stop", "backup", "restart-on-crash") or not 15 <= int(interval_minutes) <= 10080:
        raise ValueError("Choose an action and an interval from 15 to 10080 minutes.")
    if action == "backup" and (not destination or not Path(destination).is_dir()):
        raise ValueError("Choose an existing backup folder.")
    with _lock:
        rules = automation_rules(directory)
        rule = {"id": __import__("uuid").uuid4().hex, "vm": vm, "action": action,
                "interval_minutes": int(interval_minutes), "next": time.time() + int(interval_minutes) * 60,
                "destination": str(Path(destination).resolve()) if destination else None}
        rules.append(rule)
        write_json(Path(directory) / "automation.json", rules)
        return rule


def remove_rule(directory, rule_id):
    with _lock:
        rules = [r for r in automation_rules(directory) if r.get("id") != rule_id]
        write_json(Path(directory) / "automation.json", rules)


def claim_due_rules(directory, now=None):
    """Advance schedules before dispatch to prevent repeated actions on failure."""
    now = time.time() if now is None else now
    with _lock:
        rules = automation_rules(directory)
        due = []
        for rule in rules:
            if rule.get("next", float("inf")) <= now:
                due.append(dict(rule))
                rule["next"] = now + max(15, int(rule["interval_minutes"])) * 60
        if due:
            write_json(Path(directory) / "automation.json", rules)
        return due


def host_sample(previous=None):
    """Host-wide Linux counters. Network values are bytes per second between samples."""
    result = {"cpu_percent": None, "memory_used_bytes": None, "memory_total_bytes": None,
              "network_rx_bps": None, "network_tx_bps": None}
    if platform.system() == "Windows":
        return windows_host_sample(previous)
    if platform.system() != "Linux":
        return result, None
    try:
        line = Path("/proc/stat").read_text().splitlines()[0].split()[1:]
        ticks = [int(v) for v in line[:8]]
        total, idle = sum(ticks), ticks[3] + ticks[4]
        mem = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, value = line.split(":", 1)
            mem[key] = int(value.split()[0]) * 1024
        result["memory_total_bytes"] = mem["MemTotal"]
        result["memory_used_bytes"] = mem["MemTotal"] - mem.get("MemAvailable", mem.get("MemFree", 0))
        rx = tx = 0
        for line in Path("/proc/net/dev").read_text().splitlines()[2:]:
            name, values = line.split(":", 1)
            if name.strip() == "lo":
                continue
            columns = values.split()
            rx += int(columns[0])
            tx += int(columns[8])
        now = time.monotonic()
        if previous:
            old_time, old_total, old_idle, old_rx, old_tx = previous
            if total > old_total:
                result["cpu_percent"] = max(0, min(100, 100 * (1 - (idle - old_idle) / (total - old_total))))
            if now > old_time:
                result["network_rx_bps"] = max(0, (rx - old_rx) / (now - old_time))
                result["network_tx_bps"] = max(0, (tx - old_tx) / (now - old_time))
        return result, (now, total, idle, rx, tx)
    except (OSError, ValueError, IndexError, KeyError):
        return result, None


def save_usb_profile(directory, vm, vendor, product, enabled=False):
    import re
    if not re.fullmatch("[0-9a-fA-F]{4}", vendor) or not re.fullmatch("[0-9a-fA-F]{4}", product):
        raise ValueError("Choose a valid USB vendor and product ID.")
    with _lock:
        path = Path(directory) / "usb-profiles.json"
        data = read_json(path, {})
        data.setdefault(vm, {})[vendor.lower() + ":" + product.lower()] = bool(enabled)
        write_json(path, data)


def usb_profiles(directory, vm):
    return read_json(Path(directory) / "usb-profiles.json", {}).get(vm, {})


def windows_host_sample(previous=None):
    import ctypes
    from ctypes import wintypes
    result = {"cpu_percent": None, "memory_used_bytes": None, "memory_total_bytes": None,
              "network_rx_bps": None, "network_tx_bps": None}
    try:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        class Memory(ctypes.Structure):
            _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD)] + [
                (key, ctypes.c_ulonglong) for key in ("total", "available", "page_total", "page_available",
                "virtual_total", "virtual_available", "extended")]
        memory = Memory()
        memory.length = ctypes.sizeof(memory)
        if kernel.GlobalMemoryStatusEx(ctypes.byref(memory)):
            result["memory_total_bytes"] = memory.total
            result["memory_used_bytes"] = memory.total - memory.available
        idle, system, user = (wintypes.FILETIME() for _ in range(3))
        if not kernel.GetSystemTimes(ctypes.byref(idle), ctypes.byref(system), ctypes.byref(user)):
            return result, None
        num = lambda f: (f.dwHighDateTime << 32) | f.dwLowDateTime
        total, idle_ticks = num(system) + num(user), num(idle)
        if previous and total > previous[0]:
            result["cpu_percent"] = max(0, min(100, 100 * (1 - (idle_ticks - previous[1]) / (total - previous[0]))))
        return result, (total, idle_ticks)
    except (OSError, AttributeError):
        return result, None


def process_rates(sample, previous, now=None):
    """Calculate QEMU I/O rates from two samples of the same process."""
    now = time.monotonic() if now is None else now
    current = (sample.get("pid"), now, sample.get("read_bytes"), sample.get("write_bytes"))
    rates = {"disk_read_bps": None, "disk_write_bps": None}
    if previous and current[0] == previous[0] and now > previous[1]:
        for index, key in ((2, "disk_read_bps"), (3, "disk_write_bps")):
            if current[index] is not None and previous[index] is not None:
                rates[key] = max(0, (current[index] - previous[index]) / (now - previous[1]))
    return rates, current


def resource_alerts(directory, sample):
    config = read_json(Path(directory) / "resource-alerts.json", {})
    alerts = []
    cpu = sample.get("cpu_percent")
    if config.get("enabled") and cpu is not None and cpu >= config.get("cpu_percent", 90):
        alerts.append(f"Host CPU usage is {cpu:.0f}%.")
    total, used = sample.get("memory_total_bytes"), sample.get("memory_used_bytes")
    if config.get("enabled") and total and used is not None and 100 * used / total >= config.get("memory_percent", 90):
        alerts.append(f"Host memory usage is {100 * used / total:.0f}%.")
    return alerts


def save_alerts(directory, enabled, cpu=90, memory=90):
    cpu, memory = int(cpu), int(memory)
    if not 50 <= cpu <= 100 or not 50 <= memory <= 100:
        raise ValueError("Choose thresholds from 50 to 100 percent.")
    write_json(Path(directory) / "resource-alerts.json",
               {"enabled": bool(enabled), "cpu_percent": cpu, "memory_percent": memory})
