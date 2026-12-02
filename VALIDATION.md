# VALIDATION - GPU-Forge 0.1.2

Reference hardware: RTX 4080 SUPER `10de:2702` subsys `19da:4702` (Zotac Trinity), VBIOS 95.03.44.00.dd, driver
621.40, Windows 11, AM5 board with ASUS UEFI.

## Executed

| Claim | Command | Result |
|---|---|---|
| Offline suite | `python tests/run_tests.py` | 85 tests OK (23 core, 62 safety: tuner, logon guard, real parent handshake, the real worker with torch and NVML replaced) |
| Tests bind the safety rules | 67 single-behaviour mutations of `src/` in a scratch copy | 67 of 67 turn the suite red |
| Install | `Install.ps1 -Full` | venv, launcher on PATH, skill copied, optional parts reported ready |
| Fresh install from the release archive | archive extracted into a temp folder with a space in its path; `Install.ps1 -Torch -Unlock -Yes`, then `gpuforge setup`, `gpuforge bench --quick` through the launcher, then `Uninstall.ps1` | PyTorch 2.14.1+cu126 downloaded and used by the benchmark (FP16 107.5 TFLOPS, 0 wrong results); EFI rebuilt to the pinned hash; uninstall removed the launcher and the PATH entry. About 3 minutes on a fast line, 4.1 GB on disk |
| Installer refuses a packaged process | `tests/test_core.py` PackagedGuard; `Install.ps1 -DryRun` in an agent shell of the desktop app and in its Terminal panel | agent shell: exit 1 with the one-line reason (probe write landed in the package cache); Terminal panel: dry run proceeds; both tests failed before the guard existed |
| Installer round trip on a clean machine | CI, Windows runners: `Install.ps1`, launcher, `gpuforge setup --all --dry-run`, `Uninstall.ps1` | pass on Python 3.10 and 3.13 |
| Doctor on hardware | `gpuforge doctor` | GPU, admission `reported`, no interrupted sweep, logon preset armed; Secure Boot on and Fast Startup on (warn) |
| Pinned upstream fetch | `gpuforge unlock fetch` | HEAD 84c170b997aa..., clean, manifest hash = lock |
| Reproduced EFI | `gpuforge unlock build` | built = shipped = pinned `e2780f1a...c231`, 96256 B |
| Installer script review | read-only review | no upload, no obfuscation, no extra persistence; format target = freshly created partition only |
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
- `gpuforge tune` on a card other than the reference one; Python 3.10/3.13 and Linux runs happen in CI.
