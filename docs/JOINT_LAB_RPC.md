# Manual regtest for the joint asset and threshold-policy proof

[Two-node funded transfer of FIRO, test USDC and test USDT](three-asset-regtest/README.md)

This branch is an isolated research extension of the existing offline-address FiroPQ carrier. The new RPC checks a standalone public proof. It returns a JSON object with validity and lengths. The RPC is implemented in the daemon and requires regtest. It does not create a wallet address, transfer assets, authorize a funded note, or create a transaction. Existing `mintpq` and `spendpq` continue to use the earlier native single-input FIRO-only carrier. The new proof format cannot be passed to them.

## Build from pinned source

On Linux, use a fresh checkout and working directory. Never connect this experimental regtest to public networks.

```bash
git clone --branch research/packed-joint-threshold --recurse-submodules https://github.com/insomp/firopq.git
cd firopq
git init --object-format=sha256 bloom-lrs
git -C bloom-lrs remote add origin https://github.com/reubenyap/bloom-lrs.git
git -C bloom-lrs fetch --depth=1 origin dc348a1d8eacd739b6afbba37bd535acd6138988aba8d5c23d03d01aaa0073d5
git -C bloom-lrs checkout --detach FETCH_HEAD
python3 libsparkpq/experiments/native_bloom/prepare.py bloom-lrs --check
sudo apt-get update
sudo apt-get install -y build-essential cmake ninja-build pkg-config curl bison python3 autoconf automake libtool gperf patch libboost-dev
python3 scripts/prepare.py
git clone --depth 1 --branch 0.15.0 https://github.com/open-quantum-safe/liboqs.git build/oqs-source
test "$(git -C build/oqs-source rev-parse HEAD)" = 97f6b86b1b6d109cfd43cf276ae39c2e776aed80
cmake -S build/oqs-source -B build/oqs-build -DCMAKE_BUILD_TYPE=Release -DOQS_BUILD_ONLY_LIB=ON -DOQS_USE_OPENSSL=OFF -DOQS_MINIMAL_BUILD=KEM_ml_kem_768 -DBUILD_SHARED_LIBS=OFF -DCMAKE_INSTALL_PREFIX="$PWD/build/oqs-install"
cmake --build build/oqs-build --parallel 2
cmake --install build/oqs-build
make -C build/firo/depends NO_QT=1 -j2
cmake -S build/firo -B build/core -G Ninja \
  --toolchain "$PWD/build/firo/depends/$(build/firo/depends/config.guess)/toolchain.cmake" \
  -DCMAKE_BUILD_TYPE=Release -DBUILD_GUI=OFF -DBUILD_DAEMON=ON -DBUILD_CLI=ON \
  -DBUILD_TESTS=ON -DBUILD_SPARKPQ_RESEARCH=ON -DBUILD_SPARKPQ_NODE_LAB=ON \
  -DSPARKPQ_BUILD_NATIVE_BLOOM=ON -DSPARKPQ_BUILD_DURABLE_STATE=OFF \
  -DSPARKPQ_BUILD_PQ_WALLET=ON -DSPARKPQ_BLOOM_SOURCE_DIR="$PWD/bloom-lrs" \
  -DSPARKPQ_OQS_ROOT="$PWD/build/oqs-install"
cmake --build build/core --target firod firo-cli sparkpq_joint_asset_lab_tool --parallel 2
```

The committed workflow has the equivalent dependency/build steps and also runs the existing offline wallet tests.

## Run the new RPC interactively

```bash
build/core/bin/sparkpq_joint_asset_lab_tool joint-public
DATA=$(mktemp -d)
build/core/bin/firod -regtest -datadir="$DATA" -rpcport=28882 -port=28883 -listen=0 -connect=0 -dnsseed=0 -disablewallet=1 -daemon
build/core/bin/firo-cli -regtest -datadir="$DATA" -rpcport=28882 -rpcwait getblockchaininfo
build/core/bin/firo-cli -regtest -datadir="$DATA" -rpcport=28882 help pqverifyjointlab
python3 -c 'from pathlib import Path; print(Path("joint-public/statement-0.bin").read_bytes().hex()); print(Path("joint-public/proof-0.bin").read_bytes().hex())' |
  build/core/bin/firo-cli -regtest -datadir="$DATA" -rpcport=28882 -stdin pqverifyjointlab
```

Expect `"valid": true`, `"statement_bytes": 1324`, approximately 35,636 proof bytes for the compact v2 layout and `"scope": "standalone-research"`. The proof size varies slightly with fresh randomness. To test the other two possible signing subsets, change both filenames to index 1 or 2. Truncation and modifications of the context, fee and commitment must result in false. For a repeatable run covering those cases and collecting CSVs:

```bash
build/core/bin/firo-cli -regtest -datadir="$DATA" -rpcport=28882 stop
python3 integration/node/joint_lab_rpc.py --bin build/core/bin --results joint-rpc-results
```

The automatic script creates fresh public fixtures and verifies v1, v2 and v3 with each of the three possible signer pairs. It checks the node's best block and mempool before and after the public verification calls. The fixture generator holds both selected keys in one process. The node checks knowledge of the pair's key preimages and the private value constraints for every note.

## Verify three asset classes

Use the v3 fixture to exercise native FIRO (class 0), test USDC (class 1) and test USDT (class 2). Each fixture contains three inputs and four outputs. All three asset classes participate, and the fee is denominated in FIRO. The fixed classes are part of this research relation. The node receives a 1,708-byte public statement containing the context, fee, seven ordered commitments and three public keys. Amounts, per-note asset choices and the selected signer pair belong to the witness.

Fixture 0 opens inputs of 1 FIRO, 100 test USDC and 80 test USDT. Its four outputs contain 0.99 FIRO, 60 test USDC, 40 test USDC and 80 test USDT. The remaining 0.01 FIRO pays the fee.

Generate the three fixtures in a fresh directory, then submit one proof to a new local daemon.

```bash
build/core/bin/sparkpq_joint_asset_lab_tool three-asset-public v3
DATA=$(mktemp -d)
build/core/bin/firod -regtest -datadir="$DATA" -rpcport=28884 -port=28885 -listen=0 -connect=0 -dnsseed=0 -disablewallet=1 -daemon
build/core/bin/firo-cli -regtest -datadir="$DATA" -rpcport=28884 -rpcwait getblockchaininfo
python3 -c 'from pathlib import Path; p=Path("three-asset-public"); print((p/"statement-0.bin").read_bytes().hex()); print((p/"proof-0.bin").read_bytes().hex())' |
  build/core/bin/firo-cli -regtest -datadir="$DATA" -rpcport=28884 -stdin pqverifyjointlab
build/core/bin/firo-cli -regtest -datadir="$DATA" -rpcport=28884 stop
```

The fixture index selects the omitted key. Index 0 uses BC, index 1 uses AC, and index 2 uses AB. Each verification returns `valid`, `scope`, `statement_bytes` and `proof_bytes`. The test writes v3 proving and verification timings to `three-asset-benchmark.csv`. The `version=3` rows of `rpc.csv` record each fresh-node check.

For each pair the RPC test changes the fee, context and individual note commitments. It also replaces a test-USDC output commitment with a test-USDT commitment, performs the reverse substitution, and replaces a native FIRO output commitment with each test token in turn. The proof generator separately checks the witness constraints after recomputing dishonest commitments, including paying the FIRO fee in either test token. This RPC has no side effects on balances or issuance. Its asset names identify the fixed test classes.

On a fresh local Firo daemon all three v3 proofs verified and all 48 v3 mutations failed. The original two-asset layouts verified six proofs and rejected thirty mutations. The node tip and mempool stayed unchanged throughout. [Three-asset proof sizes and timings](three-asset-regtest/benchmark.csv) · [All RPC results](three-asset-regtest/rpc.csv)

## Existing offline payment RPCs

The previous suite has `getpqaddress`, `getpqviewkey`, `scanpqview`, `getpqpool`, `listpqcoins`, `getpqbalance`, `mintpq` and `spendpq`. Use the existing two-node functional test to reproduce transparent funding, offline receipt and ordinary single-input spend:

```bash
cp integration/node/offline_regtest.py build/firo/qa/rpc-tests/pq_offline_regtest.py
export FIROD="$PWD/build/core/bin/firod"
export FIROCLI="$PWD/build/core/bin/firo-cli"
cd build/firo/qa/rpc-tests
python3.11 pq_offline_regtest.py --srcdir="$(dirname "$FIROD")"
```

The legacy functional test framework requires Python 3.11 (it imports asyncore). Separate mnemonic-wallet data directories and equal experimental builds are mandatory. See the repository README for syntax and carrier limits. These RPCs do not yet accept the new proof, asset identifiers or threshold policies.

[Research relation, measurements and paper](https://github.com/insomp/libsparkpq/tree/research/joint-assets-threshold/docs/joint-asset-lab)

## Select the proof layout

A tool built with the updated submodule generates a compact v2 statement by default. The verifier dispatches using the statement's fourth byte and binds the version into the transcript. To generate the original layout for interoperability testing:

```bash
build/core/bin/sparkpq_joint_asset_lab_tool legacy-public v1
```

Use the same `pqverifyjointlab` command above with the files from `legacy-public`. The node accepts the original two-asset layouts and the three-asset v3 layout. Hinted profiles are measured in the library tool. For the wire-format comparison, see the [benchmark and research paper](https://github.com/insomp/libsparkpq/tree/research/joint-assets-threshold/docs/joint-asset-lab/compact).
