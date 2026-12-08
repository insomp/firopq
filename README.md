# FiroPQ — Firo Core + Spark PQ research integration

**Research only — no post-quantum private spending, no production activation, and no real funds.** This repository is a pinned integration superproject, not a new consensus fork or a release of Firo Core.

- Complete upstream Firo Core: `firo/`, pinned to [05f23848](https://github.com/firoorg/firo/commit/05f23848a3a40e508186788cd8bb6fe72ccf329c).
- Spark PQ library: `libsparkpq/`, pinned to [4a89401](https://github.com/insomp/libsparkpq/commit/4a8940121f1a5c9616fe6ff5c74c97beb9679cb0).
- Firo CMake integration is opt-in and builds a separate research executable, not a consensus verifier. The existing Firo daemon, wallet, chain parameters and legacy Spark formats are unchanged.

The repository's Linux CI can use an isolated runner for trusted pushes and manual runs on `main` and `research/packed-joint-threshold`. Runner setup, verification and rollback instructions are in the [research branch deployment guide](https://github.com/insomp/firopq/tree/research/packed-joint-threshold/deploy/server).

## Checkout and build (Linux)

```bash
git clone --recurse-submodules https://github.com/insomp/firopq.git
cd firopq
python3 scripts/prepare.py
make -C build/firo/depends NO_QT=1 -j2
cmake -S build/firo -B build/core \
  --toolchain "$PWD/build/firo/depends/$(build/firo/depends/config.guess)/toolchain.cmake" \
  -DBUILD_GUI=OFF -DBUILD_DAEMON=ON -DBUILD_CLI=ON \
  -DBUILD_TESTS=ON -DBUILD_SPARKPQ_RESEARCH=ON
cmake --build build/core --target firod firo-cli sparkpq_firo_check -j2
```

See upstream [build-unix.md](https://github.com/firoorg/firo/blob/05f23848a3a40e508186788cd8bb6fe72ccf329c/doc/build-unix.md) for dependency prerequisites. The prepare script creates a separate checkout; it does not dirty the pinned source submodules. It refuses to overwrite an existing work directory. Configure and build with the same depends toolchain.

`sparkpq_firo_check` runs the library's original tests, research transaction/reorg tests, and a Firo host boundary smoke test using the real upstream `uint256` type. The smoke test checks byte order and fail-closed verification; it does not activate any chain rules.

## BLOOM-only arbitrary-amount private transactions

Spark PQ targets arbitrary amounts in atomic FIRO units, as in current Spark. There are no fixed denominations. The pinned library contains a confidential-transaction laboratory with one value-independent anonymity set, opaque value commitments and notes, and required BLOOM membership/tag verification plus a linked PQ amount-proof provider. MintPQ, SpendPQ, private remints and transparent exits share this model. The 50 state-transition and selector-linkage checks exercise arbitrary amounts, incorrect selected-coin value claims, tampering, double spends and rollback using deliberately forgeable test providers. The genuine composed cryptographic providers remain unavailable; the laboratory is disabled without them. A separate executable Python reference implements a candidate lattice commitment opening, range, and balance relation with shared selector commitments. It is not another LRS, uses insecure toy parameters, is not connected to the C++ verifier and cannot authorize spending. See the [shared-selector design](https://github.com/insomp/libsparkpq/blob/research/bloom-shared-selector/docs/SHARED_SELECTOR.md). No alternate LRS, wallet, or real consensus activation is included. See the [protocol design](https://github.com/insomp/libsparkpq/blob/research/bloom-shared-selector/docs/PQ_OPERATIONS.md).

## Status and remaining gates

Exact BLOOM LRS and confidential-transaction cryptographic providers are not implemented. The test doubles are deliberately forgeable and must never be used for transactions or linked into the daemon. The research ledger is in-memory and cannot validate Firo blocks. The build workflow is provided for reproducibility; a passing full Firo build is not claimed until its results are verified.

Upstream code and the library retain their own MIT licenses. See [integration design](docs/INTEGRATION.md) for activation blockers and boundaries.
