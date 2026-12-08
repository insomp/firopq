# Diversified shielded payments on Firo regtest

The PQC6 carrier settles native regtest FIRO, test USDC and test USDT. The issuer chooses how much of each asset to fund. The bootstrap locks the chosen FIRO amount from the mature height-five coinbase output at index zero, pays a separate 0.01 FIRO fee and returns the remaining native change to the funding script. It creates the two test-token supplies once. The three initial amounts are public. Each validator checks both rows of each note commitment against the corresponding asset and amount. Subsequent shielded payments encode amounts in atomic units, with eight decimal places for FIRO and six for either test token.

A transfer consumes three hidden notes, appends four encrypted outputs and pays its public fee from the FIRO reserve. Both validators authenticate the historical notes and 48-byte spent tags against the UTXO being consumed and verify the proof before updating the pool. The two signing devices use separate key directories and processes. The carrier permits up to 63 historical notes and a 990,000-byte transaction payload. Each transaction carries the full prior state for this bounded experiment.

| Carrier | Bootstrap | Transaction types | Marker | Payload | Note | Signed frame | Packed tag |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Original shielded pool | Block 4, output 0 | 20, 21 | PQC5 | PQA version 1 | SPN1 | S3T1 | 64 bytes |
| Diversified shielded pool | Block 5, output 0 | 22, 23 | PQC6 | PQA version 3 for variable funding, version 2 for spends and historical funding | SPN2 | S3T2 | 48 bytes |

Each funded carrier keeps its own verification rules, note history and spent set. Existing PQC5 balances use the original wallet, transfer tool and RPC names. PQC6 uses a separate native reserve and a different state-root domain.

## Reproduce the two-node test

Follow the Linux checkout, pinned dependency and CMake configuration steps on the research branch. From the FiroPQ checkout, build the following targets and run with a fresh results directory. [Build prerequisites and configuration](../JOINT_LAB_RPC.md#build-from-pinned-source)

```bash
cmake --build build/core --parallel 2 --target firod firo-cli \
  sparkpq_shielded_wallet_tool sparkpq_shielded_wallet_v6_tool sparkpq_shielded_transfer_v6_tool
export FIROD="$PWD/build/core/bin/firod"
export FIROCLI="$PWD/build/core/bin/firo-cli"
export SHIELDED_SUITE_VERSION=6
export SHIELDED_V5_WALLET_TOOL="$PWD/build/core/bin/sparkpq_shielded_wallet_tool"
export SHIELDED_WALLET_TOOL="$PWD/build/core/bin/sparkpq_shielded_wallet_v6_tool"
export SHIELDED_TRANSFER_TOOL="$PWD/build/core/bin/sparkpq_shielded_transfer_v6_tool"
export PYTHONPATH="$PWD/build/firo/qa/rpc-tests"
export SHIELDED_RESULTS="$PWD/build/shielded-three-asset-v6"
python3.11 integration/node/shielded_three_asset_regtest.py --srcdir="$PWD/build/core/bin"
```

## Wallet and RPC procedure

1. Read the chain identifier with `firo-cli -regtest pqasset6pool`. Run `sparkpq_shielded_wallet_v6_tool init CHAIN WALLET ADDRESS` to create a wallet and export its first receiving address. Derive another with `address CHAIN WALLET INDEX NEW_ADDRESS`. The recipient can go offline after handing out the address.
2. Generate one issuance record per asset with `issue CHAIN ADDRESS ASSET ATOMS NOTE OPENING`. Asset identifiers are 0 for FIRO, 1 for test USDC and 2 for test USDT. Pass the hex-encoded concatenation of those records and the three matching positive integer amounts to `pqasset6bootstrap BUNDLE_HEX FIRO_ATOMS USDC_ATOMS USDT_ATOMS`. An existing pool can continue spending its issued notes. The one-argument form remains available for replaying the original funding procedure. The node wallet must control the mature height-five funding output. Mine the transaction. The next `pqasset6pool` response gives the confirmed chain identifier, root, `prevout_id`, reserve and ordered note list.
3. Export the pool records as binary files `note-0.bin`, `note-1.bin`, and so on. For each new output, run `pay CHAIN ADDRESS ASSET ATOMS NOTE OPENING` under the sender's wallet tool. Store the four outputs and private openings as `output-0.bin` through `output-3.bin` and `opening-0.bin` through `opening-3.bin`.
4. Give the transfer tool the sequence `CHAIN ROOT PREVOUT_ID FEE WALLET SLOT1 SLOT2 I,J,K LEDGER_DIR OUTPUTS_DIR PRIVATE_DRAFT` for `draft` and `review`. The fee is in FIRO atomic units. Slots are numbered 0–2. The note indices refer to the local ordered note list. Each selected device reviews the plan, then runs `approve DEVICE_DIR REVIEWED_DIGEST`. Run `sign` with the same sequence and a final path for the signed frame. Use `verify CHAIN ROOT PREVOUT_ID LEDGER_DIR FRAME` for local verification.
5. Pass the hex-encoded frame to `pqasset6raw`. Submit its raw transaction via `sendrawtransaction` and mine it. Both RPCs accept their large hex argument from standard input using `firo-cli -regtest -stdin`. Consult the confirmed `pqasset6pool` again before drafting a subsequent transfer.
6. Recover a receipt with `open CHAIN WALLET NOTE NEW_OPENING`. To share viewing access, use `export-ivk CHAIN WALLET IVK_FILE` or `export-fvk CHAIN WALLET FVK_FILE`. The `scan CHAIN VIEW_FILE NOTE` command reports the address index, asset and amount. A full view can also compute the note's packed tag and compare it to the chain's spent set.

For example, the following Bash commands fund 1.23456789 FIRO, 123.456789 test USDC and 7.000013 test USDT on a fresh pool. Set `CHAIN` and `ADDRESS` to the regtest chain identifier and the path to a previously exported address. Use a private working directory for the openings.

```bash
wallet=build/core/bin/sparkpq_shielded_wallet_v6_tool
cli=build/core/bin/firo-cli
notes=$(mktemp -d)
amounts=(123456789 123456789 7000013)
for asset in 0 1 2; do
  "$wallet" issue "$CHAIN" "$ADDRESS" "$asset" "${amounts[$asset]}" \
    "$notes/n-$asset" "$notes/o-$asset" || exit 1
done
bundle=$(python3 -c 'from pathlib import Path; import sys; print(b"".join(Path(p).read_bytes() for p in sys.argv[1:]).hex())' "$notes"/n-{0,1,2})
"$cli" -regtest pqasset6bootstrap "$bundle" "${amounts[@]}"
```

Viewing keys include a snapshot of the receiving indices issued by the wallet. Export a new incoming or full viewing key after publishing another address to let its holder scan that index. A previously exported key continues to recognize its earlier issued indices. To recover an older wallet whose address registry predates this format, reissue its known nonzero child indices using `address` and export fresh viewing keys.

## Variable-amount funded results

On two regtest nodes the 1.23456789 FIRO, 123.456789 test USDC and 7.000013 test USDT example above produced the following transactions. Both signers approved the same payment intent with independent device secrets. Each confirmed payment paid a 0.01 FIRO mining fee.

| Signing pair | Outcome at both validators | Proof | Firo transaction |
| --- | --- | ---: | ---: |
| A/B | Offline recipient recovered 1.22456789 FIRO, 123.456788 test USDC and 7.000013 test USDT. Sender recovered 0.000001 test USDC change. | 271,365 B | 290,072 B |
| A/C | A freshly signed second spend of the three original notes was rejected at the current root. | 271,441 B | 300,080 B |
| B/C | Return payment confirmed. Disconnecting and reconnecting its block restored the same reserve, 11 notes and six spent tags. | 271,376 B | 300,015 B |

Both validators rejected signed funding transactions with a mismatched declared amount, zero token supply or a native fee short by one atom. Separate runs confirmed valid public funding with zero and one native atom of transparent change. The public funding amounts fix each pool's initial supplies. Later transfers conserve each asset and keep their amounts in the encrypted notes. [Two-node test](variable-funding-regtest.json) · [Zero change](variable-funding-boundary.json) · [One-atom change](variable-funding-one-atom-change.json) · [Persistent node restart](variable-funding-restart.json)

## Historical funded results

The following measurements used the original public issuance of 1 FIRO, 100 test USDC and 80 test USDT.

| Signing pair and action | Funded history | Proof body | Signed frame | Firo transaction | Both validators |
| --- | ---: | ---: | ---: | ---: | --- |
| A/B pay an offline recipient | 3 notes | 271,412 B | 282,660 B | 290,119 B | Confirmed |
| A/C reuse the three spent notes at the new root | 7 notes | 271,364 B | 282,612 B | 300,003 B | Duplicate tag rejected |
| B/C return funds to Alice | 7 notes | 271,375 B | 282,623 B | 300,014 B | Confirmed |

Bob's incoming viewing key recovered 0.99 FIRO, 60 test USDC and 80 test USDT across published address indices 0 and 7. Alice recovered 40 test USDC in change. Bob's full viewing key computed all three tags before he spent the receipts. His return payment left 0.98 FIRO in the carrier. Each node disconnected the return block, recovered the exact post-A/B carrier and spent set, then reconnected the block and recovered 11 notes and six spent tags. [Per-transaction measurements and controls](regtest.json)

A second pair of fresh nodes reproduced the funded transfers, double-spend rejection, viewing-key results and disconnect/reconnect checks. An ordinary transparent transaction also attempted to spend the PQC6 carrier and both nodes rejected it with `pq-carrier-spend`. [Independent repeat](repeat.json)

The issued-address regression exported both viewing capabilities before and after Bob published child 7. All four exports recognized the funded FIRO receipt at child 0. The new snapshots also recognized the funded USDC receipt at child 7, while the old snapshots rejected it. Both nodes confirmed A/B and B/C, rejected the fresh A/C double-spend, and independently disconnected and restored the B/C block. [Funded issued-address test](issued-address-regtest.json)

The two-node test kept a funded PQC5 carrier on the same chain and rejected a PQC6 spend against its outpoint. A separate replay started with the block files from a previous-version daemon that had mined two PQC5 payments. The upgraded daemon reindexed all 504 blocks. The tip, serialized UTXO-set hash, v5 pool root, all 11 note records, all six spent tags and the 0.98 FIRO reserve matched. PQC6 had zero notes on that history. [Reindex results](legacy-reindex.json)

The 20 KiB research target is 20,480 bytes. The three measured funded proofs here already exceed that size. These runs used three or seven funded historical notes at signing time. The separate large-population benchmark measures proof behavior at 2²⁴ synthetic and wallet-derived headers. [Full-scale research](https://github.com/insomp/libsparkpq/tree/research/packed-joint-threshold/docs/shielded-v6)
