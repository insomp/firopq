#!/usr/bin/env python3
"""Native encrypted wallet: two upgraded nodes on isolated regtest."""
from decimal import Decimal
import json
from test_framework.test_framework import BitcoinTestFramework
from test_framework.util import assert_equal, assert_raises, JSONRPCException, start_nodes, connect_nodes_bi

class PQWalletTest(BitcoinTestFramework):
    def __init__(self):
        super().__init__()
        self.num_nodes = 2
        self.setup_clean_chain = True

    def setup_network(self):
        self.nodes = start_nodes(2, self.options.tmpdir, extra_args=[["-usemnemonic=1"], ["-usemnemonic=1"]])
        connect_nodes_bi(self.nodes, 0, 1)
        self.sync_all()

    def run_test(self):
        a,b=self.nodes
        a.generate(501)
        self.sync_all()
        assert_equal(a.getblockchaininfo()["chain"],"regtest")
        assert_equal(b.getpqpool()["coins"],0)
        contact=b.getpqcontact()
        assert_equal(contact,b.getpqcontact())
        fee=1000000
        def invoice(node):
            return node.getpqaddress()
        def funding():
            dest=a.getnewaddress()
            txid=a.sendtoaddress(dest,Decimal("2.01000000"))
            a.generate(1)
            self.sync_all()
            raw=a.decoderawtransaction(a.gettransaction(txid)["hex"])
            matches=[x for x in raw["vout"] if Decimal(str(x["value"]))==Decimal("2.01000000") and dest in x["scriptPubKey"].get("addresses",[])]
            assert_equal(len(matches),1)
            return {"txid":txid,"vout":matches[0]["n"]}
        first_index=None
        first_amount=None
        for i in range(32):
            if i==0:
                outpoint={"txid":a.getblock(a.getblockhash(1))["tx"][0],"vout":0}
            else:
                outpoint=funding()
            c=a.pqcontext(json.dumps([outpoint] if i==0 else [{"txid":a.getpqpool()["txid"],"vout":0},outpoint]))
            amount=c["funding_atomic"]-fee
            x,y=invoice(a),invoice(a)
            if i==0:
                first_index=x["index"]
                first_amount=amount//2
            txid=a.mintpq(json.dumps([outpoint]),json.dumps([{"address":x["address"],"amount":amount//2},{"address":y["address"],"amount":amount-amount//2}]),str(fee))
            assert txid in a.getrawmempool()
            a.generate(1)
            self.sync_all()
        assert_equal(a.getpqpool(),b.getpqpool())
        assert_equal(a.getpqpool()["coins"],64)
        assert_equal(a.getpqaddress(str(first_index))["index"],first_index)
        old_pool=a.getpqpool()
        old_a=a.getpqbalance()["balance_atomic"]
        amount=first_amount-fee
        request=a.pqrequestinvoice(contact,str(amount))
        reply=b.pqreplyinvoice(request["request"])
        addr=a.pqacceptinvoice(request["request"],request["reply_key"],str(amount),reply["response"])
        assert_equal(b.getpqaddress(str(reply["index"]))["address"],addr)
        txid=a.spendpq(str(first_index),json.dumps([{"address":addr,"amount":amount}]),"[]",str(fee))
        a.generate(1)
        self.sync_all()
        assert_equal(b.getpqbalance()["balance_atomic"],amount)
        assert_equal(a.getpqbalance()["balance_atomic"],old_a-first_amount)
        assert_equal(a.getpqpool()["pool_atomic"],old_pool["pool_atomic"]-fee)
        assert_equal(a.getpqpool()["tags"],1)
        assert_raises(JSONRPCException,a.spendpq,str(first_index),json.dumps([{"address":addr,"amount":amount}]),"[]",str(fee))
        # Recipient redeems their note through the native wallet.
        dest=b.getnewaddress()
        txid=b.spendpq(str(reply["index"]),"[]",json.dumps([{"address":dest,"amount":amount-fee}]),str(fee))
        blk=b.generate(1)[0]
        self.sync_all()
        assert_equal(b.getpqbalance()["balance_atomic"],0)
        assert_equal(a.getpqpool()["tags"],2)
        assert_equal(Decimal(str(a.gettxout(txid,1,False)["value"]))*100000000,Decimal(amount-fee))
        # Reorg the redemption on both peers, then reconnect.
        a.invalidateblock(blk)
        b.invalidateblock(blk)
        self.sync_all()
        assert_equal(b.getpqbalance()["balance_atomic"],amount)
        assert_equal(a.getpqpool()["tags"],1)
        a.reconsiderblock(blk)
        b.reconsiderblock(blk)
        self.sync_all()
        assert_equal(b.getpqbalance()["balance_atomic"],0)
        assert_equal(a.getpqpool()["tags"],2)
        print("PASS two-node native wallet contact, encrypted mint, transfer, redemption and reorg")

if __name__ == "__main__":
    PQWalletTest().main()
