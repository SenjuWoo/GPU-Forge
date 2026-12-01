# Tensor-core unlock on Windows

GeForce RTX cards run FP16, BF16 and TF32 tensor math with FP32 accumulation at half the rate the silicon
can do. The unlock lifts that cap. It helps AI work (image generation in FP16/BF16, training, LLM prompt
processing). **It does nothing for games, DLSS, ray tracing, FP32 CUDA, FP8/INT8 or LLM token generation.**

## Which project does what

| Project | OS | Cards | GPU-Forge use |
|---|---|---|---|
| [Zagitta/gpu-unlock](https://github.com/Zagitta/gpu-unlock) | Linux kernel module | RTX 20/30/40 | reference (the recipe everything else ports) |
| [windows-GPU-UNLOCK](https://github.com/windows-GPU-UNLOCK/Windows-GPU-UNLOCK) | Windows, UEFI | RTX 30 (GA102/104/106), exact machine profiles | not used for RTX 40 |
| [gpu-unlock-for-windows](https://github.com/Zihao-Wu06/gpu-unlock-for-windows) | Windows, UEFI | RTX 4090, 4080, 4080 SUPER, 4070 family | **driven by `gpuforge unlock`** at a pinned commit |

## How it works

A small UEFI program runs before Windows at every start, checks it is the expected card in a cold state, lets
the card's own signed firmware apply the faster setting, resets the card, hands the display back and starts
Windows Boot Manager. The setting is lost at every power-off, so it is applied at every start. Nothing is
flashed and the NVIDIA driver is unmodified.

## What GPU-Forge adds

- Fetches the pinned upstream commit (a commit SHA is a content hash).
- Rebuilds `gpuunlock.efi` from source with the pinned Zig 0.15.2 and refuses to continue unless the result is
  byte-identical to the hash in `tools.lock.json` and the upstream manifest. The installer's own scripts were
  reviewed at that commit (no upload, no obfuscation, no persistence beyond its boot entry and partition).
- Runs the upstream installer actions with JSON output, maps each failed check to a fix, and requires
  `--confirm` for every action that changes boot configuration.

## Steps

1. `gpuforge doctor` and `gpuforge card` - the card must be admitted (`reported` or `verified` for ada-windows).
2. `gpuforge setup --unlock` (the installer runs it on an admitted card) - expect `reproduced: true`. The single
   steps are `gpuforge unlock setup` and `gpuforge unlock build`.
3. **You:** BIOS -> Secure Boot off (ASUS: Boot > Secure Boot > OS Type = Other OS). Turn Fast Startup off
   (`powercfg /h off`, elevated). BitLocker / Device Encryption must be off. One monitor, on the NVIDIA card.
4. Elevated: `gpuforge unlock check` - every item `ok`.
5. Elevated: `gpuforge unlock install --mode partition --confirm` (makes a hidden 300 MiB FAT32 partition by
   shrinking an NTFS volume; the check names which) or `--mode usb --drive E: --confirm`.
6. Reboot. The first start only reads the card and writes its profile.
7. Elevated: `gpuforge unlock trial --confirm`, reboot. The screen goes black briefly during the handoff.
8. `gpuforge unlock status` (look for `unlocked: true`) and `gpuforge bench --label unlocked`.
9. Only after a verified trial: `gpuforge unlock enable --confirm` - unlock at every start.

## If the screen stays black

Hold the power button to switch off. Power on, open the boot menu (F8 on ASUS), choose **Windows Boot
Manager**, then `gpuforge unlock disable --confirm`. The trial permission is used up before the attempt, so
nothing repeats by itself. `gpuforge unlock uninstall --confirm` removes the boot entry and gives the
partition space back.

## Secure Boot and anti-cheat

The boot program is unsigned, so Secure Boot has to be off whenever the unlock is in use, and upstream lists
Secure Boot on as not supported. Games whose kernel anti-cheat requires Secure Boot will not start in that state.
The unlock does not outlast a restart, so the two can alternate: `gpuforge unlock disable --confirm` and Secure
Boot on for those games, Secure Boot off and `gpuforge unlock enable --confirm` for an AI session. Running a
self-signed copy with Secure Boot on is untested here.

## Skip once

Boot menu -> Windows Boot Manager starts Windows without the unlock.
