#!/usr/bin/env python3
"""Check mandatory runner labels, Linux build coverage and private source admission."""
import argparse
import ast
import functools
import itertools
from pathlib import Path
import re

import yaml


@functools.lru_cache(None)
def parse(raw):
    assert raw.startswith("${{") and raw.endswith("}}"), raw
    s = raw[3:-2].strip().replace("&&", " and ").replace("||", " or ")
    return ast.parse(re.sub(r"!(?!=)", " not ", s).strip(), mode="eval").body


def evaluate(node, scope):
    if isinstance(node, ast.Name):
        return scope[node.id]
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Attribute):
        return evaluate(node.value, scope).get(node.attr)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return not evaluate(node.operand, scope)
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], ast.Eq):
        a, b = evaluate(node.left, scope), evaluate(node.comparators[0], scope)
        if isinstance(a, str) and isinstance(b, str):
            return a.lower() == b.lower()
        return a == b
    if isinstance(node, ast.BoolOp):
        for child in node.values:
            value = evaluate(child, scope)
            if isinstance(node.op, ast.And) and not value:
                return value
            if isinstance(node.op, ast.Or) and value:
                return value
        return value
    raise ValueError("Unexpected Actions expression " + ast.dump(node))


def test(repo, path):
    canonical = "insomp/" + repo
    locations = [(canonical, True), (canonical, False), ("someone/" + repo, True)]
    events = ["push", "workflow_dispatch", "pull_request", "pull_request_target", "workflow_run"]
    refs = ["refs/heads/main", "refs/heads/research/packed-joint-threshold", "refs/heads/topic",
            "refs/tags/release", "refs/pull/1/merge"]
    cases = list(itertools.product(locations, events, refs, (False, True)))
    pins = None
    total = 0
    workflows = path / ".github/workflows"
    files = sorted([*workflows.glob("*.yml"), *workflows.glob("*.yaml")])
    assert files, workflows
    for workflow_path in files:
        workflow = yaml.load(workflow_path.read_text(), Loader=yaml.BaseLoader)
        assert "on" in workflow and "jobs" in workflow
        for job_name, job in workflow["jobs"].items():
            # The varying label binds the guest to a specific run and rerun attempt.
            labels = ["self-hosted", "linux", "x64", "firopq-kvm-primary",
                      repo + "-research-linux", "research-run-${{ github.run_id }}-${{ github.run_attempt }}"]
            assert sorted(job["runs-on"]) == sorted(labels), (workflow_path, job_name)
            assert "matrix" not in job.get("strategy", {}), (workflow_path, job_name)
            if workflow_path.name == "ci.yml" and job_name == "build":
                assert job["name"] == "build (Linux)"
            guard = parse(job["if"])
            total += 1
            if job_name == "source-access":
                pins = job["steps"][-1]["run"]
                check = parse(job["steps"][0]["env"]["ALLOWED"])
                assert all("secrets." not in str(step) for step in job["steps"])
            elif repo == "firopq":
                assert job["needs"] == "source-access"
                assert all(step.get("with", {}).get("persist-credentials") == "false"
                           for step in job["steps"] if step.get("uses", "").startswith("actions/checkout@"))
                private = [x for x in job["steps"] if "secrets." in str(x)]
                assert len(private) == 1
                action = private[0]
                assert re.fullmatch(r"actions/checkout@[a-f0-9]{40}", action["uses"])
                assert action["with"] == {"repository": "insomp/libsparkpq", "path": "libsparkpq",
                    "ref": "${{ needs.source-access.outputs.libsparkpq }}",
                    "token": "${{ secrets.LIBSPARKPQ_READ_TOKEN }}", "persist-credentials": "false"}
                if job_name in ("firo-offline", "firo"):
                    assert any(x.get("with", {}).get("repository") == "firoorg/firo"
                               and x["with"]["ref"] == "${{ needs.source-access.outputs.firo }}"
                               and "token" not in x["with"] for x in job["steps"])
            for (name, private), event, ref, deleted in cases:
                owner = name.split("/")[0]
                for head, author, actor in ((name, owner, owner), (name, "dependabot[bot]", owner),
                                            ("fork/" + repo, owner, owner), (name, owner, "other")):
                    ctx = {"github": {"repository": name, "repository_owner": owner, "actor": actor,
                                      "event_name": event, "ref": ref, "event": {"deleted": deleted,
                                      "repository": {"private": private}, "pull_request": {
                                          "head": {"repo": {"full_name": head}}, "user": {"login": author}}}},
                           "true": True, "false": False}
                    admitted = name == canonical and private and (
                        event == "workflow_dispatch" or event == "push" and not deleted
                        or event == "pull_request" and head == name)
                    assert evaluate(guard, ctx) == admitted, (workflow_path, job_name, ctx)
                    total += 1
                    if job_name == "source-access":
                        # The cross-repository token requires a stricter pull request policy.
                        allowed = admitted and (event != "pull_request" or owner == actor == author)
                        assert evaluate(check, ctx) == allowed, (ctx, allowed)
                        total += 1
    if repo == "firopq":
        # Exercise the exact workflow shell against real gitlinks and reject a
        # tracked blob at the same path. No workflow credentials are required.
        import os
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            destination = Path(temp)
            output = destination / "pins"
            subprocess.run(["bash", "-c", pins], cwd=path, env={**os.environ, "GITHUB_OUTPUT": str(output)}, check=True)
            for line in output.read_text().splitlines():
                dep, observed = line.split("=")
                assert dep in ("firo", "libsparkpq")
                expect = subprocess.check_output(["git", "rev-parse", "HEAD:" + dep], cwd=path, text=True).strip()
                assert observed == expect
            assert len(output.read_text().splitlines()) == 2
            subprocess.run(["git", "init", "-q"], cwd=destination, check=True)
            for name in ("firo", "libsparkpq"):
                (destination / name).write_text("regular file")
            subprocess.run(["git", "add", "firo", "libsparkpq"], cwd=destination, check=True)
            subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit",
                            "-qm", "non-gitlinks"], cwd=destination, check=True)
            rejection = subprocess.run(["bash", "-c", pins], cwd=destination, capture_output=True,
                                        env={**os.environ, "GITHUB_OUTPUT": str(output)})
            assert rejection.returncode != 0 and b"invalid gitlink" in rejection.stderr
    return total


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--firo", type=Path, required=True)
    p.add_argument("--library", type=Path, required=True)
    args = p.parse_args()
    print("Checked", test("firopq", args.firo) + test("libsparkpq", args.library), "routing and source-access cases")
