"""Facts, card admission and task routing (data in knowledge/*.json)."""
from __future__ import annotations

import re

from .util import KNOWLEDGE, load_json


def facts(grep: str | None = None, topic: str | None = None):
    fs = load_json(KNOWLEDGE / "facts.json")["facts"]
    if topic:
        fs = [f for f in fs if f["topic"] == topic]
    if grep:
        rx = re.compile(re.escape(grep), re.I)
        fs = [f for f in fs if rx.search(f["text"]) or rx.search(f["id"])]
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


ROUTES = [
    {"route": "unlock", "match": r"unlock|tensor|half.?speed|fp16|bf16|tf32|gpu.?unlock|pre.?boot|uefi",
     "steps": ["gpuforge doctor", "gpuforge card", "gpuforge unlock setup", "gpuforge unlock build",
               "gpuforge unlock check   (elevated)", "gpuforge unlock install --mode usb|partition --confirm   (elevated; user reboots)",
               "gpuforge unlock trial --confirm   (experimental cards; user reboots)", "gpuforge unlock status",
               "gpuforge bench --label unlocked   (compare with a locked run)", "gpuforge unlock enable --confirm   (after a verified trial)"],
     "docs": ["docs/UNLOCK.md"], "facts": ["unlock-no-gaming-gain", "unlock-prereqs", "unlock-recovery"],
     "avoid": ["running the upstream prebuilt EFI without 'unlock build' reproducing it",
               "Secure Boot / BitLocker changes by the agent (the user does those)", "expecting game FPS from the unlock"]},
    {"route": "tune", "match": r"overclock|\boc\b|tune|preset|undervolt|\buv\b|memory offset|core offset|power limit|firestorm|afterburner|stable|fps|gaming|game",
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
    {"route": "bench", "match": r"bench|tflops|speed test|measure|compare",
     "steps": ["gpuforge bench [--quick] --label <txt>", "gpuforge results"],
     "docs": ["docs/TUNING.md"], "facts": ["cuda-p2-memory"], "avoid": ["comparing runs at different power limits"]},
    {"route": "status", "match": r"status|state|what.*(applied|running)|check",
     "steps": ["gpuforge doctor", "gpuforge oc status", "gpuforge unlock status"], "docs": [], "facts": [], "avoid": []},
]


def plan(request: str):
    req = request.lower()
    hits = [r for r in ROUTES if re.search(r["match"], req)]
    route = hits[0] if hits else ROUTES[-1]
    return {"request": request, "route": route["route"], "matched": bool(hits), "also": [h["route"] for h in hits[1:]],
            "steps": route["steps"], "docs": route["docs"],
            "facts": [f for f in facts() if f["id"] in route["facts"]], "avoid": route["avoid"]}
