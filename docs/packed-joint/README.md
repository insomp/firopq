# Packed joint proof on two Firo regtest nodes

Two independently funded UTXOs paid one regtest FIRO each to the same exported offline address. The two validators agreed on the initial two-note balance, the payouts, the remaining value, and the terminal set of two spent tags.

| Signers | Note | Proof version | Proof B | Spend frame B | Firo transaction B | Outcome |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| AB | 1 | 2 | 99396 | 100108 | 105439 | confirmed |
| AC-retry | 1 | 2 | 99416 | 100128 | 105523 | pq-packed-duplicate-tag |
| AC-retry-JFS1 | 1 | 1 | 104478 | 105190 | 110585 | pq-packed-duplicate-tag |
| BC | 2 | 2 | 99422 | 100134 | 105529 | confirmed |

Both AC retries used fresh signed transactions after AB confirmed. Each passed cryptographic verification against the current carrier and then failed the duplicate-tag check. The mempool, carrier and remaining principal survived both retries. BC subsequently consumed the second note. The accepting peer mined each payout and the other node validated the relayed block. Cross-format tag equality permits upgrading the proof format without creating a new spending domain.

[Public spend and admission measurements](local-jfs2/spends.csv) · [Offline funding measurements](local-jfs2/funding.csv) · [Reproduce with the regtest RPCs](../PRIVATE_THRESHOLD_REGTEST.md#packed-module-lwr-two-signer-experiment)

An independent hosted build of commit `21873aa` repeated the test on fresh nodes. AB and BC confirmed with 99,413 B and 99,435 B proofs, respectively. Their complete Firo transactions measured 105,456 B and 105,542 B. The receiving node rejected AC's fresh JFS2 and JFS1 attempts on the same spent tag. The standalone asset RPC and the native offline recipient regression also passed in this build. [Hosted workflow](https://github.com/insomp/firopq/actions/runs/47995547117) · [Hosted spend data](hosted-jfs2/spends.csv) · [Hosted funding data](hosted-jfs2/funding.csv)

The Firo carrier allows ten funded notes per pool. The separate large-population size benchmark measures 2²⁴ different headers, of which two hold funds. The formal parameter and sign-response gaps remain open. [Library benchmark and security audit](https://github.com/insomp/libsparkpq/blob/research/packed-joint-threshold/docs/packed-joint/paper-optimization.md)

## Earlier multi-asset experiment

The subsequent research carrier completes a shielded three-asset transfer with independent signing processes and on-chain proof verification. [Implementation and two-node results](../shielded-three-assets/README.md)

The funded carrier redeems a fixed denomination in regtest FIRO. The separate `pqverifyjointlab` RPC checks two inputs, two outputs and two fixed asset classes. It verifies each asset's integer balance independently and charges the public fee to the FIRO class. The fixture generator holds the selected signing keys in one process. The asset proof has no funded membership check or spent tag.

On the JFS2 daemon, all six fresh native asset proofs passed across both proof formats and all three signer pairs. Thirty modified statements or proofs failed. The generator also rejected a same-total cross-asset substitution and a matched amount in the inactive asset lane. The three compact native proofs measured 35,640, 35,645 and 35,661 bytes plus a 1,324-byte public statement each. These sizes measure the standalone relation. [RPC outcomes](two-asset-regression/rpc.csv) · [Compact proof measurements](two-asset-regression/benchmark.csv) · [Original proof measurements](two-asset-regression/legacy-benchmark.csv) · [Reproduction commands](../JOINT_LAB_RPC.md)

After building the packed research branch, run the standalone RPC checks in the same checkout. Use a fresh results directory on each run.

```sh
cmake --build build/core --target firod firo-cli sparkpq_joint_asset_lab_tool --parallel 2
python3 integration/node/joint_lab_rpc.py --bin build/core/bin --results build/two-asset-rpc-results
```

For the next funded experiment, use a single note pool for FIRO and one regtest token. Bind the hidden asset identifier, amount, owner policy and spend tag to the same authenticated input. The tag must be stable for a given note across signer pairs and proof formats. Prove value conservation separately for each asset, with an explicit rule for issuing the test token. A private asset-type commitment is also a design goal in [Spats](https://eprint.iacr.org/2022/288).

An acceptance test would pay 100 TEST and 0.01 FIRO to the same offline address as two notes. With two independent signers, transfer 60 TEST to a recipient, return 40 TEST as private change and pay the 0.01 FIRO fee. Verify both recipients' balances by scanning, and test the following on two nodes.

- Reject replacing TEST change with FIRO while keeping the numerical sum unchanged.
- Reject payment of the FIRO fee with TEST and reject unapproved token creation.
- Accept a valid spend once. Reject a fresh same-note spend by another pair even if the proof version changes.

Measure the complete two-input proof, public frame and serialized transaction at the target population. The fixed-denomination optimization removes witness fields that a private variable-value transfer needs, so the funded multi-asset size requires a fresh measurement.
