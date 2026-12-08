# Two offline receipts and three signer pairs

On isolated regtest, v3 locks ordinary FIRO in one pool UTXO. Each deposit pays one FIRO into the pool and each redemption pays one FIRO less its fee to a transparent destination. Spending the common pool outpoint leaves the choice of funded note inside the proof. The verifier checks two independent approvals and the note membership proof before testing the public spend tag against confirmed history. The protocol supports up to ten actual funded records in this experiment.

[Measured funding and spend results](threshold-funded/README.md) · [Successful two-node test](https://github.com/insomp/firopq/actions/runs/47981360700)

## Reproduce the funded benchmark

Follow the [Linux build instructions](JOINT_LAB_RPC.md) on the `research/joint-assets-threshold` branch, including the pinned libsparkpq and BLOOM sources and the research wallet build options. Build the new signer and run the isolated experiment:

```bash
cmake --build build/core --target firod firo-cli sparkpq_threshold_bench --parallel 2
export FIROD="$PWD/build/core/bin/firod"
export FIROCLI="$PWD/build/core/bin/firo-cli"
export THRESHOLD_TOOL="$PWD/build/core/bin/sparkpq_threshold_bench"
export THRESHOLD_RESULTS="$PWD/build/threshold-results"
cp integration/node/threshold_regtest.py build/firo/qa/rpc-tests/pq_threshold_regtest.py
srcdir="$PWD/build/core/bin"
(cd build/firo/qa/rpc-tests && python3 pq_threshold_regtest.py --srcdir="$srcdir")
```

Use a fresh results path each time. Two paying wallets spend distinct regtest UTXOs to the same exported offline address. The first wallet funds the second wallet in a transparent setup transaction. Recipient and device processes are stopped during both payments. Pair AB redeems the first note. AC generates a fresh, otherwise valid transaction using the new carrier outpoint, a new destination, and new approvals. The independent node must reject it with `pq-threshold-duplicate-tag`, leaving the pool, mempool and remaining principal intact. BC then redeems the second note (index 1). The test also checks that ordinary transactions cannot withdraw from the pool and that its notes are absent from the v2 wallet. For each accepted spend the second node mines a block. After allowing five seconds for peer relay, the first node is also given the serialized block through `submitblock`. The test requires the same best-block hash, carrier state and confirmed payout UTXO on both nodes. The `block_delivery` column records whether the first node had already adopted the block. See `funding.csv` and `spends.csv` for timings, proof bytes and actual Firo transaction sizes.

## Manual commands

Use a fresh, funded mnemonic wallet on isolated regtest and set `DATA` and the RPC port to match your daemon. For a fresh chain, `rpc generate 501` matures the unique height-2 coinbase used to start v3. The second mint below spends change from the first. The automatic test above uses two distinct paying wallets.

```bash
set -euo pipefail
DATA=$(mktemp -d)
build/core/bin/firod -regtest -datadir="$DATA" -rpcport=28882 -port=28883 \
  -connect=0 -listen=0 -dnsseed=0 -usemnemonic=1 -daemon
rpc() { build/core/bin/firo-cli -regtest -datadir="$DATA" -rpcport=28882 "$@"; }
rpc -rpcwait getblockchaininfo
tool=build/core/bin/sparkpq_threshold_bench
rpc generate 501 >/dev/null
chain=$(rpc pqthresholdpool | jq -r .chain)
"$tool" init "$chain" devices address.bin
"$tool" pay "$chain" address.bin coin0.bin
"$tool" pay "$chain" address.bin coin1.bin
cb=$(rpc getblock "$(rpc getblockhash 2)" | jq -r '.tx[0]')
fund=$(jq -nc --arg tx "$cb" '[{txid:$tx,vout:0}]')
mint() {
  python3 -c 'import sys;from pathlib import Path;print(sys.argv[1]);print(Path(sys.argv[2]).read_bytes().hex());print("1000000")' "$1" "$2" |
    rpc -stdin pqthresholdmint
}
tx0=$(mint "$fund" coin0.bin)
rpc generate 1 >/dev/null
fund=$(jq -nc --arg tx "$tx0" '[{txid:$tx,vout:1}]')
mint "$fund" coin1.bin
rpc generate 1 >/dev/null
rpc pqthresholdpool | jq '{pool_atomic,tags,funded_records:(.coins|length)}'
```

Derive the expected script from the selected destination independently of the intent RPC, then ask each device to approve that script and fee. The following example runs all device commands on one machine. Each process reads its own private key file.

```bash
proposal() {
  local a=$1 b=$2 index=$3 prefix=$4
  dest=$(rpc getnewaddress)
  local script
  script=$(rpc validateaddress "$dest" | jq -r .scriptPubKey)
  rpc pqthresholdintent "$dest" 2000000 | jq -r .context |
    python3 -c 'import sys;from pathlib import Path;Path(sys.argv[1]).write_bytes(bytes.fromhex(sys.stdin.read()))' "$prefix.ctx"
  "$tool" approve-context "devices/device-$a" "$prefix.ctx" "$script" 2000000
  "$tool" approve-context "devices/device-$b" "$prefix.ctx" "$script" 2000000
  "$tool" spendctx-reviewed "$prefix.ctx" devices "$a" "$b" "$index" "$prefix.bin" coin0.bin coin1.bin
  rm -- "devices/device-$a/approved-context.bin" "devices/device-$b/approved-context.bin"
}
raw() {
  python3 -c 'import sys;from pathlib import Path;print(sys.argv[1]);print("2000000");print(Path(sys.argv[2]).read_bytes().hex())' "$dest" "$1" |
    rpc -stdin pqthresholdraw
}
proposal 0 1 0 AB
raw AB.bin | rpc -stdin sendrawtransaction
rpc generate 1 >/dev/null
proposal 0 2 0 AC
test "$("$tool" inspect AB.bin)" = "$("$tool" inspect AC.bin)"
if raw AC.bin | rpc -stdin sendrawtransaction 2>AC-rejection.txt; then exit 1; fi
grep -F pq-threshold-duplicate-tag AC-rejection.txt
proposal 1 2 1 BC
test "$("$tool" inspect AB.bin)" != "$("$tool" inspect BC.bin)"
raw BC.bin | rpc -stdin sendrawtransaction
rpc generate 1 >/dev/null
rpc pqthresholdpool | jq '{pool_atomic,tags}'
rpc stop
```

The final state has zero principal and two distinct tags. The raw RPC constructs a proposal and `sendrawtransaction` exercises actual node admission. For valid payments, `pqthresholdspend` constructs and broadcasts in one call. Block validation enforces the same rules. The explicit duplicate check after cryptographic verification allows this research test to distinguish a valid conflicting spend from stale or malformed authorization. It incurs full verification cost on a known tag.

Funding, transparent exits, amounts, timing, and the list of eligible public records remain visible. Two records give at most two candidate funding outputs, and each six-way signer order in the implementation is not a separate funded coin. This is a process-level demonstration; hardware separation, issuer security for arbitrary assets, and a concrete 128-bit security argument remain open.


## Packed Module-LWR two-signer experiment

Use the research/packed-joint-threshold branch for the packed suite. It has its own regtest pool and RPCs. A deposit creates one fixed-denomination funded candidate. The v4 carrier starts at the first output of the height-3 coinbase and carries its own state root. It uses transaction types 18 and 19, a 64-byte spent tag and the T4 proof decoder. The existing height-2 pool continues to validate legacy deposits and spends. Each pool accepts up to ten actual funded records.

Run the same two-node test on a fresh regtest chain after the research daemon build.

```bash
cmake --build build/core --target firod firo-cli sparkpq_packed_threshold_bench --parallel 2
export FIROD="$PWD/build/core/bin/firod"
export FIROCLI="$PWD/build/core/bin/firo-cli"
export THRESHOLD_SUITE=packed
export THRESHOLD_TOOL="$PWD/build/core/bin/sparkpq_packed_threshold_bench"
export THRESHOLD_RESULTS="$PWD/build/packed-threshold-results"
srcdir="$PWD/build/core/bin"
cp integration/node/threshold_regtest.py build/firo/qa/rpc-tests/pq_threshold_regtest.py
(cd build/firo/qa/rpc-tests && python3 pq_threshold_regtest.py --srcdir="$srcdir")
```

The public results appear in `funding.csv` and `spends.csv`. The test checks two confirmed payouts and the rejection of an independently verified conflict on a fresh chain state. It also submits a packed coin to the legacy mint decoder and submits a packed spend relabelled as a legacy transaction. Both submissions must fail.

For the manual commands above, set `tool=build/core/bin/sparkpq_packed_threshold_bench`, select `rpc getblockhash 3` for the bootstrap, and substitute these RPC names. The AC rejection string is `pq-packed-duplicate-tag`.

| Action | Packed RPC |
| --- | --- |
| Inspect confirmed pool | `pqpackedpool` |
| Fund an offline note | `pqpackedmint` |
| Retrieve the current signing context | `pqpackedintent` |
| Create a signed-spend transaction for independent submission | `pqpackedraw` |
| Build and broadcast a spend | `pqpackedspend` |

The packed run uses the optimized JFS2 proof for AB, the first conflicting AC attempt and BC. Before BC spends, AC signs a second fresh conflict using JFS1 at the same confirmed state root. Each conflict passes the proof verifier before the node rejects its spent tag. The `proof_version` column records the proof version and the test checks it against the JFS magic in the serialized spend package. Both formats spend the same v4 deposits and consume the same 64-byte tag.

The two-node test measures a pool containing exactly two funded notes. The separate library scale benchmark reports how its ring is populated at the larger dimensions.
