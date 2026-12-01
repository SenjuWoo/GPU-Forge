# Security

GPU-Forge drives a third-party pre-boot program (gpu-unlock-for-windows) and writes GPU clock settings.

- The pre-boot program is never taken on trust: `gpuforge unlock build` rebuilds it from the pinned commit with a
  pinned, hash-checked Zig and refuses to install unless the bytes equal the pinned SHA-256.
- Pins move only through a review gate recorded in `VALIDATION.md` (source review of the installer scripts,
  reproduced build, tests).
- The unlock route requires Secure Boot off. That lowers boot-chain protection; turn it back on if you uninstall.
- GPU-Forge uploads nothing. Network access: `git clone` of the pinned repository, the pinned Zig download, and
  the upstream installer's own hash-pinned downloads (download.nvidia.com, archive.archlinux.org, python.org).

Report a vulnerability through a private GitHub security advisory on this repository.
