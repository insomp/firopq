# FiroPQ — Firo Core + Spark PQ research integration

**Research only — no post-quantum private spending, no production activation, and no real funds.** This repository is a pinned integration superproject, not a new consensus fork or a release of Firo Core.

- Complete upstream Firo Core: `firo/`, pinned to [05f23848](https://github.com/firoorg/firo/commit/05f23848a3a40e508186788cd8bb6fe72ccf329c).
- Spark PQ library: `libsparkpq/`, pinned to [2e5b3ce](https://github.com/insomp/libsparkpq/commit/2e5b3ce62231d8a10bbbef8aba017ceefd8fe95b).
- Firo CMake integration is opt-in and builds a separate research executable, not a consensus verifier. The existing Firo daemon, wallet, chain parameters and legacy Spark formats are unchanged.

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

## BLOOM-only transaction operations

`main` uses Firo's proposed BLOOM LRS as the sole intended private-spend signature scheme. The independent Stern research branch is not included. The pinned library adds a bounded denomination-pool model for `MintPQ`, `SpendPQ`, private remints (`TransferPQ`) and transparent redemption (`RedeemPQ`). Its 41 state-transition checks run as part of `sparkpq_firo_check`; they use an explicitly forgeable test-only proof provider. Without the genuine BLOOM backend, mint and spend are disabled. Denominations and amounts are public; recipient privacy and legacy migration are not implemented. See the [transaction proposal](https://github.com/insomp/libsparkpq/blob/research/bloom-pq-operations/docs/PQ_OPERATIONS.md).

## Status and remaining gates

Exact BLOOM LRS and confidential-transaction cryptographic providers are not implemented. The test doubles are deliberately forgeable and must never be used for transactions or linked into the daemon. The research ledger is in-memory and cannot validate Firo blocks. The build workflow is provided for reproducibility; a passing full Firo build is not claimed until its results are verified.

Upstream code and the library retain their own MIT licenses. See [integration design](docs/INTEGRATION.md) for activation blockers and boundaries.
