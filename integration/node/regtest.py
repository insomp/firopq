#!/usr/bin/env python3
"""Actual node/regtest regression; publicly predictable fixture keys only."""
from decimal import Decimal
import json
import os
import pathlib
import subprocess
from test_framework.test_framework import BitcoinTestFramework
from test_framework.util import assert_equal, assert_raises, JSONRPCException

class NativePQTest(BitcoinTestFramework):
    def __init__(self):
        super().__init__()
        self.num_nodes = 1
        self.setup_clean_chain = True

    def setup_network(self):
        self.nodes = self.setup_nodes()

    def run_test(self):
        n = self.nodes[0]
        assert_equal(n.getblockchaininfo()["chain"], "regtest")
        n.generate(501)
        # preserve the uniquely designated height-1 coinbase output.
        genesis_funding = n.getblock(n.getblockhash(1))["tx"][0]
        first = {"txid": genesis_funding, "vout": 0}
        out = n.gettxout(first["txid"], 0)
        assert out and out["confirmations"] > 100
        tool = os.environ["SPARKPQ_CARRIER_TOOL"]
        fee = 1000000 # 0.01 FIRO
        folder = pathlib.Path(self.options.tmpdir)
        before = "-"
        carrier = None
        first_amount = None
        for idx in range(0,64,2):
            if idx == 0:
                ins = [first]
            else:
                dest = n.getnewaddress()
                fundtx = n.sendtoaddress(dest, Decimal("2.01000000"))
                n.generate(1)
                raw = n.decoderawtransaction(n.gettransaction(fundtx)["hex"])
                match = [v for v in raw["vout"] if Decimal(str(v["value"])) == Decimal("2.01000000")
                         and dest in v["scriptPubKey"].get("addresses",[])]
                assert_equal(len(match), 1)
                ins = [carrier, {"txid":fundtx,"vout":match[0]["n"]}]
            c = n.pqcontext(json.dumps(ins))
            if idx == 0:
                assert c["bootstrap"]
                first_amount = (c["funding_atomic"]-fee)//2
            after = str(folder / ("state-%d.bin"%idx))
            payload = subprocess.check_output([tool,"mint",c["context"],before,after,str(fee),str(idx)],text=True).strip()
            raw = n.pqcreateraw(json.dumps(ins),payload)
            signed = n.signrawtransaction(raw)
            assert_equal(signed["complete"],True)
            txid=n.sendrawtransaction(signed["hex"])
            n.generate(1)
            if carrier is not None:
                assert n.gettxout(carrier["txid"],0,False) is None
            carrier={"txid":txid,"vout":0}
            out=n.gettxout(txid,0,False)
            assert out
            assert_equal(int(Decimal(str(out["value"]))*100000000),
                         c["pool_atomic"]+c["funding_atomic"]-fee)
            before=after
        # An ordinary transaction cannot drain the anyone-can-spend script.
        bad = n.createrawtransaction([carrier],{n.getnewaddress():Decimal("1")})
        assert_raises(JSONRPCException,n.sendrawtransaction,bad)
        # Transfer a private coin, then redeem the newly minted output.
        context=n.pqcontext(json.dumps([carrier]))
        after=str(folder/"transfer.bin")
        payload=subprocess.check_output([tool,"transfer",context["context"],before,after,str(fee),"0",str(first_amount),"64"],text=True).strip()
        raw=n.pqcreateraw(json.dumps([carrier]),payload)
        txid=n.sendrawtransaction(raw)
        assert txid in n.getrawmempool()
        block=n.generate(1)[0]
        assert n.gettxout(carrier["txid"],0,False) is None
        assert_equal(int(Decimal(str(n.gettxout(txid,0,False)["value"]))*100000000),context["pool_atomic"]-fee)
        n.invalidateblock(block)
        assert n.gettxout(carrier["txid"],0,False)
        assert n.gettxout(txid,0,False) is None
        n.reconsiderblock(block)
        assert n.gettxout(carrier["txid"],0,False) is None
        assert n.gettxout(txid,0,False)
        carrier={"txid":txid,"vout":0}
        context=n.pqcontext(json.dumps([carrier]))
        exit_address=n.getnewaddress()
        exit_script=n.validateaddress(exit_address)["scriptPubKey"]
        value=first_amount-fee
        final=str(folder/"redeem.bin")
        redeem=subprocess.check_output([tool,"redeem",context["context"],after,final,str(fee),"64",str(value),exit_script],text=True).strip()
        txid=n.sendrawtransaction(n.pqcreateraw(json.dumps([carrier]),redeem))
        block=n.generate(1)[0]
        assert_equal(int(Decimal(str(n.gettxout(txid,1,False)["value"]))*100000000),value-fee)
        assert_equal(int(Decimal(str(n.gettxout(txid,0,False)["value"]))*100000000),context["pool_atomic"]-value)
        n.invalidateblock(block)
        assert n.gettxout(carrier["txid"],0,False)
        assert n.gettxout(txid,1,False) is None
        n.reconsiderblock(block)
        assert n.gettxout(txid,1,False)
        print("PASS actual native MintPQ, private transfer, redeem, carrier accounting and reorg")

if __name__ == "__main__":
    NativePQTest().main()
