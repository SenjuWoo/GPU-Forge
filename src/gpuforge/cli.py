"""gpuforge command line.

Every command prints one JSON object: {ok, command, version, data, errors[], warnings[], gaps[]}.
Exit codes: 0 ok, 1 failure, 2 usage, 3 environment (driver/tool/rights missing).
Add --pretty anywhere for indented output, --elevate to run one command elevated (one UAC prompt).
"""
from __future__ import annotations

import argparse
import json
import sys
import traceback

from . import __version__
from .util import ForgeError, UsageError, log


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise UsageError(message, "gpuforge --help")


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


@command("capabilities", "every command in this version (generated from the parser)")
def c_capabilities(a, out):
    p = build_parser()
    cmds = []
    for action in p._subparsers._group_actions:
        for name, sp in action.choices.items():
            subs = []
            for act in sp._actions:
                if isinstance(act, argparse._SubParsersAction):
                    subs = sorted(act.choices)
            cmds.append({"command": name, "help": COMMANDS.get(name, (None, ""))[1], "subcommands": subs,
                         "options": sorted(o for act in sp._actions for o in act.option_strings if o.startswith("--") and o != "--help")})
    return {"commands": cmds}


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
    return knowledge.plan(" ".join(a.request))


@command("facts", "verified facts with tier and source")
def c_facts(a, out):
    from . import knowledge
    return {"facts": knowledge.facts(a.grep, a.topic)}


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
    n = Nvml()
    if a.oc_cmd == "status":
        return n.status()
    require_admin(f"oc {a.oc_cmd}")
    if a.oc_cmd == "set":
        mem = a.mem if a.mem is not None else (a.mem_firestorm * 2 if a.mem_firestorm is not None else None)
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
    from . import tune
    r = tune.run(phases=tuple(a.phases.split(",")), label=a.label, power_w=a.power,
                 core_steps=[int(x) for x in a.core_steps.split(",")] if a.core_steps else None,
                 wait_idle_min=a.wait_idle, mem_max=a.mem_max, core_max=a.core_max)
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
        return presets.get(a.name)
    if a.preset_cmd == "apply":
        return presets.apply(a.name, dry=a.dry_run)
    if a.preset_cmd == "validate":
        from . import tune
        from .nvml import Nvml
        ident = Nvml().identity()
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
    from .util import powershell_list
    q = ("Get-WinEvent -FilterHashtable @{LogName='System'; StartTime=(Get-Date).AddHours(-%d)} -ErrorAction SilentlyContinue | "
         "Where-Object { $_.ProviderName -match 'nvlddmkm|WHEA' -or ($_.ProviderName -eq 'Display' -and $_.Id -eq 4101) "
         "-or ($_.ProviderName -eq 'Microsoft-Windows-Kernel-Power' -and $_.Id -eq 41) -or ($_.ProviderName -eq 'EventLog' -and $_.Id -eq 6008) "
         "-or ($_.ProviderName -eq 'Microsoft-Windows-WER-SystemErrorReporting' -and $_.Id -eq 1001) "
         "-or ($_.ProviderName -eq 'Application Popup' -and $_.Message -match 'nvlddmkm') } | "
         "Select-Object -First 50 TimeCreated,ProviderName,Id,LevelDisplayName,@{n='Message';e={$_.Message.Substring(0,[Math]::Min(200,$_.Message.Length))}}") % a.hours
    ev = powershell_list(q, timeout=120)
    if ev:
        out.warnings.append(f"{len(ev)} driver reset / crash / WHEA events in the last {a.hours} h")
    return {"hours": a.hours, "events": ev}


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


@command("results", "list saved bench/tune results")
def c_results(a, out):
    from .util import sub
    files = sorted(sub("results").glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[: a.limit]
    return {"results": [{"file": str(f), "bytes": f.stat().st_size} for f in files]}


# --- parser ---------------------------------------------------------------------

def build_parser():
    p = Parser(prog="gpuforge", description="GPU-Forge: NVIDIA tensor unlock, measured tuning and presets.")
    p.add_argument("--version", "-V", action="version", version=f"gpuforge {__version__}")
    s = p.add_subparsers(dest="cmd", required=True, parser_class=Parser)
    for name in ("version", "capabilities", "doctor"):
        s.add_parser(name, help=COMMANDS[name][1])
    sp = s.add_parser("plan", help=COMMANDS["plan"][1])
    sp.add_argument("request", nargs="+")
    sp = s.add_parser("facts", help=COMMANDS["facts"][1])
    sp.add_argument("--grep")
    sp.add_argument("--topic", choices=["unlock", "oc", "upstream"])
    sp = s.add_parser("card", help=COMMANDS["card"][1])
    sp.add_argument("--pci", help="vendor:device, e.g. 10de:2702 (default: the installed card)")

    sp = s.add_parser("oc", help=COMMANDS["oc"][1])
    o = sp.add_subparsers(dest="oc_cmd", required=True, parser_class=Parser)
    o.add_parser("status")
    x = o.add_parser("set")
    x.add_argument("--core", type=int, help="core offset MHz")
    x.add_argument("--mem", type=int, help="memory offset in NVML/Afterburner units")
    x.add_argument("--mem-firestorm", type=int, help="memory offset in FireStorm units (= NVML/2)")
    x.add_argument("--power", type=float, help="power limit W")
    x = o.add_parser("lock")
    x.add_argument("--max", type=int, required=True)
    x.add_argument("--min", type=int, default=210)
    o.add_parser("reset")

    sp = s.add_parser("bench", help=COMMANDS["bench"][1])
    sp.add_argument("--quick", action="store_true")
    sp.add_argument("--only", help="fp16,bf16,tf32,fp32,membw,errors")
    sp.add_argument("--label")

    sp = s.add_parser("tune", help=COMMANDS["tune"][1])
    sp.add_argument("--phases", default="mem,core,uv")
    sp.add_argument("--label", default="sweep")
    sp.add_argument("--power", type=float, help="power limit during the sweep (default: card max)")
    sp.add_argument("--mem-max", type=int, help="memory ramp ceiling in NVML units (default 3000, and 1000 below any recorded failure)")
    sp.add_argument("--core-max", type=int, help="core ramp ceiling in MHz (default 300, and 30 below any recorded failure)")
    sp.add_argument("--wait-idle", type=float, default=1, help="minutes to wait for the GPU to be idle before starting (default 1)")
    sp.add_argument("--core-steps", help="comma list of core offsets to try, e.g. 150,180,210,240")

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

    sp = s.add_parser("unlock", help=COMMANDS["unlock"][1])
    o = sp.add_subparsers(dest="unlock_cmd", required=True, parser_class=Parser)
    for name in ("setup", "fetch", "build", "status", "logs", "candidates"):
        o.add_parser(name)
    x = o.add_parser("check")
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


def _elevated(argv, pretty):
    """Run the same command in an elevated process (one UAC prompt) and relay its JSON document."""
    import base64
    import os
    import subprocess
    import tempfile
    from .util import forge_root
    fd, tmp = tempfile.mkstemp(prefix="gpuforge-", suffix=".json")
    os.close(fd)
    q = _psq
    src = forge_root() / "src"
    # The arguments travel as base64 JSON: no shell quoting rule can drop or change one, and unlike a
    # file they cannot be swapped between the UAC prompt and the elevated start.
    packed = base64.b64encode(json.dumps([str(x) for x in argv]).encode("utf-8")).decode()
    ps = (f"$env:GPUFORGE_ROOT={q(forge_root())}; $env:GPUFORGE_HOME={q(os.environ.get('GPUFORGE_HOME', ''))}; "
          f"if (-not $env:GPUFORGE_HOME) {{ Remove-Item Env:GPUFORGE_HOME }}; "
          f"$env:PYTHONPATH={q(src) if src.exists() else q('')}; "
          f"& {q(sys.executable)} -m gpuforge --argv-b64 {packed} --out-file {q(tmp)}" + (" --pretty" if pretty else ""))
    enc = base64.b64encode(ps.encode("utf-16-le")).decode()
    outer = ("try { $p = Start-Process powershell -Verb RunAs -Wait -PassThru -WindowStyle Hidden -ArgumentList "
             f"'-NoProfile','-ExecutionPolicy','Bypass','-EncodedCommand','{enc}'; exit $p.ExitCode }} catch {{ exit 1223 }}")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", outer], capture_output=True, text=True)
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
    argv = list(sys.argv[1:] if argv is None else argv)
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
    code, data = 0, None
    try:
        a = build_parser().parse_args(argv)
        name = a.cmd
        data = COMMANDS[a.cmd][0](a, out)
        if out.errors:
            code = 1
    except ForgeError as e:
        out.errors.append({"message": str(e), "fix": e.fix})
        code = e.code
    except SystemExit as e:  # --help
        return e.code if isinstance(e.code, int) else 0
    except Exception as e:  # last resort: still one JSON object
        out.errors.append({"message": f"{type(e).__name__}: {e}", "fix": "report this with the log in .gpuforge/logs",
                           "trace": traceback.format_exc()[-1500:]})
        code = 1
    doc = {"ok": code == 0, "command": name, "version": __version__, "data": data,
           "errors": out.errors, "warnings": out.warnings, "gaps": out.gaps}
    text = json.dumps(doc, indent=1 if pretty else None, default=str) + "\n"
    if out_file:
        with open(out_file, "w", encoding="utf-8") as f:
            f.write(text)
    sys.stdout.write(text)
    return code
