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

The Firo carrier allows ten funded notes per pool. The separate large-population size benchmark measures 2²⁴ different headers, of which two hold funds. The formal parameter and sign-response gaps remain open. [Library benchmark and security audit](https://github.com/insomp/libsparkpq/blob/research/packed-joint-threshold/docs/packed-joint/paper-optimization.md)
