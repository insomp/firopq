# Integration boundaries and release gates

This superproject pins the entire upstream Firo source and the Spark PQ research library through Git submodules. The prepare script materializes a separate source checkout and applies one CMake include; the source submodules stay unchanged. It verifies the exact upstream CMake blob before patching. No existing Spark proof path, P2P format, wallet or consensus rule is altered.

## Current integration
- Upstream Firo CMake 3.22 and C++20.
- Opt-in research targets; default build does not link libsparkpq to the daemon.
- Host smoke test checks raw byte mapping to Firo's uint256 (not display hex), and the missing-backend and network rejection paths.
- Library tests include research transaction binding, duplicate tags and in-memory rollback. No fake backend is linked to any daemon.
- CI is intended to build real Firo daemon and CLI plus the research checks; its result must be checked separately. The full upstream build is not verified locally.

## Production gates
1. Obtain exact LRS specification, independent vectors and parameter/security analysis, including the quantum random-oracle model.
2. Implement and review real KeyGen, membership/tag proof, sign-parity, rejection sampler and serialization; perform constant-time review and actual proving/verifying benchmarks.
3. Specify coin and amount commitments, linked range/balance proofs, address privacy, encrypted notes and wallet recovery. Prevent inflation, replay and framing.
4. Introduce separate versioned Firo mint/spend types and bounded canonical parsing; pin a stable nullifier domain. Design and implement durable chain state, mempool, reorg, IBD and migration logic. Preserve historical Spark validation.
5. Independent audits, fuzzing, deterministic cross-platform tests, regtest and testnet consensus testing, activation review. No production enablement in this project.

No activation height, production network switch, wallet RPC, or private transaction command has been added. Research output is not a usable privacy coin.

The pinned arbitrary-amount research model replaces fixed denomination pools. The current host smoke and state-transition tests do not test genuine BLOOM, linked amount proofs or real PQ transactions. See the revised README and library protocol documentation.

The current pin requires the explicit selector-aware BLOOM interface. CI also runs the independent Python value-proof experiment; it has no production parameter set or Firo adapter and cannot authorize a spend. Existing Firo node and consensus paths remain unchanged.
