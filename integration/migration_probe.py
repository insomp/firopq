#!/usr/bin/env python3
"""Real legacy Firo regtest + independent PQ research funding probe.
No Firo PQ consensus exists; observed outpoint is only a lab fixture.
Never run against a live node or funds.
"""
from decimal import Decimal
import os
import subprocess

from test_framework.test_framework import BitcoinTestFramework
from test_framework.util import assert_equal

class MigrationBoundaryTest(BitcoinTestFramework):
    def __init__(self):
        super().__init__()
        self.num_nodes = 4
        self.setup_clean_chain = False

    def run_test(self):
        n = self.nodes[0]
        assert_equal(n.getblockchaininfo()["chain"], "regtest")
        n.generate(501)
        self.sync_all()
        spark = n.getsparkdefaultaddress()[0]
        n.mintspark({spark: {"amount": 5, "memo": "PQ migration boundary test"}})
        n.generate(6)
        self.sync_all()
        address = n.getnewaddress()
        value = Decimal("1.23456789")
        txid = n.spendspark({address: {"amount": value, "subtractFee": False}})
        n.generate(2)
        tx = n.decoderawtransaction(n.gettransaction(txid)["hex"])
        matches = [v for v in tx["vout"] if Decimal(str(v["value"])) == value
                   and address in v["scriptPubKey"].get("addresses", [])]
        assert_equal(len(matches), 1)
        vout = matches[0]["n"]
        utxo = n.gettxout(txid, vout, False)
        assert utxo and utxo["confirmations"] >= 1
        assert_equal(Decimal(str(utxo["value"])), value)
        amount = int(value * 100000000)
        chain = bytes.fromhex(n.getblockhash(0))[::-1].hex()
        raw_txid = bytes.fromhex(txid)[::-1].hex()
        subprocess.run([os.environ["SPARKPQ_FUNDING_PROBE"], chain, raw_txid,
                        str(vout), str(amount)], check=True)
        # Real legacy UTXO is still unconsumed by the lab. Spend normally to
        # exercise the actual host boundary (not a PQ consensus mint).
        raw = n.createrawtransaction([{"txid": txid, "vout": vout}],
                                     {n.getnewaddress(): value - Decimal("0.001")})
        signed = n.signrawtransaction(raw)
        assert_equal(signed["complete"], True)
        n.sendrawtransaction(signed["hex"])
        assert n.gettxout(txid, vout, True) is None
        block = n.generate(1)[0]
        assert n.gettxout(txid, vout, False) is None
        n.invalidateblock(block)
        assert n.gettxout(txid, vout, False) is not None
        n.reconsiderblock(block)
        assert n.gettxout(txid, vout, False) is None
        print("PASS actual legacy Spark redemption UTXO spend/reorg and independent PQ funding proof boundary")

if __name__ == "__main__":
    MigrationBoundaryTest().main()
