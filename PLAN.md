# PLAN - GPU-Forge 0.3.0

Live rows only: finished work leaves at release (CHANGELOG.md and git keep it). Decisions: DECISIONS.md.

| ID | Task | Status | Owner | Verify | Note |
|---|---|---|---|---|---|
| R1 | Release 0.3.0: push main, CI green on the SHA, tag `v0.3.0`, check assets, install | pending | release stage | `gh release download v0.3.0` + `sha256sum -c SHA256SUMS` + `gh attestation verify`; `gpuforge doctor` install group passes | steps in AGENTS.md "Release" |
| H1 | Driver events with the `daily` preset: bugcheck 0x133 on 2026-12-10, nvlddmkm 153/13 events through 2026-12-15 | pending | owner (GPU load + UAC prompt) | `gpuforge preset validate daily` with the card idle; `gpuforge events --hours 72` | lower the preset if it fails or the events continue; until then FireStorm stock is the cautious choice |
| H2 | 0.2.x/0.3.0 tune, soak and bench paths on the card under load | pending | owner (GPU load) | `gpuforge tune --quick --budget 8`, `gpuforge bench --quick` | offline suite only so far |
| T8 | Unlock prerequisites (Secure Boot off, Fast Startup off) | pending | owner | `gpuforge unlock check` | deferred: Secure Boot stays on for anti-cheat games |
| T9 | Unlock install + trial + A/B bench | pending | owner (reboots) | `gpuforge unlock status` | after T8 |
| P1 | Upstream pin 35c302f -> next rebuilt payload (multi-monitor support upstream) | waiting on upstream | maintainer | `gpuforge unlock build` reproduces the new pinned hash | then relax the one-adapter / one-monitor doctor warnings together with the pin |
| L1 | Launchers start Python with `-P` (cwd cannot shadow the package) | pending | maintainer | installer test asserts the launcher line; CI installer round trip | needs a 3.10 fallback (`-P` is 3.11+); not a defect today: no `gpuforge` package sits in any cwd the launcher is used from |
| N1 | Local reference copies: `reference/nvidia-skills/` (117 MB) and `reference/windows-GPU-UNLOCK/` (22 MB, clone for the closed PR #557) | pending | owner | folders gone; DECISIONS.md triage kept | remove or keep: both are owner-placed and re-fetchable (NVIDIA/skills; the PR branch is on the fork); gitignored, never shipped |
