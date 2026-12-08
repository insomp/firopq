# Two independently validated 2-of-3 redemptions on Firo regtest

Two paying wallets locked one regtest FIRO each to the same reusable offline address. No receiving or signing process ran during the two deposits. AB redeemed the first note and BC redeemed the second. Each payout UTXO held 0.98 regtest FIRO after the 0.02 FIRO exit fee. Both validators agreed on the final best-block hash, the two consumed tags, the zero remaining pool balance and the exact confirmed payouts.

AC retried note 1 after AB confirmed, with a new carrier outpoint, updated state root, new payout script and fresh device approvals. The package passed the complete native proof verifier. The second node rejected the raw transaction with `pq-threshold-duplicate-tag`. The pool still held one FIRO before and after this retry. Its carrier and the mempool stayed unchanged. The recorded tag matches AB exactly and differs from BC.

## Measurements

| Pair | Funded note | Disposition | Proof package (B) | Firo transaction (B) | Prove (s) | Verify (s) | RPC admission (s) |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| AB | 1 | Confirmed | 729,325 | 734,656 | 2.755 | 2.230 | 2.266 |
| AC-retry | 1 | Duplicate tag rejected | 729,290 | 734,877 | 5.771 | 2.228 | 2.267 |
| BC | 2 | Confirmed | 729,293 | 734,880 | 2.706 | 2.223 | 2.236 |

| Funding wallet | Note record (B) | Firo transaction (B) | Create note (ms) |
| --- | ---: | ---: | ---: |
| 1 | 2,569 | 2,806 | 1.633 |
| 2 | 2,569 | 5,443 | 1.632 |

Each row is one observation from the hosted Linux run. Proving includes both signer processes and package serialization. Verification checks the complete native wire. RPC admission measures the independent node's `sendrawtransaction` round trip, including validation, and excludes mining. The Firo transaction carries the proof package, the previous pool state and transaction framing. Mint transactions pay a 0.01 FIRO fee and use distinct real regtest UTXOs. Wallet 1 funded wallet 2 through a transparent setup transfer.

The independent validator was given the exact serialized block after allowing five seconds for ordinary peer synchronization. The AB block was already present via peer relay. The BC block was passed to the other node by RPC. Each had to become the exact best block on both nodes. Earlier peer-only regressions stopped with the second node one block ahead. The cause of that propagation failure is unresolved. The raw data labels the chosen pairs for reproducibility. The experiment measures two funded candidates and a fixed public denomination. Observer anonymity and 128-bit concrete security remain open.

[Original GitHub Actions artifact](https://github.com/insomp/firopq/actions/runs/47981360700/artifacts/16134130485) · [Successful workflow](https://github.com/insomp/firopq/actions/runs/47981360700) · [Tested source](https://github.com/insomp/firopq/tree/944d4f5bd83886953206671641935c2b236ff594) · [Raw spend measurements](spends.csv) · [Raw funding measurements](funding.csv) · [Manual RPC instructions](../PRIVATE_THRESHOLD_REGTEST.md) · [Nine local proofs and IEEE-format paper](https://github.com/insomp/libsparkpq/tree/2a67f7339cd8a71d753c1288125609c52992872c/docs/threshold-funded)
