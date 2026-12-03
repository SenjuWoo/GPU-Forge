# PLAN - GPU-Forge 0.2.0

Goal: one owner forge for NVIDIA GPU work: RTX 40 tensor unlock on Windows (pinned, reproduced Ada UEFI port),
measured gaming/AI presets for the RTX 4080 SUPER Zotac Trinity, benchmark + stability evidence, and the
upstream contribution.

| ID | Task | Status | Depends on | Verify | Evidence |
|---|---|---|---|---|---|
| T1 | Pick unlock route for AD103 on Windows | complete | - | file:DECISIONS.md | Zagitta Linux-only; windows-GPU-UNLOCK GA10x-only; Ada port admits 2702 |
| T2 | Reproduce upstream EFI from source | complete | T1 | cmd:gpuforge unlock build | reproduced: true, sha256 e2780f1a...c231 |
| T3 | Review upstream installer scripts | complete | T1 | file:VALIDATION.md | no upload/obfuscation/extra persistence |
| T4 | Forge CLI | complete | - | cmd:python tests/run_tests.py | 82 tests OK |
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

| U1 | Event-log reader: a log that cannot be read must raise, not return `[]` (tune, persist, events) | complete | - | cmd:gpuforge verify | cmd:gpuforge verify @ 6dff9b0 exit=0 (111 tests, 135 documented commands, no failures) |
| U2 | Unlock gate: the receipt must be for the commit and EFI hash pinned now | complete | - | cmd:gpuforge verify | cmd:gpuforge verify @ 6dff9b0 exit=0 (111 tests, 135 documented commands, no failures) |
| U3 | Doctor: unreadable Secure Boot / Fast Startup is `warn`, not "off"; BitLocker transitional states warn | complete | - | cmd:gpuforge verify | cmd:gpuforge verify @ 6dff9b0 exit=0 (111 tests, 135 documented commands, no failures) |
| U4 | Presets measured on another board of the same chip are `proposed` on this one | complete | - | cmd:gpuforge verify | cmd:gpuforge verify @ 6dff9b0 exit=0 (111 tests, 135 documented commands, no failures) |
| U5 | Update keeps failure memory and logon state (state moves with the install); uninstall removes the logon task | complete | - | cmd:python -m unittest tests.test_install | cmd:python -m unittest tests.test_install @ 6dff9b0 exit=0 |
| U6 | Undervolt phase stops at the first unstable capped step | complete | - | cmd:gpuforge verify | cmd:gpuforge verify @ 6dff9b0 exit=0 (111 tests, 135 documented commands, no failures) |
| U7 | SECURITY.md network list names the PyTorch download; the mutation claim is marked as not reproducible from the repo | complete | U20 | file:SECURITY.md | file:SECURITY.md, file:VALIDATION.md @ 6dff9b0 |
| U8 | `--elevate` carries the session's GPUFORGE_* variables into the elevated run | complete | - | cmd:gpuforge verify | cmd:gpuforge verify @ 6dff9b0 exit=0 (111 tests, 135 documented commands, no failures) |
| U9 | Robustness: `unlock build` uses its own interpreter, downloads and subprocesses have timeouts and fixes, NVML temperature falls back to `nvmlDeviceGetTemperatureV`, a card without a power limit can be tuned | complete | - | cmd:gpuforge verify | cmd:gpuforge verify @ 6dff9b0 exit=0 (111 tests, 135 documented commands, no failures) |
| U10 | Installers work from a packaged (MSIX) agent shell instead of refusing | complete | - | cmd:python -m unittest tests.test_install | cmd:python -m unittest tests.test_install @ 6dff9b0 exit=0 |
| U11 | `bench`, `tune`, `preset validate` take the machine GPU lock when the bundle provides one (lesson) | complete | - | cmd:gpuforge verify | cmd:gpuforge verify @ 6dff9b0 exit=0 (111 tests, 135 documented commands, no failures) |
| U12 | Usage errors: empty `oc set`, unknown `--phases`, bad `--core-steps`; each shows the subcommand's usage; failures are logged; log rotates | complete | - | cmd:gpuforge verify | cmd:gpuforge verify @ 6dff9b0 exit=0 (111 tests, 135 documented commands, no failures) |
| U13 | PyTorch wheel indexes follow what the index serves today (cu126, cu130, cu132) | complete | - | cmd:gpuforge verify | cmd:gpuforge verify @ 6dff9b0 exit=0 (111 tests, 135 documented commands, no failures) |
| U14 | `doctor` and `setup` under 1 s (cached CUDA probe, one PowerShell call, parallel probes) | complete | - | cmd:gpuforge doctor (timed) | cmd:gpuforge doctor @ 6dff9b0 exit=0, 494 ms warm (3.7 s on the first run after an interpreter or driver change); was 5,575 ms |
| U15 | `tune --quick` and `--budget MINUTES` (lesson); quick results never become `measured` presets | complete | U6 | cmd:gpuforge verify | cmd:gpuforge verify @ 6dff9b0 exit=0 (111 tests, 135 documented commands, no failures) |
| U16 | `gpuforge verify [--quick]`: data, pins, version mirrors, every documented command against the parser, test suite; ends with `failures[]`. `capabilities` lists nested options | complete | - | cmd:gpuforge verify | cmd:gpuforge verify @ 6dff9b0 exit=0 (111 tests, 135 documented commands, no failures) |
| U17 | Release: built twice, manifest, older archives pruned; CI on 3.10/3.14/3.15 runs `verify`; tag workflow publishes with an attestation; Dependabot for actions | complete | U16 | cmd:python tools/build_release.py | cmd:python tools/build_release.py HEAD --dist <temp> @ 6dff9b0 exit=0 (reproducible, 61 files); CI run 47225940710 green on ac997b8; release run 47226249598 published v0.2.0 with SHA256SUMS, manifest and attestation, asset hashes verified |
| U18 | Upstream pin 84c170b -> 35c302f through the gate (installer diff review, rebuild, hash) | complete | U2 | cmd:gpuforge unlock build | cmd:gpuforge unlock build @ 6dff9b0 exit=0 (reproduced e2780f1a...c231 at 35c302f) |
| U19 | Dead code out (unused installer actions, unused `doctor.run(offline)`), FireStorm config read byte-safe | complete | - | cmd:gpuforge verify | cmd:gpuforge verify @ 6dff9b0 exit=0 (111 tests, 135 documented commands, no failures) |
| U20 | Docs, skill, STATE, changelog, version 0.2.0; lessons closed | complete | U1-U19 | cmd:gpuforge verify | cmd:gpuforge verify @ 6dff9b0 exit=0 (111 tests, 135 documented commands, no failures) |
| U21 | Logon task registered with a relative launcher failed at every logon: absolute path, and `doctor` / `persist status` report a task that cannot run | complete | - | cmd:gpuforge verify | cmd:gpuforge verify @ 6dff9b0 exit=0; cmd:gpuforge doctor @ 6dff9b0 exit=0 (logon-task warn on the reference machine until the task is registered again) |
| U22 | Independent review of c5a4e15: budget-cut phases as preset evidence, failed BitLocker probe shown as off, log rotation missing, lock file taken over while being written, `--budget nan`, release without a green CI run | complete | U1-U20 | cmd:gpuforge verify | cmd:gpuforge verify @ 6dff9b0 exit=0 |
| U23 | 0.2.1: a lock holder this process may not query (elevated run) counts as alive; `events` stops reading at the limit; release build pins the time zone; release workflow accepts any green CI run on the commit | complete | U22 | cmd:gpuforge verify | cmd:gpuforge verify @ REPLACESHA exit=0 (112 tests) |

## Decisions
See DECISIONS.md.

### Upgrade audit, 2026-12-03 (baseline 73cbbd2: 85 tests green in 9.7 s, cold start 120 ms, doctor 5.6 s)

Ranked by cost. Each was checked against the code or a run.

- U1 `tune.py:58`, `persist.py:50`, `cli.py:240`: `Get-WinEvent ... -ErrorAction SilentlyContinue` swallows every
  error, so `powershell_list` gets `[]`. Run: a query on log `NoSuchLog-xyz` returns `[]`, the same as an empty
  window. DECISIONS says an unreadable log is never an empty one; only the PowerShell-did-not-finish case was covered.
- U2 `unlock.py:195`: `core()` accepts any receipt with `reproduced: true`; `setup.py:48` also compares the commit.
  After a pin move the old receipt would still open `unlock install`.
- U3 `doctor.py:70-78`: `secure_boot()` / `fast_startup()` return `None` when the key cannot be read and doctor
  prints "off" with `pass`; BitLocker shell values 4, 5, 6 fall through to `pass`.
- U4 `presets.py:232`: no preset for the board falls back to the same chip on any board, tier still `measured`.
- U5 state is `<install folder>/.gpuforge` and the release zip extracts to a versioned folder: an update starts
  with no failure memory (`known_limits`) and no `persist.json`; `Install.ps1` overwrites `install.json` unread.
  `Uninstall.ps1` leaves the elevated `GPU-Forge preset` task pointing at a deleted launcher.
- U6 `tune.py:581`: `continue` after an unstable capped step runs the remaining caps at offsets that just failed.
- U8 `cli.py:452`: the elevated child gets GPUFORGE_ROOT and GPUFORGE_HOME only; a session GPUFORGE_TORCH_PYTHON,
  GPUFORGE_ZIG or GPUFORGE_ADA_DIR is lost and `tune --elevate` reports "no torch".
- U9 `unlock.py:145` bare `python`; `unlock.py:120` `urlretrieve` without timeout; `nvml.py:98` constraints rc
  ignored, then `tune.py:525` `set_power(0)`; `nvmlDeviceGetTemperature` is on NVML's deprecated list.
- U10 `Install.ps1 -DryRun` from a desktop-app agent shell: exit 1 (probe write lands in the package cache). The
  forge standard asks for a WMI-created real folder instead of a refusal.
- U13 download.pytorch.org today: cu128 stops at torch 2.11; cu126 and cu130 carry 2.14.1; cu132 carries 2.15.0.
- U14 doctor 5.6 s: 2.9 s CUDA probe (imports torch), five PowerShell starts (1.8 s), all serial. setup 3.2 s.
- U16 no single gate: `python tests/run_tests.py` only; nothing checks that a command in the docs still parses.
- U17 release build is reproducible (two builds, same SHA-256, equals the published 0.1.2 asset) but nothing
  checks that; no manifest; CI never runs the Python installed on the reference machine (3.14); 3.10 is EOL.
- U18 upstream main is 35c302f (2026-12-02, installer reports a skipped firmware start; no EFI change stated).

## Assumptions
- Compute stability approximates game stability only with margins; a game session is the final check.

## Risks
- Unlock trial can black-screen until power-off; recovery documented in docs/UNLOCK.md.
- A core ramp past the recorded failure can still reset the driver; it is opt-in (`--core-max`) and warned.
