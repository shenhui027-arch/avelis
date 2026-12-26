"""Audit both uv locks and verify the exact SQLGlot and Pillow sources."""

import json
import re
import subprocess
import tempfile
import tomllib
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORK = "https://github.com/shenhui027-arch/sqlglot"
REV = "1354500b720e7fde725ee8ab48c095530765daf4"
# setuptools-scm derives the fork version from the shared release tag and commit distance.
FORK_VERSION = "30.41.1.dev41"
BASE = "b967a18dfc29786c331e213fef24ef124690e51a"
UPSTREAM_REV = "d6aef3ee92b5dd4faf7e6f68ab02812c483a284b"
UPSTREAM = "https://github.com/tobymao/sqlglot"
VERSION = "30.41.0"
# GHSA-rr9w-vmjp-9cg9: remove the temporary source pin when the fixed release is on PyPI.
PILLOW = "https://github.com/python-pillow/Pillow"
PILLOW_REV = "bdb90fd209a0e2cbbb82f55c7d2edcd22a68ccdc"
PILLOW_FIX = "f1d7ae17507a9131ee5f7599dd045a6ef4d40e08"
PILLOW_MATH_BLOB = "8e8182a9dcef62213fe3099abde6f7edea072e40"
PILLOW_PIN = "pillow==13.1.0.dev0"
BACKEND_LOCK = ROOT / "backend/uv.lock"
UVX = ["uvx", "--python", "3.12"]


def pins(path: Path) -> list[str]:
    """Include every platform, extra and dev dependency, without executing package builds."""
    packages = tomllib.loads(path.read_text(encoding="utf-8"))["package"]
    result = []
    reviewed = set()
    for package in packages:
        name, source = package["name"], package["source"]
        if (name, source) in (("avelis", {"editable": "."}), ("avelis-dev", {"virtual": "."})):
            continue
        if path == BACKEND_LOCK and name == "pillow":
            if (
                f"pillow=={package['version']}" != PILLOW_PIN
                or source != {"git": f"{PILLOW}?rev={PILLOW_REV}#{PILLOW_REV}"}
                or name in reviewed
            ):
                raise ValueError(f"Unreviewed Pillow source in {path}")
            reviewed.add(name)
            result.append(PILLOW_PIN)
        elif name == "sqlglot":
            if package["version"] != FORK_VERSION or source != {"git": f"{FORK}?rev={REV}#{REV}"} or name in reviewed:
                raise ValueError(f"Unreviewed SQLGlot source in {path}")
            # Only the upstream release is on PyPI. audit_fork separately checks the exact source.
            reviewed.add(name)
            result.append(f"sqlglot=={VERSION}")
        elif source == {"registry": "https://pypi.org/simple"}:
            result.append(f"{name}=={package['version']}")
        else:
            raise ValueError(f"Unreviewed dependency source for {name} in {path}")
    required = {"sqlglot", "pillow"} if path == BACKEND_LOCK else {"sqlglot"}
    if reviewed != required:
        raise ValueError(f"Unexpected dependency inventory in {path}")
    return result


def audit_lock(path: Path, tmp: Path) -> None:
    # PyPI does not index the unreleased commit. OSV accepts the exact version
    # and evaluates advisory ranges. Keep registry dependencies on the PyPI service.
    groups: dict[str, list[str]] = {}
    for pin in pins(path):
        service = "osv" if path == BACKEND_LOCK and pin == PILLOW_PIN else "pypi"
        groups.setdefault(service, []).append(pin)
    for service, expected in groups.items():
        audit_pins(path, tmp, expected, service)


def _vcs_package(pin: str, url: str, commit: str) -> str:
    name, version = pin.split("==")
    return (
        f'\n[[packages]]\nname = "{name}"\nversion = "{version}"\n'
        f'vcs = {{ type = "git", url = "{url}", commit-id = "{commit}" }}\n'
    )


def audit_manifest(path: Path, service: str) -> str:
    """Export a complete, offline pylock inventory for each advisory service."""
    if service == "osv" and path == BACKEND_LOCK:
        return 'lock-version = "1.0"\ncreated-by = "avelis"\n' + _vcs_package(PILLOW_PIN, PILLOW, PILLOW_REV)
    if service != "pypi":
        raise ValueError(f"Unexpected advisory service for {path}: {service}")
    cmd = ["uv", "export", "--offline", "--frozen", "--format", "pylock.toml", "--no-emit-project"]
    cmd.extend(["--all-groups", "--all-extras", "--no-emit-package", "sqlglot"])
    if path == BACKEND_LOCK:
        cmd.extend(["--no-emit-package", "pillow"])
    manifest = subprocess.check_output(cmd, cwd=path.parent, encoding="utf-8")
    # Both locks use the same fork. audit_fork verifies the release, merge and installed source.
    return manifest + _vcs_package(f"sqlglot=={VERSION}", UPSTREAM, BASE)


def audit_pins(path: Path, tmp: Path, expected: list[str], service: str) -> None:
    with tempfile.TemporaryDirectory(dir=tmp) as directory:
        (Path(directory) / "pylock.toml").write_text(audit_manifest(path, service), encoding="utf-8")
        cmd = [*UVX, "pip-audit@2.10.1", "--strict", "--locked", "-s", service]
        cmd.extend(["--timeout", "60", "-f", "json", directory])
        run = subprocess.run(cmd, capture_output=True, encoding="utf-8")
    print(run.stderr, flush=True)
    if run.returncode:
        print(run.stdout)
        run.check_returncode()
    deps = json.loads(run.stdout)["dependencies"]
    if any(d.get("skip_reason") or d["vulns"] for d in deps):
        raise ValueError(f"Skipped or vulnerable dependency in {path}")
    actual = [f"{d['name']}=={d['version']}" for d in deps]
    if Counter(actual) != Counter(expected):
        raise ValueError(f"Audit inventory mismatch for {path}: {set(expected) ^ set(actual)}")
    print(f"{path.relative_to(ROOT)} ({service}): {len(actual)} pins audited, zero skipped", flush=True)


def audit_pillow(repo: Path) -> None:
    """Check both fix ancestry and the reviewed file, including subsequent upstream changes."""
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    fetch = ["git", "fetch", "--no-tags", "--filter=blob:none", "--depth=400", PILLOW, PILLOW_REV]
    subprocess.run(fetch, cwd=repo, check=True)
    subprocess.run(["git", "merge-base", "--is-ancestor", PILLOW_FIX, PILLOW_REV], cwd=repo, check=True)
    blob = subprocess.check_output(["git", "rev-parse", f"{PILLOW_REV}:src/_imagingmath.c"], cwd=repo, text=True)
    if blob.strip() != PILLOW_MATH_BLOB:
        raise ValueError("Pillow ImageMath source no longer matches the reviewed fix")
    print(f"{PILLOW_PIN}: verified upstream fix and ImageMath source at {PILLOW_REV}", flush=True)


def scan(repo: Path, rev: str) -> Counter:
    subprocess.run(["git", "checkout", "--quiet", "--detach", rev], cwd=repo, check=True)
    cmd = [*UVX, "bandit@1.9.4", "-q", "-r", "sqlglot", "-f", "json", "--ignore-nosec"]
    run = subprocess.run(cmd, cwd=repo, stdout=subprocess.PIPE, encoding="utf-8")
    if run.returncode not in (0, 1):
        run.check_returncode()
    data = json.loads(run.stdout)
    files = {p.relative_to(repo) for p in (repo / "sqlglot").rglob("*.py")}
    scanned = {Path(name) for name in data["metrics"] if name != "_totals"}
    if not files or data["errors"] or scanned != files:
        raise ValueError(f"Incomplete Bandit scan of {rev}: {data['errors']}")
    issues = data["results"]
    if run.returncode != int(bool(issues)):
        raise ValueError(f"Inconsistent Bandit exit status for {rev}")
    print(f"{rev}: {len(files)} files, {Counter(i['issue_severity'] for i in issues)}", flush=True)
    # Compare finding content and multiplicity, allowing line numbers to move.
    return Counter(
        (i["filename"], i["test_id"], i["issue_severity"], re.sub(r"(?m)^\d+ ", "", i["code"])) for i in issues
    )


def audit_fork(repo: Path) -> None:
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "fetch", "--no-tags", "--depth=64", FORK, REV], cwd=repo, check=True)
    for ancestor, descendant in ((BASE, UPSTREAM_REV), (UPSTREAM_REV, REV)):
        subprocess.run(["git", "merge-base", "--is-ancestor", ancestor, descendant], cwd=repo, check=True)
    ref = f"refs/tags/v{VERSION}"
    for name, source in (("upstream", UPSTREAM), ("fork", FORK)):
        tag = subprocess.check_output(["git", "ls-remote", "--exit-code", source, ref], text=True)
        if tag.split() != [BASE, ref]:
            raise ValueError(f"SQLGlot {name} tag no longer matches the reviewed base")
    base = scan(repo, BASE)
    findings = scan(repo, REV)
    extra = findings - base
    if extra:
        raise ValueError(f"New SQLGlot fork findings: {extra}")
    if findings:
        raise ValueError(f"Unresolved SQLGlot findings: {findings}")
    print(f"SQLGlot {VERSION} -> {UPSTREAM_REV} -> {REV}: zero findings")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        audit_lock(ROOT / "uv.lock", tmp)
        audit_lock(BACKEND_LOCK, tmp)
        audit_pillow(tmp / "pillow")
        audit_fork(tmp / "sqlglot")
