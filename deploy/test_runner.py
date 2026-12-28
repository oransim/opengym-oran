import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from runner import REPO, check_ci

HERE = Path(__file__).resolve().parent
SHA = "abcde" * 8


class GateTests(unittest.TestCase):
    def test_publish_gate(self):
        valid = dict(id=42, head_sha=SHA, head_branch="main", event="push", status="completed",
                     conclusion="success", head_repository={"full_name": REPO})
        jobs = [{"name": "deployable", "conclusion": "success"}]
        def fetch(path):
            if path.startswith("workflows/test.yml/runs?"):
                self.assertIn(f"head_sha={SHA}", path)
                return {"workflow_runs": [run]}
            self.assertEqual(path, "runs/42/jobs?per_page=100")
            return {"jobs": jobs}
        for change in [dict(head_sha="b"*40), dict(event="pull_request"), dict(head_branch="feature"),
                       dict(status="queued"), dict(conclusion="failure"), dict(head_repository={"full_name": "other/repo"})]:
            run = {**valid, **change}
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                check_ci(SHA, fetch)
        run = valid
        check_ci(SHA, fetch)
        jobs[0]["conclusion"] = "skipped"
        with self.assertRaises(RuntimeError):
            check_ci(SHA, fetch)

    def test_install_does_not_overwrite_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            install = [HERE / "install.sh", tmp]
            subprocess.run(install, check=True)
            config = Path(tmp) / ".env"
            self.assertEqual(config.stat().st_mode & 0o777, 0o600)
            config.write_text("existing")
            self.assertNotEqual(subprocess.run(install).returncode, 0)
            self.assertEqual(config.read_text(), "existing")

    def test_dispatch_only_sends_valid_releases_to_private_main(self):
        with tempfile.TemporaryDirectory() as tmp:
            gh = Path(tmp) / "gh"
            gh.write_text('#!/bin/sh\nif [ "$1" = repo ]; then echo "$VIS"; else echo "$@" > "$OUT"; fi\n')
            gh.chmod(0o700)
            out = Path(tmp) / "dispatch"
            def request(value, visibility="PRIVATE"):
                env = {**os.environ, "PATH": tmp + ":" + os.environ["PATH"], "VIS": visibility,
                       "OPENGYM_DEPLOY_REPO": "test/ops", "OUT": str(out)}
                return subprocess.run([HERE / "request.sh", value], env=env).returncode
            self.assertNotEqual(request("edge"), 0)
            self.assertNotEqual(request(SHA, "PUBLIC"), 0)
            self.assertFalse(out.exists())
            for value in [SHA, "rollback"]:
                self.assertEqual(request(value), 0)
                self.assertEqual(out.read_text().strip(),
                                 f"workflow run production.yml --repo test/ops --ref main -f release={value}")
