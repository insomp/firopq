# Target: Firo's BLOOM linkable-ring-signature extension

The target is the construction in the abstract by Quintyne-Collins, Slaughter and Yap, developed for Firo, not the original non-linkable BLOOM (IACR 2022/1307), and not a substitute proof system.

## Candidate relation for specification review

For an ordered public key matrix T, a binary witness s, public tag u and a secret unit selector v, the intended relation at the mathematical level is:

- A*s = T*v (candidate public-key map, confirm against the extension).
- B*s = u modulo p.
- Every coefficient of s is binary, and v selects exactly one key.

These conditions must refer to the same committed witness. If the public key map is A*s, two distinct binary witnesses for that key give A*(s-s')=0 with a short nonzero difference. The concrete reduction and norm must follow the authors' specification. A globally fixed tag matrix is necessary for the proposed spend namespace; ring- or message-dependent tags would defeat duplicate detection.

The original BLOOM sign-symmetric membership relation cannot simply be reused: the new construction requires an exact non-sign-invariant relation and a committed per-signature sign parity that allows the bimodal sampler without permitting a second witness or leaking signer information. The exact commitment, challenge, recursion and extraction equations, parameter sets, encodings and bounds remain unknown. Do not select them based on the abstract alone.

## Firo boundary

Preserve historical Spark formats. Bind proof statements to the canonical transaction message, chain, ordered cover set and tag; prevent value inflation by proving the input commitment and value refer to the same secret. The LRS alone cannot establish hidden amounts, recipient privacy or balance. No production activation or consensus entry point is added.

## Regression testing

CI first builds the pinned library, then the actual Firo dependency tree and opt-in host test, then firod and firo-cli. Existing upstream regression scripts exercise standard Spark mint/spend, batching, transaction lookup, wallet, mempool reorg and double-spend behavior. These validate preservation of existing Firo operations only; none demonstrates PQ spending or the security of the new LRS.

The exact extension's full paper (or authoritative algorithms and test vectors) is still required to complete the actual backend.

## BLOOM-only transaction operations

The main development path now includes a denomination-pool laboratory model, allowing amount conservation without an additional hidden-amount proof or alternative ring signature. `MintPQ` uses authenticated funding fixtures; `SpendPQ` checks BLOOM-style membership/tag provider results, binds all outputs and fees, and rejects duplicate tags globally across denomination rings. No genuine BLOOM provider is available and no actual Firo consensus operation is enabled. See the [full design](https://github.com/insomp/libsparkpq/blob/research/bloom-pq-operations/docs/PQ_OPERATIONS.md).
