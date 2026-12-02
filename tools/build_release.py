"""Build the release archive from a commit: python tools/build_release.py [ref]   (default: HEAD)

`git archive` applies .gitattributes, so development files marked export-ignore stay out and the
Windows scripts get their CRLF line endings. Writes dist/gpu-forge-v<version>.zip and
dist/SHA256SUMS, checks what is inside, and prints one JSON object.
"""
import hashlib
import json
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MUST_HAVE = ("START-HERE.bat", "Install.ps1", "Uninstall.ps1", "gpuforge.cmd", "README.md", "LICENSE", "THIRD-PARTY.md",
             "CHANGELOG.md", "VERSION", "pyproject.toml", "tools.lock.json", "src/gpuforge/cli.py",
             "src/gpuforge/bench_worker.py", "src/gpuforge/knowledge/facts.json", "skills/gpu-forge/SKILL.md",
             "docs/UNLOCK.md", "docs/TUNING.md", "tools/elevated-session.ps1", "tools/deadman-check.py", "tools/packaged-guard.ps1")
MUST_NOT = ("tests/", ".github/", "STATE.md", "PLAN.md", "VALIDATION.md", "WORKSPACE_OWNERSHIP.md", ".gpuforge/", ".venv/")


def git(*args):
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"git {' '.join(args)} failed: {r.stderr.strip()}")
    return r.stdout.strip()


def main():
    ref = sys.argv[1] if len(sys.argv) > 1 else "HEAD"
    commit = git("rev-parse", f"{ref}^{{commit}}")
    version = git("show", f"{commit}:VERSION").strip()
    name = f"gpu-forge-v{version}"
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    out = dist / f"{name}.zip"
    out.unlink(missing_ok=True)
    git("archive", "--format=zip", "-9", f"--prefix={name}/", "-o", str(out), commit)

    problems = []
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        for f in MUST_HAVE:
            if f"{name}/{f}" not in names:
                problems.append(f"missing: {f}")
        for f in MUST_NOT:
            if any(n.startswith(f"{name}/{f}") for n in names):
                problems.append(f"must not ship: {f}")
        for f in ("START-HERE.bat", "gpuforge.cmd", "Install.ps1"):
            data = z.read(f"{name}/{f}") if f"{name}/{f}" in names else b""
            if data.count(b"\n") != data.count(b"\r\n") or not data:
                problems.append(f"{f} is not CRLF throughout")
        if z.read(f"{name}/VERSION").decode().strip() != version:
            problems.append("VERSION inside the archive differs")
        files = sum(1 for n in names if not n.endswith("/"))
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    (dist / "SHA256SUMS").write_text(f"{digest}  {out.name}\n", encoding="utf-8", newline="\n")
    print(json.dumps({"ok": not problems, "version": version, "commit": commit, "archive": str(out), "bytes": out.stat().st_size,
                      "files": files, "sha256": digest, "problems": problems}, indent=1))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
