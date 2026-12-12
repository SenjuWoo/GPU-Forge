---
name: gpu-forge
description: Use for NVIDIA GeForce work on Windows with the gpuforge CLI - tensor-core unlock (RTX 40 via a pinned, reproducibly rebuilt UEFI port), measured overclock/undervolt tuning, presets (including Zotac FireStorm profile slots), GPU benchmarks and stability evidence. Use when the user asks to unlock FP16/BF16 speed, overclock, undervolt, tune for gaming or AI image generation, or check GPU stability.
---

# GPU-Forge

Run `gpuforge doctor`, then `gpuforge plan "<request>"`, and follow the route it returns. `gpuforge setup` lists the
optional parts (CUDA PyTorch for `bench`/`tune`, the verified unlock build) and `gpuforge setup --all` adds them. Every command prints
one JSON object; read `errors[].fix`.

- The unlock speeds up FP16/BF16/TF32 tensor math only. Say plainly that games gain nothing from it; gaming gains come from `gpuforge tune` presets.
- Never install the unlock without `gpuforge unlock build` reporting `reproduced: true`.
- BIOS changes, BitLocker and reboots are the user's; prepare them with `gpuforge unlock check` and hand over the exact steps from `docs/UNLOCK.md`.
- Writes need elevation (NVML returns 4 otherwise): add `--elevate` to one command, or batch with `tools/elevated-session.ps1 -Steps "a;b;c"` (one UAC prompt either way).
- Tuning runs toward failure by nature. Use `gpuforge tune` with its defaults (ceilings, load-gated clocks, failure memory); do not hand-apply untested offsets with `oc set`, and do not raise `--mem-max` / `--core-max` toward a recorded failure. After a crash: `gpuforge doctor`, `gpuforge events`, then tune again.
- `gpuforge preset validate <id>` soaks a preset before you recommend it. `tune --quick` results are for iterating and never back a preset.
- `bench`, `tune` and `preset validate` take the machine's GPU lock; on exit 3 naming a holder, wait for that run.
- Memory offset units: NVML/Afterburner = 2 x FireStorm.
- A preset is `measured` only with a tune file behind it; confirm in a real game and `gpuforge events`.

Runbook: `AGENTS.md` in the forge root.

## Agent contract (all forges)

- Every command accepts `--json` (JSON on stdout; errors are one JSON envelope on stdout, stderr stays empty, exit 2 = usage). `--version` exits 0.
- ``gpuforge.cmd <cmd>`` — `capabilities` is brief by default (full dump behind its flag); `doctor` and `plan "<task>"` exist on every forge.
- MCP: opt-in MCP bridge `forge_mcp.py`: tools `plan` / `capabilities` / `doctor` / `run`, stdio, never auto-started.
- Conformance: this repo's `test_agent_contract.py` runs in its suite/CI.
