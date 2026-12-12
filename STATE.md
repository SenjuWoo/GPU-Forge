- Released v0.2.2 (2026-12-11) from 9a3fee4: AI-first contract (every command takes --json; capabilities and plan everywhere; opt-in MCP bridge). CI: ci SUCCESS https://github.com/SenjuWoo/GPU-Forge/actions/runs/48924027071. Assets: gpu-forge-0.2.2.zip, SHA256SUMS.
# STATE - GPU-Forge

- **Version:** 0.2.1 (single source: `src/gpuforge/__init__.py`; mirrors VERSION and CHANGELOG, checked by `gpuforge verify`)
- **Goal:** owner forge for NVIDIA GPU work: RTX 40 tensor unlock on Windows, measured presets for the
  RTX 4080 SUPER Zotac Trinity (gaming + AI image generation), benchmarks and stability evidence.
- **Build/run:** `gpuforge verify` is the gate (`--quick` while iterating); `gpuforge doctor` on hardware
  (`gpuforge.cmd <command>` from the checkout). One elevated command: add `--elevate`. Several:
  `tools/elevated-session.ps1 -Steps "a;b;c"` (one UAC prompt).
- **Release:** push, wait for CI on that commit, then push the tag `vX.Y.Z`: `.github/workflows/release.yml`
  builds the archive (`tools/build_release.py`), attests it and publishes it with `SHA256SUMS` and a manifest.
- **Logs:** `.gpuforge/logs/gpuforge.jsonl` (rotates at 2 MiB); results `.gpuforge/results/`; upstream installer
- **References:** `reference/nvidia-skills/` is a local gitignored copy of NVIDIA/skills (Apache-2.0, placed 2026-12-05 from Tools\Github); evaluate individual skills before installing any into agent hosts.
  log `%ProgramData%\GPU-Unlock\installer.log`.
- **Last known good:** 0.2.1 (`gpuforge verify` clean with 112 tests, doctor green on the reference card).
  Released as v0.2.1 from commit b52cb9f (CI run 47228265788, release run 47228551502; zip SHA-256
  `48a0a2095f2433e903ad5d99dc73aa7649f9ea54d17586b3efa35f0e6480cdc4`, equal to a local build of the tag).
  Installed on the reference machine. v0.2.0 (ac997b8) came out an hour earlier. Rollback: tag `v0.1.2`.

## NEXT ACTION
- Nothing is in progress. PLAN.md rows U1-U20 carry the 0.2.0 evidence. The next useful hardware step is a
  full `gpuforge tune` and `gpuforge preset validate daily` on the 0.2.0 code with the card idle (see Open
  items: driver events on 2026-12-03).

## Done
- CLI: doctor, plan, facts, card, oc, bench, tune, preset (incl. validate), persist (guarded), events, unlock,
  results, capabilities; `--elevate` on any command.
- Unlock route pinned (gpu-unlock-for-windows 35c302f since 0.2.0) and reproduced: EFI rebuilt byte-identical with Zig 0.15.2.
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
  real `%LOCALAPPDATA%\GPUForge`, proven without the redirected copy, which was then removed. Since 0.2.0 the
  installers work from such a shell: the install folder is created outside the app container and proven with a
  write (`tools/packaged-guard.ps1`).
- Upstream docs PR windows-GPU-UNLOCK#557 (RTX 40 status row, EN + KO), open.

## Next
- Unlock on the reference card (owner's steps: Secure Boot off, Fast Startup off, reboots):
  `gpuforge unlock install --mode partition --confirm --elevate` -> reboot ->
  `gpuforge unlock trial --confirm --elevate` -> reboot -> `gpuforge unlock status` +
  `gpuforge bench --label unlocked` -> `gpuforge unlock enable --confirm --elevate`.
- After a verified trial: file the compatibility report with the Ada port, move the card to `verified`.

## Open items
- The logon task on the reference machine was registered by 0.1.x with a relative launcher and fails at every
  logon (`doctor` warns). Its owner runs `gpuforge persist install daily --elevate` once (one UAC prompt), after
  deciding about the driver events below. FireStorm autorun has been applying the profile meanwhile.
- Unlock not installed on the reference card: its owner keeps Secure Boot on for kernel anti-cheat games, and the
  unlock route needs it off (docs/UNLOCK.md, Secure Boot and anti-cheat). Deferred until an AI-only session.
- Presets are compute-validated; the final check is a long session in a demanding game + `gpuforge events`.
- The System log holds 67 nvlddmkm 13 (graphics exception) and 4 nvlddmkm 153 events on 2026-12-03 between
  12:00 and 14:00, with `daily` (+135 core, +1000 NVML memory) applied and the card under another program's
  load. No bugcheck or unclean shutdown, so the logon guard did not trip. Whether the preset or the program
  caused them is not known: run `gpuforge preset validate daily` with the card idle, and lower the preset if
  it fails or the events return.
- 0.2.0 was not run against the card under load (tune, soak, bench): offline suite only for those paths.
- No full multi-step sweep has run since round 1; later rounds have a one-step soak, the dead-man check and the
  offline suite behind them (see VALIDATION.md).
