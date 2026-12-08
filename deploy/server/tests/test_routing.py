#!/usr/bin/env python3
"""Test the parsed Actions routing expressions with Python 3 and PyYAML."""
import argparse
import ast
import functools
import itertools
import json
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
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        funcs = {"fromJSON": json.loads, "toJSON": json.dumps, "format": str.format}
        return funcs[node.func.id](*(evaluate(arg, scope) for arg in node.args))
    raise ValueError("Unexpected Actions expression " + ast.dump(node))


def test(repo, path):
    research = "refs/heads/research/packed-joint-threshold"
    trusted_refs = ("refs/heads/main", research)
    canonical = "insomp/" + repo
    locations = [(canonical, True), (canonical, False), ("someone/" + repo, True), ("someone/" + repo, False)]
    events = ["push", "workflow_dispatch", "pull_request", "pull_request_target", "workflow_run", "merge_group"]
    refs = [*trusted_refs, "refs/heads/topic", "refs/heads/main-copy", "refs/pull/1/merge", research + "-extra", "refs/tags/main", "refs/tags/research"]
    cases = list(itertools.product(locations, events, refs, (False, True), ("", "true", "false"), (1, 2), (False, True)))
    pins = None
    total = 0
    for workflow_path in sorted((path / ".github/workflows").glob("*.yml")):
        workflow = yaml.load(workflow_path.read_text(), Loader=yaml.BaseLoader)
        assert "on" in workflow and "jobs" in workflow
        for job_name, job in workflow["jobs"].items():
            condition = parse(job["runs-on"])
            matrix = job.get("strategy", {}).get("matrix", {}).get("os")
            if matrix:
                matrix = parse(matrix)
                opt = workflow["on"]["workflow_dispatch"]["inputs"]["linux_only"]
                assert opt["type"] == "boolean" and opt["default"] == "false"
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
            for (name, private), event, ref, deleted, enabled, attempt, linux_only in cases:
                ctx = {"github": {"repository": name, "repository_owner": name.split("/")[0], "event_name": event,
                                  "ref": ref, "run_id": 81763, "run_attempt": attempt,
                                  "event": {"deleted": deleted, "repository": {"private": private}}},
                       "vars": {"RESEARCH_RUNNER_ENABLED": enabled}, "inputs": {"linux_only": linux_only}, "true": True, "false": False}
                use_guest = (name == canonical and private and ref in trusted_refs and enabled == "true"
                             and (event == "workflow_dispatch" or event == "push" and not deleted))
                original = "ubuntu-latest" if workflow_path.name == "ci.yml" or job_name == "source-access" else "ubuntu-24.04"
                systems = evaluate(matrix, ctx) if matrix else [original]
                if matrix:
                    selected = (["ubuntu-latest"] if event == "workflow_dispatch" and linux_only else
                                ["ubuntu-latest", "macos-latest", "windows-latest"])
                    assert systems == selected, (event, linux_only, systems)
                for system in systems:
                    ctx["matrix"] = {"os": system}
                    actual = evaluate(condition, ctx)
                    expected = (["self-hosted", "linux", "x64", repo + "-research-linux", "firopq-kvm-primary", f"research-run-81763-{attempt}"]
                                if use_guest and system.startswith("ubuntu") else system)
                    if isinstance(expected, list):
                        assert isinstance(actual, list) and sorted(actual) == sorted(expected), (workflow_path.name, job_name, actual, expected)
                    else:
                        assert actual == expected, (workflow_path.name, job_name, ctx, actual, expected)
                    total += 1
                if job_name == "source-access":
                    owner = name.split("/")[0]
                    for head, author, actor in ((name, owner, owner), (name, "dependabot[bot]", owner),
                                                ("fork/firopq", owner, owner), (name, owner, "other")):
                        ctx["github"]["actor"] = actor
                        ctx["github"]["event"]["pull_request"] = {"head": {"repo": {"full_name": head}}, "user":{"login":author}}
                        expected = (name == canonical and private and (
                            event == "workflow_dispatch" or (event == "push" and not deleted)
                            or (event == "pull_request" and head == name and owner == actor == author)))
                        assert evaluate(check, ctx) == expected, (ctx, expected)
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
