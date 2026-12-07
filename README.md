# FiroPQ — Firo Core + Spark PQ research integration

**Research only — no post-quantum private spending, no production activation, and no real funds.** This repository is a pinned integration superproject, not a new consensus fork or a release of Firo Core.

- Complete upstream Firo Core: `firo/`, pinned to [05f23848](https://github.com/firoorg/firo/commit/05f23848a3a40e508186788cd8bb6fe72ccf329c).
- Spark PQ library: `libsparkpq/`, pinned to [2996bda](https://github.com/insomp/libsparkpq/commit/2996bda9c33f551d21d7ef2b39ff9c2cc61c41c0).
- Firo CMake integration is opt-in and builds a separate research executable, not a consensus verifier. The existing Firo daemon, wallet, chain parameters and legacy Spark formats are unchanged.

## Checkout and build (Linux)

```bash
git clone -b research/stern-lrs --recurse-submodules https://github.com/insomp/firopq.git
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

## Independent Stern-style LRS experiment

This branch adds an optional C++ proof backend using OpenSSL SHAKE256 and RAND_bytes. It performs actual proof generation and verification for the candidate binary-witness membership/tag relation, but uses deliberately insecure toy matrices, is not BLOOM, and has no established anonymity or post-quantum security. The `sparkpq_firo_check` target runs its tests, including research-ledger double-spend and rollback checks with a fake monetary verifier. No new consensus rules or wallet operations are enabled. See the [research design and security limitations](https://github.com/insomp/libsparkpq/blob/research/stern-lrs/docs/STERN_EXPERIMENT.md).

## Status and remaining gates

Exact BLOOM LRS and confidential-transaction cryptographic providers are not implemented. The test doubles are deliberately forgeable and must never be used for transactions or linked into the daemon. The research ledger is in-memory and cannot validate Firo blocks. The build workflow is provided for reproducibility; a passing full Firo build is not claimed until its results are verified.

Upstream code and the library retain their own MIT licenses. See [integration design](docs/INTEGRATION.md) for activation blockers and boundaries.
