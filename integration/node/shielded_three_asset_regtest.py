#!/usr/bin/env python3
"""Exercise the regtest consensus path for native FIRO and two shielded test assets."""
import hashlib
import json
import os
from decimal import Decimal
from pathlib import Path
import subprocess
import tempfile
import time

from test_framework.mininode import COutPoint, CTransaction, CTxIn, CTxOut, FromHex, ToHex
from test_framework.test_framework import BitcoinTestFramework
from test_framework.util import JSONRPCException, assert_equal, connect_nodes_bi, start_nodes


COIN = 100_000_000
FEE = 1_000_000
FIXED_ISSUANCE = (COIN, 100_000_000, 80_000_000)
EXPLICIT_ISSUANCE = (123_456_789, 123_456_789, 7_000_013)
NODE_ARGS = ["-usemnemonic=1", "-txindex=1"]


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def atoms(value):
    count = Decimal(str(value)) * COIN
    require(count == int(count), "fractional FIRO atom")
    return int(count)


def command(binary, *args, success=True):
    result = subprocess.run([str(binary), *map(str, args)], capture_output=True, text=True, timeout=900)
    if success and result.returncode:
        raise AssertionError(f"{Path(binary).name} {args[0]} failed ({result.returncode}): {result.stderr}")
    if not success and not result.returncode:
        raise AssertionError(f"{Path(binary).name} {args[0]} unexpectedly succeeded")
    return result


class ShieldedThreeAssetTest(BitcoinTestFramework):
    def __init__(self):
        super().__init__()
        self.num_nodes = 2
        self.setup_clean_chain = True

    def setup_network(self):
        self.nodes = start_nodes(2, self.options.tmpdir, extra_args=[NODE_ARGS, NODE_ARGS], timewait=300)
        connect_nodes_bi(self.nodes, 0, 1)
        self.is_network_split = False
        self.sync_all()

    def confirm(self, miner, txid):
        peer = self.nodes[1 - self.nodes.index(miner)]
        require(txid in miner.getrawmempool(), "transaction missing from miner's mempool")
        block_hash, = miner.generate(1)
        require(txid in miner.getblock(block_hash)["tx"], "transaction missing from generated block")
        delivery = peer.submitblock(miner.getblock(block_hash, 0))
        require(delivery in (None, "duplicate"), f"peer rejected the mined block: {delivery}")
        self.sync_all()
        for node in self.nodes:
            assert_equal(node.getbestblockhash(), block_hash)
            confirmed = node.getrawtransaction(txid, True)
            assert_equal(confirmed["blockhash"], block_hash)
            require(confirmed["confirmations"] >= 1, "unconfirmed transaction")
        return block_hash

    def reject_raw(self, raw, reason):
        observed = []
        for node in self.nodes:
            before = set(node.getrawmempool())
            try:
                node.sendrawtransaction(raw)
            except JSONRPCException as error:
                message = error.error["message"]
                require(reason in message, f"expected {reason!r}, received {message!r}")
                observed.append(message)
            else:
                raise AssertionError(f"consensus accepted case {reason!r}")
            assert_equal(set(node.getrawmempool()), before)
        return observed

    def reject_issuance(self, bundle, amounts=None, reason="asset issuance commitment"):
        if amounts is None:
            amounts = self.issuance if self.explicit else ()
        observed=[]
        for node in self.nodes:
            try:
                self.rpc(node,"bootstrap",bundle.hex(),*amounts)
            except JSONRPCException as error:
                message=error.error["message"]
                assert_equal(error.error["code"], -8)
                require(reason in message,message)
                observed.append(message)
            else:
                raise AssertionError("wrong issuance commitment accepted")
        return observed

    def explicit_funding_controls(self, issuer, chain, source, source_output, bundle):
        # Reconstruct the public native outputs independently. These funded
        # mutations go through raw transaction admission on each validator.
        native,usdc,usdt = self.issuance
        state = native.to_bytes(8,"little") + bytes([3]) + bundle + bytes([0])
        root = hashlib.sha256(b"FiroPQ/shielded-three-asset/state/v2"+bytes.fromhex(chain)+state).digest()
        carrier_script = bytes([36])+b"PQC"+bytes([6])+root+bytes([0x75,0x51])
        source_amount = atoms(source_output["value"])
        def candidate(public_amounts, extra_change=0):
            tx=CTransaction()
            tx.nVersion=3
            tx.nType=22
            tx.vin=[CTxIn(COutPoint(int(source,16),0),b"",0xffffffff)]
            tx.vout=[CTxOut(native,carrier_script),
                     CTxOut(source_amount-native-FEE+extra_change,bytes.fromhex(source_output["scriptPubKey"]["hex"]))]
            fields=b"".join(amount.to_bytes(8,"little") for amount in public_amounts)
            tx.vExtraPayload=b"PQA"+bytes([3])+bytes(10)+fields+bundle
            signed=issuer.signrawtransaction(ToHex(tx))
            require(signed["complete"],"authorized mint source signature missing")
            return signed["hex"]
        for label,amounts,change in (
            ("raw_declared_token_amount_mismatch",(native,usdc+1,usdt),0),
            ("raw_zero_token_supply",(native,usdc,0),0),
            ("raw_native_fee_short_one_atom",self.issuance,1),
        ):
            self.controls[label]=self.reject_raw(candidate(amounts,change),"pq-invalid-asset-transition")
        return carrier_script.hex()

    def make_notes(self, directory, chain, plan, issuance=False):
        directory.mkdir()
        result = []
        for i, (address, asset, amount) in enumerate(plan):
            note = directory / f"output-{i}.bin"
            opening = directory / f"opening-{i}.bin"
            command(self.wallet, "issue" if issuance else "pay", chain, address, asset, amount, note, opening)
            self.check_opening(opening, asset, amount)
            result.append(note.read_bytes())
        return result

    def check_opening(self, file, asset, amount):
        opening = file.read_bytes()
        assert_equal(len(opening), 137 if self.version == 6 else 201)
        assert_equal(opening[0], asset)
        assert_equal(int.from_bytes(opening[1:9], "little"), amount)

    def scan(self, chain, wallet, ledger, index, asset, amount, target, address_index=0):
        note = ledger / f"note-{index}.bin"
        opening = target / f"{wallet.name}-{index}.bin"
        recovered=command(self.wallet, "open", chain, wallet, note, opening)
        if self.version==6:
            assert_equal(json.loads(recovered.stdout)["address_index"],address_index)
        self.check_opening(opening, asset, amount)
        return opening

    def rpc(self, node, method, *args):
        if self.shared and method == "raw":
            return node.pqasset7raw(*args)
        return getattr(node, ("pqasset6" if self.version == 6 else "pqasset") + method)(*args)

    def same_state(self):
        # Compare the two persisted UTXO sets as well as the carrier. The pinned
        # Firo gettxout can return a cleared cache entry until the next flush.
        a,b=(node.gettxoutsetinfo() for node in self.nodes)
        assert_equal(a["bestblock"], b["bestblock"])
        assert_equal(a["hash_serialized_2"], b["hash_serialized_2"])
        state = self.rpc(self.nodes[0], "pool")
        assert_equal(state, self.rpc(self.nodes[1], "pool"))
        return state

    @staticmethod
    def export_notes(state, directory):
        directory.mkdir()
        for i, note in enumerate(state["notes"]):
            (directory / f"note-{i}.bin").write_bytes(bytes.fromhex(note))

    def check_state(self, previous, current, notes, fee, txid):
        assert_equal(current["notes"], previous["notes"] + [b.hex() for b in notes])
        old_tags, new_tags = set(previous["tags"]), set(current["tags"])
        require(old_tags <= new_tags, "spent tags disappeared")
        added = new_tags - old_tags
        assert_equal(len(added), 3)
        assert_equal(len(current["tags"]), len(previous["tags"]) + 3)
        require(all(len(bytes.fromhex(h)) == (48 if self.version == 6 else 64) for h in added), "malformed packed nullifier")
        assert_equal(current["pool_atomic"], previous["pool_atomic"] - fee)
        assert_equal(current["txid"], txid)
        require(current["root"] != previous["root"], "successful transfer preserved previous state root")
        return added

    def authorize(self, state, ledger, wallet, slots, indices, outputs, name, missing_device=False, prover=None):
        prover = self.prover if prover is None else prover
        draft, frame = self.private / (name+".draft"), self.private / (name+".frame")
        args = [state["chain"], state["root"], state["prevout_id"], FEE, wallet,
                *slots, ",".join(map(str,indices)), ledger, outputs, draft]
        digest = command(prover, "draft", *args).stdout.strip()
        require(len(bytes.fromhex(digest)) == 32, "invalid operator review digest")
        for n, slot in enumerate(slots):
            # Reopen the complete plan (including amounts, recipients' encrypted
            # notes, public state, fee and local openings) before each approval.
            assert_equal(command(prover, "review", *args).stdout.strip(), digest)
            command(prover, "approve", wallet/f"device-{slot}", digest)
            if n == 0 and missing_device:
                missing = command(prover, "sign", *args, frame, success=False)
                require(not frame.exists(), "one signer created a spend frame")
                self.controls["one_signer"] = missing.stderr.strip()[-320:]
        start = time.monotonic()
        stats = json.loads(command(prover, "sign", *args, frame).stdout)
        stats["prover_wall_ms"] = round(1000*(time.monotonic()-start), 3)
        check_start = time.monotonic()
        command(prover,"verify",state["chain"],state["root"],state["prevout_id"],ledger,frame)
        stats["verifier_wall_ms"] = round(1000*(time.monotonic()-check_start), 3)
        details = json.loads(command(prover,"inspect",frame).stdout)
        assert_equal(details["fee"], FEE)
        if self.shared and prover == self.prover:
            assert_equal(frame.read_bytes()[:4], b"S3T3")
            assert_equal(len(details["membership_bytes"]), 1)
            require(details["membership_bytes"][0] > 0, "empty joint input proof")
        assert_equal(stats["frame_bytes"], frame.stat().st_size)
        stats.update(case=name, signer_slots=list(slots), previous_root=state["root"], **details)
        return frame.read_bytes(), stats

    @staticmethod
    def replace_in_payload(raw, before, after):
        tx = FromHex(CTransaction(), raw)
        require(tx.vExtraPayload.count(before) == 1 and len(before) == len(after), "mutation field ambiguity")
        tx.vExtraPayload = tx.vExtraPayload.replace(before, after, 1)
        return ToHex(tx)

    def controls_before_spend(self, state, raw, frame, outputs, bob_address, token_amount):
        tx = FromHex(CTransaction(), raw)
        require(tx.vExtraPayload.endswith(frame), "missing transfer frame")
        tx.vout[0].nValue += 1
        self.controls["native_carrier_one_atom"] = self.reject_raw(ToHex(tx), "pq-invalid-asset-transition")
        corrupted = frame[:-1] + bytes([frame[-1] ^ 1])
        self.controls["changed_proof"] = self.reject_raw(self.replace_in_payload(raw, frame, corrupted),
                                                        "pq-invalid-asset-transition")
        assert_equal(frame[:4], b"S3T3" if self.shared else (b"S3T2" if self.version == 6 else b"S3T1"))
        if self.shared:
            tx = FromHex(CTransaction(), raw)
            assert_equal(tx.nType, 24)
            assert_equal(tx.vExtraPayload[:4], b"PQA\x04")
            tx.nType = 23
            self.controls["new_payload_in_old_type"] = self.reject_raw(ToHex(tx), "pq-invalid-asset-transition")
            tx.vExtraPayload = b"PQA\x02" + tx.vExtraPayload[4:]
            self.controls["shared_frame_in_old_payload"] = self.reject_raw(ToHex(tx), "pq-invalid-asset-transition")
            tx.nType = 24
            self.controls["old_payload_in_new_type"] = self.reject_raw(ToHex(tx), "pq-invalid-asset-transition")
        assert_equal(int.from_bytes(frame[4:12], "little"), FEE)
        altered_fee = frame[:4]+(FEE+1).to_bytes(8,"little")+frame[12:]
        self.controls["altered_proved_native_fee"] = self.reject_raw(
            self.rpc(self.nodes[0],"raw",altered_fee.hex()),"pq-invalid-asset-transition")
        note, opening = self.private/"inflation-note", self.private/"inflation-opening"
        command(self.wallet,"pay",state["chain"],bob_address,1,token_amount+1,note,opening)
        self.controls["substituted_inflated_token_output"] = self.reject_raw(
            self.replace_in_payload(raw, outputs[1], note.read_bytes()), "pq-invalid-asset-transition")

    def run_test(self):
        self.version = int(os.environ.get("SHIELDED_SUITE_VERSION", "5"))
        require(self.version in (5,6),"unknown shielded suite")
        self.proof_version = int(os.environ.get("SHIELDED_PROOF_VERSION", str(self.version)))
        require(self.proof_version == self.version or (self.version, self.proof_version) == (6,7),
                "unknown proof version for wallet suite")
        self.shared = self.proof_version == 7
        if self.shared:
            self.v6_prover = Path(os.environ["SHIELDED_V6_TRANSFER_TOOL"]).resolve()
        mode=os.environ.get("SHIELDED_ISSUANCE","explicit" if self.version==6 else "fixed")
        require(mode in ("fixed","explicit") and (self.version==6 or mode=="fixed"),"invalid issuance mode")
        self.explicit = mode=="explicit"
        self.issuance = EXPLICIT_ISSUANCE if self.explicit else FIXED_ISSUANCE
        native,usdc,usdt = self.issuance
        alice_change = 1 if self.explicit else 40_000_000
        bob_usdc = usdc - alice_change
        first_return_usdc = 1 if self.explicit else bob_usdc//2
        self.wallet = Path(os.environ["SHIELDED_WALLET_TOOL"]).resolve()
        self.prover = Path(os.environ["SHIELDED_TRANSFER_TOOL"]).resolve()
        result = Path(os.environ["SHIELDED_RESULTS"]).resolve()
        result.mkdir(parents=True, exist_ok=False)
        issuer, peer = self.nodes
        issuer.generate(501)
        self.sync_all()
        bootstrap = self.same_state()
        chain = bootstrap["chain"]
        assert_equal(bootstrap["notes"], [])
        assert_equal(bootstrap["tags"], [])
        assert_equal(bootstrap["pool_atomic"], 0)
        self.controls = {}
        with tempfile.TemporaryDirectory(prefix="shielded-3-asset-") as private:
            self.private = Path(private)
            alice, bob = self.private/"alice", self.private/"bob"
            alice_address, bob_address = self.private/"alice.addr", self.private/"bob.addr"
            for wallet,addr in ((alice,alice_address),(bob,bob_address)):
                command(self.wallet,"init",chain,wallet,addr)
            alice_child,bob_child=alice_address,bob_address
            if self.version==6:
                old_views=(self.private/"bob-before-7.ivk",self.private/"bob-before-7.fvk")
                for export,path in zip(("export-ivk","export-fvk"),old_views):
                    command(self.wallet,export,chain,bob,path)
                alice_child,bob_child=self.private/"alice-1.addr",self.private/"bob-7.addr"
                for wallet,first,index,child in ((alice,alice_address,1,alice_child),(bob,bob_address,7,bob_child)):
                    command(self.wallet,"address",chain,wallet,index,child)
                    require(child.read_bytes()!=first.read_bytes(),"published diversified addresses coincide")
                bob_ivk,bob_fvk=self.private/"bob.ivk",self.private/"bob.fvk"
                command(self.wallet,"export-ivk",chain,bob,bob_ivk)
                command(self.wallet,"export-fvk",chain,bob,bob_fvk)
                # Keep a funded v5 carrier live throughout the v6 run, on the same chain.
                old_tool=Path(os.environ["SHIELDED_V5_WALLET_TOOL"]).resolve()
                old_address=self.private/"v5.addr"
                command(old_tool,"init",chain,self.private/"v5",old_address)
                old_bundle=[]
                for asset,amount in enumerate((COIN,100_000_000,80_000_000)):
                    record=self.private/f"v5-note-{asset}"
                    command(old_tool,"issue",chain,old_address,asset,amount,record,self.private/f"v5-opening-{asset}")
                    old_bundle.append(record.read_bytes())
                old_txid=issuer.pqassetbootstrap(b"".join(old_bundle).hex())
                self.confirm(issuer,old_txid)
                self.legacy=issuer.pqassetpool()
                assert_equal(self.legacy,peer.pqassetpool())
                assert_equal(self.legacy["txid"],old_txid)
                assert_equal(self.legacy["notes"],[note.hex() for note in old_bundle])
                assert_equal(self.same_state(),bootstrap)
            # Both recipient wallets are offline. Issuance and each subsequent
            # sender use only the recipient's exported reusable address.
            alice_parked, bob_parked = self.private/"offline-a", self.private/"offline-b"
            alice.rename(alice_parked)
            bob.rename(bob_parked)
            genesis_terms=[(alice_address,i,amount) for i,amount in enumerate(self.issuance)]
            genesis=self.make_notes(self.private/"issuance",chain,genesis_terms,issuance=True)
            bundle=b"".join(genesis)
            # Moving USDC and USDT commitments into the wrong issuance slots
            # must fail even when the wallet controls the funding outpoint.
            self.controls["wrong_issuance_commitment"]=self.reject_issuance(genesis[0]+genesis[2]+genesis[1])
            if self.version==6:
                forged=bytearray(genesis[0])
                assert_equal(forged[:4],b"SPN2")
                # SPN2 encodes 256 owner bytes and two rows of 128 bytes each.
                start=4+256+128
                word=int.from_bytes(forged[start:start+2],"little")
                forged[start:start+2]=(1 if word==0 else 0).to_bytes(2,"little")
                self.controls["changed_second_commitment_row"]=self.reject_issuance(bytes(forged)+genesis[1]+genesis[2])
            if self.explicit:
                authority=issuer.getblock(issuer.getblockhash(5))["tx"][0]
                unspent=issuer.gettxout(authority,0,False)
                source_atoms=atoms(unspent["value"])
                expected_carrier=self.explicit_funding_controls(issuer,chain,authority,unspent,bundle)
                for label,amounts,reason in (
                    ("zero_test_issuance",(native,0,usdt),"asset issuance amount"),
                    ("negative_test_issuance",(native,usdc,-1),"asset issuance amount"),
                    ("fractional_test_issuance",(native,"1.5",usdt),"asset issuance amount"),
                    ("noncanonical_test_issuance",(native,"01",usdt),"asset issuance amount"),
                    ("token_integer_overflow",(native,str(2**64),usdt),"asset issuance amount"),
                    ("native_money_range",(21_000_000*COIN+1,usdc,usdt),"asset native issuance amount"),
                    ("insufficient_native_funding",(source_atoms-FEE+1,usdc,usdt),"asset bootstrap reserve"),
                    ("one_atom_issuance_mismatch",(native,usdc+1,usdt),"asset issuance commitment"),
                    ("implicit_fixed_vector_with_variable_notes",(),"asset issuance commitment"),
                ):
                    self.controls[label]=self.reject_issuance(bundle,amounts,reason)
                for i,amount in enumerate(self.issuance):
                    note=self.private/"issuance"/f"output-{i}.bin"
                    command(self.wallet,"verify-issuance",chain,note,i,amount)
                    command(self.wallet,"verify-issuance",chain,note,i,amount+1,success=False)
                assert_equal(self.same_state(),bootstrap)
            # Exercise both JSON integer and canonical string forms at the public RPC.
            arguments=(native,str(usdc),str(usdt)) if self.explicit else ()
            receipt=self.rpc(issuer,"bootstrap",bundle.hex(),*arguments)
            self.confirm(issuer,receipt)
            funded=self.same_state()
            assert_equal(funded["notes"],[n.hex() for n in genesis])
            assert_equal(funded["tags"],[])
            assert_equal(funded["txid"],receipt)
            assert_equal(funded["pool_atomic"],native)
            for node in self.nodes:
                tx=node.getrawtransaction(receipt,True)
                source=node.getblock(node.getblockhash(self.version-1))["tx"][0]
                assert_equal([(v["txid"],v["vout"]) for v in tx["vin"]],[(source,0)])
                if self.explicit:
                    assert_equal(tx["vout"][0]["scriptPubKey"]["hex"],expected_carrier)
                source_output=node.getrawtransaction(source,True)["vout"][0]
                source_atoms=atoms(source_output["value"])
                assert_equal(atoms(node.gettxout(receipt,funded["vout"],False)["value"]),native)
                assert_equal(atoms(tx["vout"][1]["value"]),source_atoms-native-FEE)
                assert_equal(tx["vout"][1]["scriptPubKey"]["hex"],source_output["scriptPubKey"]["hex"])
                minted=FromHex(CTransaction(),node.getrawtransaction(receipt))
                assert_equal(minted.nType,22 if self.version==6 else 20)
                version=3 if self.explicit else self.version-4
                declared=b"".join(n.to_bytes(8,"little") for n in self.issuance) if self.explicit else b""
                assert_equal(minted.vExtraPayload,b"PQA"+bytes([version])+bytes(10)+declared+bundle)
                require(node.gettxout(source,0,False) is None,"native collateral input still unspent")
            # This otherwise identical issuance spends an actual, independently
            # signed, unspent coinbase outside the singleton authority slot.
            alternative=FromHex(CTransaction(),issuer.getrawtransaction(receipt))
            alt_source=issuer.getblock(issuer.getblockhash(self.version))["tx"][0]
            alternative.vin[0].prevout.hash=int(alt_source,16)
            alternative.vin[0].scriptSig=b""
            resigned=issuer.signrawtransaction(ToHex(alternative))
            require(resigned["complete"],"alternative funding input signature missing")
            self.controls["unauthorized_issuance_outpoint"]=self.reject_raw(resigned["hex"],"pq-invalid-asset-transition")
            alice_parked.rename(alice)
            ledger0=self.private/"ledger0"
            self.export_notes(funded,ledger0)
            for i,(_,asset,amount) in enumerate(genesis_terms):
                self.scan(chain,alice,ledger0,i,asset,amount,self.private)
            # Change is a distinct encrypted output to Alice's original address.
            terms=[(bob_address,0,native-FEE),(bob_child,1,bob_usdc),
                   (alice_address,1,alice_change),(bob_address,2,usdt)]
            outputs_dir=self.private/"outputs"
            outputs=self.make_notes(outputs_dir,chain,terms)
            require(not bob.exists() and bob_parked.is_dir(),"recipient wallet came online before AB sent")
            frame,ab=self.authorize(funded,ledger0,alice,(0,1),(0,1,2),outputs_dir,"AB",missing_device=True)
            raw=self.rpc(issuer,"raw",frame.hex())
            self.controls_before_spend(funded,raw,frame,outputs,bob_address,bob_usdc)
            if self.version==6:
                # A valid v6 frame and reserve cannot authorize a v5 outpoint.
                cross=FromHex(CTransaction(),raw)
                cross.vin[0].prevout.hash=int(self.legacy["txid"],16)
                # Keep the transparent value within the *legacy* reserve so
                # both nodes reach the carrier/statement validation itself.
                cross.vout[0].nValue=self.legacy["pool_atomic"]-FEE
                self.controls["v6_against_funded_v5"]=self.reject_raw(ToHex(cross),"pq-invalid-asset-transition")
                # Replacing the type must also fail before its payload is routed.
                cross=FromHex(CTransaction(),raw)
                cross.nType=21
                self.controls["legacy_type_on_v6_marker"]=self.reject_raw(ToHex(cross),"pq-asset-shape")
                ordinary=issuer.createrawtransaction(
                    [{"txid":funded["txid"],"vout":funded["vout"]}],
                    {issuer.getnewaddress():Decimal(native-FEE)/COIN})
                self.controls["ordinary_carrier_spend"]=self.reject_raw(ordinary,"pq-carrier-spend")
            before=issuer.gettxout(funded["txid"],funded["vout"],False)
            if self.shared:
                # A second authorized pair can form a different proof against
                # this state while both nodes are still at the funding block.
                pending,pending_stats=self.authorize(funded,ledger0,alice,(0,2),(0,1,2),outputs_dir,"AC-pending")
                assert_equal(pending_stats["tags"],ab["tags"])
                pending_raw=self.rpc(peer,"raw",pending.hex())
                require(pending_raw != raw,"alternate pair produced the same transaction")
            txid=peer.sendrawtransaction(raw)
            if self.shared:
                # Explicitly submit to each validator; test policy can suppress
                # relay for the large research transactions.
                if txid not in issuer.getrawmempool():
                    assert_equal(issuer.sendrawtransaction(raw),txid)
                self.controls["alternate_pair_pending"]=self.reject_raw(pending_raw,"txn-mempool-conflict")
            self.confirm(peer,txid)
            paid=self.same_state()
            assert_equal(self.check_state(funded,paid,outputs,FEE,txid),set(ab["tags"]))
            ab.update(txid=txid,transaction_bytes=len(bytes.fromhex(raw)))
            for node in self.nodes:
                assert_equal(node.gettxout(funded["txid"],funded["vout"],False),None)
                after=node.gettxout(txid,paid["vout"],False)
                assert_equal(atoms(before["value"])-atoms(after["value"]),FEE)
            ledger1=self.private/"ledger1"
            self.export_notes(paid,ledger1)
            # The same originals are still members of the authenticated history.
            # Reprove them at the new root with a different authorized pair.
            retry_dir=self.private/"retry-outputs"
            self.make_notes(retry_dir,chain,terms)
            retry,ac=self.authorize(paid,ledger1,alice,(0,2),(0,1,2),retry_dir,"AC-retry")
            assert_equal(ac["tags"],ab["tags"])
            conflict=self.rpc(peer,"raw",retry.hex())
            self.controls["AC_fresh_conflict"]=self.reject_raw(conflict,"pq-asset-duplicate-tag")
            ac["transaction_bytes"]=len(bytes.fromhex(conflict))
            if self.shared:
                old,old_stats=self.authorize(paid,ledger1,alice,(0,2),(0,1,2),retry_dir,
                                             "v6-after-shared",prover=self.v6_prover)
                assert_equal(old_stats["tags"],ab["tags"])
                self.controls["v6_after_shared_spend"]=self.reject_raw(peer.pqasset6raw(old.hex()),
                                                                      "pq-asset-duplicate-tag")
            assert_equal(paid,self.same_state())
            if self.version==6:
                # These exported capabilities predate child 7. Both still
                # recover the same wallet's confirmed receipts at child 0.
                for view in old_views:
                    old=json.loads(command(self.wallet,"scan",chain,view,ledger1/"note-3.bin").stdout)
                    assert_equal((old["address_index"],old["asset"],old["amount"]),(0,0,native-FEE))
                    command(self.wallet,"scan",chain,view,ledger1/"note-4.bin",success=False)
                self.controls["issued_address_snapshots"]={"before_export":[0],"after_export":[0,7],
                    "scan_before_issuance_refused_child":7,"view_types":["IVK","FVK"]}
                observed_tags=[]
                for i,child in ((3,0),(4,7),(6,0)):
                    note=ledger1/f"note-{i}.bin"
                    iv=json.loads(command(self.wallet,"scan",chain,bob_ivk,note).stdout)
                    fv=json.loads(command(self.wallet,"scan",chain,bob_fvk,note).stdout)
                    _,asset,amount=terms[i-3]
                    for view in (iv,fv):
                        assert_equal((view["address_index"],view["asset"],view["amount"]),(child,asset,amount))
                    require("nullifier" not in iv,"incoming-only view exported a nullifier")
                    require(len(bytes.fromhex(fv["nullifier"]))==48,"full-view packed tag width")
                    observed_tags.append(fv["nullifier"])
                command(self.wallet,"scan",chain,bob_ivk,ledger1/"note-5.bin",success=False)
            bob_parked.rename(bob)
            for i in (3,4,6):
                _,asset,amount=terms[i-3]
                self.scan(chain,bob,ledger1,i,asset,amount,self.private,7 if i==4 else 0)
            self.scan(chain,alice,ledger1,5,1,alice_change,self.private)
            unreachable=self.private/"wrong-wallet-opening"
            command(self.wallet,"open",chain,alice,ledger1/"note-3.bin",unreachable,success=False)
            require(not unreachable.exists(),"wrong wallet recovered the other recipient's note")
            alice.rename(alice_parked)
            returned_terms=[(alice_address,0,native-2*FEE),(alice_child,1,first_return_usdc),
                            (alice_address,1,bob_usdc-first_return_usdc),(alice_address,2,usdt)]
            returned_dir=self.private/"return"
            returned_notes=self.make_notes(returned_dir,chain,returned_terms)
            require(not alice.exists() and alice_parked.is_dir(),"recipient wallet came online before BC sent")
            follow,bc=self.authorize(paid,ledger1,bob,(1,2),(3,4,6),returned_dir,"BC-return")
            if self.version==6:
                assert_equal(observed_tags,bc["tags"])
                self.controls["recipient_views"]={"indices":[0,7,0],"ivk_recovered":3,"fvk_spent_tag_matches":3}
            next_raw=self.rpc(peer,"raw",follow.hex())
            next_tx=issuer.sendrawtransaction(next_raw)
            return_block=self.confirm(issuer,next_tx)
            final=self.same_state()
            assert_equal(self.check_state(paid,final,returned_notes,FEE,next_tx),set(bc["tags"]))
            require(set(bc["tags"]).isdisjoint(ab["tags"]),"fresh outputs reused a spent tag")
            bc.update(txid=next_tx,transaction_bytes=len(bytes.fromhex(next_raw)))
            ledger2=self.private/"ledger2"
            self.export_notes(final,ledger2)
            alice_parked.rename(alice)
            for i,(_,asset,amount) in enumerate(returned_terms):
                self.scan(chain,alice,ledger2,7+i,asset,amount,self.private,1 if i==1 else 0)
            for node in self.nodes:
                carrier=node.gettxout(next_tx,final["vout"],False)
                assert_equal(atoms(carrier["value"]),native-2*FEE)
            # Replay active-chain state from each node's own authenticated UTXO
            # view across a disconnect and reconnect of the funded return.
            for node in self.nodes:
                node.invalidateblock(return_block)
            assert_equal(self.same_state(),paid)
            for node in self.nodes:
                previous=node.gettxout(paid["txid"],paid["vout"],False)
                assert_equal(atoms(previous["value"]),paid["pool_atomic"])
                assert_equal(node.gettxout(next_tx,final["vout"],False),None)
            for node in self.nodes:
                node.reconsiderblock(return_block)
            self.sync_all()
            assert_equal(self.same_state(),final)
            for node in self.nodes:
                assert_equal(node.getbestblockhash(),return_block)
                assert_equal(node.gettxout(paid["txid"],paid["vout"],False),None)
                assert_equal(atoms(node.gettxout(next_tx,final["vout"],False)["value"]),final["pool_atomic"])
            self.controls["reorg"]={"block":return_block,"rolled_back_root":paid["root"],
                                    "restored_root":final["root"],"validators":2}
            if self.version==6:
                for node in self.nodes:
                    assert_equal(node.pqassetpool(),self.legacy)
                    assert_equal(atoms(node.gettxout(self.legacy["txid"],0,False)["value"]),COIN)
            if self.shared:
                # Confirm a historical-format spend on the same carrier. A
                # freshly proven v7 retry must see the same three spent tags.
                indices=(7,9,10)
                back_usdc=bob_usdc-first_return_usdc
                extra_terms=[(bob_address,0,native-3*FEE),(bob_child,1,back_usdc-1),
                             (alice_address,1,1),(bob_address,2,usdt)]
                extra_dir=self.private/"cross-version-outputs"
                extra_notes=self.make_notes(extra_dir,chain,extra_terms)
                old,old_stats=self.authorize(final,ledger2,alice,(0,1),indices,extra_dir,
                                              "confirmed-v6",prover=self.v6_prover)
                old_raw=issuer.pqasset6raw(old.hex())
                old_txid=issuer.sendrawtransaction(old_raw)
                self.confirm(issuer,old_txid)
                mixed=self.same_state()
                assert_equal(self.check_state(final,mixed,extra_notes,FEE,old_txid),set(old_stats["tags"]))
                ledger3=self.private/"ledger3"
                self.export_notes(mixed,ledger3)
                mixed_retry_dir=self.private/"mixed-retry-outputs"
                self.make_notes(mixed_retry_dir,chain,extra_terms)
                again,again_stats=self.authorize(mixed,ledger3,alice,(1,2),indices,mixed_retry_dir,"shared-after-v6")
                assert_equal(again_stats["tags"],old_stats["tags"])
                self.controls["shared_after_v6_spend"]=self.reject_raw(peer.pqasset7raw(again.hex()),
                                                                      "pq-asset-duplicate-tag")
                assert_equal(mixed,self.same_state())
                # The small three- and seven-note histories use a base case.
                # With 15 distinct funded notes, this accepted spend also
                # exercises the shared recursion on each node.
                deep_terms=[(alice_address,0,native-4*FEE),(alice_child,1,back_usdc-2),
                            (bob_address,1,1),(alice_address,2,usdt)]
                deep_dir=self.private/"recursive-return"
                deep_notes=self.make_notes(deep_dir,chain,deep_terms)
                deep,depth_stats=self.authorize(mixed,ledger3,bob,(0,2),(11,12,14),deep_dir,"AC-recursive")
                deep_raw=peer.pqasset7raw(deep.hex())
                deep_txid=peer.sendrawtransaction(deep_raw)
                self.confirm(peer,deep_txid)
                final=self.same_state()
                assert_equal(self.check_state(mixed,final,deep_notes,FEE,deep_txid),set(depth_stats["tags"]))
                depth_stats.update(txid=deep_txid,transaction_bytes=len(bytes.fromhex(deep_raw)),
                                   funded_headers=len(mixed["notes"]))
                ledger4=self.private/"ledger4"
                self.export_notes(final,ledger4)
                deep_retry_dir=self.private/"recursive-retry-outputs"
                self.make_notes(deep_retry_dir,chain,deep_terms)
                replay,replay_stats=self.authorize(final,ledger4,bob,(0,1),(11,12,14),deep_retry_dir,"AB-recursive-retry")
                assert_equal(replay_stats["tags"],depth_stats["tags"])
                replay_raw=issuer.pqasset7raw(replay.hex())
                self.controls["recursive_fresh_pair_conflict"]=self.reject_raw(replay_raw,"pq-asset-duplicate-tag")
                replay_stats.update(funded_headers=len(final["notes"]),transaction_bytes=len(bytes.fromhex(replay_raw)))
                assert_equal(final,self.same_state())
                self.controls["mixed_history"]={"confirmed_v6":old_txid,"confirmed_shared":[txid,next_tx,deep_txid],
                                               "historical_notes":len(final["notes"]),"spent_tags":len(final["tags"])}
            report={"suite_version":self.version,"issuance_mode":mode,"bootstrap_payload_version":version,
                    "bootstrap_txid":receipt,"bootstrap_native_atoms":native,"bootstrap_fee_atoms":FEE,
                    "bootstrap_source_atoms":source_atoms,"bootstrap_change_atoms":source_atoms-native-FEE,
                    "test_asset_decimals":6,"issued_test_token_atoms":[usdc,usdt],
                    "recipient_atoms":[native-FEE,bob_usdc,usdt],"change_test_usdc_atoms":alice_change,
                    "per_transfer_native_fee_atoms":FEE,
                    "return_to_original_offline_address_atoms":[amount for _,_,amount in returned_terms],
                    "independent_nodes":2,"final_ledger_notes":len(final["notes"]),"final_spent_tags":len(final["tags"]),
                    "final_collateral_atoms":final["pool_atomic"],"controls":self.controls,"attempts":[ab,ac,bc]}
            if self.shared:
                report["proof_version"]=self.proof_version
                report["binary_sha256"]={}
                for path in (Path(os.environ["FIROD"]),self.wallet,self.v6_prover,self.prover):
                    digest=hashlib.sha256()
                    with path.open("rb") as binary:
                        for block in iter(lambda: binary.read(1024*1024),b""):
                            digest.update(block)
                    report["binary_sha256"][path.name]=digest.hexdigest()
                report["offline_receipts"]={"AB_addresses":[0,7,0],"BC_addresses":[0,1,0,0],
                                            "recipient_wallet_parked_at_send":True}
                report["attempts"].extend([depth_stats,replay_stats])
            (result/"result.json").write_text(json.dumps(report,indent=2)+"\n")
            print("PASS two-node shielded three-asset transfers",txid,next_tx,flush=True)


if __name__=="__main__":
    ShieldedThreeAssetTest().main()
