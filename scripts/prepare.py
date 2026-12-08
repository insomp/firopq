#!/usr/bin/env python3
"""Prepare a separate Firo checkout from pinned submodules; research only."""
import argparse
import pathlib
import shutil
import sys
import subprocess
import tarfile
import io

ROOT = pathlib.Path(__file__).resolve().parents[1]
FIRO = "05f23848a3a40e508186788cd8bb6fe72ccf329c"
LIB = "4728bf3ab2c1051f1cb8194ca40595178d764aef"
CMAKE_BLOB = "9a9632ea58ec242acb8f2657b6d4bfb6fbbc1797"
FILES = ("CMakeLists.txt", "LICENSE", "include", "src", "tests", "examples", "benchmarks", "experiments/native_bloom")

def git(cwd, *args):
    return subprocess.check_output(["git", "-C", str(cwd), *args], text=True).strip()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=pathlib.Path, default=ROOT / "build/firo")
    dest = parser.parse_args().destination.resolve()
    for source, revision in ((ROOT / "firo", FIRO), (ROOT / "libsparkpq", LIB)):
        if not (source / ".git").exists():
            raise SystemExit("Run git submodule update --init --recursive first")
        if git(source, "rev-parse", "HEAD") != revision:
            raise SystemExit(f"Wrong pinned revision in {source}")
        if git(source, "status", "--porcelain", "--untracked-files=all"):
            raise SystemExit(f"Refusing dirty submodule {source}")
    if dest.exists() or dest.is_symlink():
        raise SystemExit(f"Destination already exists: {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "clone", "--local", "--no-hardlinks", "--no-checkout",
                    str(ROOT / "firo"), str(dest)], check=True)
    git(dest, "checkout", "--detach", FIRO)
    cmake = dest / "src/CMakeLists.txt"
    if git(dest, "hash-object", str(cmake)) != CMAKE_BLOB:
        raise SystemExit("Unexpected Firo src/CMakeLists.txt")
    vendor = dest / "src/libsparkpq"
    vendor.mkdir()
    archive = subprocess.check_output(["git", "-C", str(ROOT / "libsparkpq"),
                                      "archive", LIB, "--", *FILES])
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        for member in tar.getmembers():
            path = pathlib.PurePosixPath(member.name)
            if path.is_absolute() or ".." in path.parts or not (member.isfile() or member.isdir()):
                raise SystemExit("Unexpected archive entry")
        tar.extractall(vendor)
    shutil.copy2(ROOT / "integration/host.cmake", vendor / "host.cmake")
    shutil.copy2(ROOT / "integration/smoke.cpp", vendor / "firo_smoke.cpp")
    with cmake.open("ab") as f:
        f.write(b'\n# Spark PQ research-only build integration\ninclude("${CMAKE_CURRENT_SOURCE_DIR}/libsparkpq/host.cmake")\n')
    subprocess.run([sys.executable, str(ROOT / "integration/node/patch.py"), str(dest)], check=True)
    print(f"Prepared {dest} at Firo {FIRO} with regtest integration and libsparkpq {LIB}.")

if __name__ == "__main__":
    main()
