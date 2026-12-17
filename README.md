# Reims Manager

Reims Manager is a native GTK desktop app for managing virtual machines created by [Reims vGPU](https://github.com/steelbrain/reims-vgpu). It currently targets Linux desktop systems such as Ubuntu and other Linux distros (Ones that support .deb).


### Beta and future ideas

- **Apple Watch passthrough is not supported in this release.** Apple Watch setup and pairing are handled through a paired iPhone, so exposing a USB device alone would not make watchOS pairing work. This remains a research item, not a working beta feature.
- A signed APT repository for Linux Mint Update Manager is also a future item. Until that is available, updates are checked and downloaded through GitHub Releases.

## Scope

This is a focused app, not a Virt Manager replacement. Reims does not use libvirt, and Reims Manager does not provide libvirt networks, snapshots, storage pools, XML editing, or SPICE redirection. Reims vGPU must be installed separately. Windows support is not available yet; this app and the current Reims host integration target Linux.

## macOS 27 on x86-64 Linux

macOS 27 can run as an ARM64 guest on an x86-64 Linux host, but QEMU must emulate the guest CPU with TCG. Reims vGPU can still provide accelerated graphics when the host has a supported Vulkan GPU, but CPU-bound work will be much slower than an x86-64 macOS guest using KVM. This is an experimental path and is not a good choice when smooth overall performance is the priority.

The current Manager UI manages VMs created by Reims; VM creation is still done with `reims-ctl`. For example:

```sh
reims-ctl create macOS-27 --ipsw latest --cpus 4 --memory 16G --disk-size 128G
```

`--ipsw latest` downloads Apple's current ARM restore image (about 25 GB) and creates a virtual disk with the requested maximum size. On x86-64 Linux, the guest CPU remains emulated even if Reims vGPU uses the host GPU. See the [Reims vGPU ARM guest guide](https://reims-vgpu.com/docs/apple-silicon/) for the restore and first-boot steps.

## First use

1. Install Reims vGPU by following its [upstream instructions](https://github.com/steelbrain/reims-vgpu).
2. Install Reims Manager from the `.deb` attached to a GitHub release, or run it from a source checkout with `python3 native_app.py`.
3. Create a VM with Reims if you have not already. Reims Manager operates VMs created by Reims; it does not create VMs or download macOS.
4. Open Reims Manager, select a VM, and choose **Start**. For USB passthrough, open **USB devices**, select a listed device, and choose **Connect to VM**. Choose **Return to Linux** when finished.

The Debian package declares GTK 3, Python GTK bindings, `usbutils`, `acl`, `udisks2`, and PolicyKit dependencies. Samba is a suggested optional package for shared folders. The package does not install Reims or create persistent host USB rules.

## USB notes

Attaching a physical USB device gives it to the VM; Linux may lose access until you detach it or stop the VM. Safely eject storage in Linux first and close host apps that use the phone. Do not attach the keyboard or mouse needed to control the host. Temporary permission to a selected USB device may trigger a system authorization prompt; the app does not create a persistent USB permission rule.

For iPhone/iPad passthrough, unlock the device and approve **Trust** in the guest if prompted. The app may temporarily stop Mint's `usbmuxd.service` if it is active, then restore it after the Apple USB device is detached or the VM stops. No persistent host service setting is changed. USB behavior inside the guest depends on the guest OS and its drivers.

## Development

On Debian or Ubuntu based systems, install the desktop dependencies:

```sh
sudo apt install python3 python3-gi gir1.2-gtk-3.0 usbutils acl policykit-1
```

Run the app from the project directory:

```sh
python3 native_app.py
```

To build a `.deb`, install `debhelper` and run:

```sh
sudo apt install debhelper
dpkg-buildpackage -us -uc -b
```

The `.deb` is written to the parent directory. The project is maintained by one person; use GitHub issues to report problems or suggest features. The MIT license permits reuse and independent forks with attribution and preservation of the license notice.

## License

MIT. See [LICENSE](LICENSE).
