# Manual regtest for the joint asset and threshold-policy proof

This branch is an isolated research extension of the existing offline-address FiroPQ carrier. The new RPC checks a standalone public proof. It returns a JSON object with validity and lengths. The RPC is implemented in the daemon and requires regtest. It does not create a wallet address, transfer assets, authorize a funded note, or create a transaction. Existing `mintpq` and `spendpq` continue to use the earlier native single-input FIRO-only carrier. The new proof format cannot be passed to them.

## Build from pinned source

On Linux, use a fresh checkout and working directory. Never connect this experimental regtest to public networks.

```bash
git clone --branch research/joint-assets-threshold --recurse-submodules https://github.com/insomp/firopq.git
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

The automatic script generates throwaway public fixtures, starts a fresh local node, verifies six valid proofs across v1 and v2, checks thirty modified frames and stops the node. It also invokes the native proof generator's internal regression tests. It needs no funded wallet or blocks. The original v1 local run is recorded in JOINT_LAB_RESULTS.md. The refreshed script covers both versions. The two asset classes and three signer public keys are fixed-format statement fields. The witness is generated centrally; this is a proof of knowledge of two independent key preimages. A multisig signing session with separate devices is still a research task.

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

Use the same `pqverifyjointlab` command above with the files from `legacy-public`. The node accepts the native wire format for both layouts. Hinted profiles are measured in the library tool. For the wire-format comparison, see the [benchmark and research paper](https://github.com/insomp/libsparkpq/tree/research/joint-assets-threshold/docs/joint-asset-lab/compact).
