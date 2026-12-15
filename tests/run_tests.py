"""Run the offline suite in parallel and report it in unittest's own format.

Each unit (one TestCase class; the installer tests one test each, since every one of them waits on
Windows PowerShell starts) runs in its own Python process with tests/ on sys.path, at most
min(CPUs, 8) at a time, slowest first. The parent prints every FAIL/ERROR block, then one
'Ran N tests in S s' line and OK / FAILED: the format gpuforge verify parses. Exit 0 only when every
unit passed.

    python tests/run_tests.py            all units in parallel
    python tests/run_tests.py --serial   one process, plain unittest (for debugging)
"""
import json
import os
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
SLOW = ("test_install",)   # split to single tests: each one starts Windows PowerShell several times
SEP1, SEP2 = "=" * 70, "-" * 70


def _ids(suite):
    for t in suite:
        if isinstance(t, unittest.TestSuite):
            yield from _ids(t)
        else:
            yield t


def units():
    """Test names to hand to the children: a class per unit, a single test for the slow modules."""
    sys.path.insert(0, str(HERE))
    out = []
    for t in _ids(unittest.defaultTestLoader.discover(str(HERE), pattern="test_*.py", top_level_dir=str(HERE))):
        tid = t.id()   # module.Class.test, or unittest.loader._FailedTest.<module> for a module that does not import
        mod, cls = tid.split(".")[0], ".".join(tid.split(".")[:2])
        name = tid if mod in SLOW else cls
        if tid.startswith("unittest.loader"):
            name = tid.split(".")[-1]   # report the import error under the module's name
        if name not in out:
            out.append(name)
    return sorted(out, key=lambda n: (n.split(".")[0] not in SLOW, n))


CHILD = r"""
import json, sys, time, unittest, io
sys.path.insert(0, sys.argv[1])
stream = io.StringIO()
t0 = time.perf_counter()
suite = unittest.defaultTestLoader.loadTestsFromNames(sys.argv[2:])
res = unittest.TextTestRunner(stream=stream, verbosity=0).run(suite)
rep = lambda pairs, kind: [[kind, str(t), tb] for t, tb in pairs]
print("\n@@RESULT@@" + json.dumps({"ran": res.testsRun, "skipped": len(res.skipped), "seconds": time.perf_counter() - t0,
      "problems": rep(res.failures, "FAIL") + rep(res.errors, "ERROR")
                  + rep([(t, "unexpected success") for t in res.unexpectedSuccesses], "FAIL")}))
"""


def run_unit(name):
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, "-c", CHILD, str(HERE), name], cwd=HERE, env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=1500, stdin=subprocess.DEVNULL)
    mark = r.stdout.rfind("@@RESULT@@")
    if mark < 0:
        tail = (r.stderr.strip() or r.stdout.strip())[-2000:]
        return {"ran": 0, "skipped": 0, "seconds": 0.0,
                "problems": [["ERROR", f"{name.split('.')[-1]} ({name})", f"the test process exited {r.returncode}:\n{tail}"]]}
    return json.loads(r.stdout[mark + len("@@RESULT@@"):].strip().splitlines()[0])


def main(argv):
    if "--serial" in argv:
        sys.path.insert(0, str(HERE))
        suite = unittest.defaultTestLoader.discover(str(HERE), pattern="test_*.py", top_level_dir=str(HERE))
        return 0 if unittest.TextTestRunner(verbosity=1).run(suite).wasSuccessful() else 1
    t0 = time.perf_counter()
    names = units()
    with ThreadPoolExecutor(max_workers=max(1, min(os.cpu_count() or 1, 8))) as pool:
        results = list(pool.map(run_unit, names))
    wall = time.perf_counter() - t0
    ran = sum(r["ran"] for r in results)
    skipped = sum(r["skipped"] for r in results)
    problems = [p for r in results for p in r["problems"]]
    for kind, desc, tb in problems:
        print(SEP1)
        print(f"{kind}: {desc}")
        print(SEP2)
        print(tb.rstrip("\n"))
        print()
    print(SEP2)
    print(f"Ran {ran} tests in {wall:.3f}s ({len(names)} units in parallel)")
    print()
    fails = sum(1 for p in problems if p[0] == "FAIL")
    errors = len(problems) - fails
    if problems:
        print("FAILED (" + ", ".join(x for x in (f"failures={fails}" if fails else "", f"errors={errors}" if errors else "") if x) + ")")
    else:
        print("OK" + (f" (skipped={skipped})" if skipped else ""))
    sys.stdout.flush()
    return 1 if problems or not ran else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
