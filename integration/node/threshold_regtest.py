#!/usr/bin/env python3
"""Exercise funded private threshold payments on two independent Firo regtest nodes."""
import csv
from decimal import Decimal
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from test_framework.test_framework import BitcoinTestFramework
from test_framework.util import (
    JSONRPCException, assert_equal, assert_raises_jsonrpc, connect_nodes_bi, start_nodes,
)

PRINCIPAL, MINT_FEE, EXIT_FEE = 100000000, 1000000, 2000000


class ThresholdRegtest(BitcoinTestFramework):
    def __init__(self):
        super().__init__()
        self.num_nodes = 2
        self.setup_clean_chain = True

    def setup_network(self):
        self.nodes = start_nodes(2, self.options.tmpdir,
                                 extra_args=[["-usemnemonic=1"], ["-usemnemonic=1"]], timewait=240)
        connect_nodes_bi(self.nodes, 0, 1)
        self.is_network_split = False
        self.sync_all()

    def run_test(self):
        first, second = self.nodes
        first.generate(501)
        self.sync_all()
        suite = os.environ.get("THRESHOLD_SUITE", "legacy")
        if suite not in ("packed", "legacy"):
            raise ValueError(f"Unknown threshold suite {suite!r}")
        packed = suite == "packed"
        prefix = "pqpacked" if packed else "pqthreshold"
        duplicate_reason = "pq-packed-duplicate-tag" if packed else "pq-threshold-duplicate-tag"
        bootstrap_height = 3 if packed else 2
        def pool_rpc(node, method, *args):
            return getattr(node, prefix + method)(*args)

        result = Path(os.environ["THRESHOLD_RESULTS"]).resolve()
        result.mkdir(parents=True, exist_ok=False)
        exe = Path(os.environ["THRESHOLD_TOOL"]).resolve()

        def tool(*args, proof_version=None):
            environment = os.environ.copy()
            if proof_version is not None:
                environment["SPARKPQ_PROOF_VERSION"] = str(proof_version)
            return subprocess.run([str(exe), *map(str, args)], text=True, check=True,
                                  stdout=subprocess.PIPE, timeout=600, env=environment).stdout

        def fund(node, outpoint, coin, addr, chain):
            row = next(csv.DictReader(io.StringIO(tool("pay", chain, addr, coin))))
            if packed:
                # The same funded record cannot also be admitted by the legacy decoder.
                assert_raises_jsonrpc(-8, "frame version", node.pqthresholdmint,
                                      json.dumps([outpoint]), coin.read_bytes().hex(), str(MINT_FEE))
            txid = pool_rpc(node, "mint", json.dumps([outpoint]), coin.read_bytes().hex(), str(MINT_FEE))
            assert txid in node.getrawmempool()
            row["firo_transaction_bytes"] = len(bytes.fromhex(node.getrawtransaction(txid)))
            node.generate(1)
            self.sync_all()
            assert node.gettxout(txid, 0, False)
            return row

        def attempt(slots, idx, case, private, files, duplicate=False, proof_version=None):
            old = pool_rpc(first, "pool")
            assert_equal(old, pool_rpc(second, "pool"))
            dest = first.getnewaddress()
            script = second.validateaddress(dest)["scriptPubKey"]
            ctx = pool_rpc(first, "intent", dest, str(EXIT_FEE))
            assert_equal(ctx["previous_root"], old["root"])
            assert_equal(ctx["destination"], script)
            assert_equal(ctx["principal"], PRINCIPAL)
            context = result / (case+"-context.bin")
            context.write_bytes(bytes.fromhex(ctx["context"]))
            frame = result / (case+"-spend.bin")
            for slot in slots:
                tool("approve-context", private/f"device-{slot}", context, script, EXIT_FEE,
                     proof_version=proof_version)
            row = next(csv.DictReader(io.StringIO(tool("spendctx-reviewed", context, private, *slots,
                                                       idx, frame, *files, proof_version=proof_version))))
            for slot in slots:
                (private/f"device-{slot}"/"approved-context.bin").unlink()
            assert_equal(tool("inspect", frame).strip(), row["tag"])
            assert_equal(int(row["wire_bytes"]), frame.stat().st_size)
            # The independent node runs the actual admission checks, including the retry.
            serialized = frame.read_bytes()
            if packed:
                # The proof is the final length-prefixed field of a canonical T4 spend.
                proof_size = int(row["proof_bytes"])
                proof_offset = len(serialized) - proof_size
                assert proof_offset >= 8 and proof_size >= 4
                assert_equal(serialized[:4], b"T4SP")
                assert_equal(int.from_bytes(serialized[proof_offset-4:proof_offset], "little"), proof_size)
                magic = serialized[proof_offset:proof_offset+4].decode("ascii")
                assert_equal(magic, f"JFS{proof_version}")
                assert_equal(int(row["proof_version"]), proof_version)
            raw = pool_rpc(first, "raw", dest, str(EXIT_FEE), serialized.hex())
            if packed:
                # A T4 spend relabelled as a T3 transaction must fail independent admission.
                relabelled = bytearray.fromhex(raw)
                assert_equal(int.from_bytes(relabelled[2:4], "little"), 19)
                relabelled[2:4] = (17).to_bytes(2, "little")
                assert_raises_jsonrpc(-26, "pq-threshold-shape", second.sendrawtransaction,
                                      relabelled.hex())
                assert_equal(second.pqthresholdpool()["coins"], [])
            size = len(bytes.fromhex(raw))
            decoded = second.decoderawtransaction(raw)
            assert_equal(decoded["vin"][0]["txid"], old["txid"])
            assert_equal(decoded["vin"][0]["vout"], old["vout"])
            before_mempool = second.getrawmempool()
            delivery = "unmined"
            start = time.monotonic()
            if duplicate:
                try:
                    second.sendrawtransaction(raw)
                except JSONRPCException as e:
                    assert duplicate_reason in e.error["message"], e.error
                    reason = duplicate_reason
                else:
                    raise AssertionError("current-state AC double spend was admitted")
                ms = 1000*(time.monotonic()-start)
                assert_equal(pool_rpc(first, "pool"), old)
                assert_equal(pool_rpc(second, "pool"), old)
                assert_equal(second.getrawmempool(), before_mempool)
                assert second.gettxout(old["txid"], old["vout"], True)
            else:
                txid = second.sendrawtransaction(raw)
                ms = 1000*(time.monotonic()-start)
                assert txid in second.getrawmempool()
                block_hash, = second.generate(1)
                assert txid in second.getblock(block_hash)["tx"]
                # Submit the exact mined bytes to the other validator. A peer may
                # already have validated the same block through normal relay.
                peer_tip = first.waitforblockheight(second.getblockcount(), 5000)
                delivery = "peer" if peer_tip["hash"] == block_hash else "submitblock"
                mined_block = second.getblock(block_hash, 0)
                submitted = first.submitblock(mined_block)
                if submitted not in (None, "duplicate"):
                    raise AssertionError(f"Block validation rejected {case}: {submitted}, "
                                         f"prior peer height {peer_tip['height']}, peers {len(first.getpeerinfo())}")
                assert_equal(first.getbestblockhash(), block_hash)
                assert_equal(second.getbestblockhash(), block_hash)
                self.sync_all()
                for node in (first, second):
                    payout = node.gettxout(txid, 1, False)
                    assert_equal(int(Decimal(str(payout["value"]))*PRINCIPAL), PRINCIPAL-EXIT_FEE)
                    assert_equal(payout["scriptPubKey"]["hex"], script)
                    assert_equal(node.gettxout(old["txid"], old["vout"], False), None)
                updated = pool_rpc(second, "pool")
                assert_equal(updated, pool_rpc(first, "pool"))
                assert_equal(updated["pool_atomic"], old["pool_atomic"]-PRINCIPAL)
                assert_equal(set(updated["tags"]), set(old["tags"]) | {row["tag"]})
                reason = "confirmed"
            row.update(suite=suite, funded_records=len(files), case=case, previous_root=old["root"], admission_ms=round(ms,3),
                       firo_transaction_bytes=size, block_delivery=delivery, result=reason)
            print("THRESHOLD_RESULT "+json.dumps(row,sort_keys=True),flush=True)
            return row

        a_fund = {"txid":first.getblock(first.getblockhash(bootstrap_height))["tx"][0],"vout":0}
        with tempfile.TemporaryDirectory(prefix="threshold-devices-") as work:
            work = Path(work)
            private, addr = work/"receiver", work/"address.bin"
            chain = pool_rpc(first, "pool")["chain"]
            tool("init",chain,private,addr)
            # All recipient processes have exited. Only the exported address is given to either payer.
            parked = work/"offline"
            private.rename(parked)
            files = [result/"note-0.bin",result/"note-1.bin"]
            payments = [fund(first,a_fund,files[0],addr,chain)]
            # Lock the distinguished bootstrap coin before general wallet coin selection.
            second_address = second.getnewaddress()
            txid = first.sendtoaddress(second_address, Decimal("2"))
            first.generate(1)
            self.sync_all()
            tx = second.decoderawtransaction(second.gettransaction(txid)["hex"])
            vout = next(x["n"] for x in tx["vout"] if second_address in x["scriptPubKey"].get("addresses", []))
            payments.append(fund(second,{"txid":txid,"vout":vout},files[1],addr,chain))
            parked.rename(private)
            pool = pool_rpc(first, "pool")
            assert_equal(pool, pool_rpc(second, "pool"))
            assert_equal(pool["coins"], [p.read_bytes().hex() for p in files])
            assert_equal(pool["pool_atomic"], 2*PRINCIPAL)
            assert_equal(pool["tags"], [])
            carrier = {"txid":pool["txid"], "vout":pool["vout"]}
            normal = first.createrawtransaction([carrier], {first.getnewaddress():Decimal("1")})
            try:
                second.sendrawtransaction(normal)
            except JSONRPCException:
                pass
            else:
                raise AssertionError("ordinary transaction spent the threshold pool")
            assert_raises_jsonrpc(-8,"wrong carrier version",first.pqcontext,json.dumps([carrier]))
            assert_equal(first.getpqpool()["coins"],0)
            version = 2 if packed else None
            ab = attempt((0,1),0,"AB",private,files,proof_version=version)
            ac = attempt((0,2),0,"AC-retry",private,files,True,version)
            assert_equal(ac["tag"],ab["tag"])
            assert ac["previous_root"]!=ab["previous_root"]
            spends = [ab, ac]
            if packed:
                # A fresh JFS1 spend sees the existing JFS2 nullifier on both nodes.
                older = attempt((0,2),0,"AC-retry-JFS1",private,files,True,1)
                assert_equal(older["tag"], ab["tag"])
                assert_equal(older["previous_root"], ac["previous_root"])
                spends.append(older)
            bc = attempt((1,2),1,"BC",private,files,proof_version=version)
            spends.append(bc)
            assert bc["tag"]!=ab["tag"]
            assert_equal(bc["previous_root"],ac["previous_root"])
            final = pool_rpc(first, "pool")
            if packed:
                assert_equal(len(bytes.fromhex(ab["tag"])), 64)
                assert_equal(len(bytes.fromhex(bc["tag"])), 64)
                assert_equal(first.pqthresholdpool()["coins"], [])
            assert_equal(final["pool_atomic"],0)
            assert_equal(len(final["tags"]),2)
            for name,rows in [("funding.csv",payments),("spends.csv",spends)]:
                with (result/name).open("w",newline="") as out:
                    writer=csv.DictWriter(out,fieldnames=rows[0].keys(),lineterminator="\n")
                    writer.writeheader()
                    writer.writerows(rows)
            print("PASS two funded offline receipts, AB/BC redemptions, fresh AC duplicate tag rejected by independent node")


if __name__=="__main__":
    ThresholdRegtest().main()
