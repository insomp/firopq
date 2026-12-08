#!/usr/bin/python3
import json
import os
import re
from pathlib import Path
import sys

def accepts(ticket, env, event):
    # GitHub supplies these variables. The host obtained the independent ticket
    # from the original private repository's GitHub Actions REST endpoint.
    kind = ticket["event"]
    repo = event.get("repository") or {}
    if (kind not in ("push", "workflow_dispatch", "pull_request")
            or repo.get("id") != ticket["repository_id"] or repo.get("full_name") != ticket["repository"]
            or repo.get("private") is not True):
        return False
    ref = env.get("GITHUB_REF", "")
    required = {
        "GITHUB_REPOSITORY": ticket["repository"], "GITHUB_REPOSITORY_ID": str(ticket["repository_id"]),
        "GITHUB_RUN_ID": str(ticket["id"]), "GITHUB_RUN_ATTEMPT": str(ticket["attempt"]),
        "GITHUB_EVENT_NAME": kind, "GITHUB_ACTOR": ticket["actor"],
        "GITHUB_WORKFLOW_REF": ticket["repository"] + "/" + ticket["path"] + "@" + ref,
    }
    if any(env.get(k) != v for k, v in required.items()):
        return False
    if kind == "pull_request":
        pr = event.get("pull_request") or {}
        head, base = pr.get("head") or {}, pr.get("base") or {}
        for side in (head, base):
            source = side.get("repo") or {}
            if source.get("id") != ticket["repository_id"] or source.get("full_name") != ticket["repository"]:
                return False
        # A PR job runs its merge commit. The REST run and the PR event refer
        # to the contributor's head commit, which is independently checked.
        expected = ticket["pull_request"]
        return (event.get("number") == expected["number"] and
                ref == f"refs/pull/{expected['number']}/merge" and
                base.get("ref") == expected["base"] and head.get("ref") == ticket["branch"] and
                head.get("sha") == ticket["sha"] and
                bool(re.fullmatch(r"[a-f0-9]{40}", env.get("GITHUB_SHA", ""))))
    if ("pull_request" in event or env.get("GITHUB_SHA") != ticket["sha"]
            or ref not in ("refs/heads/" + ticket["branch"], "refs/tags/" + ticket["branch"])):
        return False
    if kind == "push":
        return event.get("ref") == ref and event.get("after") == ticket["sha"] and event.get("deleted") is not True
    return event.get("ref") in (ref, ticket["branch"])

def main():
    try:
        ticket=json.loads(Path("/etc/research-admission.json").read_text())
        event=json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
        if accepts(ticket,os.environ,event): return 0
    except (OSError,ValueError,TypeError,KeyError):
        pass
    print("Denied: assigned Actions job does not match its approved repository, event and run.",file=sys.stderr)
    return 1

if __name__=="__main__":sys.exit(main())
