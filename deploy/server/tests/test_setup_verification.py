"""Fixture tests for setup's match of an actual GitHub job to a local JIT registration."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


SERVER = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("verify_job", SERVER / "verify-job.py")
verifier = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier)
RUN = 81763
ATTEMPT = 2
SHA = "ab" * 20
UUID = "863f43ad-5d6e-439c-9738-056e19771aea"


class SetupVerification(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        # Model root's file ownership when running without root in CI. Modes,
        # file types and symlink handling still come from the real filesystem.
        real_fstat = os.fstat
        self.uid = 0
        def owned(fd):
            fields = list(real_fstat(fd))
            fields[4] = self.uid
            return os.stat_result(fields)
        mock = patch.object(verifier.os, "fstat", owned)
        mock.start()
        self.addCleanup(mock.stop)

    def fixture(self, slot="firopq", name="standalone"):
        self.path = self.directory / f"{slot}-233.json"
        self.record = {"repository": "insomp/" + slot, "runner_id": 233,
                       "runner_name": slot + "-" + UUID, "run_id": RUN, "run_attempt": ATTEMPT}
        self.write_receipt()
        return {"id": 951, "run_id": RUN, "head_sha": SHA, "name": name,
                "status": "completed", "conclusion": "success", "runner_id": 233,
                "runner_name": slot + "-" + UUID, "labels": ["self-hosted", "Linux", "X64",
                "firopq-kvm-primary", slot + "-research-linux", f"research-run-{RUN}-{ATTEMPT}"]}

    def write_receipt(self):
        self.path.write_text(json.dumps(self.record))
        self.path.chmod(0o600)

    def verify(self, jobs, slot="firopq", ref="main"):
        return verifier.successful_build(jobs, slot, ref, RUN, ATTEMPT, SHA, self.directory)

    def test_verified_build_on_each_branch_and_repository(self):
        for (slot, ref), names in verifier.ELIGIBLE.items():
            for name in names:
                with self.subTest(slot=slot, ref=ref, name=name):
                    job = self.fixture(slot, name)
                    self.assertEqual(self.verify([job], slot, ref),
                        f"https://github.com/insomp/{slot}/actions/runs/{RUN}/job/951 runner 233 ({slot}-{UUID})")
                    self.assertIsNone(self.verify([dict(job, name="source-access")], slot, ref))
                    self.assertIsNone(self.verify([dict(job, name="build (windows-latest)")], slot, ref))

    def test_github_identity_status_and_labels(self):
        job = self.fixture()
        cases = [dict(id=0), dict(id=True), dict(id="951"), dict(runner_id=None), dict(runner_id=0),
                 dict(runner_id="233"), dict(runner_id=True), dict(runner_name="GitHub Actions 3"),
                 dict(runner_name="firopq-263f43ad-5d6e-439c-9738-056e19771aea"), dict(run_id=81800),
                 dict(run_attempt=1), dict(head_sha="ba"*20), dict(status="in_progress"),
                 dict(conclusion="failure"), dict(labels=["ubuntu-latest"])]
        cases.extend(dict(labels=[entry for entry in job["labels"] if entry != missing])
                     for missing in job["labels"])
        for changes in cases:
            with self.subTest(changes=changes):
                self.assertIsNone(self.verify([dict(job, **changes)]))

    def test_registration_must_match_the_specific_assigned_runner(self):
        job = self.fixture()
        self.path.unlink()
        self.assertIsNone(self.verify([job]))
        base = self.record.copy()
        for changes in (dict(repository="insomp/libsparkpq"), dict(run_id=RUN+1), dict(run_attempt=1),
                        dict(runner_id=999), dict(runner_name="another-host"), dict(runner_id="233")):
            with self.subTest(changes=changes):
                self.record = dict(base, **changes)
                self.write_receipt()
                self.assertIsNone(self.verify([job]))
        # More than one successful build can appear. Only the local one qualifies.
        self.record = base
        self.write_receipt()
        other = dict(job, id=122, runner_id=443)
        self.assertIn("/job/951", self.verify([other, job]))

    def test_receipt_directory_and_file_must_be_root_private(self):
        job = self.fixture()
        self.uid = 1000
        with self.assertRaisesRegex(ValueError, "root-owned"):
            self.verify([job])
        self.uid = 0
        self.directory.chmod(0o755)
        with self.assertRaisesRegex(ValueError, "directory"):
            self.verify([job])
        self.directory.chmod(0o700)
        self.path.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "regular file"):
            self.verify([job])
        self.path.unlink()
        self.path.symlink_to("/dev/null")
        with self.assertRaises(OSError):
            self.verify([job])

    def test_setup_checks_actual_attempt_job_endpoint_and_real_verifier(self):
        script = """
source "$1/setup.sh"
receipt_dir="$2"
owner_gh() {
    if [[ $2 == *"/attempts/2/jobs?per_page=100" ]]; then
        printf '%s\\n' '{"jobs":[]}'
    elif [[ $2 == "repos/insomp/firopq/actions/runs/81763" ]]; then
        printf '%s\\n' "$META"
    else
        return 1
    fi
}
verify_dispatch firopq main "$3" 81763 insomp
"""
        fields = ["2", "in_progress", "main", SHA, "insomp/firopq", "insomp/firopq",
                  "workflow_dispatch", "insomp", ".github/workflows/build.yml", str(RUN), "true", "true"]
        for change, expected in [({}, 2), ({1: "completed"}, 1), ({10: "false"}, 1),
                                 ({9: str(RUN + 1)}, 1), ({8: ".github/workflows/other.yml"}, 1)]:
            meta = fields.copy()
            for index, value in change.items():
                meta[index] = value
            with self.subTest(change=change):
                result = subprocess.run(["bash", "-c", script, "fixture", str(SERVER), str(self.directory), SHA],
                                        env=dict(os.environ, META="\t".join(meta)), capture_output=True)
                self.assertEqual(result.returncode, expected, result.stderr)


if __name__ == "__main__":
    unittest.main()
