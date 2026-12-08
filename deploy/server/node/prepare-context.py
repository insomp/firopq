#!/usr/bin/env python3
"""Verify pinned source on the host and emit a credential-free Docker build context."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
FIROPQ = "5d52c63a0ce19bbb60f0dda7e9f3bd90f931fb1a"
FIRO = "05f23848a3a40e508186788cd8bb6fe72ccf329c"
LIB = "ef8049057a91af243dcd6a16ee65d738edea8fdd"


def checkout(dest, repo, pin, env_name, default, private):
    """Use a local Git object, or perform one exact-repository, read-only fetch."""
    candidate = Path(os.environ.get(env_name, str(default))).expanduser().resolve()
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GH_PROMPT_DISABLED="1")
    git = ["git", "-c", "credential.helper=", "-c", "credential.useHttpPath=true"]
    local = subprocess.run([*git, "-C", str(candidate), "cat-file", "-e", pin+"^{commit}"],
                           env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    if local:
        url = candidate.as_uri()
        print(f"Reading pinned {repo} from the local Git object database.", flush=True)
    else:
        url = "https://github.com/"+repo+".git"
        if private:
            gh = shutil.which("gh")
            if not gh or subprocess.run([gh, "auth", "status", "--hostname", "github.com"],
                                       env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
                raise SystemExit(f"{repo}@{pin} is unavailable locally. Set {env_name} to a checkout "
                                 f"containing this commit, or authenticate gh on this host with read access to {repo}.")
            # Git still requires the exact requested URL to match the credential configuration.
            git += ["-c", f"credential.{url}.helper=!gh auth git-credential"]
        print(f"Fetching pinned {repo} using {'authenticated host gh' if private else 'public Git'}.", flush=True)
    subprocess.run([*git, "init", "--quiet", str(dest)], check=True, env=env)
    fetched = subprocess.run([*git, "-C", str(dest), "fetch", "--quiet", "--no-tags", "--depth=1",
                              url, pin], env=env)
    if fetched.returncode:
        raise SystemExit(f"Could not fetch {repo}@{pin}. Verify read access or set {env_name} to a checkout containing this commit.")
    subprocess.run([*git, "-C", str(dest), "-c", "advice.detachedHead=false",
                    "checkout", "--quiet", "--detach", "FETCH_HEAD"], env=env, check=True)
    actual = subprocess.check_output([*git, "-C", str(dest), "rev-parse", "HEAD"], text=True, env=env).strip()
    if actual != pin:
        raise SystemExit(f"Revision mismatch for {repo}.")


def package(context):
    mode = context.stat()
    if mode.st_uid != os.getuid() or mode.st_mode & 0o077:
        raise SystemExit("Source preparation requires a host-owned directory with mode 0700.")
    if any(context.iterdir()):
        raise SystemExit("Source preparation requires an empty build-context directory.")
    with tempfile.TemporaryDirectory(prefix="firopq-source-") as temp:
        wrapper = Path(temp) / "firopq"
        checkout(wrapper, "insomp/firopq", FIROPQ, "FIROPQ_SOURCE_REPO", ROOT, True)
        for name, repo, pin, setting, private in (
            ("libsparkpq", "insomp/libsparkpq", LIB, "LIBSPARKPQ_SOURCE_REPO", True),
            ("firo", "firoorg/firo", FIRO, "FIRO_SOURCE_REPO", False),
        ):
            gitlink = subprocess.check_output(["git", "-C", str(wrapper), "rev-parse", f"HEAD:{name}"], text=True).strip()
            if gitlink != pin:
                raise SystemExit(f"Unexpected {name} gitlink in the pinned checkout.")
            checkout(wrapper/name, repo, pin, setting, ROOT/name, private)

        subprocess.run(["python3", str(wrapper/"scripts/prepare.py")], cwd=wrapper, check=True)
        # Only the fresh, verified and prepared Firo tree is an image-build input.
        # Archive from a clean temporary checkout, never an operator's working tree.
        src = wrapper/"build/firo"
        prepared = context/"prepared"
        prepared.mkdir(mode=0o700)
        archive = prepared/"firo.tar"
        def source_entry(info):
            if ".git" in Path(info.name).parts:
                return None
            info.uid = info.gid = info.mtime = 0
            info.uname = info.gname = ""
            return info
        with tarfile.open(archive, "w") as stream:
            stream.add(src, arcname="firo", filter=source_entry)
        digest = hashlib.sha256()
        with archive.open("rb") as stream:
            for block in iter(lambda: stream.read(1024*1024), b""):
                digest.update(block)
        (prepared/"firo.tar.sha256").write_text(digest.hexdigest()+"  firo.tar\n")
    for name in ("Dockerfile", ".dockerignore", "build-source.sh", "run-node.sh", "verify-node.sh"):
        shutil.copy2(HERE/name, context/name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("context", type=Path, help="empty, private temporary directory")
    args = parser.parse_args()
    os.umask(0o077)
    package(args.context.resolve())
