# Decisions

- **Unlock route for RTX 40 on Windows = gpu-unlock-for-windows, driven, not vendored.** Zagitta/gpu-unlock is
  Linux-only; windows-GPU-UNLOCK admits only GA102/104/106 and has not imported Ada work. The Ada port admits
  10de:2702 and has a 4080 SUPER user report. Not vendoring keeps GPU-Forge MIT and the GPL code in its own repo.
- **Trust by reproduction.** Install is gated on a byte-identical rebuild of the pinned EFI, not on the upstream
  manifest alone (a manifest next to a binary proves nothing about the binary).
- **NVML via ctypes, no dependencies.** Same driver offsets FireStorm/Afterburner write; no pip packages.
- **Torch only in the worker.** The forge runs on plain Python; benchmarks run under whatever Python already has
  CUDA torch (ComfyUI's embedded Python is discovered through comfy-forge).
- **Measured margins, not folklore.** Memory pick = last passing step -1000 NVML (500 for the measured P2/P0 gap,
  500 margin) and at least 2000 below any failing step; core = last pass -30 MHz and 60 below any failure.
- **Bandwidth is information, not a stop signal.** The bandwidth-peak method was dropped: on the reference card
  bandwidth rose into total corruption.
- **Tuned clocks only under load.** An offset left applied after the load ends runs the idle desktop 250 MHz
  above the tested memory clock. The worker holds a load while the parent raises and lowers the values; the idle
  state of a sweep is stock clocks, not "last good".
- **Ceilings and failure memory instead of open ramps.** A ramp toward failure is the dangerous part of tuning.
  Defaults stop at +3000 NVML / +300 MHz, every recorded failure lowers later ceilings, and going past either is
  an explicit flag that produces a warning, not a refusal.
- **A crash must leave evidence.** fsync before rename for result files, a journal entry before each step.
- **Hardware failure and infrastructure failure are different records.** Only a wrong result, a CUDA error after
  the values went up, a worker lost mid-test, a driver reset or a system crash lowers later ceilings. A worker
  that never started, out-of-memory, an unreadable event log or a killed tuner is inconclusive.
- **The worker is the last line.** It holds the load, so it is the process that must not die first (own process
  group and console) and the one that restores stock clocks when its parent is gone.
- **The logon apply distrusts itself.** After an unclean shutdown it applies nothing until re-armed.
- **The journal ends with proof, not with bookkeeping.** Recording an unfinished sweep's step does not remove its
  journal. Only a completed sweep or `oc reset` (the card provably at stock) does, so no failed start can drop
  the distrust of the offsets on the card or re-enable the logon apply.
- **Evidence outranks missing evidence.** A wrong result is a failure even when the event log cannot be read;
  an unreadable log only ever removes a pass.
- **Elevated arguments travel inside the command line as base64 JSON.** No quoting rule can change them, and
  nothing on disk can be swapped between the UAC prompt and the elevated start.
- **One owner for the logon state.** FireStorm with AutoRun re-applies its own profile; the forge's task is for
  presets FireStorm cannot hold (clock caps). `persist status` warns when both are active.
- **Undervolt by clock cap.** No curve editor exists in NVML; offset + locked max clock gives the same flat-curve
  result and is scriptable. Persisted with a logon task because clock locks reset at reboot.
- **A state that could not be read is never shown as "off".** Secure Boot, Fast Startup, BitLocker, the event log
  and a build receipt each have a third answer, and the cautious branch takes it.
- **Another board's presets are proposals.** The same chip with a different cooler, VRM and memory has different
  limits, so a preset measured elsewhere loses its `measured` tier and its soak on this card.
- **One gate.** `gpuforge verify` is the done-check for people, agents and CI; it returns failures as data. The
  docs cannot name a command or option the parser lacks, because the gate parses them.
- **One GPU load per machine.** Load commands share a lock file with the other forges on the PC; it is advisory
  (`--no-lock`), never a reason a run cannot happen.
- **Quick results are never evidence.** Speed for iterating is bought by thinning the ramp, so only failures
  from a quick sweep are kept.
- **In-process system reads.** Registry and display facts come from winreg and user32; PowerShell is started
  only where nothing else answers (BitLocker, the event log), and slow probes run side by side.
- **A published version is never re-published from another commit.** The release workflow waits for CI on the
  tagged commit instead of failing early (an early failure is what led to the moved v0.2.2 tag), and when the
  release exists it re-uploads only for the same commit. Another commit needs a new version, or a manual run with
  `replace` set: a demanded confirmation, not a ban.
- **NVIDIA/skills is not installed into agent hosts.** Triage of the 520 skills (local reference copy): none
  touches overclocking, undervolting, NVML offsets or the unlock. The few GPU-related ones are developer tools:
  `cuda-python` (writing CUDA from Python; not needed, the bench worker uses torch), `compute-sanitizer-diagnose-
  cuda-bugs` (correctness of the user's own kernels; the forge has none), `nsight-port-cpu-to-gpu` (porting code
  to CUDA; out of scope), `aisim-gpu-selection-and-sizing` (data-center inference sizing; out of scope). The rest
  are TAO, DOCA, NeMo, BioNeMo and Jetson. Fetch one from NVIDIA/skills if a task ever needs it.
- **Elevation is asked for, never taken.** Commands fail with exit 3 and a fix; `--elevate` reruns one command
  behind a UAC prompt, and `tools/elevated-session.ps1` batches several elevated steps behind one prompt.
