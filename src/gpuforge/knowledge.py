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


# What people write when something goes wrong. Subject and verb are kept together ("pc turned off"), so that
# "turn off my overclock" stays a request and "survives a reboot" stays a wish.
_THING = (r"\b(?:pc|computer|system|machine|laptop|desktop|rig|windows|screens?|monitors?|displays?|gpu|card|games?|apps?|"
          r"applications?|programs?|comfyui|it|everything)")
_HOW = (r"(?: (?:will|would|can|could|just|suddenly|randomly|always|often|sometimes|keeps?|kept|then|even|now|also|has|have|"
        r"had|is|was|gets?|completely|instantly|immediately|simply|hard|by itself|itself))*")
_OFF = r"(?:shut|turn|power|switch|go|goes|went|cut)(?:s|ed|ting|ing|es)?(?: itself| themselves)? (?:off|down|out)\b"
FAULT = "|".join((
    r"crash|unstable|not stable|instab|freez|froze|\bhang(?:s|ing)?\b|\bhung\b|\block(?:s|ed|ing)?[ -]?ups?\b|\bhard[ -]?lock",
    r"bsod|blue ?screen|bug ?check|art[ie]fact|corrupt|flicker|glitch|\btdr\b|nvlddmkm|whea|dxgi|device (?:removed|lost|hung)|code 43",
    r"driver (?:reset|timeout|stopped)|(?:stop(?:s|ped)?|not|n't) respond|unresponsive|stop(?:s|ped)? working|not working|n't work",
    r"\bfail(?:s|ed|ing|ures?)?\b|\berrors?\b|(?:not|n't) (?:boot|post|start|launch|wake|turn on|power on)\b",
    r"black ?screen|\bblack(?:s|ed|ing)? ?outs?\b|(?:go(?:es|ing)?|went|turn(?:s|ed|ing)?) (?:black|blank|dark)\b",
    r"\b(?:screens?|monitors?|displays?)(?: \w+){0,2} (?:black|blank|dark|blue|green|pink)\b",
    r"no (?:signal|display|picture)\b|los(?:es|t|ing) (?:the )?signal",
    r"\b(?:restart|reboot)(?:s|ed|ing)\b|\bshutdowns?\b|\bshut(?:s|ting)(?: \w+)? (?:off|down)\b",
    r"\b(?:random|sudden|unexpected|constant|spontaneous|instant)(?:ly)? (?:restart|reboot|shut|power|turn)",
    r"\b(?:restart|reboot|clos(?:e|es|ed|ing)|quits?|exits?)(?: \w+)? (?:by itself|itself|by themselves|on its own|randomly|suddenly|loop)",
    r"\b(?:restart|reboot)s? (?:while|when|during|under|mid)\b",
    _THING + _HOW + r" (?:restart|reboot|resets\b|resetting|clos(?:e|es|ed|ing)\b|quit|exit|boots me|goes dead|" + _OFF + ")",
    r"\bkeeps? (?:clos|quit|exit|kick|boot|turning off|powering|switching off|cutting|shutting|going (?:off|black))",
    r"\bcaus\w* .{0,20}\bto (?:restart|reboot|shut|turn off|power off|close)",
    r"\bdie[sd]\b|\bdying\b|\bctd\b|(?:kick|boot|throw|drop)\w* .{0,12}to (?:the |my )?desktop",
    r"(?:weird|wrong|strange) colou?rs|\b(?:dots|lines|squares) on (?:the |my )?screen|\bkill(?:s|ed|ing)\b|disconnect|\bstuck\b",
    r"over-?heat|burning smell|\bsmok(?:e|es|ing)\b|\bmelt",
))
# Not a report: "an overclock that doesn't crash", "without freezing or crashing", "after a reboot", "I restarted".
# Only the harmless words are taken out; a real report in the same sentence still counts.
_NO_FAULT = re.compile(
    r"(?:\bwithout(?: (?:any|it|my|the|a|pc|computer|games?|system))*|\b(?:no|never|not|zero)(?: any)?|n't) (?:" + FAULT + r")\w*"
    r"(?:(?:,| or| and) (?!" + _THING + r")(?:" + FAULT + r")\w*)*"
    r"|\b(?:crash|error|artifact|flicker|glitch)[ -](?:free|proof)\b"
    r"|\b(?:surviv\w*|after|between|across|every|on)(?: (?:a|an|the|my|each|every|pc|windows|i|we))* (?:reboot|restart|shut ?down)\w*"
    r"|\bi(?: (?:have|just|then|already|even))* (?:reboot|restart|shut|turn|switch|clos)\w*")


def _reports(request: str) -> str:
    """The request without the words that only name a fault. "I can't overclock without it crashing" is a report."""
    if re.search(r"\b(?:can't|cannot|can not|cant|couldn't|unable)\b.*\bwithout\b", request):
        return request
    return _NO_FAULT.sub(" ", request)


# The first match wins, so the order is the policy: a request that reports a fault or asks to undo something
# must never land on the sweep, which drives the card toward failure on purpose. The second guard is the tune
# pattern: the word "game" alone is no reason to sweep, so a fault told in words FAULT lacks ends at status.
ROUTES = [
    {"route": "unlock", "match": r"unlock|tensor|half.?speed|fp16|bf16|tf32|gpu.?unlock|pre.?boot|uefi",
     "steps": ["gpuforge doctor", "gpuforge card", "gpuforge unlock setup", "gpuforge unlock build",
               "gpuforge unlock check   (elevated)", "gpuforge unlock install --mode usb|partition --confirm   (elevated; user reboots)",
               "gpuforge unlock trial --confirm   (experimental cards; user reboots)", "gpuforge unlock status",
               "gpuforge bench --label unlocked   (compare with a locked run)", "gpuforge unlock enable --confirm   (after a verified trial)"],
     "docs": ["docs/UNLOCK.md"], "facts": ["unlock-no-gaming-gain", "unlock-prereqs", "unlock-recovery"],
     "avoid": ["running the upstream prebuilt EFI without 'unlock build' reproducing it",
               "Secure Boot / BitLocker changes by the agent (the user does those)", "expecting game FPS from the unlock"]},
    {"route": "unstable", "match": FAULT,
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
    {"route": "tune", "match": r"overclock|\boc\b|\btun(e|ed|ing)\b(?! an? )|preset|undervolt|\buv\b|memory offset|core offset|power limit|firestorm|afterburner|stable\b(?! diffusion)"
                               r"|^(?=.*\b(?:more|higher|better|extra|boost|increase|improve|raise|gain|maximi[sz]e|fast(?:er|est)|optimi[sz]e"
                               r"|smoother|best|optimal|set)\b).*\b(?:fps|games?|gaming|frame ?rates?)\b"
                               r"|most out of|cooler|\bhot\b|\bheat|\bloud|\bnois|quiet|power draw|\bwatts?\b|efficien",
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
    req = " ".join(request.lower().replace("\u2019", "'").split())
    reports = _reports(req)
    hits = [r for r in ROUTES if re.search(r["match"], reports if r["match"] is FAULT else req)]
    route = hits[0] if hits else ROUTES[-1]
    return {"request": request, "route": route["route"], "matched": bool(hits), "also": [h["route"] for h in hits[1:]],
            "steps": route["steps"], "docs": route["docs"],
            "facts": [f for f in facts() if f["id"] in route["facts"]], "avoid": route["avoid"]}
