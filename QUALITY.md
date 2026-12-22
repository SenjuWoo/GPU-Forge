# Quality assessment

How good the current version really is, scored from evidence. "Done" means the
tasks are finished; this file says whether the result is good. Re-assess after
every release or any change that touches what is scored here.

Version: 0.4.0
Commit: 42242d02ffb4
Date: 2026-12-22
Assessor: claude-opus-5-6, the 0.4.0 build session (the builder, not a fresh reader): scores rest on the runs named below
Verdict: usable-with-gaps
Bar: MSI Afterburner's OC Scanner with nvidia-smi for tuning evidence; the upstream gpu-unlock-for-windows installer for the unlock

| Dimension | Score | Evidence |
|---|---|---|
| Works as asked (unlock, tune, presets, bench end to end) | 3 | run: sweeps, four preset soaks and benches on the reference card (evidence/), unlock build reproduced the pinned EFI; the unlock install and trial never ran on hardware (Secure Boot stays on) |
| Output quality (presets the card holds) | 3 | run: four soaks passed; seen: bugcheck 0x133 on 2026-12-10 with daily armed and nvlddmkm 153/13 events through 2026-12-19 (gpuforge events), cause not known |
| Robustness (crashes, unreadable state, bad input) | 4 | run: dead-man check on the card, stock clocks 0.11 s after the tuner was killed; seen: the logon guard turned itself off after the 12-10 bugcheck; cmd: safety tests in gpuforge verify (the 67/67 mutation run is not repeatable) |
| Code and data health | 4 | cmd: gpuforge verify exit 0 (compile, data, pins, 167 documented commands against the parser, 135 tests) |
| Install, docs and packaging | 4 | run: fresh install from the 0.3.0 archive under Windows PowerShell 5.1 (the installer is unchanged in 0.4.0); cmd: installer round trips and the archive test in the suite |
| Agent surface (contract, routes, listings, usage errors) | 4 | run: 83 requests with their expected route through `plan`, all as expected, and 39 more fault reports written afterwards (3 still reached the sweep on the first try, none after the list grew); cmd: tests/test_contract.py (usage envelope through a real process, byte ceilings, AGENTS.md as the one home) |
| Evidence (run, not assumed) | 3 | cmd: offline gate; run: unlock build reproduced the pinned EFI again (2026-12-22), oc status live block read on the card; the tune, soak and bench code of 0.2.0 and later has never run on the card under load, and 0.4.0 has not been through CI |

Scores: 1 broken, 2 works in part, 3 works with clear gaps, 4 good with small
gaps, 5 matches the bar. A 4 or 5 needs evidence from running, seeing or
comparing the result, not from reading the code. The verdict can be no better
than the lowest score allows.

## Weakest points
- Unresolved driver events on the reference card: bugcheck 0x133 with the `daily` preset armed and nvlddmkm
  153 events since; the forge has applied nothing after 12-10, so the offsets FireStorm applies at logon are
  the first suspect. Not tested at stock.
- The tensor unlock, the forge's headline feature, has never run on the reference card.

## Not checked
- `gpuforge preset validate daily`, `tune` and `bench` on 0.4.0, and `oc status` under load: they need a GPU load and a UAC prompt (owner).
- The release workflow's moved-tag refusal and `replace` path: v0.3.0 took the `new` path only; actionlint not run.
- A real game session with the presets.

## Next to raise the score
- Settle the driver events: FireStorm at stock first, then `gpuforge preset validate daily` (PLAN H1).
