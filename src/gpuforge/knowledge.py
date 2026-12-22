"""Facts, card admission and task routing (data in knowledge/*.json)."""
from __future__ import annotations

import re

from .util import KNOWLEDGE, load_json


def facts(grep: str | None = None, topic: str | None = None):
    fs = load_json(KNOWLEDGE / "facts.json")["facts"]
    if topic:
        fs = [f for f in fs if f["topic"] == topic]
    if grep:
        words = grep.lower().split()   # every word, in any order: 'memory units offset' finds what the exact phrase misses
        fs = [f for f in fs if all(w in (f["id"] + " " + f["text"]).lower() for w in words)]
    return fs


def cards():
    return load_json(KNOWLEDGE / "cards.json")


def card(device_id: str | None):
    """device_id like '10de:2702'."""
    if not device_id:
        return None
    want = device_id.strip().lower()
    if ":" not in want:   # a bare device id means an NVIDIA card
        want = "10de:" + want
    for c in cards()["cards"]:
        if c["pci"] == want:
            return c
    return None


# The first match wins, so the order is the policy: a request that reports a fault or asks to undo something
# must never land on the sweep, which drives the card toward failure on purpose.
ROUTES = [
    {"route": "unlock", "match": r"unlock|tensor|half.?speed|fp16|bf16|tf32|gpu.?unlock|pre.?boot|uefi",
     "steps": ["gpuforge doctor", "gpuforge card", "gpuforge unlock setup", "gpuforge unlock build",
               "gpuforge unlock check   (elevated)", "gpuforge unlock install --mode usb|partition --confirm   (elevated; user reboots)",
               "gpuforge unlock trial --confirm   (experimental cards; user reboots)", "gpuforge unlock status",
               "gpuforge bench --label unlocked   (compare with a locked run)", "gpuforge unlock enable --confirm   (after a verified trial)"],
     "docs": ["docs/UNLOCK.md"], "facts": ["unlock-no-gaming-gain", "unlock-prereqs", "unlock-recovery"],
     "avoid": ["running the upstream prebuilt EFI without 'unlock build' reproducing it",
               "Secure Boot / BitLocker changes by the agent (the user does those)", "expecting game FPS from the unlock"]},
    {"route": "unstable", "match": r"(?<!without )(?<!no )(?<!never )(?<!n't )(?<!not )crash|unstable|not stable|instab|freez|\bhangs?\b|\bhung\b"
                                   r"|bsod|blue ?screen|black ?screen|bug ?check|artifact|corrupt|flicker|driver (reset|timeout|stopped)"
                                   r"|stopped responding|\btdr\b|nvlddmkm|whea|random(ly)? (reboot|restart|shut)|(reboot|restart|shut)\w* (itself|randomly)",
     "steps": ["gpuforge doctor", "gpuforge events --hours 72 --full   (what Windows recorded, and when)",
               "gpuforge oc status   (what is applied right now)", "gpuforge persist status   (what comes back at logon)",
               "gpuforge oc reset --elevate   (stock values; then use the PC normally and read events again)",
               "gpuforge preset validate <id> --elevate   (only when stock stays clean: soaks the suspected preset)",
               "gpuforge persist remove --elevate   (when the logon preset is the cause)"],
     "docs": ["docs/TUNING.md"], "facts": ["tdr-silent-in-cuda", "idle-harsher-than-compute", "logon-apply-crash-loop"],
     "avoid": ["starting a sweep to find the cause: tune works its way up to a failure by design",
               "blaming the overclock before the fault has stayed away at stock clocks",
               "leaving FireStorm or Afterburner to re-apply an offset at logon while testing stock"]},
    {"route": "stock", "match": r"stock (clock|setting|speed|value)|(reset|restore|revert|back|return|put|go)\b.*\b(stock|defaults?|factory)|\boc reset|\bundo\b"
                                r"|\brevert\b|(remove|disable|turn off|get rid of|stop)\b.*(overclock|undervolt|preset|\boc\b|clock cap)",
     "steps": ["gpuforge oc status", "gpuforge oc reset --elevate   (core, memory, power limit and clock cap)",
               "gpuforge persist status", "gpuforge persist remove --elevate   (or the logon task applies its preset again)", "gpuforge oc status"],
     "docs": ["docs/TUNING.md"], "facts": [],
     "avoid": ["forgetting FireStorm or Afterburner: a profile that starts with Windows puts its offsets back"]},
    {"route": "slow", "match": r"\bslow|low fps|fps\b.*\b(low|drops?|dropping|bad)|(poor|bad) (fps|performance)|stutter|\blag(s|gy|ging)?\b|throttl|bottleneck|under.?perform",
     "steps": ["gpuforge doctor", "gpuforge oc status   (while the game or job runs: live.gpu_percent, live.limited_by, clocks.temp_c)",
               "gpuforge events --hours 72", "gpuforge bench --quick --label now   (with the GPU free)", "gpuforge results   (earlier runs to compare with)"],
     "docs": ["docs/TUNING.md"], "facts": ["cuda-p2-memory"],
     "avoid": ["tuning before live.gpu_percent is read under load: clearly below 95 means the card is waiting for something else (CPU, frame cap, disk)",
               "reading limited_by at idle", "treating sw_power_cap as a fault: a boosting card reaches its power limit in normal use"]},
    {"route": "tune", "match": r"overclock|\boc\b|\btun(e|ed|ing)\b(?! an? )|preset|undervolt|\buv\b|memory offset|core offset|power limit|firestorm|afterburner|stable\b(?! diffusion)|fps|gaming|game"
                               r"|cooler|\bhot\b|\bheat|\bloud|\bnois|quiet|power draw|\bwatts?\b|efficien",
     "steps": ["gpuforge doctor", "gpuforge oc status", "gpuforge bench --quick --label before",
               "gpuforge tune --quick   (elevated, ~5 min: iterate with this; picks are not preset evidence)",
               "gpuforge tune --phases mem,core,uv   (elevated, ~12 min, restores original values; --budget MIN caps the time)",
               "gpuforge preset from-tune", "gpuforge preset validate <id>   (elevated; soak before recommending)",
               "gpuforge preset list", "gpuforge preset apply <id>   (elevated)",
               "gpuforge preset firestorm --slot 1=<id> --slot 2=<id>   (elevated; FireStorm users)",
               "gpuforge persist install <id>   (elevated; for clock-capped presets)"],
     "docs": ["docs/TUNING.md"], "facts": ["mem-offset-units", "cuda-p2-memory", "uv-by-clock-cap", "gddr6x-edc"],
     "avoid": ["copying community offsets without a sweep", "mixing FireStorm and NVML memory units",
               "calling a preset stable without a game run and a clean event log"]},
    {"route": "ai", "match": r"\bai\b|\bllms?\b|comfyui|stable diffusion|\bflux\b|\bsdxl\b|image gen|generat\w* (image|video|picture)|inference|training|\blora\b|tokens? (per|/)|pytorch|\bcuda\b",
     "steps": ["gpuforge doctor", "gpuforge card   (does the FP16/BF16 unlock exist for this card)",
               "gpuforge oc status   (live.vram_free_mib: running out of VRAM costs more than any clock gains)",
               "gpuforge bench --quick --label before", "gpuforge preset list   (ai-image and ai-cool, when this card has been swept)",
               "gpuforge tune   (elevated, ~12 min, when it has not)", "gpuforge preset from-tune",
               "gpuforge preset apply ai-image --elevate   (or ai-cool: about 90 % of the speed for far fewer watts)"],
     "docs": ["docs/TUNING.md", "docs/UNLOCK.md"], "facts": ["unlock-no-gaming-gain", "cuda-p2-memory", "uv-by-clock-cap"],
     "avoid": ["expecting the unlock to raise LLM tokens per second: decode does not use the capped path",
               "judging AI speed by the 3D memory clock: CUDA runs the memory one step lower"]},
    {"route": "bench", "match": r"bench|tflops|speed test|measure|compare",
     "steps": ["gpuforge bench [--quick] --label <txt>", "gpuforge results"],
     "docs": ["docs/TUNING.md"], "facts": ["cuda-p2-memory"], "avoid": ["comparing runs at different power limits"]},
    {"route": "status", "match": r"status|state|what.*(applied|running)|check|vram|temperature|\btemps?\b|usage|utili[sz]ation",
     "steps": ["gpuforge doctor", "gpuforge oc status   (offsets, power, clocks; live: load, VRAM, what holds the clocks)",
               "gpuforge unlock status"], "docs": [], "facts": [], "avoid": []},
]


def plan(request: str):
    req = request.lower()
    hits = [r for r in ROUTES if re.search(r["match"], req)]
    route = hits[0] if hits else ROUTES[-1]
    return {"request": request, "route": route["route"], "matched": bool(hits), "also": [h["route"] for h in hits[1:]],
            "steps": route["steps"], "docs": route["docs"],
            "facts": [f for f in facts() if f["id"] in route["facts"]], "avoid": route["avoid"]}
