"""Windows server preflight. Healthy deployments never contact a package index."""
from importlib import metadata, util
from pathlib import Path
import subprocess
import sys
import tomllib

ROOT = Path(__file__).resolve().parents[1]


def requirements():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    return project["dependencies"] + project["optional-dependencies"]["shared"]


def missing(roots):
    try:
        from packaging.requirements import Requirement
    except ImportError:
        from pip._vendor.packaging.requirements import Requirement
    pending = [(line, "") for line in roots]
    visited, problems = set(), set()
    while pending:
        line, extra = pending.pop()
        req = Requirement(line)
        if req.marker and not req.marker.evaluate({"extra": extra}):
            continue
        try:
            dist = metadata.distribution(req.name)
        except metadata.PackageNotFoundError:
            problems.add(str(req).split(";")[0])
            continue
        if not req.specifier.contains(dist.version, prereleases=True):
            problems.add(str(req).split(";")[0])
        for requested in req.extras | {""}:
            key = (req.name.lower(), requested)
            if key not in visited:
                visited.add(key)
                pending.extend((child, requested) for child in dist.requires or ())
    return sorted(problems)


def run(*args):
    subprocess.run([sys.executable, "-m", *args], cwd=ROOT, check=True)


def check():
    print(f"OfferPath | Checking server dependencies with {sys.executable}", flush=True)
    if util.find_spec("pip") is None and util.find_spec("packaging") is None:
        run("ensurepip")
    roots = requirements()
    problems = missing(roots)
    if problems:
        print("OfferPath | Installing missing or incompatible dependencies:", ", ".join(problems), flush=True)
        if util.find_spec("pip") is None:
            run("ensurepip")
        run("pip", "--disable-pip-version-check", "--no-input", "install", *roots)
        # Recheck in a fresh interpreter so newly installed native modules are visible.
        run("tools.server_dependencies", "--verify")
    else:
        verify()


def verify():
    print("OfferPath | Checking shared workers and local OCR...", flush=True)
    import pika, uvicorn, mailcheck.web.gateway  # noqa: F401
    from mailcheck.screenshot_ai import _reader
    _reader()
    print("OfferPath | Server dependencies and OCR ready.", flush=True)


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--verify"]:
            remaining = missing(requirements())
            if remaining:
                raise RuntimeError("Still missing: " + ", ".join(remaining))
            verify()
        else:
            check()
    except Exception as exc:
        print(f"OfferPath | Dependency check failed ({type(exc).__name__}): {exc}", file=sys.stderr)
        print("Check the error above, Python permissions and network access, then rerun the launcher.", file=sys.stderr)
        sys.exit(1)
