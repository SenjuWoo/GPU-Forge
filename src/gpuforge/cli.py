"""gpuforge command line.

Every command prints one JSON object: {ok, command, version, data, errors[], warnings[], gaps[]}.
Exit codes: 0 ok, 1 failure, 2 usage, 3 environment (driver/tool/rights missing).
Add --pretty anywhere for indented output, --elevate to run one command elevated (one UAC prompt).
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import sys

from . import __version__
from .util import ForgeError, UsageError, log


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # the fix is the right call for the command that was mistyped, not a pointer to the top-level help
        nxt = f"{self.prog} --help"
        m = re.search(r"invalid choice: '([^']*)'", message)
        if m and self.prog == "gpuforge":   # an unknown command: name the closest one, else the brief listing
            close = difflib.get_close_matches(m.group(1), list(COMMANDS), n=1, cutoff=0.6)
            nxt = f"gpuforge {close[0]} --help" if close else "gpuforge capabilities"
            raise UsageError(f"{self.prog}: {message}", f"use one of the commands 'gpuforge capabilities' lists   (next: {nxt})", nxt)
        raise UsageError(f"{self.prog}: {message}", " ".join(self.format_usage().split()) + f"   (details: {self.prog} --help)", nxt)


def _usage_next(e, argv):
    """The exact command an agent runs after a usage error: the error's own, else the help of the
    (sub)command that was called. Never the example in the fix: that may be a write (oc set, tune)."""
    if getattr(e, "next", None):
        return e.next
    path = []
    for t in argv[:2]:
        if not re.fullmatch(r"[a-z][a-z-]*", t):
            break
        path.append(t)
    return "gpuforge " + (" ".join(path) + " --help" if path and path[0] in COMMANDS else "capabilities")


COMMANDS = {}


def command(name, help_):
    def deco(fn):
        COMMANDS[name] = (fn, help_)
        return fn
    return deco


# --- commands -----------------------------------------------------------------

@command("version", "forge version")
def c_version(a, out):
    return {"version": __version__}


GLOBAL_OPTIONS = ["--json", "--pretty", "--elevate"]
LISTING_CEILING = 8 * 1024   # default output of a listing command stays under this many bytes; --full lifts it


@command("capabilities", "every command in this version, generated from the parser (--full: every option)")
def c_capabilities(a, out):
    def opts(sp):
        return sorted(o for act in sp._actions for o in act.option_strings if o.startswith("--") and o != "--help")

    def args(sp):
        return [act.dest for act in sp._actions if not act.option_strings and not isinstance(act, argparse._SubParsersAction)]
    p = build_parser()
    cmds = []
    for action in p._subparsers._group_actions:
        for name, sp in action.choices.items():
            subs = {}
            for act in sp._actions:
                if isinstance(act, argparse._SubParsersAction):
                    subs = {n: {"arguments": args(x), "options": opts(x)} for n, x in sorted(act.choices.items())}
            row = {"command": name, "help": COMMANDS.get(name, (None, ""))[1], "subcommands": sorted(subs)}
            if a.full:
                row.update({"arguments": args(sp), "options": opts(sp), "sub": subs})
            cmds.append(row)
    r = {"commands": cmds, "global_options": GLOBAL_OPTIONS}
    if not a.full:
        r["next"] = "gpuforge capabilities --full (every argument and option), or gpuforge <command> --help"
    return r


@command("doctor", "health: toolchain, GPU, unlock prerequisites, payload")
def c_doctor(a, out):
    from . import doctor
    d = doctor.run()
    for c in d["checks"]:
        if c["status"] == "warn":
            out.warnings.append(f"{c['name']}: {c['detail']} -> {c['fix']}")
        if c["status"] == "fail":
            out.errors.append({"message": f"{c['name']}: {c['detail']}", "fix": c["fix"]})
    return d


@command("plan", "route a request to commands, docs and facts")
def c_plan(a, out):
    from . import knowledge
    r = knowledge.plan(" ".join(a.request))
    if not r["matched"]:
        out.gaps.append("no route matched this request, so the status route is shown: name the job (unlock, crash / unstable, "
                        "back to stock, slow / throttling, tune / undervolt, AI speed, bench) or see 'gpuforge capabilities'")
    return r


@command("facts", "verified facts with tier and source")
def c_facts(a, out):
    from . import knowledge
    fs = knowledge.facts(a.grep, a.topic)
    if not fs:
        out.gaps.append(f"no fact matches '{a.grep or a.topic}': the forge records only what it measured or read in a source")
        return {"facts": [], "ids": [f["id"] for f in knowledge.facts(None, a.topic)], "next": "gpuforge facts --grep <word from an id>"}
    if a.full:
        return {"facts": fs}
    return {"facts": [{k: v for k, v in f.items() if k != "source"} for f in fs],
            "next": "gpuforge facts --full (adds each fact's source)"}


@command("card", "this card's identity and unlock admission per route")
def c_card(a, out):
    from . import knowledge
    if a.pci:
        ident = {"pci": {"device_id": a.pci}}
    else:
        from .nvml import Nvml
        ident = Nvml().identity()
    c = knowledge.card(ident["pci"].get("device_id"))
    if not c:
        out.gaps.append("card not in knowledge/cards.json")
    return {"identity": ident, "card": c, "routes": knowledge.cards()["routes"]}


@command("oc", "clock offsets, power limit and clock caps through NVML")
def c_oc(a, out):
    from . import presets
    from .nvml import Nvml
    from .util import require_admin
    if a.oc_cmd == "set":   # a usage error is reported before the driver or admin rights are asked for
        mem = a.mem if a.mem is not None else (a.mem_firestorm * 2 if a.mem_firestorm is not None else None)
        if a.core is None and mem is None and a.power is None:
            raise UsageError("oc set: nothing to set", "gpuforge oc set --core 100 --mem 500   (any of --core, --mem | --mem-firestorm, --power)")
    n = Nvml()
    if a.oc_cmd == "status":
        return n.status()
    require_admin(f"oc {a.oc_cmd}")
    if a.oc_cmd == "set":
        done = n.apply(core=a.core, mem_nvml=mem, power_w=a.power)
        presets.forget_applied()
    elif a.oc_cmd == "lock":
        n.lock_clocks(a.min, a.max)
        done = {"lock": [a.min, a.max]}
        presets.forget_applied()
    else:  # reset
        from . import tune
        done, closed = tune.reset_to_stock(n)
        if closed:
            done["closed_sweep"] = closed
            out.warnings.append("an unfinished sweep was recorded and closed; 'gpuforge persist install <preset> --elevate' "
                                "arms the logon preset again")
    log("oc", cmd=a.oc_cmd, done=done)
    return {"applied": done, "now": n.status()}


@command("bench", "tensor/FP32 throughput, memory bandwidth and bit-exact error check")
def c_bench(a, out):
    from . import bench
    args = []
    if a.quick:
        args.append("--quick")
    if a.only:
        args += ["--only", a.only]
    from . import lock
    with lock.gpu("gpuforge bench", ttl=1800, enabled=not a.no_lock):
        r = bench.run(args, label=a.label or "")
    if bench.unstable(r):
        out.errors.append({"message": "instability detected (CUDA error or bit mismatch)", "fix": "lower the core/memory offset"})
    return r


def _previous(prev, out):
    """Say what an unfinished earlier sweep means for this one."""
    if not prev:
        return
    p = prev.get("pending")
    if p and prev.get("crashed"):
        what = f"its step {p} is recorded as a failure and later ramps stay below it"
    elif p:
        what = f"its step {p} is recorded as inconclusive (the system stayed up)"
    else:
        what = "it was between steps, so nothing was recorded"
    out.warnings.append(f"the previous sweep did not finish: {what}. The offsets found on the card were not trusted; "
                        "the card is left at stock clocks, so re-apply your preset")


@command("tune", "measured sweep: error-checked memory and core ramps, undervolt caps (elevated)")
def c_tune(a, out):
    from . import lock, tune
    phases = tuple(x for x in a.phases.split(",") if x)
    if not phases or set(phases) - {"mem", "core", "uv"}:
        raise UsageError(f"tune: unknown phase in '{a.phases}'", "gpuforge tune --phases mem,core,uv   (any of mem, core, uv)")
    try:
        core_steps = [int(x) for x in a.core_steps.split(",")] if a.core_steps else None
    except ValueError:
        raise UsageError(f"tune: --core-steps '{a.core_steps}' is not a list of MHz values", "gpuforge tune --phases core --core-steps 150,180,210")
    if a.budget is not None and not 0 < a.budget < float("inf"):   # also refuses nan
        raise UsageError("tune: --budget needs a positive number of minutes", "gpuforge tune --budget 8")
    with lock.gpu("gpuforge tune", ttl=3 * 3600, enabled=not a.no_lock):
        r = tune.run(phases=phases, label=a.label, power_w=a.power, core_steps=core_steps, wait_idle_min=a.wait_idle,
                     mem_max=a.mem_max, core_max=a.core_max, quick=a.quick, budget_min=a.budget)
    out.warnings.extend(r.get("warnings") or [])
    _previous(r.get("previous_sweep"), out)
    if r.get("restore_error"):
        out.errors.append({"message": f"the card's clocks could not be put back: {r['restore_error']}",
                           "fix": "reboot (offsets do not survive it), or run 'gpuforge oc reset --elevate'"})
    out.gaps.append("compute stress is not a game: confirm the preset in a real game and check 'gpuforge events'")
    return r


@command("preset", "list/show/apply/validate presets; write them into FireStorm profile slots")
def c_preset(a, out):
    from . import presets
    if a.preset_cmd == "list":
        ident = None
        try:
            from .nvml import Nvml
            ident = Nvml().identity()
        except ForgeError as e:
            out.warnings.append(str(e))
        return {"presets": presets.match(ident) if not a.all else presets.all_presets()}
    if a.preset_cmd == "show":
        return presets.get(a.name, presets.identity_or_none())
    if a.preset_cmd == "apply":
        return presets.apply(a.name, dry=a.dry_run)
    if a.preset_cmd == "validate":
        from . import lock, tune
        from .nvml import Nvml
        ident = Nvml().identity()
        with lock.gpu(f"gpuforge preset validate {a.name}", ttl=int(a.minutes * 60) + 1800, enabled=not a.no_lock):
            r = tune.soak(presets.get(a.name, ident), minutes=a.minutes)
        out.warnings.extend(r.get("warnings") or [])
        _previous(r.get("previous_sweep"), out)
        if r.get("restore_error"):
            out.errors.append({"message": f"the card's clocks could not be put back: {r['restore_error']}",
                               "fix": "reboot (offsets do not survive it), or run 'gpuforge oc reset --elevate'"})
        if r.get("passed"):
            r["recorded_in"] = presets.mark_validated(a.name, ident, r)
        elif r.get("inconclusive"):
            out.errors.append({"message": f"the soak of '{a.name}' could not be judged: {r['inconclusive']}",
                               "fix": "close other GPU programs and run it again; nothing was recorded against the preset"})
        else:
            out.errors.append({"message": f"preset '{a.name}' failed its soak (bit mismatch, CUDA error or driver reset)",
                               "fix": "lower the core offset by 15-30 MHz or the memory offset by 250-500, then validate again"})
        out.gaps.append("a compute soak is not a game: play your heaviest game, then run 'gpuforge events'")
        return r
    if a.preset_cmd == "from-tune":
        r = presets.from_tune(publish=a.publish)
        out.gaps.append("presets are compute-validated; confirm in a real game and run 'gpuforge events'")
        return r
    mapping = {}
    for s in a.slot:
        k, _, v = s.partition("=")
        if not k.isdigit() or not v:
            raise UsageError(f"bad --slot {s}", "use --slot 1=gaming")
        mapping[int(k)] = v
    r = presets.export_firestorm(mapping, dry=a.dry_run)
    if r.get("firestorm_running"):
        out.warnings.append(r["note"])
    return r


@command("persist", "re-apply a preset at logon (scheduled task, skipped after an unclean shutdown)")
def c_persist(a, out):
    from . import persist
    if a.persist_cmd == "status":
        r = persist.status()
        if r["installed"] and r.get("firestorm_autorun"):
            out.warnings.append("FireStorm also starts with Windows and re-applies its own profile: the later one wins. "
                                "Keep one owner for the logon state")
        if (r.get("state") or {}).get("tripped"):
            out.warnings.append(f"logon apply is off: {r['state']['tripped']['reason']}")
        if r.get("problem"):
            out.warnings.append(f"{r['problem']}: 'gpuforge persist install {(r.get('state') or {}).get('preset') or '<preset>'} "
                                "--elevate' registers it again")
        return r
    if a.persist_cmd == "install":
        return persist.install(a.name)
    if a.persist_cmd == "run":
        r = persist.run()
        if not r["applied"]:
            out.warnings.append(f"preset not applied: {r['skipped']}")
        return r
    return persist.remove()


@command("events", "recent driver resets, bugchecks, unclean shutdowns and WHEA errors (stability evidence)")
def c_events(a, out):
    from .util import win_events
    if a.hours <= 0:
        raise UsageError("events: --hours needs a positive number", "gpuforge events --hours 24")
    if a.limit is None:
        a.limit = EVENTS_FULL if a.full else EVENTS_BRIEF
    if a.limit <= 0:
        raise UsageError("events: --limit needs a positive number", "gpuforge events --hours 24 --limit 20")
    ev = win_events("LogName='System'; StartTime=(Get-Date).AddHours(-%d)" % a.hours,
                    "Where-Object { $_.ProviderName -match 'nvlddmkm|WHEA' -or ($_.ProviderName -eq 'Display' -and $_.Id -eq 4101) "
                    "-or ($_.ProviderName -eq 'Microsoft-Windows-Kernel-Power' -and $_.Id -eq 41) -or ($_.ProviderName -eq 'EventLog' -and $_.Id -eq 6008) "
                    "-or ($_.ProviderName -eq 'Microsoft-Windows-WER-SystemErrorReporting' -and $_.Id -eq 1001) "
                    "-or ($_.ProviderName -eq 'Application Popup' -and $_.Message -match 'nvlddmkm') } | "
                    "Select-Object -First %d @{n='TimeCreated';e={$_.TimeCreated.ToString('s')}},ProviderName,Id,LevelDisplayName,"
                    # nvlddmkm events carry no message text Windows can render: their detail is in the event's properties
                    "@{n='Message';e={$m = if ($_.Message) { $_.Message } else { ($_.Properties | Where-Object { $_.Value -is [string] -and $_.Value.Trim() } | "
                    "ForEach-Object { $_.Value }) -join ' ' }; $m = \"$m\" -replace '\\s+',' '; $m.Substring(0,[Math]::Min(200,$m.Length))}}"
                    % (a.limit + 1), timeout=120)
    more = len(ev) > a.limit
    ev = ev[: a.limit]
    if not a.full:   # the brief listing keeps each message's head; --full keeps up to 200 characters
        ev = [{**e, "Message": _cut(e.get("Message"), EVENTS_BRIEF_MESSAGE)} if isinstance(e, dict) else e for e in ev]
    if ev:
        out.warnings.append(f"{len(ev)}{'+' if more else ''} driver reset / crash / WHEA events in the last {a.hours} h (newest first)")
    r = {"hours": a.hours, "events": ev, "truncated": more}
    if more:
        r["next"] = f"gpuforge events --hours {a.hours} --limit {a.limit * 2}" + ("" if a.full else " --full")
    return r


EVENTS_BRIEF, EVENTS_FULL, EVENTS_BRIEF_MESSAGE = 20, 50, 120


def _cut(text, n):
    text = "" if text is None else str(text)
    return text if len(text) <= n else text[: n - 3] + "..."


@command("unlock", "tensor unlock via the pinned Ada UEFI port: setup, build, check, install, trial, status")
def c_unlock(a, out):
    from . import unlock
    cmd = a.unlock_cmd
    if cmd == "setup":
        return {**unlock.setup_zig(), "fetch": unlock.fetch()}
    if cmd == "fetch":
        return unlock.fetch()
    if cmd == "build":
        return unlock.build()
    extra = []
    if getattr(a, "dry_run", False):
        extra.append("-DryRun")
    if cmd == "install":
        extra += ["-Mode", a.mode]
        if a.drive:
            extra += ["-Drive", a.drive]
        if a.target_volume:
            extra += ["-TargetVolume", a.target_volume]
        extra.append("-AcceptExperimental")
        if a.no_enable:
            extra.append("-NoEnable")
    r = unlock.core(cmd, extra, confirm=getattr(a, "confirm", False))
    for c in r.get("failed") or []:
        out.errors.append({"message": f"{c.get('name')}: {c.get('detail')}", "fix": unlock.FIXES.get(c.get("name"), "see docs/UNLOCK.md")})
    for c in r.get("warned") or []:
        out.warnings.append(f"{c.get('name')}: {c.get('detail')}")
    if r["exit"] and not out.errors:
        out.errors.append({"message": f"installer '{cmd}' exited {r['exit']}", "fix": "read %ProgramData%\\GPU-Unlock\\installer.log"})
    if cmd == "status" and (r.get("result") or {}).get("firmwareSkipped"):
        st = r["result"]
        out.warnings.append(f"at the last start the firmware started '{st.get('skippedTo')}' instead of the boot program, so the card "
                            f"is not unlocked: in the BIOS boot settings put '{st.get('entryName')}' first (this board ignores "
                            "the boot order set from Windows)")
    if cmd in ("install", "trial", "enable"):
        out.gaps.append("the unlock only takes effect after a reboot; run 'gpuforge unlock status' and 'gpuforge bench' after it")
    return r


@command("setup", "optional parts: CUDA PyTorch for bench/tune and the verified unlock build (no boot changes)")
def c_setup(a, out):
    from . import setup
    st = setup.status()
    feat = {f["feature"]: f for f in st["features"]}
    want = [k for k, on in (("torch", a.torch or (a.all and not feat["torch"]["ready"])),
                            ("unlock", a.unlock or (a.all and feat["unlock"]["applicable"] and not feat["unlock"]["ready"]))) if on]
    if a.dry_run:
        return {"would": want, **st}
    done = {}
    for k in want:
        try:
            done[k] = setup.install_torch(force=a.force) if k == "torch" else setup.prepare_unlock()
        except ForgeError as e:  # one part failing must not hide the other
            out.errors.append({"message": f"{k}: {e}", "fix": e.fix})
    if want:
        st = setup.status()
    for f in st["features"]:
        if f["applicable"] and not f["ready"] and f.get("get"):
            out.gaps.append(f"{f['feature']}: {f['detail']}. Get it with: {f['get']}")
    return {"done": done, **st}


@command("verify", "every offline check of the forge itself; ends with failures[] (check, file, cause)")
def c_verify(a, out):
    from . import verify
    r = verify.run(quick=a.quick)
    for f in r["failures"]:
        out.errors.append({"message": f"{f['check']}: {f['file']}: {f['cause']}", "fix": "fix the named file, then run 'gpuforge verify' again"})
    out.gaps.extend(f"not run: {s}" for s in r["skipped"])
    out.gaps.append("offline checks only: hardware is 'gpuforge doctor' and 'gpuforge bench --quick'")
    return r


@command("results", "list saved bench/tune results")
def c_results(a, out):
    from .util import sub
    files = sorted(sub("results").glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[: a.limit]
    return {"results": [{"file": str(f), "bytes": f.stat().st_size} for f in files]}


# --- parser ---------------------------------------------------------------------

def build_parser():
    p = Parser(prog="gpuforge", description="GPU-Forge: NVIDIA tensor unlock, measured tuning and presets.",
               epilog="Global options, accepted anywhere on the line: --json (output is always one JSON object; "
                      "accepted for agents), --pretty (indented JSON), --elevate (run this one command elevated: "
                      "one UAC prompt). Exit codes: 0 ok, 1 failure, 2 usage, 3 environment. "
                      "Start with: gpuforge doctor, then gpuforge plan \"<request>\".")
    p.add_argument("--version", "-V", action="version", version=f"gpuforge {__version__}")
    s = p.add_subparsers(dest="cmd", required=True, parser_class=Parser)
    for name in ("version", "doctor"):
        s.add_parser(name, help=COMMANDS[name][1])
    sp = s.add_parser("capabilities", help=COMMANDS["capabilities"][1])
    sp.add_argument("--full", action="store_true", help="every argument and option of every command and subcommand")
    sp = s.add_parser("verify", help=COMMANDS["verify"][1])
    sp.add_argument("--quick", action="store_true", help="data, pins, versions and documented commands only (no test suite)")
    sp = s.add_parser("plan", help=COMMANDS["plan"][1])
    sp.add_argument("request", nargs="+")
    sp = s.add_parser("facts", help=COMMANDS["facts"][1])
    sp.add_argument("--grep")
    sp.add_argument("--topic", choices=["unlock", "oc", "upstream"])
    sp.add_argument("--full", action="store_true", help="include each fact's source")
    sp = s.add_parser("card", help=COMMANDS["card"][1])
    sp.add_argument("--pci", help="vendor:device, e.g. 10de:2702 (default: the installed card)")

    sp = s.add_parser("oc", help=COMMANDS["oc"][1])
    o = sp.add_subparsers(dest="oc_cmd", required=True, parser_class=Parser)
    o.add_parser("status")
    x = o.add_parser("set")
    x.add_argument("--core", type=int, help="core offset MHz")
    mem = x.add_mutually_exclusive_group()
    mem.add_argument("--mem", type=int, help="memory offset in NVML/Afterburner units")
    mem.add_argument("--mem-firestorm", type=int, help="memory offset in FireStorm units (= NVML/2)")
    x.add_argument("--power", type=float, help="power limit W")
    x = o.add_parser("lock")
    x.add_argument("--max", type=int, required=True)
    x.add_argument("--min", type=int, default=210)
    o.add_parser("reset")

    sp = s.add_parser("bench", help=COMMANDS["bench"][1])
    sp.add_argument("--quick", action="store_true")
    sp.add_argument("--only", help="fp16,bf16,tf32,fp32,membw,errors")
    sp.add_argument("--label")
    sp.add_argument("--no-lock", action="store_true", help="run even if another run holds the machine's GPU lock")

    sp = s.add_parser("tune", help=COMMANDS["tune"][1])
    sp.add_argument("--phases", default="mem,core,uv")
    sp.add_argument("--label", default="sweep")
    sp.add_argument("--power", type=float, help="power limit during the sweep (default: card max)")
    sp.add_argument("--mem-max", type=int, help="memory ramp ceiling in NVML units (default 3000, and 1000 below any recorded failure)")
    sp.add_argument("--core-max", type=int, help="core ramp ceiling in MHz (default 300, and 30 below any recorded failure)")
    sp.add_argument("--wait-idle", type=float, default=1, help="minutes to wait for the GPU to be idle before starting (default 1)")
    sp.add_argument("--core-steps", help="comma list of core offsets to try, e.g. 150,180,210,240")
    sp.add_argument("--quick", action="store_true", help="every other ramp step with short checks (~5 min): for iterating; "
                                                         "failures are recorded, picks are not preset evidence")
    sp.add_argument("--budget", type=float, metavar="MINUTES", help="stop starting new steps after this many minutes and say what was not run")
    sp.add_argument("--no-lock", action="store_true", help="run even if another run holds the machine's GPU lock")

    sp = s.add_parser("preset", help=COMMANDS["preset"][1])
    o = sp.add_subparsers(dest="preset_cmd", required=True, parser_class=Parser)
    x = o.add_parser("list")
    x.add_argument("--all", action="store_true")
    x = o.add_parser("show")
    x.add_argument("name")
    x = o.add_parser("apply")
    x.add_argument("name")
    x.add_argument("--dry-run", action="store_true")
    x = o.add_parser("validate")
    x.add_argument("name")
    x.add_argument("--minutes", type=float, default=3, help="soak length (default 3)")
    x.add_argument("--no-lock", action="store_true", help="run even if another run holds the machine's GPU lock")
    x = o.add_parser("from-tune")
    x.add_argument("--publish", action="store_true", help="write into src/gpuforge/presets (maintainer) instead of .gpuforge/presets")
    x = o.add_parser("firestorm")
    x.add_argument("--slot", action="append", required=True, help="N=preset, N in 1..3")
    x.add_argument("--dry-run", action="store_true")

    sp = s.add_parser("persist", help=COMMANDS["persist"][1])
    o = sp.add_subparsers(dest="persist_cmd", required=True, parser_class=Parser)
    o.add_parser("status")
    x = o.add_parser("install")
    x.add_argument("name")
    o.add_parser("run")
    o.add_parser("remove")

    sp = s.add_parser("events", help=COMMANDS["events"][1])
    sp.add_argument("--hours", type=int, default=24)
    sp.add_argument("--limit", type=int, help=f"newest events to return (default {EVENTS_BRIEF}, {EVENTS_FULL} with --full)")
    sp.add_argument("--full", action="store_true", help=f"up to {EVENTS_FULL} events with up to 200 characters of message each")

    sp = s.add_parser("unlock", help=COMMANDS["unlock"][1])
    o = sp.add_subparsers(dest="unlock_cmd", required=True, parser_class=Parser)
    for name in ("setup", "fetch", "build", "status", "logs", "candidates"):
        o.add_parser(name)
    o.add_parser("check")
    x = o.add_parser("install")
    x.add_argument("--mode", choices=["usb", "partition"], default="usb")
    x.add_argument("--drive", help="USB drive letter, e.g. E:")
    x.add_argument("--target-volume", help="NTFS volume letter to shrink (partition mode)")
    x.add_argument("--no-enable", action="store_true")
    for name in ("trial", "enable", "disable", "reenroll", "uninstall"):
        o.add_parser(name)
    for name, sub_p in o.choices.items():
        if name in ("install", "trial", "enable", "disable", "reenroll", "uninstall"):
            sub_p.add_argument("--confirm", action="store_true", help="required: this changes boot configuration")
            sub_p.add_argument("--dry-run", action="store_true")

    sp = s.add_parser("setup", help=COMMANDS["setup"][1])
    sp.add_argument("--torch", action="store_true", help="private environment with CUDA PyTorch (large download)")
    sp.add_argument("--unlock", action="store_true", help="pinned Zig + upstream, rebuilt and hash-checked EFI")
    sp.add_argument("--all", action="store_true", help="every part this PC can use and does not have yet")
    sp.add_argument("--force", action="store_true", help="reinstall PyTorch even if the environment works")
    sp.add_argument("--dry-run", action="store_true")
    sp = s.add_parser("results", help=COMMANDS["results"][1])
    sp.add_argument("--limit", type=int, default=20)
    return p


class Out:
    def __init__(self):
        self.warnings, self.gaps, self.errors = [], [], []


def _psq(s) -> str:
    """A PowerShell single-quoted literal. PowerShell treats the typographic quotes as quotes too."""
    s = str(s)
    for ch in "'\u2018\u2019\u201a\u201b":
        s = s.replace(ch, ch * 2)
    return "'" + s + "'"


def _relay_code(text: str, child_rc: int) -> int:
    """Exit code for a relayed document: 0 when it says ok, else the child's code (never 0)."""
    try:
        ok = bool(json.loads(text).get("ok"))
    except (ValueError, AttributeError):
        ok = False
    return 0 if ok else (child_rc or 1)


def _elevated_script(argv, pretty, tmp, environ) -> str:
    """The PowerShell the elevated process runs. It gets this session's GPUFORGE_* settings and lock
    folder spelled out: an elevated process is not guaranteed the caller's environment, and a
    GPUFORGE_TORCH_PYTHON that only this terminal has must not turn into 'no torch' after the prompt."""
    import base64
    import re
    from .util import forge_root
    q = _psq
    src = forge_root() / "src"
    env = {k: v for k, v in environ.items()
           if (k.upper().startswith("GPUFORGE_") or k.upper() == "UABS_LOCK_DIR") and v and re.fullmatch(r"\w+", k)}
    env["GPUFORGE_ROOT"] = str(forge_root())
    env["PYTHONPATH"] = str(src) if src.exists() else ""
    # The arguments travel as base64 JSON: no shell quoting rule can drop or change one, and unlike a
    # file they cannot be swapped between the UAC prompt and the elevated start.
    packed = base64.b64encode(json.dumps([str(x) for x in argv]).encode("utf-8")).decode()
    return ("Remove-Item Env:GPUFORGE_HOME -ErrorAction SilentlyContinue; "
            + "".join(f"$env:{k}={q(v)}; " for k, v in sorted(env.items()))
            + f"& {q(sys.executable)} -m gpuforge --argv-b64 {packed} --out-file {q(tmp)}" + (" --pretty" if pretty else ""))


def _elevated(argv, pretty):
    """Run the same command in an elevated process (one UAC prompt) and relay its JSON document."""
    import base64
    import os
    import subprocess
    import tempfile
    fd, tmp = tempfile.mkstemp(prefix="gpuforge-", suffix=".json")
    os.close(fd)
    ps = _elevated_script(argv, pretty, tmp, os.environ)
    enc = base64.b64encode(ps.encode("utf-16-le")).decode()
    outer = ("try { $p = Start-Process powershell -Verb RunAs -Wait -PassThru -WindowStyle Hidden -ArgumentList "
             f"'-NoProfile','-ExecutionPolicy','Bypass','-EncodedCommand','{enc}'; exit $p.ExitCode }} catch {{ exit 1223 }}")
    from .util import ps_env
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", outer], capture_output=True, text=True, env=ps_env())
    try:
        with open(tmp, encoding="utf-8") as f:
            text = f.read()
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    if not text.strip():
        raise ForgeError("the elevated run produced no result" + (" (UAC prompt declined)" if r.returncode == 1223 else ""),
                         "accept the UAC prompt, or run the command from an elevated terminal", 3)
    sys.stdout.write(text if text.endswith("\n") else text + "\n")
    return _relay_code(text, r.returncode)


def main(argv=None):
    argv = [x for x in (sys.argv[1:] if argv is None else argv) if x != "--json"]  # output is always JSON: accept the --json agents pass to every forge
    if "--argv-b64" in argv:  # internal: how the elevated child receives its arguments
        import base64
        i = argv.index("--argv-b64")
        argv = argv[:i] + [str(x) for x in json.loads(base64.b64decode(argv[i + 1]))] + argv[i + 2:]
    pretty = "--pretty" in argv
    argv = [x for x in argv if x != "--pretty"]
    out_file = None
    if "--out-file" in argv:  # internal: the elevated child writes its document here
        i = argv.index("--out-file")
        out_file, argv = argv[i + 1], argv[:i] + argv[i + 2:]
    if "--elevate" in argv:
        argv = [x for x in argv if x != "--elevate"]
        from .util import is_admin, is_windows
        if is_windows() and not is_admin():
            try:
                return _elevated(argv, pretty)
            except ForgeError as e:
                sys.stdout.write(json.dumps({"ok": False, "command": argv[0] if argv else "", "version": __version__, "data": None,
                                             "errors": [{"message": str(e), "fix": e.fix}], "warnings": [], "gaps": []}) + "\n")
                return e.code
    out = Out()
    name = argv[0] if argv else ""
    code, data, usage = 0, None, None
    try:
        a = build_parser().parse_args(argv)
        name = a.cmd
        data = COMMANDS[a.cmd][0](a, out)
        if out.errors:
            code = 1
    except UsageError as e:   # exit 2: the envelope also says, at the top, what was wrong and what to run next
        usage = {"error": str(e), "fix": e.fix, "next": _usage_next(e, argv)}
        out.errors.append({"message": str(e), "fix": e.fix, "next": usage["next"]})
        code = e.code
    except ForgeError as e:
        out.errors.append({"message": str(e), "fix": e.fix})
        code = e.code
    except SystemExit as e:  # --help
        return e.code if isinstance(e.code, int) else 0
    except Exception as e:  # last resort: still one JSON object
        out.errors.append({"message": f"{type(e).__name__}: {e}", "fix": "report this with the log in .gpuforge/logs",
                           "trace": __import__("traceback").format_exc()[-1500:]})
        code = 1
    if code in (1, 3):  # what failed and how it was called, for whoever reads the log next (usage errors are not news)
        log("cli.failed", argv=argv, code=code, errors=[e.get("message") for e in out.errors][:5],
            trace=next((e["trace"] for e in out.errors if e.get("trace")), None))
    doc = {"ok": code == 0, "command": name, "version": __version__, "data": data,
           "errors": out.errors, "warnings": out.warnings, "gaps": out.gaps, **(usage or {})}
    text = json.dumps(doc, indent=1 if pretty else None, default=str) + "\n"
    if out_file:
        with open(out_file, "w", encoding="utf-8") as f:
            f.write(text)
    sys.stdout.write(text)
    return code
