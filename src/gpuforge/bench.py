"""Run bench_worker.py under a Python that has CUDA torch (the forge itself needs no torch)."""
from __future__ import annotations

import functools
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .util import PKG, ForgeError, log, sub

WORKER = PKG / "bench_worker.py"
_PROBE = "import torch,sys;sys.exit(0 if torch.cuda.is_available() else 1)"
# Which torch a Python has, without importing it (importing torch costs seconds, this costs ~50 ms).
_SIGNATURE = ("import importlib.util as u,json,os\n"
              "s=u.find_spec('torch')\n"
              "v=os.path.join(os.path.dirname(s.origin),'version.py') if s and s.origin else None\n"
              "print(json.dumps([s.origin,os.path.getmtime(v),os.path.getsize(v)] if v and os.path.exists(v) else None))")


def _probe_cuda(py) -> bool:
    """The real answer: import torch under that Python and ask it for a CUDA device."""
    try:
        return subprocess.run([str(py), "-I", "-c", _PROBE], capture_output=True, timeout=120).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _signature(py):
    try:
        r = subprocess.run([str(py), "-I", "-c", _SIGNATURE], capture_output=True, text=True, timeout=60)
        return json.loads(r.stdout.strip().splitlines()[-1]) if r.returncode == 0 and r.stdout.strip() else None
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return None


def _driver():
    try:
        from .nvml import Nvml
        return Nvml().identity()["driver"]
    except Exception:
        return None


def _cache_path() -> Path:
    from .util import home
    return home() / "cache" / "torch-probe.json"


def _cache() -> dict:
    try:
        with open(_cache_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _remember(**kw):
    from .util import write_json
    try:
        write_json(_cache_path(), {**_cache(), **kw})
    except OSError:
        pass


def _has_torch(py) -> bool:
    """True when that Python has torch with a working CUDA device. A yes is remembered for the same
    torch files and the same driver, so only the first call (and the one after a torch or driver
    change) pays for importing torch; a no is always asked again."""
    sig = _signature(py)
    if sig is None:
        return False
    key = [str(py), sig, _driver()]
    if _cache().get("cuda_ok") == key:
        return True
    ok = _probe_cuda(py)
    if ok:
        _remember(cuda_ok=key)
    return ok


def forge_torch_python() -> Path:
    """The private PyTorch environment that 'gpuforge setup --torch' creates."""
    from .util import home, is_windows
    return home() / "torch" / ("Scripts/python.exe" if is_windows() else "bin/python")


NO_TORCH_FIX = ("run 'gpuforge setup --torch' (downloads CUDA PyTorch), or set GPUFORGE_TORCH_PYTHON to a python.exe "
                "that has torch+CUDA (ComfyUI's python_embeded works)")


@functools.lru_cache(maxsize=1)
def find_torch_python():
    """GPUFORGE_TORCH_PYTHON, the forge's own PyTorch environment, this interpreter, then comfy-forge's
    stack python (cached per process)."""
    cands = []
    if os.environ.get("GPUFORGE_TORCH_PYTHON"):
        cands.append(("env", os.environ["GPUFORGE_TORCH_PYTHON"]))
    own = forge_torch_python()
    if own.exists():
        cands.append(("forge", str(own)))
    cands.append(("self", sys.executable))
    for src, py in cands:
        if _has_torch(py):
            return {"python": py, "source": src}
    # comfy-forge is asked last and its answer is remembered: starting it costs half a second
    known = _cache().get("comfy_python")
    if known and Path(known).exists() and _has_torch(known):
        return {"python": known, "source": "comfy-forge"}
    cf = shutil.which("comfy-forge")
    if cf:
        try:
            r = subprocess.run(["cmd", "/c", "comfy-forge", "python"] if os.name == "nt" else [cf, "python"],
                               capture_output=True, text=True, timeout=120)
            line = (r.stdout.strip().splitlines() or [""])[-1].strip()
            if line and Path(line).exists() and _has_torch(line):
                _remember(comfy_python=line)
                return {"python": line, "source": "comfy-forge"}
        except (OSError, subprocess.TimeoutExpired):
            pass
    return None


def run(args: list[str], label="", out: Path | None = None, timeout=1800):
    tp = find_torch_python()
    if not tp:
        raise ForgeError("no Python with CUDA torch found", NO_TORCH_FIX, 3)
    out = out or (sub("results") / f"bench-{time.strftime('%Y%m%d-%H%M%S')}.json")
    out.parent.mkdir(parents=True, exist_ok=True)  # tune writes into results/steps/
    out.unlink(missing_ok=True)  # never read a stale file from an earlier run
    cmd = [tp["python"], "-I", str(WORKER), "--json", str(out), "--label", label, *args]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise ForgeError(f"the benchmark did not finish in {timeout} s",
                         "close other GPU programs and run it again, or use 'gpuforge bench --quick'") from e
    log("bench.run", args=args, rc=r.returncode, out=str(out))
    if not out.exists():
        raise ForgeError(f"benchmark produced no result (exit {r.returncode}): {(r.stderr or r.stdout).strip()[-400:]}",
                         "check 'gpuforge doctor' (torch-python), close other GPU programs and run it again")
    with open(out, encoding="utf-8") as f:
        data = json.load(f)
    data["_file"] = str(out)
    data["_exit"] = r.returncode
    data["_python"] = tp
    return data


def _wait(path: Path, proc, timeout: float) -> bool:
    """True when the flag file appears; False when the worker exits first or the time runs out."""
    end = time.time() + timeout
    while time.time() < end:
        if path.exists():
            return True
        if proc.poll() is not None:
            return path.exists()
        time.sleep(0.05)
    return False


def _lower(fn):
    try:
        fn()
    except Exception:  # NVML can refuse once right after a driver reset; the values must still come down
        time.sleep(0.5)
        fn()


def run_gated(args: list[str], label, out: Path, raise_fn, lower_fn, timeout=1200, ready_timeout=240):
    """Run the worker with tuned values live ONLY while its load is running.

    worker: start a light load -> '<out>.ready'        parent: raise_fn() -> '<out>.go'
    worker: pre-check, tests, result -> '<out>.done', keeps the load up
    parent: lower_fn() -> '<out>.release'              worker: stops
    lower_fn runs before the release on every exit path: worker crash, timeout, exception, Ctrl+C.
    The worker runs in its own process group and console, so Ctrl+C or a closed terminal reaches the
    parent first; if the parent dies, the worker puts the card back to stock itself (--parent).
    A worker that dies or writes no result is returned as {"worker": {"error": ...}}, not raised;
    "infra": True marks a worker that never got as far as testing.
    """
    tp = find_torch_python()
    if not tp:
        raise ForgeError("no Python with CUDA torch found", NO_TORCH_FIX, 3)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)
    gate = str(out.with_suffix(""))
    flag = {k: Path(f"{gate}.{k}") for k in ("ready", "go", "done", "release")}
    for f in flag.values():
        f.unlink(missing_ok=True)
    errlog = Path(gate + ".stderr.txt")
    cmd = [tp["python"], "-I", str(WORKER), "--json", str(out), "--label", label, "--gate", gate,
           "--parent", str(os.getpid()), *args]
    own = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW} if os.name == "nt"
           else {"start_new_session": True})
    stage = "start"
    with open(errlog, "w", encoding="utf-8") as ef:
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=ef, **own)
        try:
            if _wait(flag["ready"], p, ready_timeout):
                stage = "raise"
                raise_fn()
                flag["go"].touch()
                stage = "test"
                if _wait(flag["done"], p, timeout):
                    stage = "done"
        finally:
            try:
                _lower(lower_fn)
            finally:  # even if the values would not come down, the worker must not be left running
                flag["release"].touch()
                try:
                    p.wait(30)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait(10)
    for f in flag.values():
        f.unlink(missing_ok=True)
    log("bench.run_gated", args=args, rc=p.returncode, stage=stage, out=str(out))
    data = None
    if out.exists():
        try:
            with open(out, encoding="utf-8") as f:
                data = json.load(f)
        except ValueError:
            data = None
    why = None
    if stage != "done":
        tail = errlog.read_text(encoding="utf-8", errors="replace").strip()[-300:] if errlog.exists() else ""
        why = {"error": f"worker stopped at stage '{stage}' (exit {p.returncode}){': ' + tail if tail else ''}",
               "stage": stage, "infra": stage == "start"}
    if data is None:
        data = {"worker": why or {"error": "worker finished without a readable result", "stage": stage, "infra": True}}
    elif why:
        data.setdefault("worker", why)
    if errlog.exists() and not errlog.stat().st_size:
        errlog.unlink()
    data["_file"], data["_exit"], data["_python"] = str(out), p.returncode, tp
    return data


def unstable(res: dict) -> bool:
    """True when a run saw a CUDA error (driver reset), a worker failure or any bit mismatch."""
    for v in res.values():
        if isinstance(v, dict) and (v.get("error") or v.get("gemm_mismatch") or v.get("mem_mismatch")):
            return True
    return False
