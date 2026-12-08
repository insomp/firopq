#!/usr/bin/env python3
"""Funded three-asset overlay on two Firo regtest nodes.

The issuer genesis outpoints are explicit trust anchors for test tokens. Ordinary
P2PKH and FIRO amounts are enforced by Firo; clients enforce the token ledger
using a hash-committed public JAL3 sidecar. Amounts, scripts and openings are
disclosed. The sidecar's pre-pinned PQ roster is a single-process fixture.
"""
import copy
import hashlib
import json
import os
from decimal import Decimal
from pathlib import Path
import subprocess
import tempfile

from test_framework.mininode import COutPoint, CTransaction, CTxIn, CTxOut, ToHex
from test_framework.test_framework import BitcoinTestFramework
from test_framework.util import (JSONRPCException, connect_nodes_bi, start_node,
                                 start_nodes, stop_node)


COIN = 100_000_000
CARRIER = 10_000
ISSUE_FEE = 10_000
EXIT_FEE = 1_000_000
SYMBOLS = ("FIRO", "USDC", "USDT")
SUPPLY = (COIN, 100_000_000, 80_000_000)
NATIVE_FUNDING = (COIN, 2*CARRIER, CARRIER)
NODE_ARGS = ["-usemnemonic=1", "-txindex=1"]


def require(ok, message):
    if not ok:
        raise ValueError(message)


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True,
                      separators=(",", ":"), allow_nan=False).encode("ascii")


def digest(domain, *parts):
    h = hashlib.sha256(domain.encode("ascii") + b"\x00")
    for p in parts:
        h.update(len(p).to_bytes(8, "little"))
        h.update(p)
    return h.hexdigest()


def atoms(amount):
    n = Decimal(str(amount)) * COIN
    require(n == int(n), "nonintegral native amount")
    return int(n)


def marker(prefix, hash_hex):
    data = prefix + bytes.fromhex(hash_hex)
    require(len(data) == 36, "marker size")
    return (b"\x6a" + bytes([len(data)]) + data).hex()


def p2pkh(script):
    return len(script) == 50 and script.startswith("76a914") and script.endswith("88ac")


def key(vin):
    return vin["txid"], vin["vout"]


def out(tx, i):
    v = tx["vout"][i]
    require(v["n"] == i, "noncanonical output index")
    return atoms(v["value"]), v["scriptPubKey"]["hex"]


def confirmed(node, txid):
    tx = node.getrawtransaction(txid, True)
    require(tx.get("confirmations", 0) > 0, "unconfirmed transaction")
    return tx


def unsigned(inputs, outputs, locktime=0):
    tx = CTransaction()
    tx.vin = [CTxIn(COutPoint(int(txid, 16), n), b"", 0xffffffff) for txid,n in inputs]
    tx.vout = [CTxOut(amount, bytes.fromhex(script)) for amount,script in outputs]
    tx.nLockTime = locktime
    return ToHex(tx)


def sign(node, raw):
    tx = node.signrawtransaction(raw)
    require(tx["complete"], "P2PKH wallet signature missing")
    return tx["hex"]


def record(chain, symbol, origin, issuer_script, owner, policy, amount, carrier):
    return {"chain": chain, "symbol": symbol, "origin": list(origin),
            "issuer": issuer_script, "owner": owner, "policy": policy,
            "amount": amount, "native": carrier}


def issue_marker(r):
    return marker(b"J3I1", digest("regtest/JAL3/genesis/v1", canonical(r)))


def asset_id(r):
    if r["symbol"] == "FIRO":
        return "native:" + r["chain"]
    return digest("regtest/JAL3/issued-asset/v1", canonical([r["chain"],r["origin"],r["issuer"]]))


def cli(exe, *args, check=True):
    return subprocess.run([str(exe), *map(str, args)], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, check=check, timeout=300)


class Ledger:
    """Independent overlay UTXO set seeded from authenticated genesis records."""
    def __init__(self, node, registry, receipts, exe):
        self.node, self.exe, self.registry = node, exe, registry
        self.unspent = {}
        self.names = {}
        require(len(registry) == len(receipts) == len(SYMBOLS), "funding record count")
        self.chain = node.getblockhash(0)
        self.policy = registry[0]["policy"]
        origins = set()
        for i,(r,txid) in enumerate(zip(registry,receipts)):
            require(r["symbol"]==SYMBOLS[i] and type(r["amount"]) is int and r["amount"]==SUPPLY[i]
                    and type(r["native"]) is int and r["native"]==NATIVE_FUNDING[i],"pinned issuance terms")
            if i==0:
                require(r["amount"]==r["native"],"invalid native principal")
            require(r["chain"] == self.chain and self.policy == r["policy"], "chain or roster pin")
            origin = tuple(r["origin"])
            require(origin not in origins, "duplicate issuance authority")
            origins.add(origin)
            native, script = out(confirmed(node, origin[0]), origin[1])
            require(script == r["issuer"] and p2pkh(script), "pinned issuer script")
            tx = confirmed(node, txid)
            require([key(v) for v in tx["vin"]] == [origin] and len(tx["vout"]) == 2,
                    "issuance must consume its designated genesis exactly once")
            require(out(tx,0) == (r["native"],r["owner"]) and p2pkh(r["owner"]), "issuance owner or carrier")
            require(native-r["native"] == ISSUE_FEE and out(tx,1) == (0,issue_marker(r)), "issuance terms")
            require(node.gettxout(*origin,False) is None and node.gettxout(txid,0,False) is not None,
                    "genesis outpoint status")
            asset = asset_id(r)
            require(asset not in self.names and r["symbol"] not in self.names.values(), "duplicate asset")
            self.names[asset] = r["symbol"]
            self.unspent[(txid,0)] = (asset,r["amount"],r["native"],r["owner"])

    def intent(self, tx, manifest, current):
        require(tx["version"] == 1 and len(tx["vin"]) == 3 and len(tx["vout"]) == 5, "mixed shape")
        prev = [key(v) for v in tx["vin"]]
        require(len(set(prev))==len(prev) and all(p in self.unspent for p in prev), "spent or unknown overlay input")
        input_rows, input_labels = [], []
        for v, p in zip(tx["vin"],prev):
            asset, amount, value, script = self.unspent[p]
            require(out(confirmed(self.node,p[0]),p[1]) == (value,script), "input conflicts with chain history")
            if current:
                require(self.node.gettxout(*p,False) is not None, "spent native input")
            require(v["sequence"] == 0xffffffff, "unexpected sequence")
            input_rows.append([p[0],p[1],v["sequence"],asset,amount,value,script])
            input_labels.append((self.names[asset],amount))
        require([a for a,_ in input_labels] == list(SYMBOLS), "unexpected input classes")
        require(len(manifest)==4, "output claims")
        output_rows, output_labels, result = [], [], []
        native_output = 0
        for i, claim in enumerate(manifest):
            require(isinstance(claim,list) and len(claim)==2, "output declaration format")
            asset,amount=claim
            require(asset in self.names and type(amount) is int and 0<amount<2**63, "output amount or asset ID")
            value,script=out(tx,i)
            require(p2pkh(script), "token or FIRO payment requires a P2PKH owner")
            symbol=self.names[asset]
            require(value==(amount if symbol=="FIRO" else CARRIER), "native output or token carrier mismatch")
            native_output+=value
            output_rows.append([i,asset,amount,value,script])
            output_labels.append((symbol,amount))
            result.append((asset,amount,value,script))
        require([a for a,_ in output_labels]==["FIRO","USDC","USDC","USDT"], "wrong asset order")
        require(out(tx,4)[0]==0,"nonzero metadata output")
        fee=sum(row[5] for row in input_rows)-native_output
        require(fee==EXIT_FEE,"native miner fee")
        for symbol in SYMBOLS:
            issued=sum(v for s,v in input_labels if s==symbol)
            paid=sum(v for s,v in output_labels if s==symbol)
            require(issued-paid==(fee if symbol=="FIRO" else 0), "asset balance: "+symbol)
        # Omit signatures and the recursive proof hash. All other spend semantics,
        # genesis domains, output indices, recipient scripts and fee are bound.
        intent=digest("regtest/JAL3/mixed-transfer/v1",canonical(
            [self.chain,self.registry,tx["version"],tx["locktime"],input_rows,output_rows,fee]))
        labels=[f"{s}:{v}" for s,v in input_labels+output_labels]
        return intent,labels,result

    def verify(self, tx, manifest, files, current=True):
        intent,labels,outputs=self.intent(tx,manifest,current)
        statement,proof,openings=[f.read_bytes() for f in files]
        h=digest("regtest/JAL3/sidecar/v1",bytes.fromhex(intent),canonical(manifest),statement,proof,openings)
        require(out(tx,4)==(0,marker(b"J3X1",h)), "sidecar hash mismatch")
        require(self.node.pqverifyjointlab(statement.hex(),proof.hex())["valid"], "public JAL3 proof")
        # The RPC and command-line verifier consume the same immutable snapshot.
        with tempfile.TemporaryDirectory(prefix="jal3-verify-") as copy_dir:
            copies=[Path(copy_dir)/name for name in ("statement","proof","openings")]
            for file,data in zip(copies,(statement,proof,openings)):
                file.write_bytes(data)
            p=cli(self.exe,"verify-funded3",intent,*copies,*labels,self.policy,check=False)
            require(p.returncode==0,"opening, authorized roster or context failed: "+p.stderr.strip())
        return outputs

    def apply(self, txid, manifest, files):
        tx=confirmed(self.node,txid)
        outputs=self.verify(tx,manifest,files,current=False)
        require(all(self.node.gettxout(*key(v),False) is None for v in tx["vin"]), "native input still unspent")
        for i in range(len(outputs)):
            require(self.node.gettxout(txid,i,False) is not None, "native output missing")
        for v in tx["vin"]:
            del self.unspent[key(v)]
        self.unspent.update({(txid,i): row for i,row in enumerate(outputs)})

    def balances(self,script):
        balance={s:0 for s in SYMBOLS}
        balance["token_carrier_firo_atoms"]=0
        for point,(asset,amount,value,owner) in self.unspent.items():
            if owner==script and self.node.gettxout(*point,False) is not None:
                symbol=self.names[asset]
                balance[symbol]+=amount
                if symbol!="FIRO":
                    balance["token_carrier_firo_atoms"]+=value
        return balance


def rejects(callback, reason):
    try:
        callback()
    except ValueError as error:
        require(reason in str(error),f"unexpected rejection: {error}")
    else:
        raise AssertionError("accepted invalid " + reason)


class ThreeAssetFundedTest(BitcoinTestFramework):
    def __init__(self):
        super().__init__()
        self.num_nodes=2
        self.setup_clean_chain=True

    def setup_network(self):
        self.nodes=start_nodes(2,self.options.tmpdir,extra_args=[NODE_ARGS,NODE_ARGS],timewait=240)
        connect_nodes_bi(self.nodes,0,1)
        self.is_network_split=False
        self.sync_all()

    def run_test(self):
        issuer,payer=self.nodes
        issuer.generate(501)
        self.sync_all()
        chain=issuer.getblockhash(0)
        receiver=payer.getnewaddress()
        owner=payer.validateaddress(receiver)["scriptPubKey"]
        destination=issuer.getnewaddress()
        target=issuer.validateaddress(destination)["scriptPubKey"]
        exe=Path(os.environ["JOINT_ASSET_TOOL"]).resolve()
        results=Path(os.environ["THREE_ASSET_RESULTS"]).resolve()
        results.mkdir(parents=True,exist_ok=False)
        with tempfile.TemporaryDirectory(prefix="jal3-keys-") as private:
            secret=Path(private)/"pq-policy.seed"
            policy=cli(exe,"init-funded3-policy",secret).stdout.strip()
            require(len(bytes.fromhex(policy))==32,"policy fingerprint")
            stop_node(payer,1)
            registry,receipts=[],[]
            for symbol,amount,native in zip(SYMBOLS,SUPPLY,NATIVE_FUNDING):
                authority=issuer.getnewaddress()
                issuer_script=issuer.validateaddress(authority)["scriptPubKey"]
                # Native FIRO is a transfer of mined funds. Each mock issuer
                # designates its own pre-funded UTXO as its single issuance authority.
                funding=issuer.sendtoaddress(authority,Decimal(native+ISSUE_FEE)/COIN)
                issuer.generate(1)
                f=confirmed(issuer,funding)
                matches=[v["n"] for v in f["vout"] if out(f,v["n"])==(native+ISSUE_FEE,issuer_script)]
                require(len(matches)==1,"ambiguous issuer origin")
                origin=(funding,matches[0])
                r=record(chain,symbol,origin,issuer_script,owner,policy,amount,native)
                raw=sign(issuer,unsigned([origin],[(native,owner),(0,issue_marker(r))]))
                receipt=issuer.sendrawtransaction(raw)
                issuer.generate(1)
                registry.append(r)
                receipts.append(receipt)
            payer=start_node(1,self.options.tmpdir,extra_args=NODE_ARGS,timewait=240)
            self.nodes[1]=payer
            connect_nodes_bi(self.nodes,0,1)
            self.sync_all()
            ledgers=[Ledger(n,registry,receipts,exe) for n in self.nodes]
            inputs=[(txid,0) for txid in receipts]
            wallet_coins={(u["txid"],u["vout"]) for u in payer.listunspent(1,999999,[receiver])}
            require(wallet_coins==set(inputs),"offline wallet funding receipts")
            initial={"FIRO":COIN,"USDC":100_000_000,"USDT":80_000_000,"token_carrier_firo_atoms":3*CARRIER}
            require(all(l.balances(owner)==initial for l in ledgers),"initial typed balances")
            native,usdc,usdt=map(asset_id,registry)
            manifest=[[native,99_000_000],[usdc,60_000_000],[usdc,40_000_000],[usdt,80_000_000]]
            vouts=[(99_000_000,target),(CARRIER,target),(CARRIER,owner),(CARRIER,target)]
            stub=unsigned(inputs,vouts+[(0,marker(b"J3X1","00"*32))])
            intent,labels,_=ledgers[1].intent(payer.decoderawtransaction(stub),manifest,current=True)
            files=tuple(results/name for name in ("statement.bin","proof.bin","openings.bin"))
            cli(exe,"prove-funded3",intent,*files,secret)
            statement,proof,openings=[f.read_bytes() for f in files]
            sidecar_hash=digest("regtest/JAL3/sidecar/v1",bytes.fromhex(intent),canonical(manifest),statement,proof,openings)
            vouts.append((0,marker(b"J3X1",sidecar_hash)))
            raw=sign(payer,unsigned(inputs,vouts))
            conflict=sign(payer,unsigned(inputs,vouts,locktime=1))
            txid=payer.decoderawtransaction(raw)["txid"]
            conflict_id=payer.decoderawtransaction(conflict)["txid"]
            require(conflict_id!=txid,"conflicting transaction must have a distinct ID")
            for l in ledgers:
                tx=l.node.decoderawtransaction(raw)
                l.verify(tx,manifest,files)
                rejects(lambda: l.verify(l.node.decoderawtransaction(conflict),manifest,files),"sidecar hash")
                changed=copy.deepcopy(manifest)
                changed[1][0]=usdt
                rejects(lambda: l.verify(tx,changed,files),"asset order")
                changed=copy.deepcopy(manifest)
                changed[1][1]+=1
                rejects(lambda: l.verify(tx,changed,files),"asset balance")
                wrong=copy.deepcopy(tx)
                wrong["vin"][1]=wrong["vin"][0]
                rejects(lambda: l.verify(wrong,manifest,files),"spent or unknown")
            changed_registry=copy.deepcopy(registry)
            changed_registry[1]["symbol"]="USDT"
            rejects(lambda: Ledger(issuer,changed_registry,receipts,exe),"issuance terms")
            # An independently valid JAL3 body cannot replace the pinned roster.
            other=Path(private)/"other.seed"
            other_policy=cli(exe,"init-funded3-policy",other).stdout.strip()
            require(other_policy!=policy,"different roster")
            other_files=tuple(Path(private)/("other-"+f.name) for f in files)
            cli(exe,"prove-funded3",intent,*other_files,other)
            cli(exe,"verify-funded3",intent,*other_files,*labels,other_policy)
            require(cli(exe,"verify-funded3",intent,*other_files,*labels,policy,check=False).returncode!=0,
                    "independently valid other roster authorized")
            require(issuer.sendrawtransaction(raw)==txid,"mempool admission")
            issuer.generate(1)
            self.sync_all()
            for l in ledgers:
                l.apply(txid,manifest,files)
                rejects(lambda: l.apply(txid,manifest,files),"spent or unknown")
                try:
                    l.node.sendrawtransaction(conflict)
                except JSONRPCException as error:
                    require(error.error["code"] in (-25,-26) and
                            ("missing" in error.error["message"].lower() or "spent" in error.error["message"].lower()),
                            "unexpected native conflict result: "+str(error))
                    conflict_reason=error.error["message"]
                else:
                    raise AssertionError("native double spend entered mempool")
            paid={"FIRO":99_000_000,"USDC":60_000_000,"USDT":80_000_000,"token_carrier_firo_atoms":2*CARRIER}
            change={"FIRO":0,"USDC":40_000_000,"USDT":0,"token_carrier_firo_atoms":CARRIER}
            require(all(l.balances(target)==paid and l.balances(owner)==change for l in ledgers),
                    "final independently replayed balances")
            report={"network":"Firo regtest","test_token_symbols":["USDC","USDT"],"policy":policy,
                "receiver":receiver,"destination":destination,"genesis_records":registry,"receipt_txids":receipts,
                "before_offline_owner_atomic":initial,"recipient_after_atomic":paid,"change_after_atomic":change,
                "mixed_txid":txid,"mixed_block":confirmed(issuer,txid)["blockhash"],
                "native_input_atoms":COIN+3*CARRIER,"native_output_atoms":99_000_000+3*CARRIER,
                "fee_atoms":EXIT_FEE,"carrier_atoms_in_and_out":3*CARRIER,"transaction_bytes":len(bytes.fromhex(raw)),
                "sidecar_digest":sidecar_hash,"intent":intent,"output_manifest":manifest,
                "sidecar_file_bytes":dict(zip((f.name for f in files),map(len,(statement,proof,openings)))),
                "independent_node_verifications":2,"conflicting_txid":conflict_id,"native_double_spend":conflict_reason,
                "scope":"Transparent fixed-scenario client overlay. Daemons enforce FIRO script ownership and UTXOs. JAL3 uses a pre-pinned single-process research roster. Tokens are mock issuances."}
            (results/"result.json").write_text(json.dumps(report,indent=2)+"\n")
            (results/"mixed.hex").write_text(raw+"\n")
            print("PASS two-node funded three-asset transfer",txid,"native fee",EXIT_FEE,"atoms")


if __name__=="__main__":
    ThreeAssetFundedTest().main()
