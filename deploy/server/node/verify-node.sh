#!/bin/sh
set -eu
rpc() { firo-cli -regtest "-datadir=${FIRO_DATADIR:-/var/lib/firo}" "$@"; }
chain=$(rpc getblockchaininfo)
printf '%s\n' "$chain" | grep -Eq '"chain"[[:space:]]*:[[:space:]]*"regtest"'
test "$(rpc getconnectioncount)" = 0
rpc getwalletinfo >/dev/null
rpc help pqasset6bootstrap | grep -Fq 'firo_atomic usdc_atomic usdt_atomic'
rpc help pqasset6raw >/dev/null
rpc pqasset6pool
printf 'Regtest height %s, tip %s, peers 0\n' "$(rpc getblockcount)" "$(rpc getbestblockhash)"
