# Reims Manager 2.0.0-2

## Repository audit

The shared Python backend invokes reims-ctl for VM lifecycle, configuration,
installation and hardware discovery. GTK and Windows Tk each provide their own
native interface. The optional web interface uses the same backend. Reims Link
is a separate Swift macOS application. Debian and Windows packages and the
companion DMG are built by GitHub Actions.

Reims owns VM records and disk formats. Its snapshot commands support stopped
VMs and retain persistent state, not RAM or external disks. Raw snapshots may
copy the entire disk. Availability depends on the installed Reims version.
Windows has different acceleration and USB limitations. Experimental macOS 27
uses the ARM restore path and retains its first-boot requirements.

## Implementation order

1. Add shared host checks and reusable configuration profiles. Expose stopped-VM
   snapshots through the existing Reims commands. Confirm restore and deletion.
   Test validation and compatibility with older installations.
2. Add verified backup and recovery and a supported clone workflow. Require
   stopped VMs, sufficient storage, and unique identities. Coordinate import and
   clone support with Reims before copying registrations.
3. Add resource sampling, operation history and diagnostic export. Prefer
   platform-native counters and report unavailable metrics explicitly.
4. Expose supported Reims networking options. Keep NAT local by default.
   Bridging and guest addresses depend on backend capabilities.
5. Extend Link with multiple folders, queued transfers and reconnection.
   Guest and host protocol changes must be versioned together. Clipboard and
   resume need guest-side support and end-to-end testing.
6. Add display profiles and arrangement where the vGPU exposes them. Do not
   imply that arbitrary layouts or refresh rates are supported.
7. Add USB history and opt-in device profiles using the existing attachment
   mechanism. Windows USB requires a separate backend.
8. Add opt-in scheduling, crash handling and resource alerts. Require explicit
   destinations and retention policies for backups.
9. Expand the dashboard, installation library and recovery guidance. Evaluate
   benchmarking and remote management only with suitable backend support.

## Verification

Run Python unit tests and compile checks after each stage. Exercise GTK on Linux
and Tk on Windows, and test the Swift companion on macOS before claiming
platform support. Tests using a fake Reims executable do not establish that a
real guest boots or that USB and Link work. Do not modify existing VM data in
automated tests.

## 2.0.0-2 implementation status

- Phase 1: Snapshot and profile interfaces use shared helpers. Backup archives
  are verified and restored into a new folder. Reims disk import supplies a
  limited x86 clone workflow. Restored folders are not registered automatically.
- Phase 2: Linux and Windows process sampling, a host dashboard, local operation
  history, and JSON reports are implemented. Network throughput and disk-rate
  graphs remain unimplemented. Windows counters need Windows validation.
- Phase 3: Localhost port forwards use the installed Reims CLI. NAT remains
  managed by Reims. Bridging and guest network diagnostics remain planned.
- Phase 4: Link adds multi-file selection, drag and drop, sequential upload and
  session history. Multi-folder access, clipboard and resumable transfers remain
  planned. The Swift changes have not been built on this Linux host.
- Phase 5: Local display profiles apply supported Reims settings. Visual
  arrangement and per-display identification remain planned.
- Phase 6: USB identification history is available. Automatic attachment and
  Windows USB remain planned.
- Phase 7: Optional interval start/stop rules run only while Manager is open.
  Backup schedules, crash restart and resource notifications remain planned.
- Phase 8: The dashboard and report provide initial hardware information.
  Recovery libraries, benchmarking and remote management remain planned.

No existing VM was modified during tests. Full VM boot, USB, Link, Windows and
packaged-app integration tests remain necessary before a stable release.

## Expanded preview revision

- Link supports named host folders, folder selection, queued uploads, retry
  with explicit offsets, pause/resume during an open session, transfer history,
  and opt-in macOS-to-host text clipboard synchronization. Manual clipboard
  transfer works in both directions where the host clipboard tools are available.
  Restarting the companion does not resume an abandoned transfer automatically.
- Display layout accepts one to four sizes, refresh and borderless preferences
  through Reims. Display identification and live arrangement depend on guest
  display controls and the installed Reims backend.
- USB profiles can opt in to attachment of an unambiguous vendor/product match.
  Identical devices are not automatically selected. Profiles are checked while
  Manager runs. Windows USB remains dependent on the upstream backend.
- Automation adds non-overwriting backup schedules, crash detection based on
  observed state changes, and resource alert history. Schedules run while Manager
  is open. A crash occurring while Manager is closed cannot be detected reliably.
- Backup import uses Reims disk creation with a new identity on x86. ARM
  registration remains unavailable. The full archive remains available for
  manual recovery.
- Network details include guest addresses reported by Link. NAT and local port
  forwarding are supported by Reims. Bridged networking and custom virtual
  networks require a backend that exposes those operations.
- Host and guest CPU samples are basic throughput checks. They do not measure
  GPU performance. Remote host management remains unimplemented.
