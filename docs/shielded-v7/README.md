# Shared-fold FIRO and test-token regtest

The experimental type 24 transaction spends v6 notes with one S3T3 proof. Type 23 (S3T2) and type 24 share the same carrier state, reserve and spent-nullifier history. Existing public funding creates notes for either spend format. Each ordinary payment checks native FIRO, test USDC and test USDT independently. The fee is paid in FIRO. This rule is gated to the research build on regtest.

The two-node functional test funds the notes in arbitrary atomic amounts, pays diversified addresses while the receiver is offline, checks the recovered amounts, and uses different eligible signer pairs. It exercises mempool conflicts, confirmed-nullifier rejection against an updated root, cross-version spending, block reorganization and a funded spend with a nonzero membership recursion depth.

## Recorded two-node run

| Confirmed v7 transaction | Signer pair | Historical notes before spend | Proof body (B) | Full Firo transaction (B) |
|---|---|---:|---:|---:|
| Pay offline recipient | AB | 3 | 270,559 | 289,258 |
| Return to original wallet | BC | 7 | 270,455 | 299,086 |
| Spend after a v6 transition | AC | 15 | 272,092 | 320,587 |

The offline payment delivered 1.22456789 FIRO, 123.456788 test USDC and 7.000013 test USDT. Addresses at indices 0 and 7 received the three assets, with one USDC atom of change and a 0.01 FIRO fee. Both nodes rejected a competing proof in the mempool and fresh spends of confirmed nullifiers at the updated chain root, including switches from v6 to v7 and back. The final AB retry used a different pair from the confirmed AC transaction and a pool containing 19 notes. Both nodes also disconnected and restored the return block. The final state contained 19 notes, 12 spent tags and 1.19456789 FIRO in collateral. The [machine-readable result](variable-funding-regtest.json) includes per-attempt sizes, binary hashes and rejection reasons.

## Reproduction

See the [functional test](../../integration/node/shielded_three_asset_regtest.py) and the [pinned library](../../libsparkpq) for the proof implementation. To repeat the node test with a prepared native research build, run these commands from the FiroPQ repository root. The wallet suite remains at version 6 and the transaction proof version is 7. The v6 transfer tool is also exercised for cross-version replay.

```sh
bin="$PWD/build/core/bin"
export FIROD="$bin/firod" FIROCLI="$bin/firo-cli"
export SHIELDED_SUITE_VERSION=6 SHIELDED_PROOF_VERSION=7
export SHIELDED_V5_WALLET_TOOL="$bin/sparkpq_shielded_wallet_tool"
export SHIELDED_WALLET_TOOL="$bin/sparkpq_shielded_wallet_v6_tool"
export SHIELDED_V6_TRANSFER_TOOL="$bin/sparkpq_shielded_transfer_v6_tool"
export SHIELDED_TRANSFER_TOOL="$bin/sparkpq_shielded_transfer_v7_tool"
export SHIELDED_RESULTS="$PWD/build/shared-fold-regtest"
PYTHONPATH="$PWD/build/firo/qa/rpc-tests" python3 integration/node/shielded_three_asset_regtest.py --srcdir="$bin"
```
