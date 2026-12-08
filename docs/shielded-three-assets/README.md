# Two-node shielded FIRO, test USDC and test USDT payments

The research daemon validates the encrypted outputs, three hidden input memberships, per-asset balances and two-device authorization in the transaction payload. Both the mempool and block validation use the same consensus checks. Nodes can verify the payment using the current carrier UTXO, the supplied prior state and public proof, without wallet keys or an external proof sidecar.

The regtest-only carrier starts from the first output of the height-four coinbase. Its one-time bootstrap locks 1 FIRO and issues exactly 100 test USDC and 80 test USDT, with a separate 0.01 FIRO bootstrap fee. The initial quantities are public. Each later shielded transaction spends three notes and creates four new notes. It pays its public miner fee from the native reserve. A spent note remains in the membership history, and each accepted spend records its three nullifiers. The carrier holds up to 63 historical notes. The ordinary Firo network does not activate these transaction types.

## Run the functional test

Use `research/packed-joint-threshold`, initialize the pinned submodules and build the experimental Firo node as in the [build instructions](../JOINT_LAB_RPC.md). From the FiroPQ repository root, use a fresh results directory and Python 3.11.

```sh
cmake --build build/core --parallel 2 --target firod firo-cli sparkpq_shielded_wallet_tool sparkpq_shielded_transfer_tool
export FIROD="$PWD/build/core/bin/firod"
export FIROCLI="$PWD/build/core/bin/firo-cli"
export SHIELDED_WALLET_TOOL="$PWD/build/core/bin/sparkpq_shielded_wallet_tool"
export SHIELDED_TRANSFER_TOOL="$PWD/build/core/bin/sparkpq_shielded_transfer_tool"
export SHIELDED_RESULTS="$PWD/build/shielded-three-asset-results"
export PYTHONPATH="$PWD/build/firo/qa/rpc-tests"
python3.11 integration/node/shielded_three_asset_regtest.py --srcdir="$PWD/build/core/bin"
```

The test keeps the recipient wallets unavailable while creating their incoming payments. Alice recovers all three bootstrap notes, and devices A and B pay Bob 0.99 FIRO, 60 test USDC and 80 test USDT. A fourth encrypted output returns 40 test USDC to Alice's original address. Devices A and C prepare a fresh transaction from the new chain state to spend the original notes again. Bob then recovers his three notes and uses devices B and C for a second payment. Alice scans the new outputs using the same offline address.

| Signers and operation | Historical notes before spend | Proof bytes | Shielded frame bytes | Complete Firo transaction bytes | Local result |
| --- | ---: | ---: | ---: | ---: | --- |
| AB, pay Bob | 3 | 259,204 | 270,220 | 277,757 | Confirmed on both nodes |
| AC, try Alice's spent inputs again | 7 | 259,230 | 270,246 | 287,867 | Both nodes rejected the existing nullifiers |
| BC, pay Alice's original address | 7 | 259,217 | 270,233 | 287,854 | Confirmed on both nodes |

The AC candidate passed public proof verification at the updated root and produced the same three nullifiers as AB. Both validators rejected it with `pq-asset-duplicate-tag`. A missing second approval prevented signing. The nodes also rejected a substituted USDC output and a changed FIRO fee. Disconnecting the BC block restored the post-AB reserve, note history and spent tags. Reconsidering it restored the final 0.98 FIRO reserve, 11 historical notes and six spent tags on both nodes. [Raw measurements, transaction IDs and rejection reasons](regtest.json)

A second run from a fresh chain reproduced both confirmations, both duplicate-tag rejections and both nodes’ disconnect/reconnect results. At 2²⁴ distinct headers the median proof grew to 270,112 bytes and the median shielded frame to 281,128 bytes. That population used three wallet notes and 16,777,213 deterministic synthetic headers. [Full-scale measurements](https://github.com/insomp/libsparkpq/blob/aa4e6dbb71588520864816b94b857c1351f51be3/docs/shielded-three-assets/scale.md)

## RPC and wallet interfaces

| Operation | Interface |
| --- | --- |
| Read the active carrier, root, notes, reserve and spent tags | `firo-cli -regtest pqassetpool` |
| Bootstrap with the three canonical notes in FIRO, USDC, USDT order | `firo-cli -regtest -stdin pqassetbootstrap` with one hex-encoded bundle on standard input |
| Produce a raw transaction from a signed shielded frame | `firo-cli -regtest -stdin pqassetraw` with one hex-encoded frame on standard input |
| Submit a raw transaction for validation | `firo-cli -regtest -stdin sendrawtransaction` |
| Create a reusable receiving address or recover an encrypted opening | `sparkpq_shielded_wallet_tool init` and `open` |
| Prepare a payment, review and approve the intent, and run the two signing devices | `sparkpq_shielded_transfer_tool draft`, `review`, `approve` and `sign` |

The [functional test](../../integration/node/shielded_three_asset_regtest.py) supplies complete arguments and examples, including multi-hundred-kilobyte frames sent over RPC. The two signing devices run as separate OS processes with separate key directories on one host. [Proof relation and security limits](https://github.com/insomp/libsparkpq/blob/1668bc82ec3d0d4de3718a1b65407e433dda6fa7/docs/shielded-three-assets/README.md)
