# STATE - GPU-Forge

- **Version:** 0.1.2 (single source: `src/gpuforge/__init__.py`; mirrors VERSION, CHANGELOG, test-enforced)
- **Goal:** owner forge for NVIDIA GPU work: RTX 40 tensor unlock on Windows, measured presets for the
  RTX 4080 SUPER Zotac Trinity (gaming + AI image generation), benchmarks and stability evidence.
- **Build/run:** `python tests/run_tests.py`; `gpuforge doctor` (or `gpuforge.cmd doctor` from the checkout).
  One elevated command: add `--elevate`. Several: `tools/elevated-session.ps1 -Steps "a;b;c"` (one UAC prompt).
- **Logs:** `.gpuforge/logs/gpuforge.jsonl`; results `.gpuforge/results/`; upstream installer log
  `%ProgramData%\GPU-Unlock\installer.log`.
- **Last known good:** 0.1.2 (85 offline tests green, 67 of 67 safety mutations caught, doctor green on the
  reference card; release archive install-tested from the published asset of 0.1.0).

## Done
- CLI: doctor, plan, facts, card, oc, bench, tune, preset (incl. validate), persist (guarded), events, unlock,
  results, capabilities; `--elevate` on any command.
- Unlock route pinned (gpu-unlock-for-windows 84c170b) and reproduced: EFI rebuilt byte-identical with Zig 0.15.2.
  Installer scripts reviewed (no upload, obfuscation or extra persistence). Elevated `unlock check` fails only on
  Secure Boot on the reference machine.
- Tuner hardened in two rounds after a sweep bugchecked the reference machine (memory +4000 NVML left applied
  after the load ended). Round 1: load-gated offsets, stock clocks between steps, error pre-check and first-error
  stop, memory ramped at stock core, default ceilings, failure memory across runs, fsynced results, crash
  journal, guarded logon apply. Round 2 (independent review): offsets found after an unfinished sweep are not
  restored, each value lowered separately, journal kept when the card cannot be put back, soak and undervolt
  failures remembered, inconclusive steps, worker dead-man's switch in its own process group. Round 3 (second
  review): the journal outlives its bookkeeping, `oc reset` writes each value and closes an unfinished sweep, a
  preset's clock cap is given back, the watchdog has a fallback probe, an unreadable event log is an error.
- Dead-man's switch proven on the reference card: tuner killed mid-step, stock clocks 0.11 s later.
- Measured on the reference card: memory clean to +3000 (failure on record at +4000), core clean to +210 (reset
  on record at +240), undervolt caps at +180.
- Presets `daily` +135/+1000, `gaming-max` +180/+2000, `ai-image` +180/+1000, `ai-cool` +180/+1000 cap 2655 MHz,
  `stock`; all four tuned presets passed their soak. Shipped in `src/gpuforge/presets/10de-2702_19da-4702.json`.
- One-step install: `START-HERE.bat` / `Install.ps1 -Full`, `gpuforge setup` for CUDA PyTorch and the verified
  unlock build, release archive from `tools/build_release.py`.
- MSIX redirect repaired: earlier installs run from the desktop app's agent shell had landed in the app's package
  cache (`LocalCache\Local\GPUForge`), invisible to other terminals. Reinstalled from an unpackaged terminal into
  real `%LOCALAPPDATA%\GPUForge`, proven without the redirected copy, which was then removed. The installers now
  refuse a packaged process (`tools/packaged-guard.ps1`). Run installs from the Terminal panel or a Start-menu terminal.
- Upstream docs PR windows-GPU-UNLOCK#557 (RTX 40 status row, EN + KO), open.

## Next
- Unlock on the reference card (owner's steps: Secure Boot off, Fast Startup off, reboots):
  `gpuforge unlock install --mode partition --confirm --elevate` -> reboot ->
  `gpuforge unlock trial --confirm --elevate` -> reboot -> `gpuforge unlock status` +
  `gpuforge bench --label unlocked` -> `gpuforge unlock enable --confirm --elevate`.
- After a verified trial: file the compatibility report with the Ada port, move the card to `verified`.

## Open items
- Unlock not installed on the reference card: its owner keeps Secure Boot on for kernel anti-cheat games, and the
  unlock route needs it off (docs/UNLOCK.md, Secure Boot and anti-cheat). Deferred until an AI-only session.
- Presets are compute-validated; the final check is a long session in a demanding game + `gpuforge events`.
- No full multi-step sweep has run since round 1; later rounds have a one-step soak, the dead-man check and the
  offline suite behind them (see VALIDATION.md).
