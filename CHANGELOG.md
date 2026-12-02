# Changelog

## [0.1.2] - 2026-12-01

- `Install.ps1` and `Uninstall.ps1` refuse to run from a packaged (MSIX) process, such as a shell an AI desktop
  app started for its agent, and say so in one line before writing anything. Windows silently redirects that
  process's writes under `%LOCALAPPDATA%` into the app's package cache, so the launcher looked installed to that
  app and did not exist for any other terminal. The check covers a package identity, an install folder inside a
  package cache, and a probe write that lands in one.

## [0.1.1] - 2026-12-01

- `gpuforge --version` (or `-V`) prints `gpuforge <version>` and exits 0.
- Pinned dependencies checked against upstream: the gpu-unlock-for-windows pin is its newest commit, the CI
  actions' major tags already resolve to their newest releases, and Zig stays at 0.15.2 because the upstream EFI
  build and its published hash are tied to it. Nothing changed.

## [0.1.0] - 2026-12-01

First release.

- `gpuforge` CLI with one JSON envelope and stable exit codes: `doctor`, `plan`, `facts`, `card`, `oc`, `bench`,
  `tune`, `preset`, `persist`, `events`, `unlock`, `results`, `capabilities`.
- Tensor-core unlock for RTX 40 on Windows through gpu-unlock-for-windows at a pinned commit: fetch, pinned Zig
  0.15.2, reproducible EFI rebuild gated on the pinned hash, installer actions with `--confirm`, failed checks
  mapped to fixes.
- NVML through ctypes: clock offsets, power limit, clock caps; FireStorm unit conversion (NVML = 2 x FireStorm).
- Measured tuning: error-checked memory and core ramps and a clock-cap undervolt, with P2-memory and core
  margins; original values restored afterwards.
- Tuning safety: tuned clocks are applied only while the worker's load runs (ready / go / done / release
  handshake) and the card sits at stock clocks between steps; each step starts with an error pre-check and stops
  at the first wrong result; memory is ramped at stock core; default ceilings (+3000 NVML memory, +300 MHz core)
  with `--mem-max` / `--core-max`; ramps stay below every failure recorded for the card (tune and soak files);
  a journal entry is fsynced before each step and a crashed step is recorded as a failure by the next run.
- Dead-man's switch: the worker runs in its own process group and restores stock clocks itself if the tuner
  process disappears or goes silent (`tools/deadman-check.py` verifies it on hardware).
- Inconclusive steps: a worker that never started, ran out of memory, or an unreadable event log stops the ramp
  without being recorded as a hardware failure. Offsets found on the card after an unfinished sweep are not
  restored. Each value is lowered separately; a card that cannot be put back keeps the journal.
- The journal of an unfinished sweep stays until a sweep completes or `oc reset` closes it, so a run that
  cannot start (not elevated, no torch) does not lose it. `oc reset` writes every stock value on its own.
- A sweep gives back the clock cap of the preset applied through `preset apply`.
- An event log that cannot be read is never taken for an empty one: a clean-looking step becomes inconclusive,
  a wrong result stays a failure, and the logon apply skips that logon without tripping.
- The error check sizes its memory pattern to the free VRAM, so smaller cards are tested instead of failing with
  out-of-memory.
- `daily` and the AI presets use half the measured memory pick: the long-term setting.
- `preset validate <id>`: fixed-point soak with the memory 500 NVML above the preset (the clock a game uses).
- `persist run`: the logon apply skips itself after an unclean shutdown or an unfinished sweep, until re-armed.
- `--elevate` on any command: one UAC prompt, result relayed as the same JSON document.
- One-step install: `START-HERE.bat` (or `Install.ps1 -Full`) installs the command and every part the PC can use.
  `gpuforge setup` reports the optional parts and adds them: a private CUDA PyTorch environment for `bench` and
  `tune` when no other Python has it (`--torch`), and the pinned Zig, upstream source and rebuilt, hash-checked
  EFI for the unlock (`--unlock`). `doctor` reports which PyTorch it will use.
- Release archive built from the tagged commit by `git archive`, published with its SHA-256.
- `events` also lists bugchecks (1001), Kernel-Power 41 and unexpected shutdowns (6008).
- Benchmark worker (FP16/BF16/TF32/FP32 GEMM, median copy bandwidth, bit-exact repeat check, NVML telemetry)
  running under any CUDA torch Python (ComfyUI's is found through comfy-forge).
- Presets for the RTX 4080 SUPER Zotac Trinity, export to FireStorm profile slots, logon task for clock caps.
- Result files are written durably (fsync before rename).
- `tools/elevated-session.ps1` batches elevated steps behind one UAC prompt.
