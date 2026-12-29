Reims Manager 1.0.4-1 for Windows 10 and Windows 11 (x64)

1. Install Reims vGPU first. Its current Windows install guide is at:
   https://reims-vgpu.com/docs/install/
   Reims may need Windows Hypervisor Platform enabled and one restart.
2. Extract this ZIP to a folder. Keep ReimsManager.exe and
   ReimsManagerLink.exe together in the same folder.
3. Run ReimsManager.exe. The app uses the Reims tools already installed on
   your PC; it does not install drivers, QEMU, or Windows features itself.

Choose a VM storage folder in the New macOS VM screen. Each VM is created in a
subfolder named after the VM. Keep both EXEs together so Reims Link file
transfer can call the small helper executable while a VM is running.

Windows USB passthrough is not available in this Reims Manager release. VM
keyboard and mouse input work normally. Reims Link inside macOS can browse and
transfer files from the selected Windows host folder.

Reims Manager does not include or redistribute macOS. Apple’s current macOS
license is for Apple-branded systems; check the license that applies to your
copy of macOS and host hardware before installing or running a VM.

This portable ZIP is not code-signed. Windows SmartScreen may show a first-run
warning. Reims Manager 1.0.4-1 supports 64-bit Windows 10 and Windows 11 only.
