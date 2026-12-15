# Security

GPU-Forge drives a third-party pre-boot program (gpu-unlock-for-windows) and writes GPU clock settings.

- The pre-boot program is never taken on trust: `gpuforge unlock build` rebuilds it from the pinned commit with a
  pinned, hash-checked Zig and refuses to install unless the bytes equal the pinned SHA-256.
- The installer is only run with a build receipt for the commit and hash pinned now; a receipt from before a pin
  move does not count.
- Pins move only through a review gate recorded in the repository's
  [VALIDATION.md](https://github.com/SenjuWoo/GPU-Forge/blob/main/VALIDATION.md) (source review of the installer
  scripts, reproduced build, tests).
- The unlock route requires Secure Boot off. That lowers boot-chain protection; turn it back on if you uninstall.
- GPU-Forge uploads nothing. Network access: `git clone` of the pinned repository, the pinned Zig download, and
  the upstream installer's own hash-pinned downloads (download.nvidia.com, archive.archlinux.org, python.org),
  and, only for `gpuforge setup --torch` / `Install.ps1 -Torch`, pip installing PyTorch from download.pytorch.org
  and its dependencies from pypi.org into the forge's own `.venv`.

Report a vulnerability through a private GitHub security advisory on this repository.
