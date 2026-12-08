#!/usr/bin/env python3
"""Verify public laboratory frames through a fresh isolated Firo regtest node."""
import argparse
import csv
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time

def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin", type=Path, required=True)
    parser.add_argument("--results", type=Path, required=True)
    args = parser.parse_args()
    binary = args.bin.resolve()
    results = args.results.resolve()
    results.mkdir()
    with (results / "benchmark.csv").open("w") as f:
        subprocess.run([binary / "sparkpq_joint_asset_lab_tool", results / "fixtures"], stdout=f, check=True)
    with (results / "legacy-benchmark.csv").open("w") as f:
        subprocess.run([binary / "sparkpq_joint_asset_lab_tool", results / "legacy-fixtures", "v1"], stdout=f, check=True)
    with tempfile.TemporaryDirectory(prefix="sparkpq-joint-regtest-") as temp:
        rpcport, p2p = port(), port()
        common = ["-regtest", "-datadir=" + temp, "-rpcport=" + str(rpcport)]
        with (results / "daemon.log").open("w") as log:
            process = subprocess.Popen([binary / "firod", *common, "-port=" + str(p2p),
                                        "-listen=0", "-connect=0", "-dnsseed=0",
                                        "-disablewallet=1"], stdout=log, stderr=subprocess.STDOUT)
            def rpc(method, *params):
                request = "\n".join(params) + ("\n" if params else "")
                return subprocess.run([binary / "firo-cli", *common, "-stdin", method],
                                      input=request, text=True, capture_output=True, check=True, timeout=40).stdout
            try:
                for _ in range(120):
                    if process.poll() is not None:
                        raise RuntimeError("regtest daemon exited")
                    try:
                        if json.loads(rpc("getblockchaininfo"))["chain"] == "regtest":
                            break
                    except (subprocess.SubprocessError, ValueError):
                        time.sleep(0.5)
                else:
                    raise RuntimeError("regtest RPC startup timeout")
                with (results / "rpc.csv").open("w", newline="") as f:
                    writer = csv.writer(f)
                    writer.writerow(("subset","case","valid","elapsed_ms","version"))
                    for version, directory in [(1, "legacy-fixtures"), (2, "fixtures")]:
                        for i in range(3):
                            statement = (results / directory / f"statement-{i}.bin").read_bytes()
                            proof = (results / directory / f"proof-{i}.bin").read_bytes()
                            if statement[:4] != b"JAL" + bytes([version]):
                                raise RuntimeError("unexpected statement version")
                            different_version = bytearray(statement)
                            different_version[3] = 3 - version
                            different_context = bytearray(statement)
                            different_context[4] ^= 1
                            different_fee = bytearray(statement)
                            different_fee[36] ^= 1
                            different_commitment = bytearray(statement)
                            different_commitment[44] ^= 1
                            for name, pub, sig, expected in [
                                ("valid", statement, proof, True),
                                ("different_version", different_version, proof, False),
                                ("different_context", different_context, proof, False),
                                ("different_fee", different_fee, proof, False),
                                ("different_commitment", different_commitment, proof, False),
                                ("truncated", statement, proof[:-1], False),
                            ]:
                                start = time.monotonic()
                                response = json.loads(rpc("pqverifyjointlab",pub.hex(),sig.hex()))
                                elapsed = (time.monotonic()-start)*1000
                                assert response["scope"]=="standalone-research" and response["valid"] is expected, response
                                assert response["statement_bytes"]==len(pub) and response["proof_bytes"]==len(sig)
                                writer.writerow((i,name,response["valid"],round(elapsed,3),version))
                print("PASS six public native proof fixtures and thirty changed-data rejections via Firo RPC")
            finally:
                if process.poll() is None:
                    try:
                        rpc("stop")
                        process.wait(timeout=30)
                    except subprocess.SubprocessError:
                        process.terminate()
                        process.wait(timeout=10)

if __name__ == "__main__":
    main()
