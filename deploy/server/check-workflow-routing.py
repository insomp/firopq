#!/usr/bin/env python3
"""Check every job's runner assignment before activating the designated host."""
import sys

import yaml


def check(document, repo, require_dispatch):
    expected = {"self-hosted", "linux", "x64", "firopq-kvm-primary",
                f"{repo}-research-linux", "research-run-${{ github.run_id }}-${{ github.run_attempt }}"}
    jobs = document.get("jobs")
    if not isinstance(jobs, dict) or not jobs:
        raise ValueError("expected at least one job")
    for name, job in jobs.items():
        labels = job.get("runs-on")
        if not isinstance(labels, list) or set(labels) != expected:
            raise ValueError(f"job {name} must explicitly require the designated Linux runner")
    # PyYAML's YAML 1.1 parser treats the unquoted GitHub key 'on' as True.
    events = document.get("on", document.get(True, {}))
    if require_dispatch and "workflow_dispatch" not in events:
        raise ValueError("the activation workflow must support manual dispatch")


if __name__ == "__main__":
    repo, name, workflow = sys.argv[1:]
    try:
        check(yaml.safe_load(sys.stdin), repo, name == workflow)
    except (ValueError, TypeError, AttributeError, yaml.YAMLError) as error:
        sys.exit(f"{name}: {error}")
