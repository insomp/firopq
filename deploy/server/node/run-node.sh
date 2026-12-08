#!/bin/sh
set -eu
umask 077
exec firod -regtest -server=1 -daemon=0 -printtoconsole=1 \
    "-datadir=${FIRO_DATADIR:-/var/lib/firo}" -usemnemonic=1 -txindex=1 \
    -listen=0 -connect=0 -discover=0 -dnsseed=0 -listenonion=0 -upnp=0 \
    -rpcbind=127.0.0.1 -rpcallowip=127.0.0.1
