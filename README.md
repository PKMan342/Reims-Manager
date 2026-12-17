# Reims Manager

![Reims Manager icon](assets/reims-manager.svg)

Manage Reims macOS virtual machines from a Linux desktop app. Reims Manager provides a guided VM creator, VM controls, settings, shared-folder setup, USB passthrough, and release update checks.

> **1.0.3-3 Pre-Release** — adds Reims Link, a companion app for macOS guests with in-VM USB controls and Linux file transfer. This build is for review.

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
- Share a Linux folder with macOS over the VM's private SMB network.
- Install **Reims Link** in macOS to connect USB devices from the guest, see VM and connection status, and open the shared Linux folder in Finder without leaving full-screen macOS.
- Check GitHub Releases for updates, with optional automatic checks. The app does not silently install updates.
- Use the native GTK desktop interface; the source also includes a loopback-only browser interface.

## Requirements and limits

- Linux desktop with GTK 3 and a supported Reims vGPU installation.
- Reims vGPU is installed separately; Reims Manager does not install host drivers, QEMU, kernel settings, or persistent USB permission rules.
- The macOS 27 restore path needs a Reims build with `--ipsw` support and `reims-restore` installed. Reims Manager reports an actionable error if that path is unavailable.
- Physical USB devices belong to the VM while attached, so Linux may lose access until they are returned. Safely eject storage and close apps using a device first.
- A shared folder requires Samba's `smbd` on the host. Reims Manager does not install or enable Samba. In macOS Finder, use **Go → Connect to Server** and enter `smb://10.0.3.4/qemu`.
- Reims Link uses QEMU's guest-forwarding channel, which is private to that VM; it does not open a host network port. USB requests use the existing manager checks and four-device limit.
- To install Reims Link, open Safari in the VM, visit the [1.0.3-3 prerelease](https://github.com/PKMan342/Reims-Manager/releases/tag/1.0.3-3), download `Reims-Link-1.0.3-3.dmg`, open it, and drag **Reims Link** to Applications. On first launch, macOS may require Control-click → **Open** because the app is not notarized. The universal app supports Intel and Apple Silicon macOS 13 or newer.
- Linux file transfer requires choosing a folder in Reims Manager's **Shared folder** page. Reims Link opens that share in Finder; drag files in either direction there.
- This is not a Virt Manager/libvirt replacement. It does not provide libvirt networks, snapshots, storage pools, XML editing, or SPICE redirection. Windows support is not available.

## Install

Install Reims vGPU by following its [upstream instructions](https://github.com/steelbrain/reims-vgpu), then install Reims Manager from the `.deb` attached to a release:

```sh
sudo apt install ./Reims-Manager_1.0.3-3_Pre-Release.deb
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
