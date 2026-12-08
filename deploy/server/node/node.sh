#!/bin/sh
set -eu
dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
image=firopq-regtest:v6-d62ab8b
compose() { docker compose -f "$dir/compose.yaml" "$@"; }
build_image() (
    umask 077
    context=$(mktemp -d)
    trap 'rm -rf -- "$context"' EXIT
    trap 'exit 1' HUP INT TERM
    python3 "$dir/prepare-context.py" "$context"
    # GitHub credentials are used by the host fetch helper only.
    unset GH_TOKEN GITHUB_TOKEN GH_ENTERPRISE_TOKEN GITHUB_ENTERPRISE_TOKEN
    DOCKER_BUILDKIT=1 docker build --tag "$image" "$context"
)
ready_image() {
    expected='d62ab8b5f9c4b2cf3620e31f87e0b0048fa9f4c9 00fca205e534bafa2fc96429fac014c0724c6ef0'
    format='{{index .Config.Labels "org.opencontainers.image.revision"}} {{index .Config.Labels "org.firopq.libsparkpq.revision"}}'
    actual=$(docker image inspect --format "$format" "$image" 2>/dev/null) || return 1
    test "$actual" = "$expected"
}
case "${1:-}" in
    build) build_image ;;
    up) ready_image || build_image; compose up -d --wait node ;;
    verify) compose exec -T node verify-node.sh ;;
    restart) compose restart node && compose up -d --wait node ;;
    stop) compose stop node ;;
    rpc) shift; compose exec -T node firo-cli -regtest -datadir=/var/lib/firo "$@" ;;
    *) printf '%s\n' "Usage: $0 {build|up|verify|restart|stop|rpc METHOD [ARGS...]}" >&2; exit 2 ;;
esac
