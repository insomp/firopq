#!/usr/bin/env python3
"""Match a successful GitHub build to the JIT runner launched on this KVM host."""
import json
import os
from pathlib import Path
import re
import stat
import sys


RECEIPTS = Path("/var/lib/research-runners/launch-receipts")
RESEARCH = "research/packed-joint-threshold"
ELIGIBLE = {
    ("firopq", "main"): {"standalone", "firo"},
    ("firopq", RESEARCH): {"offline", "firo-offline"},
    ("libsparkpq", "main"): {"build (ubuntu-latest)"},
    ("libsparkpq", RESEARCH): {"build (ubuntu-latest)"},
}


def launch_receipt(directory, slot, runner_id):
    try:
        root = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    try:
        info = os.fstat(root)
        if info.st_uid != 0 or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError("the launch receipt directory must be root-owned and mode 0700")
        try:
            fd = os.open(f"{slot}-{runner_id}.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                         dir_fd=root)
        except FileNotFoundError:
            return None
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 4096):
                raise ValueError("the launch receipt must be a root-owned regular file of mode 0600")
            return json.load(stream)
    finally:
        os.close(root)


def successful_build(jobs, slot, branch, run_id, attempt, sha, directory=RECEIPTS):
    names = ELIGIBLE[slot, branch]
    repo = "insomp/" + slot
    labels = {"self-hosted", "linux", "x64", "firopq-kvm-primary", slot + "-research-linux",
              f"research-run-{run_id}-{attempt}"}
    runner_name = re.compile(re.escape(slot) + r"-[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}")
    for job in jobs:
        jid, rid, name = job.get("id"), job.get("runner_id"), job.get("runner_name")
        if (job.get("status") != "completed" or job.get("conclusion") != "success" or job.get("name") not in names
                or type(jid) is not int or jid <= 0 or type(rid) is not int or rid <= 0
                or not isinstance(name, str) or not runner_name.fullmatch(name)
                or job.get("run_id") != run_id or job.get("head_sha") != sha
                or job.get("run_attempt", attempt) != attempt
                or not labels.issubset(label.lower() for label in job.get("labels", []))):
            continue
        receipt = launch_receipt(directory, slot, rid)
        if receipt is None:
            continue
        expected = {"repository": repo, "run_id": run_id, "run_attempt": attempt,
                    "runner_id": rid, "runner_name": name}
        if all(type(receipt.get(k)) is type(v) and receipt[k] == v for k, v in expected.items()):
            # GitHub assigns the job ID after JIT registration. The matched runner ID
            # links the actual completed job to the host's earlier launch record.
            return f"https://github.com/{repo}/actions/runs/{run_id}/job/{jid} runner {rid} ({name})"
    return None


if __name__ == "__main__":
    slot, branch, run_id, attempt, sha = sys.argv[1:]
    match = successful_build(json.load(sys.stdin)["jobs"], slot, branch, int(run_id), int(attempt), sha)
    if match:
        print(match)
