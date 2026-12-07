#!/usr/bin/env python3
"""Two independent mnemonic wallets; receiver is actually stopped during payments."""
from decimal import Decimal
import json
from test_framework.test_framework import BitcoinTestFramework
from test_framework.util import (
    assert_equal, assert_raises, JSONRPCException, start_nodes, start_node,
    stop_node, connect_nodes_bi, sync_blocks,
)

class OfflinePQTest(BitcoinTestFramework):
    def __init__(self):
        super().__init__()
        self.num_nodes = 2
        self.setup_clean_chain = True

    def setup_network(self):
        self.nodes = start_nodes(2, self.options.tmpdir,
                                 extra_args=[["-usemnemonic=1"], ["-usemnemonic=1"]],
                                 timewait=180)
        connect_nodes_bi(self.nodes, 0, 1)
        self.is_network_split = False
        self.sync_all()

    def run_test(self):
        a,b = self.nodes
        assert_equal(a.getblockchaininfo()["chain"], "regtest")
        a.generate(501)
        self.sync_all()
        sender, recipient = a.getpqaddress(), b.getpqaddress()
        assert sender != recipient
        assert_equal(recipient, b.getpqaddress())
        view = b.getpqviewkey()
        mint_fee, spend_fee = 1000000, 2000000

        for i in range(32):
            if i == 0:
                funding = {"txid":a.getblock(a.getblockhash(1))["tx"][0], "vout":0}
            else:
                address = a.getnewaddress()
                txid = a.sendtoaddress(address, Decimal("2.01000000"))
                a.generate(1)
                tx = a.decoderawtransaction(a.gettransaction(txid)["hex"])
                matches = [v for v in tx["vout"]
                           if Decimal(str(v["value"])) == Decimal("2.01000000")
                           and address in v["scriptPubKey"].get("addresses",[])]
                assert_equal(len(matches),1)
                funding = {"txid":txid, "vout":matches[0]["n"]}
            pool = a.getpqpool()
            ins = [funding] if i == 0 else [{"txid":pool["txid"],"vout":0}, funding]
            ctx = a.pqcontext(json.dumps(ins))
            value = ctx["funding_atomic"] - mint_fee
            txid = a.mintpq(json.dumps([funding]),json.dumps([
                {"address":sender,"amount":value//2},
                {"address":sender,"amount":value-value//2}
            ]),str(mint_fee))
            a.generate(1)
            assert a.gettxout(txid,0,False) is not None
        self.sync_all()
        assert_equal(a.getpqpool(), b.getpqpool())
        assert_equal(a.getpqpool()["coins"],64)
        assert_equal(b.getpqbalance()["balance_atomic"],0)
        coins = a.listpqcoins()
        assert_equal(len(coins),64)
        assert all(c["spent"] is False for c in coins)
        assert_equal(len({c["key"] for c in coins}),64)
        old_pool=a.getpqpool()
        old_balance=a.getpqbalance()["balance_atomic"]

        # The recipient is not simply disconnected: its daemon is stopped.
        stop_node(b,1)
        paid=0
        try:
            for coin in coins[:2]:
                amount=coin["amount_atomic"]-spend_fee
                assert amount>0
                txid=a.spendpq(coin["key"],json.dumps([{"address":recipient,"amount":amount}]),"[]",str(spend_fee))
                assert txid in a.getrawmempool()
                a.generate(1)
                assert a.gettxout(txid,0,False) is not None
                paid+=amount
            assert_equal(a.getpqpool()["tags"],2)
            assert_equal(a.getpqpool()["pool_atomic"],old_pool["pool_atomic"]-2*spend_fee)
            assert_equal(a.getpqbalance()["balance_atomic"],old_balance-paid-2*spend_fee)
            assert_equal({c["key"] for c in a.listpqcoins() if c["spent"] is True},
                         {c["key"] for c in coins[:2]})
            assert_raises(JSONRPCException,a.spendpq,coins[0]["key"],
                          json.dumps([{"address":recipient,"amount":coins[0]["amount_atomic"]-spend_fee}]),"[]",str(spend_fee))
        finally:
            self.nodes[1]=start_node(1,self.options.tmpdir,extra_args=["-usemnemonic=1"],timewait=180)
        b=self.nodes[1]
        connect_nodes_bi(self.nodes,0,1)
        sync_blocks(self.nodes,timeout=180)
        assert_equal(b.getpqaddress(),recipient)
        assert_equal(b.getpqbalance()["balance_atomic"],paid)
        received=b.listpqcoins()
        assert_equal(len(received),2)
        assert received[0]["key"]!=received[1]["key"]
        watched=a.scanpqview(view["address"],view["view_root"])
        assert_equal(sum(c["amount_atomic"] for c in watched),paid)
        assert_equal({c["key"] for c in watched},{c["key"] for c in received})

        # Verify the carrier cannot be drained through a normal transaction.
        pool=a.getpqpool()
        bad=a.createrawtransaction([{"txid":pool["txid"],"vout":0}],{a.getnewaddress():Decimal("1")})
        assert_raises(JSONRPCException,a.sendrawtransaction,bad)

        note=received[0]
        out=note["amount_atomic"]-spend_fee
        dest=b.getnewaddress()
        txid=b.spendpq(note["key"],"[]",json.dumps([{"address":dest,"amount":out}]),str(spend_fee))
        blk=b.generate(1)[0]
        sync_blocks(self.nodes,timeout=180)
        assert_equal(a.getpqpool()["tags"],3)
        assert_equal(b.getpqbalance()["balance_atomic"],paid-note["amount_atomic"])
        assert_equal(int(Decimal(str(a.gettxout(txid,1,False)["value"]))*100000000),out)
        assert_equal(a.getpqpool()["pool_atomic"],pool["pool_atomic"]-note["amount_atomic"])
        a.invalidateblock(blk)
        b.invalidateblock(blk)
        sync_blocks(self.nodes,timeout=180)
        assert_equal(a.getpqpool()["tags"],2)
        assert_equal(b.getpqbalance()["balance_atomic"],paid)
        a.reconsiderblock(blk)
        b.reconsiderblock(blk)
        sync_blocks(self.nodes,timeout=180)
        assert_equal(a.getpqpool()["tags"],3)
        assert_equal(b.getpqbalance()["balance_atomic"],paid-note["amount_atomic"])
        print("PASS offline recipient stopped during two native payments, restart recovery, view-only scan, redemption, double-spend rejection and reorg")

if __name__=="__main__":
    OfflinePQTest().main()
