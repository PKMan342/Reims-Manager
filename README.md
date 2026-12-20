# Reims Manager

## Reims Manager 1.0.3-4 — Pre-Release

- Replace macOS Finder SMB sharing with direct, private Reims Link file browsing and transfer between a selected Linux folder and macOS.
- Add in-app Reims Link upload/download controls and keep USB passthrough available in the same macOS companion.
- Add a Packages page showing required and optional Linux packages without installing or removing anything.
- Improve shared-folder validation and status messages, plus general release stability fixes.

Reims Link file transfer requires Reims Manager to stay open on Linux and the VM to be running. This feature has not been end-to-end verified against a live macOS guest in this build environment.

![Reims Manager icon](assets/reims-manager.svg)

Manage Reims macOS virtual machines from a Linux desktop app. Reims Manager provides a guided VM creator, VM controls, settings, shared-folder setup, USB passthrough, and release update checks.

> **1.0.3-4 Pre-Release** — improves Reims Link file transfer, adds package status, and includes stability fixes. This build is for review.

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
- Choose CPU cores, memory, virtual disk capacity, and host Vulkan GPU; review host memory and free storage before creating a VM.
- Start, stop, configure, and remove Reims VMs. Removal requires the exact name and a stopped VM.
- Connect or return up to four physical USB devices. The VM's virtual keyboard and mouse do not use passthrough slots.
- Select a Linux folder in Reims Manager, then browse, upload, and download files through **Reims Link** inside macOS.
- Use Reims Link to connect USB devices from the guest and see VM and connection status without leaving full-screen macOS.
- Check GitHub Releases for updates, with optional automatic checks. The app does not silently install updates.
- Use the native GTK desktop interface; the source also includes a loopback-only browser interface.

## Requirements and limits

- Linux desktop with GTK 3 and a supported Reims vGPU installation.
- Reims vGPU is installed separately; Reims Manager does not install host drivers, QEMU, kernel settings, or persistent USB permission rules.
- The macOS 27 restore path needs a Reims build with `--ipsw` support and `reims-restore` installed. Reims Manager reports an actionable error if that path is unavailable.
- Physical USB devices belong to the VM while attached, so Linux may lose access until they are returned. Safely eject storage and close apps using a device first.
- Reims Link uses QEMU guest forwarding, private to the VM; it does not open a host network port. File requests are limited to the folder selected in Reims Manager. USB requests use existing manager checks and the four-device limit.
- To install Reims Link, open Safari in the VM, visit the [1.0.3-4 prerelease](https://github.com/PKMan342/Reims-Manager/releases/tag/1.0.3-4), download `Reims-Link-1.0.3-4.dmg`, open it, and drag **Reims Link** to Applications. On first launch, macOS may require Control-click → **Open** because the app is not notarized. The universal app supports Intel and Apple Silicon macOS 13 or newer.
- File transfer requires choosing a folder in Reims Manager's **Shared folder** page. Files are browsed and copied in Reims Link; Samba is not needed.
- This is not a Virt Manager/libvirt replacement. It does not provide libvirt networks, snapshots, storage pools, XML editing, or SPICE redirection. Windows support is not available.

## Install

Install Reims vGPU by following its [upstream instructions](https://github.com/steelbrain/reims-vgpu), then install Reims Manager from the `.deb` attached to a release:

```sh
sudo apt install ./Reims-Manager_1.0.3-4_Pre-Release.deb
```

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
