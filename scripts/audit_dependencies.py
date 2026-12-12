"""Audit both uv locks, including the reviewed SQLGlot fork outside PyPI."""

import json
import re
import subprocess
import tempfile
import tomllib
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORK = "https://github.com/shenhui027-arch/sqlglot"
REV = "fa80ef8621ec7f648e2481d4fb164edbbb360c00"
BASE = "324cdefc4abf291f997c8b241f40c0f5444896a5"  # tobymao/sqlglot v30.35.0
VERSION = "30.35.0"
UVX = ["uvx", "--python", "3.12"]


def pins(path: Path) -> list[str]:
    """Include every platform, extra and dev dependency, without executing package builds."""
    packages = tomllib.loads(path.read_text(encoding="utf-8"))["package"]
    result = []
    fork_seen = False
    for package in packages:
        name, source = package["name"], package["source"]
        if (name, source) in (("avelis", {"editable": "."}), ("avelis-dev", {"virtual": "."})):
            continue
        if source == {"registry": "https://pypi.org/simple"}:
            result.append(f"{name}=={package['version']}")
        elif (
            name == "sqlglot"
            and package["version"] == "30.35.1.dev9"
            and source == {"git": f"{FORK}?rev={REV}#{REV}"}
            and path == ROOT / "backend/uv.lock"
        ):
            # Only the upstream release is on PyPI. audit_fork separately checks the exact source.
            fork_seen = True
            result.append(f"sqlglot=={VERSION}")
        else:
            raise ValueError(f"Unreviewed dependency source for {name} in {path}")
    if not result or (path == ROOT / "backend/uv.lock" and not fork_seen):
        raise ValueError(f"Unexpected dependency inventory in {path}")
    return result


def audit_lock(path: Path, tmp: Path) -> None:
    expected = pins(path)
    req = tmp / "requirements.txt"
    req.write_text("\n".join(expected) + "\n", encoding="utf-8")
    cmd = [*UVX, "pip-audit@2.10.1", "--strict", "--no-deps", "--disable-pip", "-r", str(req), "-f", "json"]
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
    print(f"{path.relative_to(ROOT)}: {len(actual)} pins audited, zero skipped", flush=True)


def scan(repo: Path, rev: str) -> Counter:
    subprocess.run(["git", "checkout", "--quiet", "--detach", rev], cwd=repo, check=True)
    cmd = [*UVX, "bandit@1.9.4", "-q", "-r", "sqlglot", "-f", "json", "--ignore-nosec"]
    run = subprocess.run(cmd, cwd=repo, stdout=subprocess.PIPE, encoding="utf-8")
    if run.returncode not in (0, 1):
        run.check_returncode()
    data = json.loads(run.stdout)
    files = {str(p.relative_to(repo)) for p in (repo / "sqlglot").rglob("*.py")}
    if not files or data["errors"] or set(data["metrics"]) - {"_totals"} != files:
        raise ValueError(f"Incomplete Bandit scan of {rev}: {data['errors']}")
    issues = data["results"]
    print(f"{rev}: {len(files)} files, {Counter(i['issue_severity'] for i in issues)}", flush=True)
    # Compare finding content and multiplicity, allowing line numbers to move.
    return Counter(
        (i["filename"], i["test_id"], i["issue_severity"], re.sub(r"(?m)^\d+ ", "", i["code"])) for i in issues
    )


def audit_fork(repo: Path) -> None:
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "fetch", "--no-tags", "--depth=10", FORK, REV], cwd=repo, check=True)
    subprocess.run(["git", "merge-base", "--is-ancestor", BASE, REV], cwd=repo, check=True)
    tag = subprocess.check_output(
        ["git", "ls-remote", "--exit-code", "https://github.com/tobymao/sqlglot", f"refs/tags/v{VERSION}"],
        text=True,
    )
    if tag.split()[0] != BASE:
        raise ValueError("SQLGlot upstream tag no longer matches the reviewed base")
    base = scan(repo, BASE)
    extra = scan(repo, REV) - base
    if extra:
        raise ValueError(f"New SQLGlot fork findings: {extra}")
    print(f"SQLGlot {VERSION} -> {REV}: no additional findings")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        audit_lock(ROOT / "uv.lock", tmp)
        audit_lock(ROOT / "backend/uv.lock", tmp)
        audit_fork(tmp / "sqlglot")
