# Regtest payments with one shielded input and a fee in the same asset

The [recorded two-node run](one-input-regtest.json) covers all three assets, offline recovery, duplicate-spend rejection and miner claims. Each miner redeemed the fee in the payment asset. A subsequent two-signer payment spent the claimed test USDC note. Both validators ended with 15 notes, five spent nullifiers and 122,456,789 native reserve atoms.

A recipient exports a reusable diversified address and can go offline. Each S1T8 payment spends one funded note with two of its three signer roles. The two outputs carry the recipient amount and the sender's change, both in the input asset. The proof binds the fee asset and its integer amount. The public fee therefore identifies the asset being spent. Issuance, historical SPN2 notes and 48-byte nullifiers use the existing PQC6 carrier.

## Funded examples

All amounts below are in atomic units. Native FIRO has eight decimal places and the two test tokens have six. The three rows are separate transactions from three independently generated notes. They share one variable-amount bootstrap on the regtest ledger.

| Asset | Input | Recipient | Change | Fee | Signers |
|---|---:|---:|---:|---:|---|
| FIRO | 123,456,789 | 120,000,037 | 2,456,752 | 1,000,000 FIRO atoms | A and B |
| Test USDC | 234,567,891 | 234,567,000 | 574 | 317 test USDC atoms | A and C |
| Test USDT | 7,000,013 | 6,123,456 | 876,210 | 347 test USDT atoms | B and C |

The regression parks the recipient wallet while the three transactions are created and confirmed. It then scans the confirmed coin records with incoming and full viewing keys and spends a recovered test USDT note using another eligible signer pair. Both nodes compare the carrier reserve, spent tags and ordered note records, then disconnect and restore the last payment.

Against the first payment, a second authorized pair generates a different and valid proof at the same root. Both validators reject the conflicting pending transaction. Another pair regenerates a valid proof at the new root after confirmation and both validators reject its spent tag. A v7 proof opens all three original notes at that same updated root. Only the FIRO input has been spent at that point and both validators reject its repeated nullifier. Other controls alter the public fee, denomination and collateral and submit the resulting raw transaction to each node.

## Who collects the fee

The FIRO transaction pays its miner through the ordinary native input/output difference. A test-token payment preserves the full native reserve and creates a zero-FIRO receipt at output 1. The receipt records the fee's public asset and amount. A miner can collect the receipt after confirmation by selecting a new shielded note for the same asset and amount, asking `pqasset8claimmessage` for the note-specific message, signing with the key that received the block's first coinbase output, and passing the signature and note to `pqasset8claimraw`. Broadcasting that claim consumes the receipt and appends the shielded reward note. Constructing a claim with these RPCs requires access to the block that mined the fee.

Consensus checks the supplied coinbase and its Merkle branch against the block header selected by the receipt UTXO's creation height. A signature binds that block, the carrier and receipt outpoints, the fee terms and the new note. The regression submits altered inclusion proofs, a second miner's signature, and correctly signed reward notes with the wrong asset or amount. It also checks claim conflicts, reverses and restores a confirmed claim, and spends the claimed 317 test USDC atoms in a further two-signer transfer of 314 atoms, with 2 atoms in change and a 1-atom fee.

Each outstanding token receipt reserves one of the carrier's 63 note slots. A later v6, v7 or v8 payment must leave that space available. The reservation identifies the payment by its transaction ID. The newest payment is identified by the carrier outpoint on the next transition. A claim consumes only its own reservation.

## Run the regression

The fee-state test exercises the node's ledger transition code at the 63-note limit, including historical spend formats, immediate and delayed claims, unrelated receipt IDs and malformed reservation encodings. Run it in a configured research node build with tests enabled.

```sh
cmake --build build/core --target sparkpq_fee_state_tests --parallel 2
ctest --test-dir build/core -R '^sparkpq_fee_state_tests$' --no-tests=error --output-on-failure
```

Build the research branch's node, v6 wallet, v7 prover and v8 prover as in the `.github/workflows/build.yml` Linux integration job. From the root of that checkout, set `B` to the absolute directory containing the binaries. Set `SRC` to the patched Firo source tree and `OUT` to a fresh result path. The command starts and stops two isolated nodes. The nodes use a zero minimum block fee and disabled relay-priority policy so the regtest can mine a payment whose protocol fee is denominated in a test token.

```sh
export FIROD="$B/firod" FIROCLI="$B/firo-cli"
export SHIELDED_WALLET_TOOL="$B/sparkpq_shielded_wallet_v6_tool"
export SHIELDED_V7_TRANSFER_TOOL="$B/sparkpq_shielded_transfer_v7_tool"
export SHIELDED_TRANSFER_TOOL="$B/sparkpq_shielded_transfer_v8_tool"
export SHIELDED_RESULTS="$OUT"
export PYTHONPATH="$SRC/qa/rpc-tests${PYTHONPATH:+:$PYTHONPATH}"
python3 integration/node/shielded_single_asset_regtest.py --srcdir="$B"
```

The test writes `result.json` with payment sizes, signer slots, timings, fee amounts, miner claims, reserve changes and both nodes' rejection messages. Large-anonymity-set proof measurements use the separate libsparkpq benchmark. This test uses actual issued and received notes on two validators.
