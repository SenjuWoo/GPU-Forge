---
name: gpu-forge
description: Use for NVIDIA GeForce work on Windows with the gpuforge CLI - tensor-core unlock (RTX 40 via a pinned, reproducibly rebuilt UEFI port), measured overclock/undervolt tuning, presets (including Zotac FireStorm profile slots), GPU benchmarks and stability evidence. Use when the user asks to unlock FP16/BF16 speed, overclock, undervolt, tune for gaming or AI image generation, go back to stock clocks, find out why the GPU is slow or throttling, or check GPU stability after crashes.
---

# GPU-Forge

Run `gpuforge doctor`, then `gpuforge plan "<request>"`, and follow the route it returns. `gpuforge setup` lists the
optional parts (CUDA PyTorch for `bench`/`tune`, the verified unlock build) and `gpuforge setup --all` adds them. Every command prints
one JSON object; read `errors[].fix`. `gpuforge capabilities` lists every command (`--full`: every option).

- The unlock speeds up FP16/BF16/TF32 tensor math only. Say plainly that games gain nothing from it; gaming gains come from `gpuforge tune` presets.
- Never install the unlock without `gpuforge unlock build` reporting `reproduced: true`.
- BIOS changes, BitLocker and reboots are the user's; prepare them with `gpuforge unlock check` and hand over the exact steps from `docs/UNLOCK.md`.
- Writes need elevation (NVML returns 4 otherwise): add `--elevate` to one command, or batch with `tools/elevated-session.ps1 -Steps "a;b;c"` (one UAC prompt either way).
- Tuning runs toward failure by nature. Use `gpuforge tune` with its defaults (ceilings, load-gated clocks, failure memory); do not hand-apply untested offsets with `oc set`, and do not raise `--mem-max` / `--core-max` toward a recorded failure. After a crash follow `gpuforge plan "it crashed"` (events, stock clocks, then a soak): a sweep is not a diagnosis.
- Slow or throttling: `gpuforge oc status` while the workload runs; `live.limited_by` and `live.gpu_percent` say whether the card is the limit at all.
- `gpuforge preset validate <id>` soaks a preset before you recommend it. `tune --quick` results are for iterating and never back a preset.
- `bench`, `tune` and `preset validate` take the machine's GPU lock; on exit 3 naming a holder, wait for that run.
- Memory offset units: NVML/Afterburner = 2 x FireStorm.
- A preset is `measured` only with a tune file behind it; confirm in a real game and `gpuforge events`.

Agent contract and runbook: `AGENTS.md` in the forge root.
