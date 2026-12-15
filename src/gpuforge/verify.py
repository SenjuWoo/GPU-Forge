"""One gate: every offline check of the forge, ending in a list of failures.

  quick   data files, pins, version mirrors, and every 'gpuforge ...' command written in the docs,
          the skill and the route table parsed against the real parser (milliseconds)
  full    quick + the source compiles + the offline test suite (when the checkout has one; the
          release archive ships without tests and says so under 'skipped')

Each failure is {check, file, cause}. Nothing here needs a GPU, a driver, admin rights or a network.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

from . import __version__, knowledge
from .util import KNOWLEDGE, PKG, PRESETS, forge_root, load_json

DOCS = ("README.md", "AGENTS.md", "docs/TUNING.md", "docs/UNLOCK.md", "skills/gpu-forge/SKILL.md", "SECURITY.md")
GLOBAL_FLAGS = {"--pretty", "--elevate", "--help", "--version"}
TIERS_FACT = ("measured", "source", "reported", "doc")
TIERS_PRESET = ("measured", "proposed", "stock")
TIERS_ADMISSION = ("verified", "reported", "source", "none")


def _subparsers(p):
    for a in p._actions:
        if isinstance(a, argparse._SubParsersAction):
            return a.choices
    return {}


def _flags(p):
    return {o for a in p._actions for o in a.option_strings}


def command_problem(parser, text: str):
    """Why 'gpuforge <text>' as written in a document does not match the parser, or None.
    Checks the command path and every --flag; placeholders, values and [optional] marks are skipped.
    'a | b <x> | c --flag' lists alternatives under the same parent command."""
    text = re.sub(r"\s+#.*$", "", text)            # trailing shell comment
    text = re.sub(r"\s{3,}\(.*$", "", text)        # route steps: 'command   (note)'
    segs = [s.strip() for s in text.split(" | ")]
    first = segs[0].replace("[", " ").replace("]", " ").split()
    if not first:
        return None
    top = _subparsers(parser)
    name = first[0]
    if name.startswith(("<", "-", '"')) or not re.fullmatch(r"[a-z][a-z-]*", name):
        return None                                  # 'gpuforge <command>', 'gpuforge --version'
    if name not in top:
        return f"no command '{name}'"
    for i, seg in enumerate(segs):
        toks = seg.replace("[", " ").replace("]", " ").split()
        if i == 0:
            toks = toks[1:]
        p, subs = top[name], _subparsers(top[name])
        if subs and toks and re.fullmatch(r"[a-z][a-z-]*", toks[0]):
            if toks[0] not in subs:
                return f"'{name}' has no subcommand '{toks[0]}'"
            p, toks = subs[toks[0]], toks[1:]
        ok = _flags(p) | GLOBAL_FLAGS
        for t in toks:
            if t.startswith("--"):
                flag = re.match(r"--[a-z][a-z0-9-]*", t)
                if flag and flag.group(0) not in ok:
                    return f"'{p.prog}' has no option '{flag.group(0)}'"
    return None


def commands_in(text: str):
    """(line number, command text) for each 'gpuforge ...' inside a code span or a fenced block."""
    out, fenced = [], False
    for n, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        spans = [line] if fenced else re.findall(r"`([^`]+)`", line)
        for s in spans:
            m = re.match(r"\s*gpuforge\s+(\S.*)$", s)
            if m:
                out.append((n, m.group(1).strip()))
    return out


def _check_docs(root: Path, parser, fail):
    seen = 0
    for rel in DOCS:
        f = root / rel
        if not f.exists():
            continue
        for n, cmd in commands_in(f.read_text(encoding="utf-8")):
            seen += 1
            why = command_problem(parser, cmd)
            if why:
                fail("docs-commands", f"{rel}:{n}", f"`gpuforge {cmd}`: {why}")
    for r in knowledge.ROUTES:
        for step in r["steps"]:
            seen += 1
            why = command_problem(parser, step.split("gpuforge ", 1)[1]) if step.startswith("gpuforge ") else "a route step must start with 'gpuforge '"
            if why:
                fail("route-steps", "src/gpuforge/knowledge.py", f"route '{r['route']}' step `{step}`: {why}")
        for d in r["docs"]:
            if not (root / d).exists():
                fail("route-steps", "src/gpuforge/knowledge.py", f"route '{r['route']}' names a missing document {d}")
    return seen


def _check_data(root: Path, parser, fail):
    try:
        facts = load_json(KNOWLEDGE / "facts.json")["facts"]
        ids = [f["id"] for f in facts]
        for f in facts:
            if f["tier"] not in TIERS_FACT or not f.get("source") or not f.get("text") or not f.get("topic"):
                fail("facts", "src/gpuforge/knowledge/facts.json", f"fact '{f.get('id')}' needs topic, text, source and a tier in {TIERS_FACT}")
        if len(ids) != len(set(ids)):
            fail("facts", "src/gpuforge/knowledge/facts.json", "duplicate fact ids")
        topics = next(a.choices for a in _subparsers(parser)["facts"]._actions if a.dest == "topic")
        for t in sorted({f["topic"] for f in facts} - set(topics)):
            fail("facts", "src/gpuforge/knowledge/facts.json", f"topic '{t}' is not offered by 'gpuforge facts --topic'")
        for r in knowledge.ROUTES:
            for i in set(r["facts"]) - set(ids):
                fail("facts", "src/gpuforge/knowledge.py", f"route '{r['route']}' names a missing fact '{i}'")
    except (OSError, ValueError, KeyError, TypeError, StopIteration) as e:
        fail("facts", "src/gpuforge/knowledge/facts.json", f"{type(e).__name__}: {e}")
    try:
        cards = load_json(KNOWLEDGE / "cards.json")
        for c in cards["cards"]:
            if not re.fullmatch(r"[0-9a-f]{4}:[0-9a-f]{4}", c["pci"]):
                fail("cards", "src/gpuforge/knowledge/cards.json", f"bad pci id '{c['pci']}'")
            for route, tier in c["unlock"].items():
                if route not in cards["routes"] or tier not in TIERS_ADMISSION:
                    fail("cards", "src/gpuforge/knowledge/cards.json", f"{c['pci']}: unknown route or tier {route}={tier}")
    except (OSError, ValueError, KeyError, TypeError) as e:
        fail("cards", "src/gpuforge/knowledge/cards.json", f"{type(e).__name__}: {e}")
    for f in sorted(PRESETS.glob("*.json")):
        rel = f"src/gpuforge/presets/{f.name}"
        try:
            d = load_json(f)
            if not re.fullmatch(r"[0-9a-f]{4}:[0-9a-f]{4}", d["card"]):
                fail("presets", rel, f"bad card id '{d['card']}'")
            ids = [p["id"] for p in d["presets"]]
            if len(ids) != len(set(ids)):
                fail("presets", rel, "duplicate preset ids")
            for p in d["presets"]:
                if p["tier"] not in TIERS_PRESET:
                    fail("presets", rel, f"preset '{p['id']}': tier '{p['tier']}'")
                if p["tier"] == "measured" and not p.get("evidence"):
                    fail("presets", rel, f"preset '{p['id']}' is 'measured' without evidence")
                if (p.get("mem_offset_nvml") or 0) % 2:
                    fail("presets", rel, f"preset '{p['id']}': an odd NVML memory offset has no FireStorm value")
        except (OSError, ValueError, KeyError, TypeError) as e:
            fail("presets", rel, f"{type(e).__name__}: {e}")
    try:
        lk = load_json(root / "tools.lock.json")
        pin, zig = lk["ada-windows"], lk["zig"]
        for what, value, rx in (("ada-windows commit", pin["commit"], r"[0-9a-f]{40}"), ("ada-windows efi_sha256", pin["efi_sha256"], r"[0-9a-f]{64}"),
                                ("zig sha256", zig["sha256"], r"[0-9a-f]{64}")):
            if not re.fullmatch(rx, str(value)):
                fail("pins", "tools.lock.json", f"{what} is not a full hash")
        if zig["version"] not in zig["url"] or zig["version"] not in zig["folder"]:
            fail("pins", "tools.lock.json", "zig url/folder do not match its version")
    except (OSError, ValueError, KeyError, TypeError) as e:
        fail("pins", "tools.lock.json", f"{type(e).__name__}: {e}")


def changelog_heading(version: str) -> str:
    """The CHANGELOG section heading the release builder needs: '## [X.Y.Z]' (brackets required).
    tools/build_release.py builds its notes from the same pattern; a test pins the two together."""
    return rf"^## \[{re.escape(version)}\]"


# Records that mirror the version when they exist. The release archive ships without STATE.md (export-ignore),
# so an installed copy skips that one. Each pattern captures the version the file states.
VERSION_RECORDS = (("STATE.md", r"^- \*\*Version:\*\*\s*v?(\d+\.\d+\.\d+)"),
                   ("QUALITY.md", r"^Version:\s*v?(\d+\.\d+\.\d+)"))


def _check_version(root: Path, fail, version: str = __version__):
    v = root / "VERSION"
    if v.exists() and v.read_text(encoding="utf-8").strip() != version:
        fail("version", "VERSION", f"says {v.read_text(encoding='utf-8').strip()}, the package says {version}")
    cl = root / "CHANGELOG.md"
    if cl.exists() and not re.search(changelog_heading(version), cl.read_text(encoding="utf-8"), re.M):
        fail("version", "CHANGELOG.md", f"no '## [{version}]' section (the release notes are built from it)")
    for rel, rx in VERSION_RECORDS:
        f = root / rel
        if not f.exists():
            continue
        m = re.search(rx, f.read_text(encoding="utf-8"), re.M)
        if not m:
            fail("version", rel, f"no version line matching {rx}")
        elif m.group(1) != version:
            fail("version", rel, f"says {m.group(1)}, the package says {version}")
    comp = root / "uabs-companion.json"
    if comp.exists():
        try:
            if load_json(comp)["id"] != "gpu-forge":
                fail("version", "uabs-companion.json", "id is not gpu-forge")
        except (ValueError, KeyError) as e:
            fail("version", "uabs-companion.json", f"{type(e).__name__}: {e}")


def _check_compile(fail):
    for f in sorted(PKG.glob("*.py")):   # bench_worker.py is never imported by the forge, so nothing else compiles it
        try:
            compile(f.read_text(encoding="utf-8"), str(f), "exec")
        except SyntaxError as e:
            fail("compile", f"src/gpuforge/{f.name}:{e.lineno}", e.msg)


def _run_tests(root: Path, fail):
    r = subprocess.run([sys.executable, str(root / "tests" / "run_tests.py")], capture_output=True, text=True, timeout=1800,
                       encoding="utf-8", errors="replace")
    out = r.stderr + r.stdout
    ran = re.search(r"Ran (\d+) tests? in ([\d.]+)s", out)
    for kind, test, where in re.findall(r"^(FAIL|ERROR): (\S+) \(([^)]+)\)", out, re.M):
        cause = re.search(rf"{kind}: {re.escape(test)} .*?\n-+\n(.*?)\n\n(?:=|-){{20,}}", out, re.S)
        lines = cause.group(1).strip().splitlines() if cause else []
        # the exception line; a multi-line assertion message continues below it, so the last line alone says little
        named = [x for x in lines if re.match(r"[A-Za-z_.]+(Error|Exception|Exit|Interrupt)", x)]
        why = (named or lines or ["see the test output"])[-1 if not named else 0]
        fail("tests", f"tests/{where.split('.')[0]}.py", f"{test}: {why[:300]}")
    if r.returncode and not re.search(r"^(FAIL|ERROR): ", out, re.M):
        fail("tests", "tests/run_tests.py", f"exit {r.returncode}: {out.strip()[-200:]}")
    return {"ran": int(ran.group(1)) if ran else 0, "seconds": float(ran.group(2)) if ran else None}


def run(quick=False, root: Path | None = None):
    from .cli import build_parser
    root, parser = root or forge_root(), build_parser()
    failures, checks, skipped = [], [], []

    def section(name, fn, *args):
        before = len(failures)
        extra = fn(*args, lambda check, file, cause: failures.append({"check": check, "file": file, "cause": cause}))
        checks.append({"check": name, "ok": len(failures) == before, **({"detail": extra} if extra is not None else {})})
    section("version", _check_version, root)
    section("data", _check_data, root, parser)
    section("docs-commands", lambda root, parser, fail: {"commands_checked": _check_docs(root, parser, fail)}, root, parser)
    if quick:
        skipped += ["compile (full mode)", "tests (full mode)"]
    else:
        section("compile", _check_compile)
        if (root / "tests" / "run_tests.py").exists():
            section("tests", _run_tests, root)
        else:
            skipped.append("tests (this install ships without the test suite; run verify from a git checkout)")
    return {"quick": quick, "checks": checks, "skipped": skipped, "failures": failures}
