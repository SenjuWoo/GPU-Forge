# AGENTS.md - GPU-Forge runbook

You are pointed at this repository to unlock, tune or measure an NVIDIA GeForce card on Windows. Use the
`gpuforge` CLI; every command prints one JSON object `{ok, command, version, data, errors[], warnings[], gaps[]}`
and exits 0 ok, 1 failure, 2 usage, 3 environment (driver, tool or admin rights missing). Read `errors[].fix` first.

## Cold start

```
gpuforge doctor                    # GPU, driver, Secure Boot, Fast Startup, BitLocker, displays, Zig, payload
gpuforge plan "<what the user asked for>"
gpuforge card                      # this card's unlock admission per route
```

Not installed? `gpuforge.cmd <command>` runs from the checkout; `Install.ps1 -Full` puts `gpuforge` on PATH and adds
the optional parts. `gpuforge setup` reports what is ready (CUDA PyTorch for `bench`/`tune`, the verified unlock
build) and `gpuforge setup --all` adds what is missing.

## The loops

Unlock (tensor cores, AI only; no game FPS):
```
gpuforge unlock setup              # pinned Zig + pinned upstream commit
gpuforge unlock build              # rebuild gpuunlock.efi from source; must equal the pinned hash
gpuforge unlock check              # elevated; lists every prerequisite with a fix
gpuforge unlock install --mode partition|usb [--drive E:] --confirm     # elevated; the USER reboots
gpuforge unlock trial --confirm    # experimental cards: one attempt on the next boot
gpuforge unlock status             # after the reboot: FINAL line, unlocked yes/no
gpuforge bench --label unlocked    # compare with a locked run (fp16/bf16 roughly double)
gpuforge unlock enable --confirm   # only after a verified trial
```

Tuning (games and AI):
```
gpuforge oc status
gpuforge tune                      # elevated, ~12 min, stock clocks between steps, restores the original values
gpuforge tune --quick --budget 8   # iterating: thinned ramp, short checks, stops at the budget; never preset evidence
gpuforge preset from-tune          # presets from the newest uncontended results, clamped by every recorded failure
gpuforge preset validate <id>      # fixed-point soak at the game memory clock; records 'validated'
gpuforge preset list | apply <id> | firestorm --slot 1=<id>
gpuforge persist install <id>      # clock-capped (undervolt) presets need this to survive reboots
gpuforge events --hours 24         # driver resets / bugchecks / WHEA = not stable
```

## Sources of truth

| Question | Where |
|---|---|
| Card admission per unlock route | `src/gpuforge/knowledge/cards.json` (`gpuforge card`) |
| Facts with tier and source | `src/gpuforge/knowledge/facts.json` (`gpuforge facts --grep x`) |
| Presets and their evidence | `src/gpuforge/presets/<card>-<board>.json` |
| Pins (upstream commit, EFI hash, Zig) | `tools.lock.json` |
| Measured runs | `.gpuforge/results/*.json`; curated copies in `evidence/` |

## Module map (`src/gpuforge/`)

cli (parser, JSON contract, generated capabilities) - verify (the gate) - lock (machine GPU lock) - util (errors,
home, PowerShell, event log, admin) - nvml (ctypes
NVML: identity, offsets, power, clock locks) - system (Secure Boot, Fast Startup, BitLocker, displays) -
knowledge (facts, cards, plan routes) - doctor - bench + bench_worker (torch worker, runs under any CUDA
torch python, load-gated handshake) - tune (mem/core/uv sweeps, soak, crash journal) - presets (apply, FireStorm
export) - persist (guarded logon task) -
unlock (fetch, Zig, reproducible build, installer driver).

## Boundaries

- Never install the unlock without a `reproduced: true` build receipt. Never run the upstream prebuilt EFI on trust.
- BIOS changes (Secure Boot, iGPU), BitLocker and reboots are the user's. The agent prepares and checks.
- Writes are explicit commands: `oc set/lock/reset`, `tune`, `preset apply/firestorm`, `persist`, `unlock install/trial/enable/disable/uninstall` (`--confirm`).
- A preset is `measured` only with a tune file behind it; compute stress is not a game run - say so.
- Tuning safety is not optional: never apply a value under test with `oc set` and leave it; never raise
  `--mem-max` / `--core-max` toward a recorded failure to "confirm" it; a default `gpuforge tune` already stays
  below every failure on record. After any crash run `gpuforge doctor` and `gpuforge events` before tuning again.
- `--elevate` puts one UAC prompt in front of the user; tell them it is coming.
- An `inconclusive` step or soak is not a failure of the card: fix the cause (other GPU programs, missing torch)
  and run again. `tools/deadman-check.py` (elevated) checks the worker's stock-clock fallback on new hardware.
  After an unfinished sweep, `gpuforge oc reset --elevate` is the way back: it writes stock values, records the
  step and closes the journal.
- One GPU load at a time: `bench`, `tune` and `preset validate` hold the machine's GPU lock. Exit 3 naming a
  holder means wait; `--no-lock` only when the holder is known to be gone.
- Memory units: NVML/Afterburner = 2 x FireStorm. Convert, never mix.
- Writable state lives in `.gpuforge/` (results, upstream checkout, backups, logs).

## Gate

`gpuforge verify` (offline: data, pins, every command in the docs against the parser, the test suite; `--quick`
skips the suite, well under a second). It passes when `data.failures` is empty. On a machine with the card:
`gpuforge doctor`, `gpuforge bench --quick`.

## Agent contract (all forges)

- Every command accepts `--json` (JSON on stdout; errors are one JSON envelope on stdout, stderr stays empty, exit 2 = usage). `--version` exits 0.
- ``gpuforge.cmd <cmd>`` — `capabilities` is brief by default (full dump behind its flag); `doctor` and `plan "<task>"` exist on every forge.
- MCP: opt-in MCP bridge `forge_mcp.py`: tools `plan` / `capabilities` / `doctor` / `run`, stdio, never auto-started.
- Conformance: this repo's `test_agent_contract.py` runs in its suite/CI.
