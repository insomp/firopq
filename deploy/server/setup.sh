#!/usr/bin/env bash
# Ubuntu host entry point for the persistent regtest node and private Actions VMs.
set +x
set -euo pipefail
shopt -s inherit_errexit
base=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
config_dir=/etc/research-runners
installed=/opt/research-runners
store=/var/lib/libvirt/images/research-runners
branch=research/packed-joint-threshold
slots=(libsparkpq firopq)
updated=0
gh_user=
gh_bin=
enable=0
read_file=

usage() {
    cat <<'HELP'
Usage: setup.sh all|node|runners|status [--enable] [--read-token-file PATH]

  all       Start and verify the node, then prepare the two private runner slots.
  node      Build or reuse the node image and verify the persistent regtest node.
  runners   Install controllers and assets and preflight both repository tokens.
  status    Inspect node health and runner timers without changing settings.
  --enable  After preflight, start both timers, enable private Linux jobs and
            wait for a verified successful Linux build on both branches in both repositories.
  --read-token-file PATH  Protected libsparkpq Contents:read token used only
            when the Firo Actions secret LIBSPARKPQ_READ_TOKEN is missing.

Root or sudo is required for setup. Existing root-only slot tokens are reused.
A first-time setup prompts for missing credentials on the operator's terminal.
HELP
}
die() { printf '%s\n' "$*" >&2; exit 1; }

install_packages() {
    local item
    local missing=()
    for item in "$@"; do
        if [[ $(dpkg-query -W -f='${db:Status-Status}' "$item" 2>/dev/null || true) != installed ]]; then
            missing+=("$item")
        fi
    done
    ((${#missing[@]} == 0)) && return 0
    if (( ! updated )); then apt-get update; updated=1; fi
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-remove "${missing[@]}"
}
host_check() {
    [[ $EUID == 0 ]] || die "Run from the root console or use sudo."
    local ID VERSION_ID
    source /etc/os-release
    [[ $ID == ubuntu && ( $VERSION_ID == 22.04 || $VERSION_ID == 24.04 ) && $(uname -m) == x86_64 ]] ||
        die "This entry point requires Ubuntu 22.04 or 24.04 x86-64."
}

# Use the operator's existing CLI login on the host, including a sudo caller's login.
choose_gh() {
    gh_bin=$(command -v gh)
    if "$gh_bin" auth status --hostname github.com >/dev/null 2>&1; then return; fi
    if [[ -n ${SUDO_USER:-} && $SUDO_USER != root ]] &&
       sudo -H -u "$SUDO_USER" -- "$gh_bin" auth status --hostname github.com >/dev/null 2>&1; then
        gh_user=$SUDO_USER
    fi
}
owner_gh() {
    if [[ -n $gh_user ]]; then sudo -H -u "$gh_user" -- "$gh_bin" "$@"
    else "$gh_bin" "$@"; fi
}

node_setup() {
    install_packages git python3 ca-certificates
    command -v gh >/dev/null || install_packages gh
    choose_gh
    if ! command -v docker >/dev/null; then install_packages docker.io; fi
    local compose_pkg=docker-compose-v2 buildx_pkg=docker-buildx
    if dpkg-query -W -f='${db:Status-Status}' docker-ce-cli 2>/dev/null | grep -qx installed; then
        compose_pkg=docker-compose-plugin; buildx_pkg=docker-buildx-plugin
    fi
    docker compose version >/dev/null 2>&1 || install_packages "$compose_pkg"
    docker buildx version >/dev/null 2>&1 || install_packages "$buildx_pkg"
    systemctl is-active --quiet docker || systemctl enable --now docker
    docker info >/dev/null
    (
        # The source stager may call gh as Git's credential helper. Keep the
        # sudo caller's credential storage and CLI execution on the host.
        if [[ -n $gh_user ]]; then
            shim=$(mktemp -d)
            trap 'rm -rf -- "$shim"' EXIT
            printf '%s\n' '#!/bin/sh' 'exec /usr/bin/sudo -H -u "$SETUP_GH_USER" -- "$SETUP_GH_BIN" "$@"' > "$shim/gh"
            chmod 0700 "$shim/gh"
            export SETUP_GH_USER=$gh_user SETUP_GH_BIN=$gh_bin PATH="$shim:$PATH"
        fi
        "$base/node/node.sh" up
        "$base/node/node.sh" verify
    )
}

init_config() {
    [[ ! -e $config_dir/config.json ]] || return 0
    local wan
    wan=$(ip -j -4 route get 1.1.1.1 | python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["dev"])')
    python3 - "$config_dir/config.json" "$wan" <<'PY'
import json, os, sys
config = dict(wan=sys.argv[2], deny=[], trusted_writers=["insomp"], memory_mib=6144, vcpus=2,
              disk_gib=64, reserve_ram_mib=2048, reserve_disk_gib=16, deadline_minutes=235)
with os.fdopen(os.open(sys.argv[1], os.O_CREAT|os.O_EXCL|os.O_WRONLY, 0o600), "w") as f:
    json.dump(config, f, indent=2)
    f.write("\n")
PY
}

prepare_runners() {
    [[ -c /dev/kvm ]] || die "Hardware virtualization is unavailable at /dev/kvm."
    install_packages qemu-kvm qemu-utils libvirt-daemon-system libvirt-clients nftables genisoimage \
        iproute2 python3 curl gpgv ubuntu-cloudimage-keyring ca-certificates
    systemctl enable --now libvirtd
    install -d -m0755 "$installed"
    install -d -m0700 "$config_dir"
    install -d -m0711 "$store"
    local file slot
    for file in runner.py guest-start.sh guest-run.sh guest-gate.sh guest-gate.py research-job.service; do
        install -m0644 "$base/runners/$file" "$installed/$file"
    done
    for file in research-runner@.service research-runner@.timer; do
        install -m0644 "$base/runners/$file" "/etc/systemd/system/$file"
    done
    init_config
    systemctl daemon-reload
    python3 "$installed/runner.py" doctor
    if [[ ! -s $store/base/ubuntu.img || ! -s $store/base/runner.tgz ]]; then
        python3 "$installed/runner.py" assets
    fi
    for slot in "${slots[@]}"; do
        if [[ ! -e $config_dir/$slot.token ]]; then
            [[ -t 0 ]] || die "Provide $config_dir/$slot.token (root:root, mode 0600) or run from a terminal."
            python3 "$installed/runner.py" credential "$slot"
        fi
        python3 "$installed/runner.py" preflight "$slot"
    done
    python3 - "$config_dir" <<'ENDPY'
from pathlib import Path
import sys
config = Path(sys.argv[1])
if (config / "firopq.token").read_bytes().strip() == (config / "libsparkpq.token").read_bytes().strip():
    sys.exit("The two runner slots require separate repository-scoped credentials.")
ENDPY
    if (( ! enable )); then
        printf '%s\n' "Both private repositories passed preflight. Use runners --enable to activate and verify."
    fi
}

set_read_secret() {
    local names token
    names=$(owner_gh api 'repos/insomp/firopq/actions/secrets?per_page=100' --paginate --jq '.secrets[].name') || die "Unable to inspect Firo repository secrets."
    if grep -Fxq LIBSPARKPQ_READ_TOKEN <<<"$names"; then return; fi
    if [[ -n $read_file ]]; then
        # Open and validate the same file descriptor. A renamed path cannot
        # substitute a different token between a permissions check and a read.
        token=$(python3 - "$read_file" <<'PYTOKEN'
import os, stat, sys
fd = os.open(sys.argv[1], os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
with os.fdopen(fd, "rb") as f:
    s = os.fstat(f.fileno())
    if not stat.S_ISREG(s.st_mode) or s.st_mode & 0o077 or s.st_uid not in {0, int(os.getenv("SUDO_UID", 0))}:
        sys.exit("The read-token file must be a protected regular file owned by root or the invoking operator.")
    token = f.read(4097).strip()
    if not token or len(token) > 4096 or any(c in b" \n\r\t" for c in token):
        sys.exit("Invalid checkout token in the supplied file.")
    sys.stdout.buffer.write(token)
PYTOKEN
) || die "Unable to read the protected checkout token."
    else
        [[ -t 0 ]] || die "Missing LIBSPARKPQ_READ_TOKEN. Supply --read-token-file or use a terminal."
        read -r -s -p 'libsparkpq Contents:read token for the Firo checkout: ' token
        printf '\n' >&2
        [[ -n $token ]] || die "A read token is required for the Firo checkout."
    fi
    printf '%s' "$token" | owner_gh secret set LIBSPARKPQ_READ_TOKEN --repo insomp/firopq || die "Unable to set the Firo checkout credential."
    unset token
}

refs=(main "$branch")
receipt_dir=/var/lib/research-runners-setup
workflow_for() {
    if [[ $1 == firopq ]]; then printf 'build.yml'; else printf 'ci.yml'; fi
}

check_workflow() {
    local slot=$1 ref=$2 workflow sha source
    workflow=$(workflow_for "$slot")
    sha=$(owner_gh api "repos/insomp/$slot/git/ref/heads/$ref" --jq .object.sha) || die "Cannot read $slot $ref head."
    [[ $sha =~ ^[0-9a-f]{40}$ ]] || die "Cannot resolve insomp/$slot $ref."
    source=$(owner_gh api -X GET -H 'Accept: application/vnd.github.raw+json' \
        "repos/insomp/$slot/contents/.github/workflows/$workflow" -f ref="$sha") || die "Cannot read $slot $ref workflow."
    local marker
    if [[ $slot == libsparkpq && $source != *linux_only* ]]; then die "Publish the Linux-only dispatch input on insomp/$slot $ref first."; fi
    for marker in workflow_dispatch RESEARCH_RUNNER_ENABLED "$slot-research-linux" 'research-run-' "refs/heads/$ref"; do
        [[ $source == *"$marker"* ]] || die "Publish the private-runner workflow on insomp/$slot $ref before enabling routing (missing $marker)."
    done
    printf '%s\n' "$sha"
}

enable_variable() {
    local slot=$1 name=RESEARCH_RUNNER_ENABLED listing
    listing=$(owner_gh api --paginate "repos/insomp/$slot/actions/variables?per_page=100" \
        --jq '.variables[] | select(.name=="RESEARCH_RUNNER_ENABLED") | .value')
    [[ $listing != true ]] || return 0
    if [[ -z $listing ]]; then
        # An existing empty variable needs PATCH. Test its name separately.
        listing=$(owner_gh api --paginate "repos/insomp/$slot/actions/variables?per_page=100" --jq '.variables[].name')
        if ! grep -Fxq "$name" <<<"$listing"; then
            owner_gh api -X POST "repos/insomp/$slot/actions/variables" -f name="$name" -f value=true >/dev/null
            return
        fi
    fi
    owner_gh api -X PATCH "repos/insomp/$slot/actions/variables/$name" -f name="$name" -f value=true >/dev/null
}

# Consume the response for one branch/workflow. Only the operator's dispatch
# of the checked source revision can satisfy this invocation's receipt.
dispatch_id() {
    local slot=$1 ref=$2 sha=$3 actor=$4 after=$5
    owner_gh api -X GET "repos/insomp/$slot/actions/workflows/$(workflow_for "$slot")/runs" \
        -f branch="$ref" -f event=workflow_dispatch -f per_page=100 |
    python3 -c '
import json, sys
repo, ref, sha, actor, after = sys.argv[1:]
ids = [r["id"] for r in json.load(sys.stdin)["workflow_runs"]
       if r["id"] > int(after) and r["head_sha"] == sha and r["head_branch"] == ref
       and r["event"] == "workflow_dispatch" and r["actor"]["login"].lower() == actor.lower()
       and r["repository"]["full_name"] == repo and r["head_repository"]
       and r["head_repository"]["full_name"] == repo]
print(max(ids, default=0))' "insomp/$slot" "$ref" "$sha" "$actor" "$after"
}

# Match a real build (source-access alone only proves the gate ran).
successful_build() {
    python3 -c '
import json, re, sys
slot, ref, run_id, attempt = sys.argv[1:]
labels = {"self-hosted", "linux", "x64", slot + "-research-linux", "research-run-" + run_id + "-" + attempt}
if slot == "libsparkpq":
    names = {"build (ubuntu-latest)"}
elif ref == "main":
    names = {"standalone", "firo"}
else:
    names = {"offline", "firo-offline"}
runner = re.compile(re.escape(slot) + r"-[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}")
for job in json.load(sys.stdin)["jobs"]:
    if (job["status"] == "completed" and job["conclusion"] == "success" and job["name"] in names
            and labels <= {x.lower() for x in job["labels"]}
            and runner.fullmatch(job.get("runner_name") or "")):
        print(job["html_url"], job["runner_name"])
        break' "$@"
}

queue_check() {
    local slot=$1 ref=$2 sha=$3 actor=$4 receipt="$receipt_dir/$1-${2//\//_}"
    local old_sha old_id run_id=0 after end
    if [[ -s $receipt ]] && read -r old_sha old_id < "$receipt" && [[ $old_sha == "$sha" && $old_id =~ ^[0-9]+$ ]]; then
        run_id=$old_id
        if [[ $(owner_gh api "repos/insomp/$slot/actions/runs/$run_id" --jq '.conclusion // ""') =~ ^(cancelled|failure|timed_out|action_required|stale|startup_failure)$ ]]; then run_id=0; fi
    fi
    if [[ $run_id == 0 ]]; then
        after=$(dispatch_id "$slot" "$ref" "$sha" "$actor" 0)
        python3 -c '
import json, sys
payload = {"ref": sys.argv[1]}
if sys.argv[2] == "libsparkpq":
    payload["inputs"] = {"linux_only": "true"}
print(json.dumps(payload))' "$ref" "$slot" |
            owner_gh api -X POST "repos/insomp/$slot/actions/workflows/$(workflow_for "$slot")/dispatches" --input - >/dev/null
        end=$((SECONDS + 180))
        until (( run_id > 0 )); do
            run_id=$(dispatch_id "$slot" "$ref" "$sha" "$actor" "$after")
            (( run_id > 0 )) && break
            (( SECONDS < end )) || die "GitHub accepted insomp/$slot $ref but no matching dispatch appeared. Verify the branch head before retrying."
            sleep 5
        done
        (umask 077; printf '%s %s\n' "$sha" "$run_id" > "$receipt.tmp"; mv -f "$receipt.tmp" "$receipt")
    fi
    printf 'Tracking insomp/%s %s at https://github.com/insomp/%s/actions/runs/%s\n' "$slot" "$ref" "$slot" "$run_id" >&2
    printf '%s\n' "$run_id"
}

verify_dispatch() {
    local slot=$1 ref=$2 sha=$3 run_id=$4 actor=$5 meta attempt status match
    meta=$(owner_gh api "repos/insomp/$slot/actions/runs/$run_id" --jq \
        '[.run_attempt,.status,.head_branch,.head_sha,.repository.full_name,.head_repository.full_name,.event,.actor.login,.path] | @tsv') || return 1
    local read_ref read_sha repo head_repo event login path
    IFS=$'\t' read -r attempt status read_ref read_sha repo head_repo event login path <<<"$meta"
    [[ $read_ref == "$ref" && $read_sha == "$sha" && $repo == "insomp/$slot" && $head_repo == "$repo" &&
       $event == workflow_dispatch && ${login,,} == "${actor,,}" && $path == ".github/workflows/$(workflow_for "$slot")" &&
       $attempt =~ ^[1-9][0-9]*$ ]] || die "GitHub run $run_id does not match the expected private source, operator, or workflow."
    match=$(owner_gh api "repos/insomp/$slot/actions/runs/$run_id/attempts/$attempt/jobs?per_page=100" | successful_build "$slot" "$ref" "$run_id" "$attempt") || return 1
    if [[ -n $match ]]; then printf 'Verified %s %s, attempt %s: %s\n' "$repo" "$ref" "$attempt" "$match"; return 0; fi
    if [[ $status == completed ]]; then
        rm -f -- "$receipt_dir/$slot-${ref//\//_}"
        die "Run $run_id finished without a successful eligible Linux build for $repo $ref. Inspect its jobs, then rerun setup."
    fi
    return 2
}

activate() {
    command -v gh >/dev/null || install_packages gh
    choose_gh
    local actor slot ref key end result
    local -A shas=() runs=()
    actor=$(owner_gh api user --jq .login) || die "Sign in on the host using gh auth login --hostname github.com."
    python3 - "$config_dir/config.json" "$actor" <<'PY'
import json, sys
with open(sys.argv[1]) as f:
    writers = json.load(f).get("trusted_writers", ["insomp"])
if sys.argv[2].lower() not in {w.lower() for w in writers}:
    sys.exit("The current gh user must be a reviewed trusted_writers login before dispatch.")
PY
    for slot in "${slots[@]}"; do
        for ref in "${refs[@]}"; do
            shas["$slot:$ref"]=$(check_workflow "$slot" "$ref") || die "Activation stopped at insomp/$slot $ref."
        done
    done
    set_read_secret || die "Unable to confirm the Firo checkout credential."
    install -d -m0700 "$receipt_dir"
    systemctl enable --now research-runner@libsparkpq.timer research-runner@firopq.timer
    for slot in "${slots[@]}"; do
        systemctl is-active --quiet "research-runner@$slot.timer"
        enable_variable "$slot"
    done
    for slot in "${slots[@]}"; do
        for ref in "${refs[@]}"; do
            key="$slot:$ref"
            runs["$key"]=$(queue_check "$slot" "$ref" "${shas[$key]}" "$actor")
        done
    done
    # Two slots may share one guest's worth of memory/disk. The timer retries
    # allocation and jobs may queue behind other builds in the same workflow.
    end=$((SECONDS + 43200))
    while (( ${#runs[@]} )); do
        for key in "${!runs[@]}"; do
            if verify_dispatch "${key%%:*}" "${key#*:}" "${shas[$key]}" "${runs[$key]}" "$actor"; then
                unset 'runs[$key]'
            else
                result=$?
                (( result == 2 )) || die "Failed to query $key. Retry runners --enable to resume."
            fi
        done
        (( ${#runs[@]} == 0 )) && break
        (( SECONDS < end )) || die "Verification timed out. Re-run runners --enable to resume the recorded runs."
        sleep 30
    done
}

status() {
    if command -v docker >/dev/null && docker compose version >/dev/null 2>&1; then
        if ! "$base/node/node.sh" verify; then printf '%s\n' "Node unavailable or verification failed."; fi
    else printf '%s\n' "Node unavailable (Docker Compose v2 not found)."; fi
    local slot
    for slot in "${slots[@]}"; do
        if command -v systemctl >/dev/null && systemctl is-active --quiet "research-runner@$slot.timer" 2>/dev/null; then
            printf '%s runner timer active\n' "$slot"
        else printf '%s runner timer inactive or unavailable\n' "$slot"; fi
    done
}

main() {
    local action=${1:-}
    case "$action" in -h|--help|help|'') usage; return;; all|node|runners|status) shift;; *) usage >&2; die "Unknown action: $action";; esac
    while (($#)); do
        case $1 in --enable) enable=1;; --read-token-file) (($# >= 2)) || die "Missing token file path."; read_file=$2; shift;;
            -h|--help) usage; return;; *) die "Unknown option: $1";; esac
        shift
    done
    if (( enable )) && [[ $action != all && $action != runners ]]; then die "--enable requires all or runners."; fi
    if [[ -n $read_file ]] && (( ! enable )); then die "--read-token-file requires --enable."; fi
    if [[ $action == status ]]; then status; return; fi
    host_check
    if [[ $action == all || $action == node ]]; then node_setup; fi
    if [[ $action == all || $action == runners ]]; then
        prepare_runners
        if (( enable )); then activate; fi
    fi
}
if [[ ${BASH_SOURCE[0]} == "$0" ]]; then main "$@"; fi
