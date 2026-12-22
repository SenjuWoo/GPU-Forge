<div align="center">

![GPU Forge: an anvil carrying a GPU die with tensor-core cells, with the tagline 'Full-rate tensor cores on Windows, plus overclock and undervolt presets measured on your own card.'](docs/presentation/hero.png)

[![CI](https://github.com/SenjuWoo/GPU-Forge/actions/workflows/ci.yml/badge.svg)](https://github.com/SenjuWoo/GPU-Forge/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.10%2B-7ce840)](pyproject.toml)
[![Dependencies](https://img.shields.io/badge/runtime%20deps-none-40dce6)](pyproject.toml)
[![Platform](https://img.shields.io/badge/platform-Windows-ffd678)](#install)
[![License: MIT](https://img.shields.io/badge/license-MIT-8c9c92)](LICENSE)

**[Install](#install)** · **[Tour](#a-two-minute-tour)** · **[Unlock](#tensor-core-unlock)** · **[Tuning](#measured-tuning)** · **[Commands](#commands)** · **[Changelog](CHANGELOG.md)**

</div>

GPU-Forge is a command-line forge for **NVIDIA GeForce cards on Windows**, built so an AI agent (or a person) can
go from "make my 4080 faster for games and ComfyUI" to applied, measured settings in a handful of commands. It
does two separate jobs and keeps them apart, because they help different things:

| Job | Helps | Does not help |
|---|---|---|
| **Tensor-core unlock** (RTX 40) | FP16 / BF16 / TF32 AI math: image generation, training, LLM prompt processing | games, DLSS, ray tracing, FP8/INT8, LLM token generation |
| **Measured tuning** (any NVML card) | games and AI: clock, memory and power headroom, undervolting | - |

## What you get

- **One CLI, JSON everywhere.** `gpuforge <command>` prints one object with `ok`, `data`, `errors` (each with a fix), `warnings` and `gaps`, and exits 0 ok, 1 failure, 2 usage, 3 environment.
- **An unlock you do not have to trust.** RTX 40 cards are unlocked by a small UEFI program that runs before Windows ([gpu-unlock-for-windows](https://github.com/Zihao-Wu06/gpu-unlock-for-windows), pinned). `gpuforge unlock build` rebuilds it from source with a pinned compiler, and install is refused unless the result matches the pinned hash byte for byte.
- **Tuning by measurement.** `gpuforge tune` ramps memory and core with bit-exact error checks *and* the Windows driver-reset log, then tries clock caps for a flat-curve undervolt. Tuned clocks are live only while the test load runs, the ramps have ceilings and remember every failure, and your original settings come back at the end.
- **Presets from the results.** `gpuforge preset from-tune` turns a sweep into `daily`, `gaming-max`, `ai-image`, `ai-cool` and `stock` (plus `efficient` when a lower cap was measured), with the margin behind each one written next to it. `gpuforge preset validate` soaks one at the clock a game will use.
- **Works with what you have.** Writes into Zotac FireStorm profile slots (with a backup), converts memory units between FireStorm and Afterburner, runs benchmarks under the CUDA PyTorch you already have (ComfyUI's is found automatically), and keeps clock caps across reboots with a logon task that switches itself off after an unclean shutdown.
- **No dependencies.** Plain Python 3.10+, NVML through ctypes. Nothing vendored.

![Terminal: gpuforge doctor finds an RTX 4080 SUPER 10de:2702 with subsystem 19da:4702 and driver 621.40, unlock admission 'reported' for the Windows Ada port, Secure Boot on with the BIOS fix, Fast Startup on; gpuforge card shows AD103 BOOT0 0x193 16 GB and the 4080 SUPER user report; gpuforge unlock build reproduces the pinned boot program byte for byte](docs/presentation/screenshot-doctor-unlock.png)

## Install

Requirements: Windows 10/11, Python 3.10+ and an NVIDIA driver.

1. Download the `gpu-forge` zip from the [latest release](https://github.com/SenjuWoo/GPU-Forge/releases/latest) and extract it anywhere.
2. Double-click `START-HERE.bat`.

That puts the `gpuforge` command on your PATH and adds every part this PC can use:

| Part | Needed for | Installed |
|---|---|---|
| `gpuforge` command | everything | always |
| PyTorch with CUDA (about 2.7 GB, asks first) | `bench`, `tune`, `preset validate` | only when no Python with CUDA PyTorch is found; a ComfyUI install is used as it is |
| verified unlock build (about 100 MB) | the tensor unlock | only on a card the unlock route admits; nothing on the PC is changed |
| agent skill | AI coding agents that drive the forge | when an agent home folder exists |

From a clone, or to pick the parts yourself:

```powershell
git clone https://github.com/SenjuWoo/GPU-Forge
cd GPU-Forge
.\Install.ps1 -Full      # what START-HERE.bat runs; or any of -Skills -Torch -Unlock (-Yes skips the download question)
gpuforge setup           # what is ready, what is missing, and the command that adds it
gpuforge doctor
```

The installer also works from a shell that an AI desktop app from the Microsoft Store starts for its agent, where
Windows redirects AppData writes into that app's own storage: it creates its folder outside the app's container
and checks that with a write. Updating is the same two steps with the new zip: the installer moves `.gpuforge`
(results, the card's failure memory, the PyTorch environment, backups) from the old folder to the new one
(`-NoStateMove` leaves it). `gpuforge.cmd <command>` runs from the folder without installing. `Uninstall.ps1`
removes the launcher, the PATH entry, the skill copies and the logon task (`-KeepTask` keeps it), and keeps
`.venv` and `.gpuforge`.

## A two-minute tour

```powershell
gpuforge doctor                       # card, driver, Secure Boot, Fast Startup, BitLocker, displays
gpuforge plan "best stable overclock for gaming and ComfyUI"
gpuforge bench --quick --label before
# elevated terminal from here on
gpuforge tune                         # ~12 min, stock clocks between steps, restores your settings afterwards
gpuforge preset from-tune
gpuforge preset list
gpuforge preset validate gaming-max   # 3-minute soak at the clock a game will use
gpuforge preset apply gaming-max
gpuforge preset firestorm --slot 1=daily --slot 2=gaming-max --slot 3=ai-image   # FireStorm users
gpuforge preset apply ai-cool --elevate   # capped undervolt for long AI runs, one UAC prompt
gpuforge events --hours 24            # after a long game session: no nvlddmkm / bugcheck / WHEA = stable
```

![Terminal: gpuforge tune on an RTX 4080 SUPER, memory offsets with their error counts, core offsets, and undervolt clock caps with TFLOPS and watts](docs/presentation/screenshot-tune.png)

## Tensor-core unlock

GeForce cards run FP16/BF16/TF32 tensor math with FP32 accumulation at half rate. The unlock removes that cap
for the current power-on; a small UEFI program re-applies it at every start before Windows loads the driver.
Nothing is flashed and the NVIDIA driver is untouched.

```powershell
gpuforge card                          # is this card admitted, and on which route?
gpuforge setup --unlock                # pinned Zig + pinned upstream commit + rebuilt, hash-checked EFI
gpuforge unlock build                  # reproduced: true, or nothing gets installed
# you: BIOS Secure Boot off, Fast Startup off, BitLocker off, one monitor on the NVIDIA card
gpuforge unlock check                  # elevated: every prerequisite with its fix
gpuforge unlock install --mode partition --confirm    # or --mode usb --drive E:
# reboot (first start only reads the card), then:
gpuforge unlock trial --confirm        # one attempt on the next start
# reboot, then:
gpuforge unlock status
gpuforge bench --label unlocked        # FP16/BF16 roughly double vs your 'before' run
gpuforge unlock enable --confirm       # every start from now on
```

Black screen during a trial: hold power, boot menu (F8 on ASUS) -> Windows Boot Manager, then
`gpuforge unlock disable --confirm`. The full guide, including which project supports which card, is
[docs/UNLOCK.md](docs/UNLOCK.md).

| Route | Cards | Used by GPU-Forge |
|---|---|---|
| [gpu-unlock-for-windows](https://github.com/Zihao-Wu06/gpu-unlock-for-windows) | RTX 4090 (tested), 4080 and 4080 SUPER (user reports), 4070 family | yes, pinned + rebuilt |
| [windows-GPU-UNLOCK](https://github.com/windows-GPU-UNLOCK/Windows-GPU-UNLOCK) | RTX 30, exact machine profiles | no (no Ada support) |
| [Zagitta/gpu-unlock](https://github.com/Zagitta/gpu-unlock) | RTX 20/30/40 on Linux | reference |

## Measured tuning

| Phase | Method | Margin in the presets |
|---|---|---|
| memory | offset ramp at stock core, bit-exact matmul repeats + 4 GiB pattern check per step | last pass -1000 NVML units, and 2000 below any failing step |
| core | offset ramp, bit-exact FP16 matmul repeats + System-log driver resets per step | last pass -30 MHz, and 60 below any failing step (`daily`: a further -45) |
| undervolt | clock caps at the picks, TFLOPS and watts | best TFLOPS/W that keeps 90 % of the uncapped speed |

The sweep is built not to hurt the PC it runs on: tuned clocks are applied only while the test load is running
and removed before it stops, the worker puts the card back to stock itself if the tuner dies, each step ends at
the first wrong result, the ramps stop at a ceiling and below every failure ever recorded for the card, and the
step about to run is journaled to disk first. Memory bandwidth is
reported but never trusted as a warning sign. The reasons are in [docs/TUNING.md](docs/TUNING.md).

Memory units: NVML and MSI Afterburner use twice the number FireStorm and nvidia-smi show (`+1000` in Afterburner
= `+500` in FireStorm). `gpuforge oc set --mem` takes NVML units, `--mem-firestorm` takes FireStorm units.
More in [docs/TUNING.md](docs/TUNING.md).

## Reference results

One RTX 4080 SUPER (Zotac Trinity), tensor cores still locked. Silicon varies, so these show what the forge
produces, not numbers to copy. Full tables and the raw files are in
[evidence/rtx4080s-zotac-trinity](evidence/rtx4080s-zotac-trinity/README.md).

| Preset | Core | Memory (Afterburner / FireStorm) | Clock cap | FP16 TFLOPS | Power | Soak |
|---|---|---|---|---|---|---|
| `stock` | +0 | +0 | - | 104.5 | 321 W | - |
| `daily` | +135 | +1000 / +500 | - | 110.5 | 332 W | 0 wrong in 12,680 repeats |
| `gaming-max` | +180 | +2000 / +1000 | - | 114.1 | 346 W | 0 wrong in 26,280 repeats |
| `ai-image` | +180 | +1000 / +500 | - | 114.0 | 345 W | 0 wrong in 12,760 repeats |
| `ai-cool` | +180 | +1000 / +500 | 2655 MHz | 105.2 | 250 W | 0 wrong in 11,480 repeats, 12 C cooler |

The card's limits behind those picks: memory passed to +3500 and corrupted 98 % of results at +4000; core
passed to +210 and reset the driver at +240. The tensor unlock, where a card supports it, roughly doubles the
FP16 column on top of this.

## Commands

| Command | Does |
|---|---|
| `doctor` | health checks grouped by cause (payload, toolchain, gpu, state, system, install), each with a fix; install compares the agent skill copies with the source by hash |
| `verify [--quick]` | the forge's own gate: data, pins, every documented command against the parser, the test suite; ends in a `failures` list |
| `plan "<task>"` | route, commands, documents and facts for a request |
| `facts [--grep x] [--full]` | facts with tier (measured / source / reported / doc); `--full` adds each source |
| `card [--pci 10de:2702]` | card identity and unlock admission per route |
| `oc status / set / lock / reset` | NVML offsets, power limit, clock caps, and live: load, free VRAM and what limits the clocks (writes need elevation) |
| `bench [--quick] [--only ...]` | FP16/BF16/TF32/FP32 TFLOPS, bandwidth, error check, telemetry |
| `tune [--phases mem,core,uv] [--mem-max n] [--core-max n] [--quick] [--budget min]` | measured sweep with ceilings, restores settings afterwards; `--quick` and `--budget` are for iterating |
| `preset list / show / apply / validate / from-tune / firestorm` | presets, fixed-point soak and FireStorm export |
| `persist status / install / run / remove` | re-apply a preset at logon; skipped after an unclean shutdown |
| `events [--hours n] [--full]` | driver resets, bugchecks, unclean shutdowns and WHEA errors from the System log (newest 20; `--full` 50) |
| `unlock setup / fetch / build / check / install / trial / enable / disable / status / logs / reenroll / uninstall` | the tensor unlock |
| `setup [--torch] [--unlock] [--all]` | optional parts: CUDA PyTorch for `bench`/`tune`, the verified unlock build; without a switch it reports what is ready |
| `capabilities [--full]` | every command in this version, generated from the parser; `--full` adds every option |

Any command takes `--json` (output is always JSON), `--pretty` (indented JSON) and `--elevate` (run it elevated
behind one UAC prompt). `bench`,
`tune` and `preset validate` hold one machine-wide GPU lock while they run, so two loads never share the card;
a second run exits 3 and names the holder (`--no-lock` runs anyway).

## How it works

`src/gpuforge/` is plain Python: `nvml` talks to the driver through ctypes, `tune` and `bench` measure, `presets`
turns results into settings, `unlock` pins, rebuilds and drives the UEFI port. Card admission and facts are data
files with their sources (`src/gpuforge/knowledge/`). Everything the forge writes stays in `.gpuforge/`. The
runbook for agents is [AGENTS.md](AGENTS.md).

## Credits

[Zagitta/gpu-unlock](https://github.com/Zagitta/gpu-unlock) found and implemented the unlock on Linux;
[gpu-unlock-for-windows](https://github.com/Zihao-Wu06/gpu-unlock-for-windows) ported it to a Windows pre-boot
program for RTX 40; [windows-GPU-UNLOCK](https://github.com/windows-GPU-UNLOCK/Windows-GPU-UNLOCK) did the RTX 30
UEFI work. See [THIRD-PARTY.md](THIRD-PARTY.md).

MIT licensed. Not affiliated with NVIDIA or Zotac.
