# Measured tuning

`gpuforge tune` finds this card's own limits instead of copying someone else's offsets. It needs an elevated
terminal, runs about twelve minutes and puts your offsets and power limit back when it finishes. A clock cap comes
back too when it belongs to the preset you applied with `gpuforge preset apply` (the driver cannot read a cap
back, so a cap set any other way is cleared).
Close games, ComfyUI and other GPU-heavy programs first.

## What each phase does

| Phase | Method | Result |
|---|---|---|
| mem | memory offset ramp at stock core (NVML 0 -> +3000): bit-exact repeated matmul and a 4 GiB pattern check at each step, copy bandwidth for information | last passing step and, if one fails, the first failing step |
| core | core offset ramp at the memory pick: bit-exact repeated FP16 matmul, plus the Windows driver-reset log for the step's time window | last passing step |
| uv | clock caps below the uncapped clock, at the picks: FP16 throughput and power | best TFLOPS per watt that keeps 90 % of the uncapped speed |

A step fails on a wrong result, a CUDA error, a worker lost mid-test or a driver reset in the System log. A step
that could not be judged at all (the worker would not start, ran out of memory, or the event log could not be
read) is *inconclusive*: the ramp stops there, and it counts neither as a pass nor as a failure.

## Safety rules

Every rule here exists because breaking it crashed or misled a real sweep.

- **Tuned clocks are live only under load.** The worker starts a light load and signals ready, the forge raises
  the offsets, the worker tests, the forge lowers the offsets, and only then does the worker stop. Between steps
  the card runs stock clocks. Under CUDA load the driver runs the memory one step lower (P2) than at idle or in
  games (P0), 250 nvidia-smi MHz apart. An offset left applied after the load ends therefore puts the idle
  desktop 250 MHz *above* what was just tested. On the reference card that crashed Windows a few seconds after
  a failing memory step.
- **Dead-man's switch.** The worker runs in its own process group and console, so Ctrl+C or a closed terminal
  reaches the tuner first. If the tuner process disappears anyway, the worker writes stock clocks itself and
  exits. It does the same when the tuner goes silent before or after a step. `tools/deadman-check.py` proves this
  on your hardware at a harmless offset.
- **Nothing found on the card is trusted after an unfinished sweep.** If the previous sweep did not finish, the
  offsets on the card may be the ones it was testing, so the next run leaves the card at stock instead of
  "restoring" them.
- **Each value is lowered on its own.** A refused memory write cannot leave the core offset or a clock cap
  raised. If the card cannot be put back at all, the journal stays, `gpuforge doctor` reports it and the logon
  task applies nothing. `gpuforge oc reset --elevate` writes stock values the same way, records the unfinished
  sweep and closes it; a completed tune or `preset validate` closes it as well.
- **An unreadable event log is not an empty one.** A step that looks clean while the System log cannot be read
  is inconclusive, a wrong result stays a failure whatever the log says, and the logon task skips a logon whose
  shutdown history it cannot read.
- **Early stop.** Each step begins with a two-second error check and ends at the first wrong result.
- **Ceilings.** The memory ramp stops at +3000 NVML and the core ramp at +300 MHz unless you raise them with
  `--mem-max` / `--core-max`. Both also stay below any value that already failed on this card (memory 1000 below,
  core 30 below), across runs. A failed soak or undervolt step counts against both of its offsets.
- **Bandwidth is not a warning.** The usual advice is that GDDR6X loses bandwidth to retries before it corrupts.
  On the reference card bandwidth kept *rising* into a step where 98 % of the checks were wrong. The forge
  reports bandwidth and never steers by it.
- **Idle GPU.** Before every step the sweep checks utilisation with its own load stopped. Above 15 % for a
  minute (a game or ComfyUI running) it stops, restores your settings and says why.
- **Driver resets.** A recovered reset (nvlddmkm 13/14/153, Display 4101) does not always reach the CUDA process;
  on the reference card it showed only as a throughput dip. The System log is read for every step, after the
  clocks are back at stock.
- **Crash journal.** The step about to run is written to disk (fsync) before the clocks change. If the PC
  crashes or loses power, the next `gpuforge tune` records that step as a failure and stays below it;
  `gpuforge doctor` shows it too. If only the tuner process was stopped and Windows stayed up, the step is
  recorded as inconclusive instead.

- **One load at a time.** `bench`, `tune` and `preset validate` hold a machine-wide GPU lock for the run. A second
  run exits 3 and names the holder instead of loading the card: two loads give both wrong numbers, and an
  overlap is how a sweep gets blamed for another program's crash. A lock whose process is gone is taken over;
  `--no-lock` runs anyway.

## Quick runs and a time budget

`gpuforge tune --quick` tests every other ramp step (the top of the ramp always) with short checks, and
`--budget MINUTES` stops starting new steps once the time is used; the result lists what was `skipped`. Both
are for iterating on a setup. A failure found this way is recorded and respected like any other; a pass is not
evidence, so `preset from-tune` ignores quick sweeps and any phase the budget cut short. Run the full `gpuforge tune` before trusting a preset.

## Margins built into the recommendation

| Value | Rule | Why |
|---|---|---|
| memory | last passing step -1000 NVML, and at least 2000 below any failing step | 500 for the P2/P0 gap (the game clock must equal a compute-tested clock), 500 margin; failures on this memory are abrupt, so distance from the failure matters more than the last pass |
| core | last passing step -30 MHz, and at least 60 below any failing step | compute load is not a game load |
| `daily` | a further -45 MHz core; memory at half the measured pick | the long-term setting: for games the sweep cannot imitate, with memory headroom left unused |
| `ai-image`, `ai-cool`, `efficient` | the `daily` memory offset | a wrong bit in a long render is silent, and memory speed buys image generation nothing |

## The presets

| Preset | What it is | Lives in FireStorm |
|---|---|---|
| `daily` | everyday gaming with extra margin | yes |
| `gaming-max` | the measured picks | yes |
| `ai-image` | full tensor speed: the `gaming-max` core offset with the `daily` memory offset | yes |
| `ai-cool` | `ai-image` plus the clock cap with the best TFLOPS per watt that keeps 90 % of the speed | no (clock cap) |
| `efficient` | the lowest cap tried with the default power limit; only when that cap is lower than `ai-cool`'s | no (clock cap) |
| `stock` | no offsets, default power, clocks unlocked | - |

A positive core offset plus a clock cap is a flat-curve undervolt: the card reaches the capped clock at the
voltage of a lower one. Clock caps reset at reboot, so a capped preset is applied on demand
(`gpuforge preset apply ai-cool --elevate`) or kept with the logon task.

## Validate a preset

```powershell
gpuforge preset validate gaming-max --minutes 3
```

This is a soak at one fixed point, not a ramp: the preset's core offset and clock cap, with the memory 500 NVML
above the preset so the compute clock equals the clock a game will use. A pass is recorded on the preset
(`validated`). It is still a compute test: play your heaviest game for 30+ minutes, then run
`gpuforge events --hours 2`. Any `nvlddmkm`, bugcheck or WHEA event means back the core offset off by 15-30 MHz.

## Units

| Tool | Memory offset unit | +1000 NVML equals |
|---|---|---|
| NVML / MSI Afterburner / `gpuforge oc set --mem` | double data rate MHz | +1000 |
| Zotac FireStorm / nvidia-smi clock reading / `gpuforge oc set --mem-firestorm` | memory clock MHz | +500 |

## After tuning

1. `gpuforge preset from-tune`, then `gpuforge preset list`, shows the presets measured on this card.
2. Apply one now: `gpuforge preset apply <id> --elevate` (one UAC prompt), or from an elevated terminal.
3. FireStorm users: `gpuforge preset firestorm --slot 1=<id> --slot 2=<id>` writes profile slots (backup kept in
   `.gpuforge/backups`). Clock-capped presets cannot live in FireStorm.
4. One owner for the logon state. FireStorm set to start with Windows re-applies its own profile; the forge's
   logon task (`gpuforge persist install <id>`) does the same job for presets FireStorm cannot hold. Running both
   means the later one wins.

## The logon task protects itself

`gpuforge persist install <id>` re-applies a preset 20 seconds after logon. If Windows records an unclean
shutdown (Kernel-Power 41, EventLog 6008 or a bugcheck) after the task was armed, or a sweep did not finish, the
task applies nothing and stays off until you run `gpuforge persist install <id>` again. An unstable preset can
therefore crash the PC once, not at every start.
