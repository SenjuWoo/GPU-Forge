# Changelog

## [0.4.0] - 2026-12-22

Added

- `gpuforge oc status` has a `live` block: GPU load, used and free VRAM, and `limited_by`, the driver's own answer
  to what holds the clocks right now (`idle`, `sw_power_cap`, `sw_thermal`, `hw_thermal`, `hw_slowdown`, ...).
  Read it while the game or job runs. Works without administrator rights.
- `gpuforge plan` has routes for a crashing or freezing PC, for going back to stock, for "why is it slow" and
  for AI speed (image generation, LLMs, training), next to unlock, tune, bench and status.

Fixed

- `gpuforge plan "my pc crashed while gaming"` answered with a full overclocking sweep, which drives the card up
  to a failure. A fault report (crash, freeze, restart, shutdown, black screen, a game that closes, overheating)
  now leads to the event log, stock clocks and a soak of the suspected preset, and a request to remove an
  overclock leads to `oc reset` and the logon task. Low frame rates lead to a reading under load before any
  tuning. The word "game" alone no longer picks the sweep, so a fault told in unknown words gets a status check.
- `gpuforge facts --grep` finds facts by words in any order, and a search without a hit lists the facts that exist
  instead of an empty answer.

## [0.3.0] - 2026-12-15

Changed (agent contract)

- `capabilities` is brief by default (command, help, subcommands, about 2.4 KB); `--full` gives every argument
  and option as before. `facts` leaves out each fact's source unless `--full`; `events` returns the newest 20
  with messages cut at 120 characters (`--full`: 50 at 200). Default listings stay under 8 KB, and a test
  holds them there.
- A usage error now carries top-level `error`, `fix` and `next` in its JSON envelope (stdout only, exit 2).
  `next` is the help of the command that was called, or the closest command for a mistyped one; never an
  example that would write.
- `gpuforge --help` names the global `--json`, `--pretty` and `--elevate` and the exit codes.
- `doctor` has an install group: the install record and the paths it names, the installed agent skill copies
  compared with `skills/gpu-forge` by SHA-256, and `GPUFORGE_*` paths that are set but gone. All warnings with
  a fix, never a red forge.
- The agent contract lives in AGENTS.md only (its stamped copy in the skill, with a claim about a flag that did
  not exist, is gone); `CLAUDE.md` points to it.

Fixed

- `gpuforge verify` accepted a CHANGELOG heading without brackets, which the release builder then rejected, and
  did not read STATE.md at all, so a stale version there passed the gate. It now uses the builder's heading
  pattern and checks STATE.md and QUALITY.md when they exist.
- Windows PowerShell 5.1 children (the unlock installer, event-log and BitLocker reads, the elevation helper)
  no longer inherit a PowerShell 7 `PSModulePath`.
- Atomic JSON writes and the FireStorm config replace retry briefly when a scanner holds the target (seen as
  access denied under parallel tests).
- `Install.ps1` builds the venv from the base interpreter, not from a venv python that happens to be on PATH.
- The release workflow waits for CI on the tagged commit instead of failing (the early failure is what led to
  the moved v0.2.2 tag), and refuses to re-publish a version from another commit unless a manual run sets
  `replace`; a replace also updates the notes.

Tests

- The suite runs in parallel (`tests/run_tests.py`; `--serial` for plain unittest): `gpuforge verify` takes
  about 20 s instead of 50. `python -m unittest tests.test_cli` works from the repository root.
- New: usage envelope through a real process (stderr empty), listing byte ceilings, version mirrors, the
  builder and verify reading the same heading, skill drift by hash, public text names no person or machine,
  every file the docs name ships in the archive.

## [0.2.2] - 2026-12-11

AI-first contract: --json accepted on every command, capabilities and plan on every forge, an opt-in stdio MCP bridge (python forge_mcp.py: plan, capabilities, doctor, run), and an agent-contract test in the suite.

## [0.2.1] - 2026-12-03

- The GPU lock treated a holder it was not allowed to query (an elevated `tune` seen from a normal terminal) as
  gone and took the lock over. Access denied now counts as alive.
- `events` read the whole time window before taking the first rows (0.2.0 regression: 1.1 s instead of 0.6 s for
  a day); the log read stops at the limit again.
- `tools/build_release.py` pins the time zone, so a local build has the same SHA-256 as the published archive on
  any machine (the 0.2.0 archive was built in UTC; a local build without the pin differed in the stored times).
- The release workflow accepts any successful CI run on the tagged commit; it used to read the newest run, which
  is the tag's own run and still in progress.

## [0.2.0] - 2026-12-03

Fixed

- An event log that could not be read was taken for an empty one in two places: a tuning step could pass, and
  the logon task could re-apply a preset, with no proof that nothing had crashed. Only "no matching events" is
  empty now; everything else is an error, and the cautious branch runs.
- `persist install` run from the forge folder registered the logon task with a relative launcher path, so the
  task failed at every logon and the preset was never re-applied. The task now gets an absolute path, and
  `doctor` and `persist status` say when an installed task cannot run or its last run failed. Run
  `gpuforge persist install <preset> --elevate` once to repair a task made by an earlier version.
- A build receipt from before a pin move let the unlock installer run. The receipt must name the commit and EFI
  hash pinned now.
- `doctor` showed Secure Boot, Fast Startup or BitLocker as off when the value could not be read.
- Presets measured on another board of the same chip were offered as `measured` and `validated`. They are
  proposals now, and `doctor` says so.
- The undervolt phase kept loading offsets that had just failed at the next clock cap.
- `--elevate` could lose `GPUFORGE_*` settings of the calling terminal (a torch Python, the state folder).
- A crashed sweep whose result folder had moved could not be recorded.
- Usage errors showed the top-level usage; `oc set` without a value wrote nothing and said ok;
  `--mem` with `--mem-firestorm` silently picked one.
- Timeouts and readable errors for git, Zig, the Zig download, the build and the installer, which could hang or
  end in a traceback.
- Temperature is read through the current NVML call (the old one is deprecated), with the old one as fallback.
- PyTorch builds offered by `setup --torch` follow what the index publishes today (cu126, cu130, cu132; RTX 50
  starts at cu130).
- `Install.ps1` works from a packaged (MSIX) agent shell instead of refusing: the install folder is created
  outside the app container and proven with a write. 0.1.2 stopped there with a message.
- Installing a new release from a new folder left the results, the card's failure memory and the PyTorch
  environment behind in the old one. The installer moves `.gpuforge` over (`-NoStateMove` to opt out).
- `Uninstall.ps1` left the logon task behind, pointing at a launcher that no longer existed (`-KeepTask` keeps it).
- The release archive is built by a tag-triggered workflow with `SHA256SUMS`, a file manifest and a build
  provenance attestation; older archives in `dist/` are pruned to the previous one.
- The forge log rotates at 2 MiB; FireStorm profile backups keep the first and the newest.

Added

- `gpuforge verify [--quick]`: one gate that checks version mirrors, facts, cards, presets, pins and every
  `gpuforge` command written in the docs, the skill and the route table against the real parser, then compiles
  the source and runs the test suite. The result is a `failures` list of `{check, file, cause}`.
- `gpuforge tune --quick` and `--budget MINUTES` for iterating; the result lists the steps it `skipped`.
- A machine-wide GPU lock around `bench`, `tune` and `preset validate` (`--no-lock` to override).
- `doctor` groups its checks by cause (`payload`, `toolchain`, `gpu`, `state`, `system`) with a status per group.
- `capabilities` lists positional arguments, options of nested subcommands and the global options.
- `events --limit`, with `truncated` in the result.
- `plan` says when no route matched instead of answering with the default one.
- `events` shows the driver's own detail for nvlddmkm events (Windows cannot render their message text), and
  `unlock status` warns when the firmware started something other than the boot program.

Changed

- gpu-unlock-for-windows pin moved to 35c302f (installer only: its status now tells when a board ignored the
  boot order). The EFI rebuilt to the same pinned hash.

Faster

- `doctor` 5.6 s to 0.5 s and `setup` 3.2 s to 0.4 s: registry and display facts are read in-process instead of
  through one PowerShell start each, the remaining probes overlap, and the search for a CUDA PyTorch is cached
  against the interpreter and driver it was made with.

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
