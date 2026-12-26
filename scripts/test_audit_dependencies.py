"""Offline regression cases for the dependency audit gates."""

import json
import subprocess
import tempfile
import tomllib
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import Mock, patch

from scripts import audit_dependencies as audit


class AuditTests(unittest.TestCase):
    def test_unreviewed_fork_rejected(self):
        path = audit.ROOT / "backend/uv.lock"
        lock = path.read_text(encoding="utf-8")
        self.assertIn(f"sqlglot=={audit.VERSION}", audit.pins(path))
        for value in (audit.REV, audit.FORK, "30.35.1.dev9"):
            with (
                self.subTest(value=value),
                patch.object(Path, "read_text", return_value=lock.replace(value, "unknown")),
            ):
                with self.assertRaises(ValueError):
                    audit.pins(path)

    def test_pillow_requires_one_reviewed_source_and_version(self):
        lock = tomllib.loads(audit.BACKEND_LOCK.read_text(encoding="utf-8"))
        pillow = next(p for p in lock["package"] if p["name"] == "pillow")
        rest = [p for p in lock["package"] if p is not pillow]
        for invalid in (
            [],
            [pillow, pillow],
            [dict(pillow, version="13.0.0")],
            [dict(pillow, source={"registry": "https://pypi.org/simple"})],
            [dict(pillow, source={"git": pillow["source"]["git"].replace(audit.PILLOW_REV, "unknown")})],
            [dict(pillow, source={"git": pillow["source"]["git"].replace(audit.PILLOW, "https://example.org")})],
        ):
            with (
                self.subTest(invalid=invalid),
                patch.object(audit.tomllib, "loads", return_value={"package": rest + invalid}),
            ):
                with self.assertRaises(ValueError):
                    audit.pins(audit.BACKEND_LOCK)

    def test_every_pin_is_audited_once_by_its_service(self):
        for path in (audit.ROOT / "uv.lock", audit.BACKEND_LOCK):
            expected = audit.pins(path)
            with self.subTest(lock=path), patch.object(audit, "audit_pins") as scan:
                audit.audit_lock(path, Path("unused"))
                by_service = {c.args[3]: c.args[2] for c in scan.call_args_list}
                self.assertCountEqual([p for c in scan.call_args_list for p in c.args[2]], expected)
                self.assertEqual(by_service.get("osv", []), [audit.PILLOW_PIN] if path == audit.BACKEND_LOCK else [])
                self.assertCountEqual(by_service["pypi"], [p for p in expected if p != audit.PILLOW_PIN])
                for service, pins in by_service.items():
                    manifest = tomllib.loads(audit.audit_manifest(path, service))
                    self.assertEqual(manifest["lock-version"], "1.0")
                    packages = manifest["packages"]
                    self.assertCountEqual([f"{p['name']}=={p['version']}" for p in packages], pins)
                    for p in packages:
                        if path == audit.BACKEND_LOCK and p["name"] in {"pillow", "sqlglot"}:
                            commit = audit.PILLOW_REV if p["name"] == "pillow" else audit.BASE
                            self.assertEqual(p["vcs"]["commit-id"], commit)
                        else:
                            artifacts = p.get("wheels", []) + ([p["sdist"]] if "sdist" in p else [])
                            self.assertTrue(artifacts and all(a["hashes"]["sha256"] for a in artifacts))

    @patch("builtins.print")
    def test_incomplete_or_dirty_reports_rejected(self, _print):
        with tempfile.TemporaryDirectory() as tmp:
            for service, pin in (("pypi", "example==1"), ("osv", audit.PILLOW_PIN)):
                name, version = pin.split("==")
                dep = {"name": name, "version": version, "vulns": []}
                path = audit.BACKEND_LOCK if service == "osv" else audit.ROOT / "uv.lock"
                for deps in ([], [dep, dep], [dict(dep, skip_reason="unknown")], [dict(dep, vulns=[{"id": "test"}])]):
                    report = Mock(returncode=0, stdout=json.dumps({"dependencies": deps}), stderr="")
                    with (
                        self.subTest(service=service, deps=deps),
                        patch.object(audit, "pins", return_value=[pin]),
                        patch.object(audit, "audit_manifest", return_value=""),
                        patch.object(audit.subprocess, "run", return_value=report),
                    ):
                        with self.assertRaises(ValueError):
                            audit.audit_lock(path, Path(tmp))

    @patch("builtins.print")
    def test_scanner_error_rejects_even_a_clean_report(self, _print):
        for service in ("pypi", "osv"):
            clean = {"dependencies": [{"name": "example", "version": "1", "vulns": []}]}
            failed = subprocess.CompletedProcess(["pip-audit"], 1, json.dumps(clean), "audit failed")
            with (
                self.subTest(service=service),
                tempfile.TemporaryDirectory() as tmp,
                patch.object(audit, "audit_manifest", return_value=""),
                patch.object(audit.subprocess, "run", return_value=failed) as run,
            ):
                with self.assertRaises(subprocess.CalledProcessError):
                    audit.audit_pins(audit.BACKEND_LOCK, Path(tmp), ["example==1"], service)
                command = run.call_args.args[0]
                self.assertIn("--strict", command)
                self.assertIn("--locked", command)
                self.assertNotIn("--no-deps", command)
                self.assertEqual(command[command.index("-s") + 1], service)

    @patch.object(audit.subprocess, "run")
    def test_pillow_fix_ancestry_and_file_must_both_match(self, git):
        repo = Path("unused")
        with patch.object(audit.subprocess, "check_output", return_value="changed"):
            with self.assertRaisesRegex(ValueError, "ImageMath"):
                audit.audit_pillow(repo)
        check = ["git", "merge-base", "--is-ancestor", audit.PILLOW_FIX, audit.PILLOW_REV]
        git.assert_any_call(check, cwd=repo, check=True)
        git.side_effect = [None, None, subprocess.CalledProcessError(1, check)]
        with self.assertRaises(subprocess.CalledProcessError):
            audit.audit_pillow(repo)

    @patch.object(audit.subprocess, "run")
    @patch.object(audit.subprocess, "check_output", return_value=audit.BASE + "\trefs/tags/v" + audit.VERSION)
    def test_repeated_finding_is_not_hidden(self, _tag, _git):
        with patch.object(audit, "scan", side_effect=[Counter(issue=1), Counter(issue=2)]):
            with self.assertRaisesRegex(ValueError, "New SQLGlot"):
                audit.audit_fork(Path("unused"))
