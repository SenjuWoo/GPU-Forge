# VALIDATION - GPU-Forge 0.3.0

Reference hardware: RTX 4080 SUPER `10de:2702` subsys `19da:4702` (Zotac Trinity), VBIOS 95.03.44.00.dd, driver
621.40, Windows 11, AM5 board with ASUS UEFI.

## Executed

| Claim | Command | Result |
|---|---|---|
| Gate | `gpuforge verify` | no failures: version mirrors, facts, cards, presets, pins, 135 documented commands parsed against the parser, source compiles, 112 offline tests (core, safety, command surface, installers) |
| Tests bind the safety rules (0.1.0, not repeatable) | 67 single-behaviour mutations of `src/` in a scratch copy | 67 of 67 turned the suite red. The mutation list was not kept in the repository, so this is a record of that run, not a check anyone can run again |
| Install | `Install.ps1 -Full` | venv, launcher on PATH, skill copied, optional parts reported ready |
| Fresh install from the release archive | archive extracted into a temp folder with a space in its path; `Install.ps1 -Torch -Unlock -Yes`, then `gpuforge setup`, `gpuforge bench --quick` through the launcher, then `Uninstall.ps1` | PyTorch 2.14.1+cu126 downloaded and used by the benchmark (FP16 107.5 TFLOPS, 0 wrong results); EFI rebuilt to the pinned hash; uninstall removed the launcher and the PATH entry. About 3 minutes on a fast line, 4.1 GB on disk |
| Installer from a packaged (MSIX) agent shell | `tests/test_install.py` PackagedGuard, run inside a desktop app's agent shell | the install folder is created outside the app container through a WMI-started process and proven with a write that an outside process sees; a state folder inside a package cache is still refused before any write |
| Update keeps the card's history | `tests/test_install.py` StateMove; CI installs twice, then installs this commit's archive from a second folder | `.gpuforge` moves to the new folder once; nothing moves when both hold files, on `-NoStateMove`, or in a dry run |
| CI on the release commit ac997b8 | run 47225940710: Windows and Linux, Python 3.10 / 3.14 / 3.15 | `gpuforge verify`, installer twice + update from a second folder + uninstall (Windows), release archive (Linux), CLI smoke: all green. The first push failed on Windows because the installer tests compared an 8.3 temp path with its long form; reproduced locally and fixed in the tests |
| Release v0.2.0 | tag workflow run 47226249598; `gh release download`, `sha256sum -c SHA256SUMS`, `gh attestation verify` | zip `58b5eaf1...e42b` and manifest match `SHA256SUMS`; attestation verifies; all 61 files in the zip match the manifest; a local `TZ=UTC` build of the tag has the same SHA-256 |
| Release v0.2.1 | CI run 47228265788 on b52cb9f, tag workflow run 47228551502 (first run of the corrected CI lookup), `sha256sum -c`, `gh attestation verify`, local build of the tag | published zip `48a0a209...cdc4` = `SHA256SUMS` = local build; attestation verifies; installed, `gpuforge --version` 0.2.1 by bare name, doctor passes |
| Gate 0.3.0 | `gpuforge verify` on the final tree | exit 0, no failures: 132 offline tests in parallel units, 143 documented commands parsed, version mirrors (VERSION, CHANGELOG heading, STATE, QUALITY); about 14 s wall (the serial suite took 53 s) |
| Agent contract 0.3.0 | `tests/test_contract.py` | usage errors through a real process: one JSON line, top-level error/fix/next, stderr empty, exit 2; default capabilities, facts, events (worst case), plan, card, preset list and doctor under 8 KB |
| Release archive 0.3.0 (local) | `python tools/build_release.py --dist dist` at d0b2984; `python tools/build_release.py v0.2.2 --dist dist` | 0.3.0: two builds identical, 63 files, AGENTS.md, CLAUDE.md, forge_mcp.py and every other file the shipped docs name are inside; the v0.2.2 rebuild equals the published zip `048f8119...b16e` |
| Fresh install from the 0.3.0 archive | archive extracted to a temp folder; `Install.ps1 -SkipTests` under Windows PowerShell 5.1 with `PSModulePath` cleared, temp install state, PATH untouched | exit 0; venv built from the base interpreter (pyvenv.cfg names it); launcher prints 0.3.0; `verify --quick` passes |
| Install on the reference machine (0.3.0) | `powershell -NoProfile -ExecutionPolicy Bypass -File Install.ps1 -Skills -SkipTests`, then `gpuforge doctor` | exit 0; install.json 0.3.0; both skill copies byte-equal to the source (`fc /b`, doctor SHA-256); doctor ok with the install group passing |
| Release workflow 0.3.0 | YAML parse of both workflows, `bash -n` of every release run step | clean; actionlint not run |
| Release v0.3.0 | main pushed at bae42f8; CI run 49636605356 (Windows and Linux, Python 3.10 / 3.14 / 3.15) and CodeQL 49636604903 green on that SHA; Dependabot, code-scanning and secret-scanning alerts 0; then tag `v0.3.0` pushed once, release run 49637173638; `gh release download`, SHA256SUMS check, `gh attestation verify` | published once (state `new`, no re-upload); zip `84a06ced...4f97` = `SHA256SUMS` = local `build_release.py HEAD` on Windows; manifest commit bae42f8; attestation verifies the zip digest |
| Install on the reference machine (v0.3.0 release) | `powershell -NoProfile -ExecutionPolicy Bypass -File Install.ps1 -Skills -SkipTests` under Windows PowerShell 5.1 (`-DryRun` first), then `gpuforge doctor` | exit 0; install.json 0.3.0; both skill copies match the source by SHA-256; doctor ok, install group pass; warnings only for the logon guard (0x133 on 12-10), Secure Boot and Fast Startup |
| Release v0.2.2 (record) | release runs 48924254483 (9a3fee4) and 48924335467 (81584b8) failed: the tag was pushed before CI finished; the tag was then moved to 4533107 (run 48926122170, published 2026-12-12 03:37Z) and again to 829ecbd (run 48941187295), which re-uploaded the assets with `--clobber` | published zip `048f8119...b16e` = `SHA256SUMS` on the release; the release body keeps the first run's notes. The tag stays where it is; 0.3.0 makes the workflow wait for CI and refuse a second commit for a published version |
| Install on the reference machine | `Install.ps1 -Full -SkipTests` from a packaged agent shell, then `gpuforge doctor` through the installed launcher | exit 0, launcher 0.2.0, folder proven outside the app container; doctor passes with warnings for the logon task (registered by 0.1.x with a relative path), Secure Boot and Fast Startup |
| Doctor on hardware (0.2.0) | `gpuforge doctor` | 0.5 s (was 5.6 s); payload, toolchain, gpu, state pass; system warns on Secure Boot on and Fast Startup on |
| Unreadable event log | `util.win_events` against a log that does not exist; the same test in the suite | raises; an empty window of the real System log is an empty list |
| Stale build receipt | pin moved in `tools.lock.json`, then `gpuforge setup` | unlock build reported not ready until `gpuforge unlock build` reproduced the EFI at the new commit |
| NVML temperature call | `nvmlDeviceGetTemperatureV` on driver 621.40 | rc 0, same reading as the deprecated call |
| Driver event detail | `gpuforge events --hours 12` | nvlddmkm 13 and 153 events listed with the driver's own text |
| Pinned upstream fetch | `gpuforge unlock fetch` | HEAD 35c302fb39f2..., clean, manifest hash = lock |
| Reproduced EFI | `gpuforge unlock build` | built = shipped = pinned `e2780f1a...c231`, 96256 B |
| Installer script review | read-only review of the full installer at 84c170b and of the diff to 35c302f | no upload, no obfuscation, no extra persistence; format target = freshly created partition only; the diff adds a read of the UEFI `BootCurrent` variable and one HKLM value to `status` |
| Installer check (elevated) | `gpuforge unlock check` | fails on Secure Boot only; a partition candidate exists |
| NVML reads as user / writes need admin | `gpuforge oc status`, `oc set` | reads OK; write rc 4 |
| Memory unit mapping | FireStorm +430 vs NVML +860 vs nvidia-smi 11931 MHz | NVML = 2 x FireStorm |
| Worker handshake on hardware, no offset change (final code) | probe through `bench.run_gated` | memory at the P2 clock during the hold and after the tests with the load kept up (250 MHz below idle); watchdog thread running, no false trigger; exit 0 |
| Dead-man's switch on hardware (round 2 code) | `tools/deadman-check.py`, elevated | tuner killed mid-step at +500 NVML: worker wrote stock clocks 0.11 s later and left its note; journal kept; step recorded inconclusive, no failure recorded; the offsets found before were put back |
| Soak after round 2 | `gpuforge preset validate daily --minutes 1`, elevated | 0 wrong in 12,780 repeats and 639 memory checks, 113.65 TFLOPS, 0 driver events, settings restored |
| Event log reader on the real System log | `tune.driver_resets_since`, `persist.unclean_shutdowns_since`, `gpuforge events` | empty window = empty list; the recorded reset and bugcheck events are found; a failing query raises |
| Soaks of the long-term memory value (round 3 code) | `gpuforge preset validate daily / ai-image / ai-cool --minutes 1`, elevated | 0 wrong in 36,920 repeats and 1,846 memory checks, 0 driver events, settings restored, `daily` applied, logon task re-armed |
| Hardened sweep (round 1 code) | `gpuforge tune` | 19 steps, 0 wrong results, 0 driver events, ceilings +3000 / +210 from recorded failures, settings restored, journal removed |
| Undervolt caps (round 1 code) | `gpuforge tune --phases uv` | uncapped 111.4 TFLOPS / 330 W; 2655 MHz 101.1 / 238 W picked |
| Preset soaks (round 1 code) | `gpuforge preset validate <id>` | gaming-max, ai-image (3 min), daily, ai-cool (2 min): 0 wrong in 81,160 repeats and 4,058 memory checks, 0 driver events |
| FireStorm export | `gpuforge preset firestorm --slot 1=daily --slot 2=gaming-max --slot 3=ai-image` | three slots written, backup kept |
| Logon guard on real events | `persist.unclean_shutdowns_since` | finds the bugcheck trio (1001, 41, 6008); guard says skip when armed before it, apply when armed after |
| Elevated relay + logon apply | `gpuforge persist run --elevate` | one UAC prompt, JSON relayed, `daily` applied |
| Locked throughput with `daily` | `gpuforge bench --quick` | FP16 111.1 / BF16 102.8 / TF32 52.2 / FP32 36.2 TFLOPS, 0 wrong in 4220 repeats |

Raw files: `evidence/rtx4080s-zotac-trinity/`.

## Failures that shaped this version

| What happened | Evidence | Change |
|---|---|---|
| Core +240: recovered driver reset invisible to CUDA | tune-1, System log nvlddmkm 13/153 | System log read per step |
| Bandwidth readings 14-470 GB/s for one setting | first memory re-sweep | wall-clock sub-window medians (also for GEMM throughput) |
| Memory +4000 NVML corrupted 98 % of results, then Windows bugchecked 4 s after the step with the offset still applied | tune-2 (reconstructed), bugcheck 1001 | load-gated offsets, stock idle, early stop, ceilings, failure memory |
| Result file returned as NUL bytes after the bugcheck | tune-2 original | fsync before rename, crash journal |
| Logon task re-applied the preset 65 s after the bugcheck reboot | forge log | guarded `persist run` |
| Independent review: offsets found after a killed sweep would be "restored"; a refused lowering left no trace; soak failures were forgotten; a worker that could not start was recorded as a hardware failure; a third of the safety rules had no binding test | review report, mutation runs | round 2 hardening, rewritten safety tests |
| Second review: an unreadable event log could hide a measured failure; recording an unfinished sweep deleted its journal before the next sweep could start; `oc reset` stopped at the first refused write; the worker's watchdog had no fallback and no offline test; a sweep cleared a preset's clock cap; an elevated success exited 1 | review report, 63 reviewer mutations | round 3: journal lifetime, per-value reset, cap restore, watchdog probe fallback, strict event-log reader, tests on the real worker module |

## Not executed

- Unlock install, trial boot and unlocked benchmark (needs Secure Boot off and reboots by the owner).
- Game-load validation of the presets (compute soaks only).
- A full multi-step sweep after hardening rounds 2 and 3. The sweep and four-preset soak evidence was produced
  by round 1; a one-step soak and the dead-man check ran on round 2; round 3 (journal lifetime, per-value
  reset, cap restore, watchdog fallback, event-log reader) is covered by the offline suite, a live read of the
  System log and a non-elevated run of the real worker.
- A real system crash against the journal and logon guard: covered by offline tests and by real event data, not
  by crashing a PC again.
- `gpuforge tune` on a card other than the reference one; Python 3.10/3.14/3.15 and Linux runs happen in CI.
- Anything that loads or writes the card with the 0.2.0 code: `tune` (including `--quick` / `--budget`),
  `preset validate`, `bench` and the GPU lock under two real loads. The card was in use by its owner during
  this release, and an elevated sweep needs their go-ahead; these paths are covered by the offline suite with
  the driver and the worker replaced.
- The `unlock status` warning for a skipped firmware start (needs an installed unlock on a board that ignores
  the boot order).
