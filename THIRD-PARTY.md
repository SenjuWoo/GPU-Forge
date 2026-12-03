# Third-party components

Nothing third-party is vendored. These are fetched at pinned versions on demand:

| Component | License | How it is used |
|---|---|---|
| [gpu-unlock-for-windows](https://github.com/Zihao-Wu06/gpu-unlock-for-windows) @ 35c302f | GPL-2.0-only (its EFI also carries EDK2 BSD-2-Clause-Patent, NVIDIA MIT and CMP40HX MIT notices) | cloned into `.gpuforge/upstream`, EFI rebuilt from source, its installer run as a separate program |
| [Zig](https://ziglang.org) 0.15.2 | MIT | compiler for the EFI rebuild, downloaded into `.gpuforge/tools` |
| NVIDIA firmware inputs | NVIDIA license | downloaded and unpacked on your PC by the upstream installer; never stored in this repository |

Research credits: [Zagitta/gpu-unlock](https://github.com/Zagitta/gpu-unlock) (the Linux recipe),
[windows-GPU-UNLOCK](https://github.com/windows-GPU-UNLOCK/Windows-GPU-UNLOCK) (the Ampere UEFI port).
