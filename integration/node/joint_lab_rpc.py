#!/usr/bin/env python3
"""Verify public laboratory frames through a fresh isolated Firo regtest node."""
import argparse
import csv
import json
from pathlib import Path
import socket
import subprocess
import tempfile
import time

def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]

def changed_byte(data, offset, value):
    altered = bytearray(data)
    altered[offset] = value
    return altered


def verification_cases(statement, proof, version, subset):
    yield "valid", statement, proof, True
    yield "different_version", changed_byte(statement, 3, 1 if version != 1 else 2), proof, False
    yield "different_context", changed_byte(statement, 4, statement[4] ^ 1), proof, False
    yield "different_fee", changed_byte(statement, 36, statement[36] ^ 1), proof, False
    if version < 3:
        yield "different_commitment", changed_byte(statement, 44, statement[44] ^ 1), proof, False
    else:
        # Each 128-byte commitment consists of 64 little-endian field elements.
        # Choose a different canonical coefficient so decoding succeeds.
        start, width, inputs, outputs = 44, 128, 3, 4
        for index in range(inputs + outputs):
            offset = start + index * width
            changed = bytearray(statement)
            coefficient = int.from_bytes(statement[offset:offset+2], "little")
            changed[offset:offset+2] = (1 if coefficient == 0 else coefficient - 1).to_bytes(2, "little")
            side = "input" if index < inputs else "output"
            n = index if index < inputs else index - inputs
            yield f"changed_{side}_{n}", changed, proof, False
        # Asset labels are known from this test fixture. They are private in the proof.
        output_assets = (
            ("FIRO", "USDC", "USDC", "USDT"),
            ("USDT", "FIRO", "USDC", "USDT"),
            ("USDC", "FIRO", "USDT", "FIRO"),
        )[subset]
        for target, source in [("USDC", "USDT"), ("USDT", "USDC"),
                               ("FIRO", "USDC"), ("FIRO", "USDT")]:
            target_start = start + (inputs + output_assets.index(target)) * width
            source_start = start + (inputs + output_assets.index(source)) * width
            substituted = bytearray(statement)
            substituted[target_start:target_start+width] = statement[source_start:source_start+width]
            assert substituted != statement
            yield f"{target}_output_replaced_by_{source}", substituted, proof, False
        roster = start + (inputs + outputs) * width
        wrong_roster = bytearray(statement)
        wrong_roster[roster:roster+256] = statement[roster+256:roster+512]
        yield "duplicate_policy_key", wrong_roster, proof, False
    yield "truncated", statement, proof[:-1], False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin", type=Path, required=True)
    parser.add_argument("--results", type=Path, required=True)
    args = parser.parse_args()
    binary = args.bin.resolve()
    results = args.results.resolve()
    results.mkdir()
    profiles = [
        (1, "legacy-fixtures", "legacy-benchmark.csv"),
        (2, "fixtures", "benchmark.csv"),
        (3, "three-asset-fixtures", "three-asset-benchmark.csv"),
    ]
    for version, directory, report in profiles:
        with (results / report).open("w") as f:
            subprocess.run([binary / "sparkpq_joint_asset_lab_tool", results / directory, f"v{version}"],
                           stdout=f, check=True)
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
                passed, rejected = 0, 0
                tip = rpc("getbestblockhash")
                initial_mempool = json.loads(rpc("getrawmempool"))
                assert initial_mempool == []
                with (results / "rpc.csv").open("w", newline="") as f:
                    writer = csv.writer(f)
                    writer.writerow(("subset", "case", "valid", "elapsed_ms", "version", "signers"))
                    for version, directory, _ in profiles:
                        for i, pair in enumerate(("BC", "AC", "AB")):
                            statement = (results / directory / f"statement-{i}.bin").read_bytes()
                            proof = (results / directory / f"proof-{i}.bin").read_bytes()
                            expected_size = 1708 if version == 3 else 1324
                            assert len(statement) == expected_size and statement[:4] == b"JAL" + bytes([version])
                            for name, pub, sig, expected in verification_cases(statement, proof, version, i):
                                start = time.monotonic()
                                response = json.loads(rpc("pqverifyjointlab", pub.hex(), sig.hex()))
                                elapsed = (time.monotonic()-start)*1000
                                assert response["scope"] == "standalone-research" and response["valid"] is expected, response
                                assert response["statement_bytes"] == len(pub) and response["proof_bytes"] == len(sig)
                                writer.writerow((i, name, response["valid"], round(elapsed, 3), version, pair))
                                if expected:
                                    passed += 1
                                else:
                                    rejected += 1
                assert rpc("getbestblockhash") == tip
                assert json.loads(rpc("getrawmempool")) == initial_mempool
                print(f"PASS {passed} joint proofs and {rejected} changed-data rejections via Firo RPC")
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
