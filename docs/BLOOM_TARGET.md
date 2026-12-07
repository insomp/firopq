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


## Arbitrary-amount Spark PQ

The main path now uses value-independent cover sets with one-time keys and opaque amount commitments. BLOOM remains the sole intended anonymous spend signature; additional PQ value proofs must establish ranges, integer conservation and the same hidden selected coin and secret as BLOOM. No denomination pools or alternative ring signatures. See the [revised protocol](https://github.com/insomp/libsparkpq/blob/research/bloom-confidential/docs/PQ_OPERATIONS.md). Both cryptographic providers remain unimplemented; no Firo consensus activation.

## Explicit shared-selector commitment

Each input now carries a commitment D to the hidden selector. The C++ pool requires a selector-aware BLOOM verifier; signing D as message bytes alone is insufficient. A separate Python value-proof experiment demonstrates the candidate integer and commitment relations, not the BLOOM extension or a secure composed protocol. See [design and measured limits](https://github.com/insomp/libsparkpq/blob/research/bloom-shared-selector/docs/SHARED_SELECTOR.md).
