"""Hardware check of the tuner's dead-man's switch. Run elevated: python tools/deadman-check.py <out.json>

Starts a real `gpuforge tune` memory ramp limited to +500 NVML (a value every card passes), waits until
that offset is live under load, then kills the tuner process the hard way. The worker must notice,
write stock clocks itself and exit. Uses a throwaway GPUFORGE_HOME, so nothing is recorded against
the card, and puts the offsets it found back at the end.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from gpuforge import tune  # noqa: E402
from gpuforge.nvml import CLOCK_GRAPHICS, CLOCK_MEM, Nvml  # noqa: E402
from gpuforge.util import is_admin  # noqa: E402

TEST_MEM = 500


def offsets(n):
    return n.offset(CLOCK_GRAPHICS).get("offset"), n.offset(CLOCK_MEM).get("offset")


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("deadman.json")
    res = {"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "admin": is_admin(), "passed": False}
    n = before = None
    try:
        if not is_admin():
            raise SystemExit("run elevated")
        n = Nvml()
        before = offsets(n)
        res["offsets_before"] = before
        with tempfile.TemporaryDirectory(prefix="gpuforge-deadman-", ignore_cleanup_errors=True) as home:
            env = dict(os.environ, GPUFORGE_HOME=home, PYTHONPATH=str(ROOT / "src"), GPUFORGE_ROOT=str(ROOT))
            py = getattr(sys, "_base_executable", None) or sys.executable   # the real interpreter, not a venv launcher
            child = subprocess.Popen([py, "-m", "gpuforge", "tune", "--phases", "mem", "--mem-max", str(TEST_MEM), "--wait-idle", "2"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env, cwd=ROOT,
                                     creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            t0, seen = time.time(), None
            while time.time() - t0 < 240 and child.poll() is None:
                if offsets(n)[1] == TEST_MEM:
                    seen = time.time()
                    break
                time.sleep(0.05)
            res["raised_seen_after_s"] = round(seen - t0, 1) if seen else None
            if not seen:
                child.kill()
                raise RuntimeError(f"the +{TEST_MEM} step was never observed (tuner exit {child.poll()})")
            time.sleep(1.0)                      # well inside the test window
            subprocess.run(["taskkill", "/F", "/PID", str(child.pid)], capture_output=True)   # the tuner only, not its worker
            killed = time.time()
            back = None
            while time.time() - killed < 15:
                if offsets(n) == (0, 0):
                    back = time.time()
                    break
                time.sleep(0.02)
            res["stock_after_kill_s"] = round(back - killed, 2) if back else None
            res["offsets_after_kill"] = offsets(n)
            time.sleep(1.5)
            notes = list(Path(home).rglob("*.parent-gone.json"))
            res["worker_note"] = json.loads(notes[0].read_text(encoding="utf-8")) if notes else None
            os.environ["GPUFORGE_HOME"] = home
            j = tune.interrupted()
            res["journal_left"] = {"pending": (j or {}).get("pending")} if j else None
            info = tune.absorb_crash()
            res["absorbed"] = {"crashed": info.get("crashed"), "pending": info.get("pending")} if info else None
            res["limits_after"] = tune.known_limits(n.identity())
            os.environ.pop("GPUFORGE_HOME", None)
        res["passed"] = bool(back and res["worker_note"] and res["journal_left"] and res["absorbed"]
                             and res["absorbed"]["crashed"] is False and res["limits_after"]["mem_fail_nvml"] is None)
    except BaseException as e:  # always leave a result file
        res["error"] = f"{type(e).__name__}: {e}"
    finally:
        os.environ.pop("GPUFORGE_HOME", None)
        if n is not None and before is not None:  # whatever happened above, give back the offsets found
            try:
                n.apply(core=before[0], mem_nvml=before[1])
                res["offsets_restored"] = offsets(n)
            except Exception as e:
                res["restore_error"], res["passed"] = str(e), False
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    print(json.dumps(res, indent=1, default=str))
    return 0 if res["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
