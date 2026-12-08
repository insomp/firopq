#!/usr/bin/env python3
"""Check private source staging and its no-credential failure path without Docker."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent


def exercise():
    with tempfile.TemporaryDirectory(prefix="firopq-input-test-") as folder:
        base = Path(folder)
        missing = base/"missing"
        missing.mkdir(mode=0o700)
        tools = base/"tools"
        tools.mkdir()
        (tools/"git").symlink_to(shutil.which("git"))
        env = dict(os.environ, PATH=str(tools), FIROPQ_SOURCE_REPO=str(base/"not-a-repo"))
        rejected = subprocess.run([sys.executable, str(HERE/"prepare-context.py"), str(missing)],
                                  env=env, capture_output=True, text=True)
        assert rejected.returncode != 0 and "Set FIROPQ_SOURCE_REPO" in rejected.stderr
        assert not rejected.stdout and not list(missing.iterdir())

        context = base/"context"
        context.mkdir(mode=0o700)
        subprocess.run([sys.executable, str(HERE/"prepare-context.py"), str(context)], check=True)
        allowed = {"Dockerfile", ".dockerignore", "build-source.sh", "run-node.sh", "verify-node.sh", "prepared"}
        assert {p.name for p in context.iterdir()} == allowed
        archive = context/"prepared/firo.tar"
        expected = (context/"prepared/firo.tar.sha256").read_text().split()[0]
        digester = hashlib.sha256()
        with archive.open("rb") as stream:
            for block in iter(lambda: stream.read(1024*1024), b""):
                digester.update(block)
        assert digester.hexdigest() == expected
        with tarfile.open(archive) as stream:
            members = stream.getmembers()
            assert all((parts := Path(m.name).parts) and parts[0]=="firo" and not ({".git", ".."} & set(parts))
                       for m in members)
            assert stream.getmember("firo/src/libsparkpq/experiments/native_bloom/shielded_index_v6.cpp").isfile()
            assert stream.getmember("firo/src/libsparkpq/host.cmake").isfile()
            assert stream.getmember("firo/src/CMakeLists.txt").isfile()
        print("PASS pinned source staging, archive checksum, context allowlist, and no-credential refusal.")


if __name__ == "__main__":
    exercise()
