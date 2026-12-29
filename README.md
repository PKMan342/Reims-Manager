# Reims Manager

## Reims-Manager 2.0.0-2 Pre-Release

This development preview adds VM tools to the existing desktop interfaces.
See [the audit and roadmap](docs/ROADMAP-2.0.md) for dependencies and remaining work.

### What's new in this preview

- Named stopped-VM snapshots, timestamps, local descriptions, restore and delete.
- Reusable creation profiles and display preferences.
- Stopped-VM backup archives with checksums, verification and restoration to a
  new folder. Restoration does not register the folder with Reims.
- Disk-import cloning for supported x86 VMs through Reims.
- Process monitoring, a host dashboard, operation history and diagnostic export.
- Localhost-only port forwarding and optional interval start/stop schedules
  while Manager is open.
- USB identification history and improved Link file selection, drop and upload queue.
- Minimum host requirements of 2 logical CPUs, 8 GiB RAM and a supported
  architecture. This is a Manager baseline, not a guarantee that a guest will run well.

### Expanded preview revision

The VM tools now include backup import for supported x86 guests, optional
backup and crash-restart schedules, resource alerts, display layout settings,
USB profiles, host benchmarking, installer listings and recovery guidance.
Reims Link adds named shared folders, clipboard transfer, optional one-way
clipboard synchronization, upload retries, pause/resume during a session,
guest CPU sampling and guest network address reporting.

### Preview limitations

The roadmap describes the remaining platform dependencies. Bridged networking,
custom virtual networks, remote host management and Windows USB passthrough
remain unavailable. Reims does not expose guest display identification here.
Link cannot resume an interrupted upload after the app quits. Clipboard support
requires host clipboard utilities on Linux. Backup import creates a new x86 VM
with Reims defaults for settings beyond CPU, memory and graphics. ARM import
registration remains unavailable. Real guest boot, USB and Link tests are still
needed. No existing VM was modified during automated tests.

## Reims Manager 1.0.4-1 Pre-Release

This preview improves Reims Link connection handling and Apple USB device tracking. Install the matching `Reims-Link-1.0.4-1.dmg` and host package, shut down the VM, then start it from Reims Manager. Allow local network access when macOS asks. Select a host folder in Shared folder to enable file transfer.

VM settings now include display count, disk controller, shutdown timeout, audio backend, and host wireless sharing where supported by the installed Reims tools. Linux also offers an SSH port setting. Stop the VM before changing settings. Disk controller changes can affect booting, so leave the current setting if unsure.

Apple USB connections release matching Linux AFC and camera mounts before handoff. If the phone reappears as a second entry after switching USB mode, connect the new entry once to replace the earlier assignment. Unlock the device and approve the Trust prompt in macOS if offered. The host must have a current Reims installation with USB support. Actual device behavior depends on the host and device.

## Reims Manager 1.0.3 — Stable

Reims Manager 1.0.3 adds a Windows 10/11 x64 desktop app, selectable VM storage folders on Linux and Windows, improved Reims Link file sharing, and stability updates. It is the first stable 1.0.3 release; the current preview is described above.

![Reims Manager icon](assets/reims-manager.svg)

Manage Reims macOS virtual machines from Linux or Windows. Reims Manager provides a guided VM creator, VM controls, settings, selectable storage, shared-folder setup, and release update checks. Install Reims vGPU separately on the host.

## Screenshots

These previews show the bundled browser interface with example VM and host details.

![Reims Manager VM overview](docs/screenshots/vm-overview.png)

![Create macOS 27 ARM VM flow](docs/screenshots/macos27-create.png)

## macOS 27 support status

The creator can make a macOS 27 **ARM64** VM from Apple's current IPSW restore image. Reims boots it with its ARM firmware and Reims vGPU.

On an Intel or AMD x86-64 Linux host, QEMU's TCG emulates the ARM CPU by translating instructions while the VM runs. This does **not** convert macOS or ARM app files into x86-64 binaries. The GPU can still accelerate graphics, but CPU-heavy tasks remain much slower than a native-architecture KVM VM. On an ARM64 Linux host, Reims can use hardware virtualization instead. See the [Reims ARM guest guide](https://reims-vgpu.com/docs/apple-silicon/) for upstream details.

The Manager uses `reims-ctl create --ipsw latest` for macOS 27. Apple supplies the current restore image; the download is about 25 GB. The ARM profile uses Reims vGPU and one display. Start the VM once from Reims Manager. After its first boot resets or shows the Ambrosia APFS boot-object error, stop it; the overview then offers **Finish first-boot setup**. Choose that action and start the VM again. If Reims requests one more first boot, repeat the action after that boot.

For manual recovery, the equivalent command is:

```sh
reims-restore finish-eacs ~/.local/share/reims-ctl/vms/VM_NAME
```

The following start proceeds to Setup Assistant. Keep enough free host storage for the restore image and the VM's growing virtual disk.

## Features

- Create macOS 11–15 and 26 x86-64 VMs, or macOS 27 ARM64 VMs where the installed Reims build supports IPSW restore.
- Choose CPU cores, memory, virtual disk capacity, host GPU, and a storage folder; review host memory and free storage before creating a VM.
- Start, stop, configure, and remove Reims VMs. Removal requires the exact name and a stopped VM.
- On Linux, connect or return up to four physical USB devices. Windows USB passthrough is not available in this release. VM keyboard and mouse do not use passthrough slots.
- Select a host folder and transfer files through **Reims Link** inside macOS. On Linux with Samba installed, Reims Link can open the SMB share in Finder; file transfer in Reims Link works without Samba.
- Use Reims Link to connect supported USB devices from the guest and see VM and connection status without leaving full-screen macOS.
- Check GitHub Releases for updates, with optional automatic checks. The app does not silently install updates.
- Use the native GTK desktop interface on Linux or the Reims-themed Windows app on Windows 10/11 x64.

## Requirements and limits

- Linux desktop with GTK 3, or 64-bit Windows 10/11, and a supported Reims vGPU installation.
- Reims vGPU is installed separately; Reims Manager does not install host drivers, QEMU, kernel settings, or persistent USB permission rules.
- Windows requires the Windows Hypervisor Platform and Reims vGPU's Windows installation. Its installer can request administrator access to enable WHPX and may require a restart.
- The macOS 27 restore path needs a Reims build with `--ipsw` support and `reims-restore` installed. Reims Manager reports an actionable error if that path is unavailable.
- Physical USB devices belong to the VM while attached, so Linux may lose access until they are returned. Safely eject storage and close apps using a device first.
- Reims Link uses QEMU guest forwarding, private to the VM; it does not open a host network port. File requests are limited to the folder selected in Reims Manager.
- To install Reims Link, open Safari in the VM, visit the [1.0.3 stable release](https://github.com/PKMan342/Reims-Manager/releases/tag/1.0.3), download `Reims-Link-1.0.3.dmg`, open it, and drag **Reims Link** to Applications. The universal app supports Intel and Apple Silicon macOS 13 or newer; it is not notarized by Apple.
- Reims Link file transfer requires Reims Manager to remain open on the host and the VM to be running. Linux Finder mounting also requires host Samba; Windows file transfer is handled inside Reims Link.
- macOS licensing is governed by Apple's terms. Review the license that came with your copy of macOS and your host hardware before installing or running a VM.
- This is not a Virt Manager/libvirt replacement. Snapshots use Reims, and libvirt networks, storage pools, XML editing and SPICE redirection are not provided.

## Install

Install Reims vGPU by following its [upstream instructions](https://reims-vgpu.com/docs/install/), then install Reims Manager for your host:

```sh
sudo apt install ./Reims-Manager_1.0.3_Stable.deb
```

On Windows, download `Reims-Manager_1.0.3_Windows-x64.zip`, extract it, and run `ReimsManager.exe`. Keep `ReimsManagerLink.exe` beside it. The Windows app is portable and expects Reims vGPU to be installed separately.

Open **Reims Manager** from the desktop menu, choose **Create macOS VM**, configure the VM, and keep the app open while Reims downloads and prepares the image. macOS Recovery and Setup Assistant need network access.

## Build from source

On Debian- or Ubuntu-based systems, install build dependencies and build the package:

```sh
sudo apt install debhelper python3 python3-gi gir1.2-gtk-3.0 usbutils acl policykit-1
dpkg-buildpackage -us -uc -b
```

The `.deb` is written to the parent directory. To run the native app directly from the source tree:

```sh
python3 native_app.py
```

The project is maintained by one person. Use GitHub issues to report problems or suggest features.

## License

MIT. See [LICENSE](LICENSE).
