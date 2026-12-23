# Reims Manager 1.0.3

Stable release for Linux and 64-bit Windows 10/11.

## What's new

- Added a Windows desktop application and portable ZIP package. Windows uses the Reims vGPU tools installed on that PC.
- Added a storage-folder chooser when creating a VM on Linux and Windows.
- Improved Reims Link folder sharing. On Linux with Samba, Reims Link can open the SMB share in Finder; without Samba, Reims Link still transfers files directly. Windows supports direct Reims Link file browsing and transfer.
- Updated the VM setup and host information screens and added clearer Reims Link and Windows USB limitations.
- Added stable release update checks and a Reims Link macOS DMG.

## Requirements and known limits

- Install Reims vGPU separately before using Reims Manager.
- Windows USB passthrough is unavailable because the upstream Reims USB command is Linux-only.
- macOS 27 ARM VM creation is available only on supported Linux hosts in this release. Windows VM creation supports the x86-64 macOS versions exposed by the installed Reims tools.
- Reims Manager does not include macOS. Follow Apple's license and hardware terms for your copy.
