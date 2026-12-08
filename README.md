# FiroPQ — Firo Core and Spark PQ research integration

[One-input 2-of-3 payments and same-asset miner fees on two Firo regtest nodes](docs/shielded-v8/README.md)

[Shared-fold 2-of-3 payments on two Firo regtest nodes](docs/shielded-v7/README.md)

GitHub Actions builds and tests run on GitHub-hosted Ubuntu 24.04. Each build checks out the public libsparkpq revision pinned by the FIRO commit. [Run the persistent regtest node on your own server](deploy/server/README.md)

[Diversified FIRO and test-token payments, viewing keys and two-node regtest](docs/shielded-v6/README.md)

[Consensus-enforced shielded FIRO, test USDC and test USDT with two signers](docs/shielded-three-assets/README.md)

[Packed two-device proof, cross-version double-spend tests and measured Firo transaction sizes](docs/packed-joint/README.md)

The current PQC6 regtest carrier accepts user-selected amounts of native FIRO, test USDC and test USDT. Two of three signers can authorize a shielded payment to an offline recipient. Each asset balances independently and the fee is paid in FIRO. The earlier threshold-funded experiment used 1 FIRO deposits and transparent payouts.

[Funded two-node benchmark](docs/threshold-funded/README.md) · [Manual RPC commands](docs/PRIVATE_THRESHOLD_REGTEST.md) · [Benchmarks and research paper](https://github.com/insomp/libsparkpq/tree/research/joint-assets-threshold/docs/threshold-funded)

The upstream core is pinned to [firoorg/firo 05f23848](https://github.com/firoorg/firo/commit/05f23848a3a40e508186788cd8bb6fe72ccf329c). The funded build uses [insomp/libsparkpq 4728bf3a](https://github.com/insomp/libsparkpq/commit/4728bf3ab2c1051f1cb8194ca40595178d764aef). The new transaction types activate only in the opt-in research build on regtest.

## Checkout and build (Linux)

```bash
git clone -b research/packed-joint-threshold --recurse-submodules https://github.com/insomp/firopq.git
cd firopq
git init --object-format=sha256 bloom-lrs
git -C bloom-lrs remote add origin https://github.com/reubenyap/bloom-lrs.git
git -C bloom-lrs fetch --depth=1 origin dc348a1d8eacd739b6afbba37bd535acd6138988aba8d5c23d03d01aaa0073d5
git -C bloom-lrs checkout --detach FETCH_HEAD
python3 libsparkpq/experiments/native_bloom/prepare.py bloom-lrs --check
python3 scripts/prepare.py
make -C build/firo/depends NO_QT=1 -j2
cmake -S build/firo -B build/core \
  --toolchain "$PWD/build/firo/depends/$(build/firo/depends/config.guess)/toolchain.cmake" \
  -DBUILD_GUI=OFF -DBUILD_DAEMON=ON -DBUILD_CLI=ON \
  -DBUILD_TESTS=ON -DBUILD_SPARKPQ_RESEARCH=ON \
  -DSPARKPQ_BUILD_NATIVE_BLOOM=ON -DSPARKPQ_BLOOM_SOURCE_DIR="$PWD/bloom-lrs" -DSPARKPQ_BUILD_DURABLE_STATE=OFF -DBUILD_SPARKPQ_NODE_LAB=ON
cmake --build build/core --target firod firo-cli sparkpq_firo_check sparkpq_firo_native_check -j2
```

See upstream [build-unix.md](https://github.com/firoorg/firo/blob/05f23848a3a40e508186788cd8bb6fe72ccf329c/doc/build-unix.md) for dependency prerequisites. The prepare script creates a separate checkout; it does not dirty the pinned source submodules. It refuses to overwrite an existing work directory. Configure and build with the same depends toolchain.

`sparkpq_firo_check` runs the library's original tests, research transaction/reorg tests, and a Firo host boundary smoke test using the real upstream `uint256` type. The smoke test checks byte order and fail-closed verification; it does not activate any chain rules.

## BLOOM-only arbitrary-amount private transactions

Spark PQ targets arbitrary amounts in atomic FIRO units, as in current Spark. There are no fixed denominations. The pinned library contains a confidential-transaction laboratory with one value-independent anonymity set, opaque value commitments and notes, and required BLOOM membership/tag verification plus a linked PQ amount-proof provider. MintPQ, SpendPQ, private remints and transparent exits share this model. The 50 state-transition and selector-linkage checks exercise arbitrary amounts, incorrect selected-coin value claims, tampering, double spends and rollback using deliberately forgeable test providers. The genuine composed cryptographic providers remain unavailable; the laboratory is disabled without them. A separate executable Python reference implements a candidate lattice commitment opening, range, and balance relation with shared selector commitments. It is not another LRS, uses insecure toy parameters, is not connected to the C++ verifier and cannot authorize spending. See the [shared-selector design](https://github.com/insomp/libsparkpq/blob/research/bloom-shared-selector/docs/SHARED_SELECTOR.md). No alternate LRS, wallet, or real consensus activation is included. See the [protocol design](https://github.com/insomp/libsparkpq/blob/research/bloom-shared-selector/docs/PQ_OPERATIONS.md).

## Actual upstream BLOOM integration experiment

This branch content-pins the reviewed source of Reuben's upstream [BLOOM implementation](https://github.com/reubenyap/bloom-lrs/commit/dc348a1d8eacd739b6afbba37bd535acd6138988aba8d5c23d03d01aaa0073d5) as a separate operator/CI checkout. No upstream source is redistributed. The optional native experiment builds a local extension of the original recursive membership relation: augmented columns contain the original key, original amount commitment and a freshly blinded commitment to the same amount. The original tag is unchanged. A separate amount proof reuses the BLOOM proof machinery with exact bit/carry equations, rather than a second anonymous spend signature scheme. The native laboratory test generates and verifies actual proofs for mint, transfer and redemption with pre-authenticated funding fixtures. See [native experiment design and limitations](https://github.com/insomp/libsparkpq/blob/research/bloom-native/docs/NATIVE_BLOOM.md). Build and test status must be checked in CI. No daemon consensus/wallet modifications; no security claim.

## Wallet, durable state and scaling experiment
This branch adds optional ML-KEM-768/AES-256-GCM one-time invoice addresses, view-only scans and deterministic recovery; canonical laboratory wire serialization, SQLite block journaling/replay and conflict staging; larger cover-depth support and exact integer verifier decisions. See [implementation details and limitations](https://github.com/insomp/libsparkpq/blob/research/bloom-wallet-state/docs/WALLET_STATE_RESEARCH.md). These components are NOT Firo consensus, reusable stealth addressing, or migration of real funds. The wallet also constructs complete lab MintPQ and SpendPQ transactions with fresh provider randomness, encrypted payments and change, and recipient recovery/redemption. The wallet requires OpenSSL 3.5+; it is built separately from the Firo depends toolchain.
 
A separate regression probe exercises actual legacy Spark redemption to a confirmed transparent regtest UTXO, validates an experimental MintPQ proof with that observed amount, and tests normal UTXO consumption/reorg. It does NOT mint PQ coins on the Firo chain or atomically bridge the two systems.

## Experimental native regtest node
The opt-in `BUILD_SPARKPQ_NODE_LAB` flag adds transaction types 12/13 and mandatory pool-transition validation on regtest only. A single state carrier UTXO binds the amount and spent-tag state, so ordinary Firo UTXO writes, undo and mempool conflict handling apply atomically. Bootstrap uses height-1 coinbase vout 0, after maturity and DIP0003 activation. Requires all local peers to run this exact build; never connect to unmodified regtest or public networks. Use `pqcontext`, `pqcreateraw`, `pqinspect` plus the normal `signrawtransaction`/ `sendrawtransaction` commands. The standalone fixture tool uses publicly predictable secrets; not a real wallet. State is capped at 128 coins, 64-member rings, one private input, two outputs and 145000 bytes. See [carrier design](https://github.com/insomp/libsparkpq/blob/research/bloom-regtest/docs/REGTEST_CARRIER.md). Reusable addresses are interactive encrypted invoice contacts, not noninteractive stealth addresses. Native wallet DB and a reusable offline address design remain open. CI status must be checked.

## Status and remaining gates

The upstream BLOOM LRS and an experimental extended value relation are now included in the optional build path. They are not an audited or production-ready cryptographic provider. The test doubles are deliberately forgeable and must never be used for transactions or linked into the daemon. The research ledger is in-memory and cannot validate Firo blocks. The build workflow is provided for reproducibility; a passing full Firo build is not claimed until its results are verified.

Firo and libsparkpq retain their MIT licenses; the separate BLOOM checkout has no explicit license file at the pin, so confirm the applicable license and permissions before distribution. See [integration design](docs/INTEGRATION.md) for activation blockers and boundaries.

### Native wallet RPCs (experimental)
The node wallet derives PQ roots from the unlocked Firo mnemonic seed, reserves invoice indices in the wallet database, scans the active chain for encrypted notes and checks the carrier's spent-tag set. It adds getpqcontact, getpqaddress, pqrequestinvoice, pqreplyinvoice, pqacceptinvoice, getpqviewkey, getpqpool, listpqcoins, getpqbalance, mintpq and spendpq. All amounts are integer atomic units. The optional native wallet requires a separate static liboqs 0.15.0 installation, built with ML-KEM-768 only and OQS_USE_OPENSSL=OFF, passed as SPARKPQ_OQS_ROOT together with SPARKPQ_BUILD_PQ_WALLET=ON. Firo's OpenSSL 1.1.1 continues to provide AES-GCM and HMAC. The standalone OpenSSL 3.5 wallet remains supported. The node uses a mnemonic wallet; use -usemnemonic=1 at creation. Scan and invoice index cap is 4096, chain scan cap 10000 blocks. No native GUI. Native wallet and node tests must pass before the branch can be considered usable for isolated regtest.

## Noninteractive offline-address research
The offline suite supports sending to a reusable address while the recipient is completely offline. It combines ML-KEM-768 with a diversified binary BLOOM witness and a recipient-keyed tag circuit using SHAKE256. See [specification and security limitations](https://github.com/insomp/libsparkpq/blob/research/bloom-offline-address/docs/OFFLINE_ADDRESS.md). This is a new, incompatible research suite with its own native regtest transaction types 14/15 and carrier version 2. Do not reuse data directories from the previous invoice experiments. The workflow tests the wallet/circuit, a full 64-member proof and the two-node Firo path. Verify CI before claiming node readiness. No security or deployability claim.

### Offline wallet RPCs (experimental, regtest only)
- `getpqaddress`: one stable, hex-encoded reusable address. Recipient need not be running during mint or transfer.
- `getpqviewkey` and `scanpqview address view_root`: incoming note scanning, no spending authority.
- `getpqpool`, `listpqcoins`, `getpqbalance`: confirmed state and seed-derived wallet recovery.
- `mintpq funding_outpoints_json recipients_json fee_atomic`: explicit transparent inputs, arbitrary positive amounts, exact funding. First mint must consume height-1 coinbase output 0 after maturity/activation. `spendpq coin_key recipients_json transparent_exits_json fee_atomic`: one private input, exact balance, up to two outputs/exits. Example recipient list: `[{"address":"<reusable hex address>","amount":123456789}]`. Fees and amounts are atomic units. New receiving outputs use fresh ML-KEM encapsulations even for repeated addresses.
- `pqcontext`, `pqcreateraw`, `pqinspect`: version-2 public carrier tools.

Build with the pinned dependencies and flags in the CI workflow. Use fresh isolated regtest data directories and mnemonic wallets. This variant increases ONLY the experimental regtest block weight ceiling to 4,000,000 and PQ payload ceiling to 900,000 bytes; the 2 MB serialized block limit remains. Ordinary network limits are unchanged. All peers must run the same experimental version. No public testnet, mainnet, GUI, automatic coin selection, production security, or reusable-address anonymity proof is claimed. Run the two-node integration test using the exact command in the workflow. The test stops the recipient daemon during two payments and verifies restart recovery, view scan, spend, redemption, replay rejection and reorg. Check the workflow result, not merely existence of the test.

## Joint asset and authorization lab

The regtest-only `pqverifyjointlab` RPC checks the standalone two-asset, two-input/two-output balance and authorization proof. See [the complete manual and regression instructions](docs/JOINT_LAB_RPC.md). The ledger, wallet, and existing payment RPCs still use the earlier offline suite. See the linked libsparkpq research note for remaining protocol work.
