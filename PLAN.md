# PLAN - GPU-Forge 0.1.0

Goal: one owner forge for NVIDIA GPU work: RTX 40 tensor unlock on Windows (pinned, reproduced Ada UEFI port),
measured gaming/AI presets for the RTX 4080 SUPER Zotac Trinity, benchmark + stability evidence, and the
upstream contribution.

| ID | Task | Status | Depends on | Verify | Evidence |
|---|---|---|---|---|---|
| T1 | Pick unlock route for AD103 on Windows | complete | - | file:DECISIONS.md | Zagitta Linux-only; windows-GPU-UNLOCK GA10x-only; Ada port admits 2702 |
| T2 | Reproduce upstream EFI from source | complete | T1 | cmd:gpuforge unlock build | reproduced: true, sha256 e2780f1a...c231 |
| T3 | Review upstream installer scripts | complete | T1 | file:VALIDATION.md | no upload/obfuscation/extra persistence |
| T4 | Forge CLI | complete | - | cmd:python tests/run_tests.py | 75 tests OK |
| T5 | First elevated sweep: mem / core / uv | complete | T4 | file:evidence/rtx4080s-zotac-trinity/tune-1-first-sweep.json | core +240 reset, +270 CUDA error |
| T6 | Memory re-sweep | complete (ended in a bugcheck) | T5 | file:evidence/rtx4080s-zotac-trinity/tune-2-memory-to-failure-reconstructed.json | +3500 clean, +4000 corrupt, bugcheck 0x7E |
| T14 | Harden the tuner, round 1 (load-gated offsets, ceilings, failure memory, journal, fsync, guarded logon apply) | complete | T6 | cmd:python tests/run_tests.py | tests/test_safety.py |
| T15 | Hardened sweep + undervolt caps on hardware | complete | T14 | file:evidence/rtx4080s-zotac-trinity/tune-3-hardened-sweep.json | 19 steps, 0 errors, 0 driver events |
| T7 | Measured presets for 10de:2702 / 19da:4702 + soaks | complete | T15 | cmd:gpuforge preset list | 4 soaks passed |
| T16 | Harden the tuner, round 2 (independent review findings) | complete | T14 | cmd:python tests/run_tests.py | 37 safety tests, 34/34 mutations caught |
| T17 | Dead-man's switch on hardware | complete | T16 | file:evidence/rtx4080s-zotac-trinity/deadman-check.json | stock clocks 0.11 s after the tuner was killed |
| T18 | Harden the tuner, round 3 (second review findings) | complete | T16 | cmd:python tests/run_tests.py | 62 safety tests, 67/67 mutations caught |
| T8 | Unlock prerequisites (Secure Boot off, Fast Startup off) | pending (owner) | T2 | cmd:gpuforge unlock check | Secure Boot on, Fast Startup on |
| T9 | Unlock install + trial + A/B bench | pending (owner reboots) | T8 | cmd:gpuforge unlock status | - |
| T10 | Upstream docs PR (RTX 40 status row) | complete | - | cmd:gh pr view 557 -R windows-GPU-UNLOCK/Windows-GPU-UNLOCK | PR #557 open |
| T11 | Install.ps1 (venv, PATH launcher, skill) | complete | T4 | cmd:gpuforge doctor | launcher on PATH |
| T19 | One-step install (`-Full`, `gpuforge setup`) and release archive | complete | T11 | cmd:python tools/build_release.py | fresh install from the archive, see VALIDATION.md |
| T12 | README presentation, CI, GitHub repo | see VALIDATION.md | T7 | file:README.md | - |

## Decisions
See DECISIONS.md.

## Assumptions
- Compute stability approximates game stability only with margins; a game session is the final check.

## Risks
- Unlock trial can black-screen until power-off; recovery documented in docs/UNLOCK.md.
- A core ramp past the recorded failure can still reset the driver; it is opt-in (`--core-max`) and warned.
