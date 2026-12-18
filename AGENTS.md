# AGENTS.md - GPU-Forge runbook

You are pointed at this repository to unlock, tune or measure an NVIDIA GeForce card on Windows. Use the
`gpuforge` CLI. This file is the agent contract; `CLAUDE.md` only points here.

## Agent contract

- Every command prints one JSON object `{ok, command, version, data, errors[], warnings[], gaps[]}` (compact;
  `--pretty` indents) and exits 0 ok, 1 failure, 2 usage, 3 environment (driver, tool or admin rights missing).
  Read `errors[].fix` first.
- `--json` is accepted anywhere (output is always JSON). A usage error is one envelope on stdout with top-level
  `error`, `fix` and `next` (the one command to run next, e.g. `gpuforge oc set --help`), stderr empty, exit 2.
- `--help` and `--version` only print. No command prompts; writes are explicit commands, boot changes need
  `--confirm`, and `--elevate` asks once through UAC (tell the user it is coming).
- Listings are brief and under 8 KB by default: `gpuforge capabilities` (`--full`: every option),
  `gpuforge facts` (`--full`: sources), `gpuforge events` (newest 20; `--full`: 50), `gpuforge doctor`.
- Trio: `gpuforge doctor` (forge health apart from what the PC lacks; its install group compares the installed
  skill copies with `skills/gpu-forge` by SHA-256), `gpuforge plan "<task>"`, `gpuforge verify` (the gate:
  data, pins, version mirrors, documented commands, the test suite; passes when `data.failures` is empty;
  `--quick` skips the suite). With the card: `gpuforge bench --quick`.
- MCP: `forge_mcp.py` is an opt-in stdio bridge (tools plan, capabilities, doctor, run); nothing starts it.

## Cold start

```
gpuforge doctor                    # GPU, driver, Secure Boot, Fast Startup, BitLocker, displays, Zig, install
gpuforge plan "<what the user asked for>"
gpuforge card                      # this card's unlock admission per route
```

Not installed? `gpuforge.cmd <command>` runs from the checkout; `Install.ps1 -Full` installs everything.
`gpuforge setup` reports the optional parts; `gpuforge setup --all` adds them.

## The loops

Unlock (tensor cores, AI only; no game FPS):
```
gpuforge unlock setup              # pinned Zig + pinned upstream commit
gpuforge unlock build              # rebuild gpuunlock.efi from source; must equal the pinned hash
gpuforge unlock check              # elevated; every prerequisite with a fix
gpuforge unlock install --mode partition|usb [--drive E:] --confirm     # elevated; the USER reboots
gpuforge unlock trial --confirm    # experimental cards: one attempt on the next boot
gpuforge unlock status             # after the reboot: unlocked yes/no
gpuforge bench --label unlocked    # compare with a locked run (fp16/bf16 roughly double)
gpuforge unlock enable --confirm   # only after a verified trial
```

Tuning (games and AI):
```
gpuforge oc status
gpuforge tune                      # elevated, ~12 min, stock clocks between steps, restores the original values
gpuforge tune --quick --budget 8   # iterating only; never preset evidence
gpuforge preset from-tune          # presets from the newest results, clamped by every recorded failure
gpuforge preset validate <id>      # fixed-point soak; records 'validated'
gpuforge preset list | apply <id> | firestorm --slot 1=<id>
gpuforge persist install <id>      # clock-capped (undervolt) presets need this to survive reboots
gpuforge events --hours 24         # driver resets / bugchecks / WHEA = not stable
```

## Sources of truth

| Question | Where |
|---|---|
| Card admission per unlock route | `src/gpuforge/knowledge/cards.json` (`gpuforge card`) |
| Facts with tier and source | `src/gpuforge/knowledge/facts.json` (`gpuforge facts --grep x --full`) |
| Presets and their evidence | `src/gpuforge/presets/<card>-<board>.json` |
| Pins (upstream commit, EFI hash, Zig) | `tools.lock.json` |
| Measured runs | `.gpuforge/results/*.json`; curated copies in `evidence/` |

## Boundaries

- Never install the unlock without a `reproduced: true` build receipt; never run the upstream prebuilt EFI on trust.
- BIOS changes (Secure Boot, iGPU), BitLocker and reboots are the user's. The agent prepares and checks.
- A preset is `measured` only with a tune file behind it; compute stress is not a game run - say so.
- Tuning safety is not optional: never leave a value under test applied with `oc set`; never raise `--mem-max` /
  `--core-max` toward a recorded failure to "confirm" it. After any crash: `gpuforge doctor`, `gpuforge events`.
- An `inconclusive` step is not a failure of the card: fix the cause (other GPU programs, missing torch) and run
  again. After an unfinished sweep, `gpuforge oc reset --elevate` writes stock values and closes the journal.
  `tools/deadman-check.py` (elevated) checks the worker's stock-clock fallback on new hardware.
- One GPU load at a time: `bench`, `tune`, `preset validate` hold the machine's GPU lock; exit 3 naming a holder
  means wait (`--no-lock` only when the holder is known to be gone).
- Memory units: NVML/Afterburner = 2 x FireStorm. Convert, never mix. Writable state lives in `.gpuforge/`.

## Release (maintainers, git checkout)

1. Bump `src/gpuforge/__init__.py`, `VERSION`, the `## [X.Y.Z] - date` heading of `CHANGELOG.md` (brackets
   required) and the version lines of STATE.md and QUALITY.md (checkout-only records); `gpuforge verify`.
2. Push main; wait for `ci.yml` success on that exact SHA; check CodeQL and Dependabot alerts.
3. Push tag `vX.Y.Z`, never move it (a mistake is a new patch version). `release.yml` waits for CI, runs the
   gate, builds the reproducible archive, attests and publishes zip, manifest and `SHA256SUMS`; it refuses
   a second commit for a published version unless run by hand with `replace`.
4. `gh release download vX.Y.Z`, `sha256sum -c SHA256SUMS`, `gh attestation verify <zip> -R SenjuWoo/GPU-Forge`.
5. On this PC: `powershell -NoProfile -ExecutionPolicy Bypass -File Install.ps1 -Skills -SkipTests`, then
   `gpuforge doctor` (install group passes: record and skill copies match the source).

## Learning loop

- Before working, read `lesson-inbox/` and judge each lesson on its merits: reproduce a defect and fix it with a
  test, apply anything else that holds, then close it with `lesson.py done <file> --into "<file or commit>"`
  (or `--into "rejected: <reason>"`).
- What you learn about another owner's tool, forge or skill that the next agent should not have to rediscover
  goes to that owner with the bundle's `lesson.py drop <owner>`; a defect is only one case of that.
