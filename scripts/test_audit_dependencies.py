"""Offline regression cases for the dependency audit gates."""

import json
import tempfile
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

    def test_incomplete_or_dirty_reports_rejected(self):
        dep = {"name": "example", "version": "1", "vulns": []}
        with tempfile.TemporaryDirectory() as tmp, patch.object(audit, "pins", return_value=["example==1"]):
            for deps in ([], [dep, dep], [dict(dep, skip_reason="unknown")], [dict(dep, vulns=[{"id": "test"}])]):
                report = Mock(returncode=0, stdout=json.dumps({"dependencies": deps}), stderr="")
                with self.subTest(deps=deps), patch.object(audit.subprocess, "run", return_value=report):
                    with self.assertRaises(ValueError):
                        audit.audit_lock(audit.ROOT / "uv.lock", Path(tmp))

    @patch.object(audit.subprocess, "run")
    @patch.object(audit.subprocess, "check_output", return_value=audit.BASE + "\trefs/tags/v" + audit.VERSION)
    def test_repeated_finding_is_not_hidden(self, _tag, _git):
        with patch.object(audit, "scan", side_effect=[Counter(issue=1), Counter(issue=2)]):
            with self.assertRaisesRegex(ValueError, "New SQLGlot"):
                audit.audit_fork(Path("unused"))
