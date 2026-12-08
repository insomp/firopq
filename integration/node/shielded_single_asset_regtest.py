#!/usr/bin/env python3
"""Two validators, three variable-amount single-asset payments and fee accounting."""
import hashlib
import json
from decimal import Decimal
import os
from pathlib import Path
import tempfile
import time

from test_framework.mininode import CTransaction, CTxOut, FromHex, ToHex
from test_framework.util import JSONRPCException, assert_equal, connect_nodes_bi, start_nodes
from shielded_three_asset_regtest import (
    FEE as LEGACY_FEE, NODE_ARGS, ShieldedThreeAssetTest, atoms, command, require,
)


# (input atoms, paid atoms, fee atoms, signing pair), in FIRO, test USDC and test USDT order.
PAYMENTS = (
    (123_456_789, 120_000_037, 1_000_000, (0, 1)),
    (234_567_891, 234_567_000, 317, (0, 2)),
    (7_000_013, 6_123_456, 347, (1, 2)),
)


class SingleAssetFeeTest(ShieldedThreeAssetTest):
    def setup_network(self):
        policy = NODE_ARGS + ["-blockmintxfee=0", "-relaypriority=0"]
        self.nodes = start_nodes(2, self.options.tmpdir, extra_args=[policy, policy], timewait=300)
        connect_nodes_bi(self.nodes, 0, 1)
        self.is_network_split = False
        self.sync_all()

    def sign_one(self, state, ledger, wallet, pair, index, outputs, asset, fee, case, require_both=False):
        draft, frame = (self.private / (case + suffix) for suffix in (".draft", ".frame"))
        args = (state["chain"], state["root"], state["prevout_id"], asset, fee, wallet,
                *pair, index, ledger, outputs, draft)
        intent = command(self.prover, "draft", *args).stdout.strip()
        require(len(bytes.fromhex(intent)) == 32, "invalid v8 intent digest")
        for slot in pair:
            assert_equal(command(self.prover, "review", *args).stdout.strip(), intent)
            command(self.prover, "approve", wallet/f"device-{slot}", intent)
            if require_both and slot == pair[0]:
                failed = command(self.prover, "sign", *args, frame, success=False)
                assert_equal(failed.returncode, 1)
                require(not frame.exists(), "one approved device published a payment")
                self.controls["one_approval_refused"] = True
        start = time.monotonic()
        stats = json.loads(command(self.prover, "sign", *args, frame).stdout)
        stats["prove_wall_ms"] = round((time.monotonic()-start)*1000, 3)
        start = time.monotonic()
        command(self.prover, "verify", state["chain"], state["root"], state["prevout_id"], ledger, frame)
        stats["verify_wall_ms"] = round((time.monotonic()-start)*1000, 3)
        fields = json.loads(command(self.prover, "inspect", frame).stdout)
        raw = frame.read_bytes()
        assert_equal(raw[:4], b"S1T8")
        assert_equal(len(raw), stats["frame_bytes"])
        assert_equal((fields["fee_asset"], fields["fee"]), (asset, fee))
        assert_equal(len(fields["tags"]), 1)
        assert_equal(len(bytes.fromhex(fields["tags"][0])), 48)
        stats.update(case=case, signer_slots=list(pair), input_index=index,
                     input_root=state["root"], funded_headers=len(state["notes"]), **fields)
        return raw, stats

    def admit_both(self, raw):
        txid = self.nodes[0].sendrawtransaction(raw)
        if txid not in self.nodes[1].getrawmempool():
            assert_equal(self.nodes[1].sendrawtransaction(raw), txid)
        return txid

    @staticmethod
    def receipt_script(asset, fee):
        return b"\x0dPQF\x01" + bytes([asset]) + fee.to_bytes(8, "little") + b"\x75\x51"

    def check_accounting(self, before, after, notes, stats, raw, txid):
        assert_equal(after["notes"], before["notes"] + [n.hex() for n in notes])
        assert_equal(set(after["tags"])-set(before["tags"]), set(stats["tags"]))
        assert_equal(len(after["tags"]), len(before["tags"])+1)
        require(set(before["tags"]) <= set(after["tags"]), "previous spent tags disappeared")
        assert_equal(after["txid"], txid)
        require(after["root"] != before["root"], "payment failed to advance root")
        asset, fee = stats["fee_asset"], stats["fee"]
        assert_equal(after["pending_token_claims"], before["pending_token_claims"] + int(asset != 0))
        expected_reserve = before["pool_atomic"] - (fee if asset == 0 else 0)
        assert_equal(after["pool_atomic"], expected_reserve)
        tx = FromHex(CTransaction(), raw)
        assert_equal(tx.nType, 25)
        assert_equal(tx.vExtraPayload[:4], b"PQA\x05")
        assert_equal(tx.vout[0].nValue, expected_reserve)
        assert_equal(len(tx.vout), 1 if asset == 0 else 2)
        if asset:
            receipt = tx.vout[1]
            assert_equal((receipt.nValue, bytes(receipt.scriptPubKey)), (0, self.receipt_script(asset, fee)))
        for node in self.nodes:
            confirmed = node.getrawtransaction(txid, True)
            assert_equal(atoms(confirmed["vout"][0]["value"]), expected_reserve)
            assert_equal(atoms(node.gettxout(txid, 0, False)["value"]), expected_reserve)
            assert_equal(node.gettxout(before["txid"], before["vout"], False), None)
        stats.update(txid=txid, transaction_bytes=len(bytes.fromhex(raw)),
                     native_reserve_before=before["pool_atomic"], native_reserve_after=expected_reserve,
                     native_miner_fee_atoms=before["pool_atomic"]-sum(v.nValue for v in tx.vout))
        assert_equal(stats["native_miner_fee_atoms"], fee if asset == 0 else 0)

    def malformed_fee_tests(self, tx_hex, frame, asset, fee):
        for name, new_asset, new_fee in (("incorrect_fee_asset", (asset+1) % 3, fee),
                                         ("incorrect_fee_amount", asset, fee+1)):
            modified = frame[:4] + bytes([new_asset]) + new_fee.to_bytes(8, "little") + frame[13:]
            self.controls[f"{name}_{asset}"] = self.reject_raw(
                self.replace_in_payload(tx_hex, frame, modified), "pq-invalid-asset-transition")
        if asset:
            for name, new_asset, new_fee in (("wrong_receipt_asset", 0, fee), ("wrong_receipt_amount", asset, fee+1)):
                bad = FromHex(CTransaction(), tx_hex)
                bad.vout[1].scriptPubKey = self.receipt_script(new_asset, new_fee)
                self.controls[f"{name}_{asset}"] = self.reject_raw(ToHex(bad), "pq-invalid-asset-transition")
            missing = FromHex(CTransaction(), tx_hex)
            del missing.vout[1]
            self.controls[f"missing_miner_receipt_{asset}"] = self.reject_raw(ToHex(missing), "pq-invalid-asset-transition")
        wrong_collateral = FromHex(CTransaction(), tx_hex)
        wrong_collateral.vout[0].nValue -= 1
        self.controls[f"one_atom_missing_collateral_{asset}"] = self.reject_raw(
            ToHex(wrong_collateral), "pq-invalid-asset-transition")

    def fee_claim(self, miner, asset, fee, receipt_txid, reward_block, state, miner_wallet, test_rollback):
        peer = self.nodes[1 - self.nodes.index(miner)]
        chain = state["chain"]
        stem = self.private/f"miner-{asset}"
        address = self.private/f"miner-{asset}.pub"
        command(self.wallet, "init", chain, miner_wallet, address)

        def issue_note(label, note_asset, amount):
            note = Path(f"{stem}-{label}.bin")
            command(self.wallet, "issue", chain, address, note_asset, amount, note, f"{note}.opening")
            return note.read_bytes()

        note = issue_note("reward", asset, fee)
        for node in self.nodes:
            receipt = node.gettxout(receipt_txid, 1, False)
            assert_equal(atoms(receipt["value"]), 0)
            assert_equal(receipt["scriptPubKey"]["hex"], self.receipt_script(asset, fee).hex())
        metadata = miner.pqasset8claimmessage(receipt_txid, note.hex())
        assert_equal(metadata, peer.pqasset8claimmessage(receipt_txid, note.hex()))
        assert_equal((metadata["fee_asset"], int(metadata["fee_atomic"]), metadata["reward_block"], metadata["receipt_vout"]),
                     (asset, fee, reward_block, 1))
        require(miner.validateaddress(metadata["address"])["ismine"], "the mining wallet does not hold its receipt key")
        require(not peer.validateaddress(metadata["address"])["ismine"], "two validators unexpectedly share a miner key")
        message = metadata["message"]
        bad_sig = peer.signmessage(peer.getnewaddress(), message)
        wrong_owner = peer.pqasset8claimraw(receipt_txid, note.hex(), bad_sig)
        self.controls[f"non_miner_claim_{asset}"] = self.reject_raw(wrong_owner, "pq-invalid-asset-transition")
        signature = miner.signmessage(metadata["address"], message)
        good = miner.pqasset8claimraw(receipt_txid, note.hex(), signature)
        tx = FromHex(CTransaction(), good)
        assert_equal((tx.nType, tx.vExtraPayload[:4], len(tx.vin), len(tx.vout)), (26, b"PQA\x06", 2, 1))
        assert_equal([(x.prevout.hash, x.prevout.n) for x in tx.vin],
                     [(int(state["txid"], 16), state["vout"]), (int(receipt_txid, 16), 1)])
        assert_equal(tx.vout[0].nValue, state["pool_atomic"])
        require(tx.vExtraPayload.count(note) == 1, "ambiguous reward-note position")
        start = tx.vExtraPayload.index(note) + len(note) + 65
        coinbase_size = int.from_bytes(tx.vExtraPayload[start:start+4], "little")
        start += 4
        end = start + coinbase_size
        depth = tx.vExtraPayload[end]
        require(depth > 0 and end+1+32*depth == len(tx.vExtraPayload), "incomplete reward proof")
        if test_rollback:
            # The receipt's unspent output supplies the block height. The claim
            # must prove its miner coinbase belongs to that block's header.
            broken_path = FromHex(CTransaction(), good)
            broken_path.vExtraPayload = tx.vExtraPayload[:-1] + bytes([tx.vExtraPayload[-1] ^ 1])
            self.controls["wrong_reward_merkle_sibling"] = self.reject_raw(ToHex(broken_path), "pq-invalid-asset-transition")
            coinbase = tx.vExtraPayload[start:end]
            changed = FromHex(CTransaction(), coinbase.hex())
            changed.vout[0].nValue += 1
            self.controls["wrong_reward_coinbase"] = self.reject_raw(
                self.replace_in_payload(good, coinbase, changed.serialize_without_witness()), "pq-invalid-asset-transition")
            for label, note_asset, amount in (("excess",asset,fee+1), ("wrong-asset",(asset+1)%3,fee)):
                bad_note = issue_note(label, note_asset, amount)
                bad_message = miner.pqasset8claimmessage(receipt_txid, bad_note.hex())["message"]
                # The real miner signs the altered note. Consensus must check the opening
                # against the receipt in addition to authenticating the miner signature.
                bad_signature = miner.signmessage(metadata["address"], bad_message)
                bad = miner.pqasset8claimraw(receipt_txid, bad_note.hex(), bad_signature)
                self.controls[f"misdenominated_reward_{label}"] = self.reject_raw(bad, "pq-invalid-asset-transition")
            ordinary = miner.createrawtransaction([{"txid":receipt_txid,"vout":1}], {peer.getnewaddress():0})
            self.controls["ordinary_receipt_spend"] = self.reject_raw(ordinary,"pq-token-fee-claim-required")
            funder = self.nodes[0]
            funding = next(output for output in funder.listunspent(101) if output["spendable"])
            ordinary = funder.createrawtransaction(
                [{"txid":funding["txid"],"vout":funding["vout"]}],
                {funder.getnewaddress():funding["amount"]-Decimal("0.01")})
            copied = FromHex(CTransaction(), ordinary)
            copied.vout.append(CTxOut(0, self.receipt_script(asset, fee)))
            signed = funder.signrawtransaction(ToHex(copied))
            assert_equal(signed["complete"], True)
            self.controls["ordinary_receipt_creation"] = self.reject_raw(signed["hex"], "pq-token-fee-receipt-type")
            alternate = issue_note("competing", asset, fee)
            alternate_message = miner.pqasset8claimmessage(receipt_txid, alternate.hex())
            alternate_sig = miner.signmessage(metadata["address"], alternate_message["message"])
            alternate_claim = miner.pqasset8claimraw(receipt_txid, alternate.hex(), alternate_sig)
        txid = self.admit_both(good)
        if test_rollback:
            self.controls["competing_miner_claim"] = self.reject_raw(alternate_claim, "txn-mempool-conflict")
        block = self.confirm(peer, txid)
        after = self.same_state()
        assert_equal(after["notes"], state["notes"]+[note.hex()])
        assert_equal(after["tags"], state["tags"])
        assert_equal(after["pool_atomic"], state["pool_atomic"])
        assert_equal(after["pending_token_claims"], state["pending_token_claims"]-1)
        assert_equal(after["txid"], txid)
        for node in self.nodes:
            assert_equal(node.gettxout(receipt_txid,1,False),None)
            assert_equal(atoms(node.gettxout(txid,0,False)["value"]), state["pool_atomic"])
        ledger = self.private/f"miner-ledger-{asset}"
        self.export_notes(after, ledger)
        index = len(state["notes"])
        self.scan(chain, miner_wallet, ledger, index, asset, fee, self.private)
        duplicate = []
        for node in self.nodes:
            try:
                node.pqasset8claimmessage(receipt_txid, note.hex())
            except JSONRPCException as e:
                duplicate.append(e.error["message"])
            else:
                raise AssertionError("spent fee receipt treated as claimable")
        self.controls[f"claimed_receipt_{asset}"] = duplicate
        if test_rollback:
            self.controls["repeated_miner_claim_after_confirmation"] = self.reject_raw(alternate_claim, "Missing inputs")
            for node in self.nodes:
                node.invalidateblock(block)
            assert_equal(self.same_state(), state)
            for node in self.nodes:
                assert_equal(node.gettxout(receipt_txid,1,False)["scriptPubKey"]["hex"], self.receipt_script(asset,fee).hex())
                assert_equal(node.gettxout(txid,0,False), None)
            for node in self.nodes:
                node.reconsiderblock(block)
            self.sync_all()
            assert_equal(self.same_state(), after)
            for node in self.nodes:
                assert_equal(node.gettxout(receipt_txid,1,False), None)
            self.controls["reward_claim_reorg"] = dict(block=block, previous_root=state["root"],
                                                      restored_root=after["root"], validators=2)
        return after, dict(asset=asset, amount_atoms=fee, reward_note_index=index,
                           receipt_txid=receipt_txid, reward_block=reward_block, claim_txid=txid,
                           claim_bytes=len(bytes.fromhex(good)), authorized_miner=metadata["address"],
                           coinbase_bytes=coinbase_size, merkle_siblings=depth,
                           pending_receipts_before=state["pending_token_claims"],
                           pending_receipts_after=after["pending_token_claims"],
                           native_reserve_before=state["pool_atomic"], native_reserve_after=after["pool_atomic"])

    def run_test(self):
        self.version, self.shared = 6, False
        self.wallet = Path(os.environ["SHIELDED_WALLET_TOOL"]).resolve()
        self.prover = Path(os.environ["SHIELDED_TRANSFER_TOOL"]).resolve()
        old_prover = Path(os.environ["SHIELDED_V7_TRANSFER_TOOL"]).resolve()
        result_dir = Path(os.environ["SHIELDED_RESULTS"]).resolve()
        result_dir.mkdir(parents=True, exist_ok=False)
        self.controls = {}
        first, peer = self.nodes
        first.generate(501)
        self.sync_all()
        empty = self.same_state()
        assert_equal((empty["pool_atomic"], empty["notes"], empty["tags"], empty["pending_token_claims"]),
                     (0, [], [], 0))
        chain = empty["chain"]
        attempts, receipts, changes, fee_origins = [], [], [], {}
        with tempfile.TemporaryDirectory(prefix="shielded-asset-fee-") as working:
            self.private = Path(working)
            owner, recipient = (self.private/name for name in ("owner", "recipient"))
            owner_address, recipient_address, child_address = (self.private/name for name in ("owner.pub", "recipient.pub", "child.pub"))
            for wallet, public in ((owner, owner_address), (recipient, recipient_address)):
                command(self.wallet, "init", chain, wallet, public)
            command(self.wallet, "address", chain, recipient, 7, child_address)
            ivk, fvk = self.private/"incoming.view", self.private/"full.view"
            command(self.wallet, "export-ivk", chain, recipient, ivk)
            command(self.wallet, "export-fvk", chain, recipient, fvk)
            parked = self.private/"recipient-offline"
            recipient.rename(parked)
            amounts = [p[0] for p in PAYMENTS]
            issued = self.make_notes(self.private/"issuance", chain,
                                     [(owner_address, asset, n) for asset, n in enumerate(amounts)], issuance=True)
            issue_txid = first.pqasset6bootstrap(b"".join(issued).hex(), *amounts)
            self.confirm(first, issue_txid)
            state = self.same_state()
            assert_equal(state["notes"], [note.hex() for note in issued])
            assert_equal(state["tags"], [])
            assert_equal(state["pool_atomic"], amounts[0])
            for asset, (gross, paid, fee, pair) in enumerate(PAYMENTS):
                change = gross-paid-fee
                changes.append(change)
                require(change > 0, "fixture must test positive change in each asset")
                recipient_key = child_address if asset == 1 else recipient_address
                output_dir = self.private/f"outputs-{asset}"
                output_notes = self.make_notes(output_dir, chain,
                    [(recipient_key, asset, paid), (owner_address, asset, change)])
                ledger = self.private/f"ledger-{asset}"
                self.export_notes(state, ledger)
                require(parked.is_dir() and not recipient.exists(), "recipient came online before the send")
                if asset:
                    bad_args = (chain, state["root"], state["prevout_id"], 0, fee, owner,
                                *pair, asset, ledger, output_dir, self.private/f"mismatched-fee-{asset}")
                    bad = command(self.prover, "draft", *bad_args, success=False)
                    assert_equal(bad.returncode, 1)
                    self.controls[f"funded_note_fee_asset_mismatch_{asset}"] = True
                frame, stats = self.sign_one(state, ledger, owner, pair, asset, output_dir, asset, fee,
                                              f"asset-{asset}", require_both=asset == 0)
                raw = first.pqasset8raw(frame.hex())
                self.malformed_fee_tests(raw, frame, asset, fee)
                if asset == 1:
                    for label, wrong_asset, wrong_amount in (("cross_asset_output", 2, paid),
                                                             ("one_extra_recipient_atom", asset, paid+1)):
                        wrong_dir = self.private/label
                        wrong = self.make_notes(wrong_dir, chain, [(recipient_key, wrong_asset, wrong_amount),
                                                                   (owner_address, asset, change)])
                        bad_plan = command(self.prover, "draft", chain, state["root"], state["prevout_id"],
                                           asset, fee, owner, *pair, asset, ledger, wrong_dir,
                                           self.private/(label+".draft"), success=False)
                        assert_equal(bad_plan.returncode, 1)
                        self.controls[label] = self.reject_raw(
                            self.replace_in_payload(raw, output_notes[0], wrong[0]), "pq-invalid-asset-transition")
                if asset == 0:
                    pending, alternate = self.sign_one(state, ledger, owner, (0,2), asset,
                                                      output_dir, asset, fee, "alternative-pending")
                    assert_equal(alternate["tags"], stats["tags"])
                    pending_raw = peer.pqasset8raw(pending.hex())
                    require(pending_raw != raw, "distinct pair produced identical competing transaction")
                txid = self.admit_both(raw)
                if asset == 0:
                    self.controls["competing_pair_in_mempool"] = self.reject_raw(pending_raw, "txn-mempool-conflict")
                    attempts.append(alternate)
                miner = peer if asset == 1 else first
                payment_block = self.confirm(miner, txid)
                if asset:
                    fee_origins[asset] = (txid, payment_block, miner)
                after = self.same_state()
                self.check_accounting(state, after, output_notes, stats, raw, txid)
                stats.update(input_atoms=gross, recipient_atoms=paid, same_asset_change_atoms=change)
                attempts.append(stats)
                if asset == 0:
                    live = self.private/"live-root"
                    self.export_notes(after, live)
                    fresh_outputs = self.private/"competing-live-outputs"
                    self.make_notes(fresh_outputs, chain, [(recipient_key, asset, paid), (owner_address, asset, change)])
                    fresh, duplicate = self.sign_one(after, live, owner, (1,2), 0, fresh_outputs, asset, fee,
                                                      "alternative-confirmed")
                    assert_equal(duplicate["tags"], stats["tags"])
                    self.controls["competing_pair_at_live_root"] = self.reject_raw(
                        peer.pqasset8raw(fresh.hex()), "pq-asset-duplicate-tag")
                    attempts.append(duplicate)
                    # A fresh v7 proof opens the original three notes at the live root.
                    # Only its first nullifier has been consumed at this point.
                    legacy_dir = self.private/"legacy-outputs"
                    self.make_notes(legacy_dir, chain, [
                        (recipient_address,0,amounts[0]-LEGACY_FEE),
                        (child_address,1,amounts[1]-1),(owner_address,1,1),
                        (recipient_address,2,amounts[2])])
                    old, old_stats = self.authorize(after, live, owner, (0,2), (0,1,2), legacy_dir,
                                                   "v7-after-v8", prover=old_prover)
                    assert_equal(set(old_stats["tags"]) & set(after["tags"]), set(stats["tags"]))
                    self.controls["v7_after_v8_duplicate"] = self.reject_raw(
                        peer.pqasset7raw(old.hex()), "pq-asset-duplicate-tag")
                    assert_equal(after, self.same_state())
                state = after

            final_ledger = self.private/"confirmed-payments"
            self.export_notes(state, final_ledger)
            require(not recipient.exists(), "recipient wallet unexpectedly online")
            parked.rename(recipient)
            for asset, (_, paid, _, _) in enumerate(PAYMENTS):
                index = len(PAYMENTS) + 2*asset
                note = final_ledger/f"note-{index}.bin"
                incoming = json.loads(command(self.wallet, "scan", chain, ivk, note).stdout)
                full = json.loads(command(self.wallet, "scan", chain, fvk, note).stdout)
                child = 7 if asset == 1 else 0
                for view in (incoming,full):
                    assert_equal((view["address_index"],view["asset"],view["amount"]), (child,asset,paid))
                require("nullifier" not in incoming, "incoming view exposed nullifier")
                assert_equal(len(bytes.fromhex(full["nullifier"])), 48)
                self.scan(chain, recipient, final_ledger, index, asset, paid, self.private, child)
                self.scan(chain, owner, final_ledger, index+1, asset, changes[asset], self.private)
                receipts.append(dict(asset=asset,amount=paid,address_index=child,ledger_index=index,
                                     full_view_nullifier=full["nullifier"]))
            # Collect the most recent fee immediately, then the earlier one
            # against a different carrier. Each was mined by a different node.
            claims = []
            assert_equal(state["pending_token_claims"], 2)
            for asset in (2,1):
                paid_txid, payment_block, miner = fee_origins[asset]
                miner_wallet = self.private/f"mining-wallet-{asset}"
                state, claim = self.fee_claim(miner, asset, PAYMENTS[asset][2], paid_txid,
                                              payment_block, state, miner_wallet, asset == 1)
                claims.append(claim)
            assert_equal(state["pending_token_claims"], 0)
            final_ledger = self.private/"after-fee-claims"
            self.export_notes(state, final_ledger)
            # Spend a recovered recipient note to an offline owner after reaching
            # eleven real headers, and compare each validator across a reorganization.
            owner.rename(self.private/"owner-offline")
            last = receipts[-1]
            output_dir = self.private/"return"
            return_fee, return_change = 41, 19
            return_amount = last["amount"] - return_fee - return_change
            returned = self.make_notes(output_dir, chain, [(owner_address,2,return_amount),
                                                            (recipient_address,2,return_change)])
            frame, stats = self.sign_one(state, final_ledger, recipient, (0,1), last["ledger_index"],
                                         output_dir, 2, return_fee, "offline-recipient-spend")
            assert_equal(stats["tags"], [last["full_view_nullifier"]])
            raw = peer.pqasset8raw(frame.hex())
            txid = self.admit_both(raw)
            block = self.confirm(peer, txid)
            after = self.same_state()
            self.check_accounting(state, after, returned, stats, raw, txid)
            stats.update(input_atoms=last["amount"], recipient_atoms=return_amount, same_asset_change_atoms=return_change)
            attempts.append(stats)
            for node in self.nodes:
                node.invalidateblock(block)
            assert_equal(self.same_state(), state)
            for node in self.nodes:
                assert_equal(atoms(node.gettxout(state["txid"], 0, False)["value"]), state["pool_atomic"])
            for node in self.nodes:
                node.reconsiderblock(block)
            self.sync_all()
            assert_equal(self.same_state(), after)
            self.controls["reorg"] = dict(block=block, previous_root=state["root"],
                                           restored_root=after["root"], validators=2)
            self.private.joinpath("owner-offline").rename(owner)
            return_ledger = self.private/"confirmed-return"
            self.export_notes(after, return_ledger)
            self.scan(chain, owner, return_ledger, len(state["notes"]), 2, return_amount, self.private)
            # Spend the test USDC paid to the miner with two approving devices.
            reward_ledger = self.private/"reward-ledger"
            self.export_notes(after, reward_ledger)
            miner_wallet = self.private/"mining-wallet-1"
            usdc_claim = next(claim for claim in claims if claim["asset"] == 1)
            reward = usdc_claim["amount_atoms"]
            spend_fee = 1
            reward_dir = self.private/"spent-reward-outputs"
            notes = self.make_notes(reward_dir, chain, [(owner_address,1,reward-spend_fee-2),
                                                        (self.private/"miner-1.pub",1,2)])
            reward_frame, stats = self.sign_one(after, reward_ledger, miner_wallet, (1,2),
                                                usdc_claim["reward_note_index"], reward_dir, 1, spend_fee,
                                                "spend-miner-test-usdc")
            reward_raw = first.pqasset8raw(reward_frame.hex())
            txid = self.admit_both(reward_raw)
            self.confirm(first, txid)
            final = self.same_state()
            self.check_accounting(after,final,notes,stats,reward_raw,txid)
            stats.update(input_atoms=reward,recipient_atoms=reward-spend_fee-2,same_asset_change_atoms=2)
            attempts.append(stats)
            final_ledger = self.private/"after-reward-spend"
            self.export_notes(final,final_ledger)
            self.scan(chain,owner,final_ledger,len(after["notes"]),1,reward-spend_fee-2,self.private)
            report = dict(format="S1T8", validators=2, funding_txid=issue_txid, initial_atoms=amounts,
                          attempts=attempts, offline_receipts=receipts, miner_claims=claims, controls=self.controls,
                          final_root=final["root"], final_note_count=len(final["notes"]),
                          final_pending_token_claims=final["pending_token_claims"],
                          final_spent_tags=len(final["tags"]), final_native_reserve_atoms=final["pool_atomic"])
            report["binary_sha256"] = {binary.name: hashlib.sha256(binary.read_bytes()).hexdigest()
                                        for binary in (Path(os.environ["FIROD"]), self.wallet, self.prover, old_prover)}
            (result_dir/"result.json").write_text(json.dumps(report,indent=2)+"\n")
            print("PASS two validating nodes, three same-asset fees and cross-format double-spend rejection", flush=True)


if __name__ == "__main__":
    SingleAssetFeeTest().main()
