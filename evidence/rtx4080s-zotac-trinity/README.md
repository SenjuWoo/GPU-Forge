# RTX 4080 SUPER, Zotac Trinity (10de:2702 / 19da:4702)

VBIOS 95.03.44.00.dd, driver 621.40, tensor cores locked (stock), power limit 352 W.
One sample: silicon varies, so run `gpuforge tune` on your own card instead of copying these numbers.

## Memory (NVML offset units; FireStorm = half)

| Offset | Core | Memory clock under load | Bit-exact repeats wrong | Pattern checks wrong | Bandwidth GB/s | File |
|---|---|---|---|---|---|---|
| +0 | +0 | 11251 MHz | 0 / 2880 | 0 / 144 | 548.9 | tune-3 |
| +500 | +0 | 11501 MHz | 0 / 2980 | 0 / 149 | 564.8 | tune-3 |
| +1000 | +0 | 11751 MHz | 0 / 3060 | 0 / 153 | 577.5 | tune-3 |
| +1500 | +0 | 12001 MHz | 0 / 2960 | 0 / 148 | 591.1 | tune-3 |
| +2000 | +0 | 12251 MHz | 0 / 3120 | 0 / 156 | 603.1 | tune-3 |
| +2250 | +0 | 12376 MHz | 0 / 3140 | 0 / 157 | 609.6 | tune-3 |
| +2500 | +0 | 12501 MHz | 0 / 3120 | 0 / 156 | 614.5 | tune-3 |
| +2750 | +0 | 12626 MHz | 0 / 3280 | 0 / 164 | 639.6 | tune-3 |
| +3000 | +0 | 12751 MHz | 0 / 3300 | 0 / 165 | 645.9 | tune-3 |
| +0 | +210 | 11251 MHz | 0 / 3020 | 0 / 151 | 579.6 | tune-2 |
| +1000 | +210 | 11751 MHz | 0 / 3300 | 0 / 165 | 540.5 | tune-2 |
| +1500 | +210 | 12001 MHz | 0 / 3240 | 0 / 162 | 623.5 | tune-2 |
| +2000 | +210 | 12251 MHz | 0 / 2800 | 0 / 140 | 630.9 | tune-2 |
| +2500 | +210 | 12501 MHz | 0 / 3180 | 0 / 159 | 537.4 | tune-2 |
| +3000 | +210 | 12751 MHz | 0 / 3380 | 0 / 169 | 658.5 | tune-2 |
| +3500 | +210 | 13001 MHz | 0 / 3440 | 0 / 172 | 676.9 | tune-2 |
| +4000 | +210 | 13251 MHz | 3385 / 3460 | 25 / 173 | 690.6 | tune-2 |

tune-2 was run by an earlier version of the tuner that ramped past +3000 with the offsets left applied between steps. +4000 corrupted almost every result and Windows bugchecked (0x7E) about 4 s after the step ended. Bandwidth rose all the way into the failure.

## Core (at memory +2000, 352 W)

| Offset | FP16 TFLOPS | Power W | Wrong / repeats | Driver resets |
|---|---|---|---|---|
| +0 | 104.52 | 320.9 | 0 / 5360 | 0 |
| +100 | 107.76 | 323.8 | 0 / 5420 | 0 |
| +150 | 109.62 | 328.2 | 0 / 5480 | 0 |
| +180 | 110.64 | 330.3 | 0 / 5480 | 0 |
| +210 | 111.58 | 333.0 | 0 / 5500 | 0 |

tune-1 went further: +240 produced a recovered driver reset (nvlddmkm 13/153) that the CUDA process never saw, +270 a CUDA illegal-memory-access error. Later sweeps stop at +210.

## Undervolt by clock cap (core +180, memory +2000)

| Clock cap | FP16 TFLOPS | Power W | TFLOPS/W | Speed | Power |
|---|---|---|---|---|---|
| none | 111.35 | 329.6 | 0.3378 | 100 % | 100 % |
| 2655 MHz | 101.05 | 237.7 | 0.4251 | 91 % | 72 % |
| 2715 MHz | 103.42 | 249.3 | 0.4148 | 93 % | 76 % |
| 2775 MHz | 105.76 | 276.6 | 0.3824 | 95 % | 84 % |
| 2835 MHz | 106.0 | 298.5 | 0.3551 | 95 % | 91 % |

## Presets and their soaks

| Preset | Core | Memory (NVML / FireStorm) | Clock cap | Soak: memory tested | Minutes | Wrong / repeats | Driver resets | FP16 TFLOPS | Power W | Max C |
|---|---|---|---|---|---|---|---|---|---|---|
| gaming-max | +180 | +2000 / +1000 | - | +2500 | 3 | 0 / 26280 | 0 | 114.06 | 346.0 | 83 |
| ai-image | +180 | +1000 / +500 | - | +1500 | 1 | 0 / 12760 | 0 | 113.95 | 344.9 | 81 |
| daily | +135 | +1000 / +500 | - | +1500 | 1 | 0 / 12680 | 0 | 110.45 | 331.6 | 79 |
| ai-cool | +180 | +1000 / +500 | 2655 | +1500 | 1 | 0 / 11480 | 0 | 105.23 | 250.5 | 69 |

The soak runs the memory 500 NVML above the preset because compute uses the P2 memory clock, 250 MHz below the clock a game uses.
`daily`, `ai-image` and `ai-cool` use half the measured memory pick (+1000 NVML, a 12,000 MHz memory clock in games on this card): the long-term setting. The same three presets also passed at +1500 (`soak-daily.json`, `soak-ai-image.json`, `soak-ai-cool.json`).
These are compute soaks. A long session in a demanding game followed by `gpuforge events` is the last check.

## Locked throughput with `daily` applied (`bench --quick`)

FP16 111.14, BF16 102.84, TF32 52.2, FP32 36.19 TFLOPS; copy bandwidth 659.3 GB/s; 0 wrong of 4220 repeats. This is the 'before' side of the tensor-unlock comparison.

## Dead-man's switch (`tools/deadman-check.py`)

The tuner process was killed while a +500 NVML memory step was live under load. The worker wrote stock clocks
0.11 s later and left its note, the journal stayed on disk, the step was recorded as inconclusive (the system
stayed up) and no failure was recorded against the card. File: `deadman-check.json`.

A one-minute soak of `daily` on the same code passed: 0 wrong of 12,780 repeats, 113.65 TFLOPS, 341 W, 76 C,
no driver events (`soak-daily-after-round-2.json`).
