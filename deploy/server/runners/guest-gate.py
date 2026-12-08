#!/usr/bin/python3
import json
import os
from pathlib import Path
import sys

def accepts(ticket, env, event):
    # GitHub supplies these default variables to the Actions job. The expected
    # values come from the authenticated REST response obtained on the host.
    required = {
        "GITHUB_REPOSITORY":ticket["repository"],"GITHUB_REPOSITORY_ID":str(ticket["repository_id"]),
        "GITHUB_RUN_ID":str(ticket["id"]),"GITHUB_RUN_ATTEMPT":str(ticket["attempt"]),
        "GITHUB_REF":"refs/heads/"+ticket["branch"],"GITHUB_SHA":ticket["sha"],
        "GITHUB_EVENT_NAME":ticket["event"],"GITHUB_ACTOR":ticket["actor"],
        "GITHUB_WORKFLOW_REF":ticket["repository"]+"/"+ticket["path"]+"@refs/heads/"+ticket["branch"]}
    if ticket["event"] not in ("push","workflow_dispatch") or any(env.get(k)!=v for k,v in required.items()):
        return False
    repo=event.get("repository") or {}
    if (repo.get("id")!=ticket["repository_id"] or repo.get("full_name")!=ticket["repository"]
            or repo.get("private") is not True or "pull_request" in event):
        return False
    if event.get("ref") not in (ticket["branch"],"refs/heads/"+ticket["branch"]):
        return False
    return ticket["event"]!="push" or event.get("after")==ticket["sha"]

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
