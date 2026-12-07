# Local regression evidence (8 December 2026)

Linux x86-64, Intel Xeon Platinum 8573C, GCC 14.2.0, Release. Incremental rebuild of the pinned Firo source and dependencies succeeded.

- Joint proof RPC: three valid frames accepted, twelve changed-context/fee/commitment/truncated frames rejected.
- Native tool: insufficient signers and cross-asset value substitution rejected.
- Existing library arithmetic: 2,654 checks.
- Existing research transaction and reorg tests: passed.
- Existing confidential tests: 50 checks using test-only providers.
- Existing native BLOOM tests: 38 checks.
- Existing carrier tests: 69 checks.
- Existing wallet tests: 28 checks.
- Existing two-node offline wallet regression: passed. Receiver stopped during two native payments, recovered after restart, view-only scan, redemption, repeat-spend rejection and reorganization.
- New standalone hosted library workflow: [success](https://github.com/insomp/libsparkpq/actions/runs/47934302976).

The daemon proof-verification test and two-node payment regression used separate fresh regtest environments. The latter exercises the older one-input FIRO-only payment format. The proof-only RPC does not change the pool.

Firo originally pinned the joint proof source at 1e38797ad58f8ba9df99fe725a28cf37ce522062. The current pin adds the explicit standard string header to an existing unrelated Windows test. Proof, node, and wallet implementations are identical. The earlier Firo workflow is the relevant clean-build run: https://github.com/insomp/firopq/actions/runs/47934416364.

See [manual RPC guide](JOINT_LAB_RPC.md) and [measurement CSVs](https://github.com/insomp/libsparkpq/tree/research/joint-assets-threshold/docs/joint-asset-lab).
