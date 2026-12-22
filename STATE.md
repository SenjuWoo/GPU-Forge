# STATE - GPU-Forge

- **Version:** 0.4.0 (single source `src/gpuforge/__init__.py`; `gpuforge verify` checks that VERSION, the
  CHANGELOG `## [X.Y.Z]` heading, this line and QUALITY.md agree)
- **Goal:** owner forge for NVIDIA GPU work: RTX 40 tensor unlock on Windows, measured presets for the
  RTX 4080 SUPER Zotac Trinity (gaming + AI image generation), benchmarks and stability evidence.
- **Published:** v0.3.0 (tag at bae42f8, zip SHA-256
  `84a06cedbef7e08909b48be171b3b6da9704fdc798b141e8906f045111904f97`); it is also the rollback. 0.4.0 is
  committed, not pushed, tagged or released.

## Next action
- Release 0.4.0 (AGENTS.md, Release from step 2); the installed skill copies are 0.3.0 until step 5 runs.
- Hardware (owner): the driver events below (PLAN H1).

## Open limits
- Driver events (owner's call, nothing changed by the forge): bugcheck 0x133 (DPC watchdog) on
  2026-12-10 03:37 with `daily` (+135 core, +1000 NVML memory) armed; the logon guard then turned logon apply
  off, as designed. nvlddmkm 153 and 13 events continue through 12-19 (`gpuforge events --hours 336`). The
  forge applies nothing since 12-10: on 12-22 the card reads +120 core / +950 NVML memory, not a forge preset, and
  FireStorm starts with Windows and applies its own profile. The logon task itself is healthy (`gpuforge persist
  status`: Ready, last result 0). Next step: FireStorm to stock and watch the events; if they stop,
  `gpuforge preset validate daily` with the card idle; if they go on at stock, the overclock is not the cause.
- Unlock not installed on the reference card: the owner keeps Secure Boot on for kernel anti-cheat games, and
  the unlock route needs it off (docs/UNLOCK.md). Deferred until an AI-only session (PLAN T8, T9).
- Presets are compute-validated; the final check is a long session in a demanding game + `gpuforge events`.
- The tune, soak and bench code of 0.2.0 and later has never run on the card under load: offline suite only.
- Upstream pin stays at 35c302f: upstream main (1e6f605) changed the EFI source but has not rebuilt the
  shipped payload, so a pin move would not reproduce. Move it through the gate when upstream publishes it.

## Dead ends
- Upstream docs PR windows-GPU-UNLOCK#557 (RTX 40 status row): closed unmerged 2026-12-01. The branch is on
  the owner's fork; nothing pending.
- Zagitta gpu-unlock is Linux-only; windows-GPU-UNLOCK admits GA10x only (DECISIONS.md).

## Map
- `src/gpuforge/` CLI (one module per job, each with a docstring; README "How it works"); `tests/` offline suite (`tests/run_tests.py`, parallel);
  `tools/` release builder, elevated session, dead-man check; `evidence/` curated hardware runs;
  `skills/gpu-forge/` agent skill; `forge_mcp.py` opt-in MCP bridge.
- Writable state: `.gpuforge/` (results, upstream checkout, backups, logs at `.gpuforge/logs/gpuforge.jsonl`,
  rotated at 2 MiB). Upstream installer log: `%ProgramData%\GPU-Unlock\installer.log`.
- Install record: `%LOCALAPPDATA%\GPUForge\install.json`; launcher `%LOCALAPPDATA%\GPUForge\bin\gpuforge.cmd`
  runs this checkout. `gpuforge doctor` compares the installed skill copies with `skills/gpu-forge` by hash.
- Local reference copies (gitignored, not shipped): `reference/nvidia-skills/` (NVIDIA/skills, Apache-2.0,
  re-fetchable; triage in DECISIONS.md), `reference/windows-GPU-UNLOCK/` (clone for the closed PR #557; its
  branch is on the fork), `reference/zagitta-gpu-unlock-linux/`. Removal is the owner's call (PLAN N1).

## Commands
- Gate: `gpuforge verify` (`--quick` while iterating). Hardware: `gpuforge doctor`, `gpuforge bench --quick`.
- One elevated command: add `--elevate`. Several: `tools/elevated-session.ps1 -Steps "a;b;c"` (one prompt).
- Refresh the install and skills: `powershell -NoProfile -ExecutionPolicy Bypass -File Install.ps1 -Skills -SkipTests`.
