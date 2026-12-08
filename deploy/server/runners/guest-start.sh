#!/bin/bash
# Runs inside a new Noble guest, never on the hypervisor.
set -euo pipefail
umask 077
exec </dev/null
test "$(id -u)" -eq 0
test "$(systemd-detect-virt)" = kvm || test "$(systemd-detect-virt)" = qemu
systemctl disable --now ssh.socket ssh.service 2>/dev/null || true
export DEBIAN_FRONTEND=noninteractive
apt-get -o Acquire::Retries=3 update
apt-get -o Acquire::Retries=3 install -y --no-install-recommends docker.io git ca-certificates curl sudo unzip zip     build-essential cmake libssl-dev python3 jq rsync
systemctl enable --now docker
useradd --create-home --shell /bin/bash --groups docker actions
# These jobs install their own dependencies. Sudo and Docker are confined to this disposable VM.
install -m 0440 /dev/stdin /etc/sudoers.d/90-actions <<< 'actions ALL=(ALL) NOPASSWD: ALL'
install -d -o actions -g actions /opt/actions /opt/hostedtoolcache
mount -o ro /dev/sr0 /mnt
tar -xzf /mnt/runner.tgz --no-same-owner -C /opt/actions
install -m 0600 -o actions -g actions /mnt/jit /home/actions/jit
umount /mnt
chown -R actions:actions /opt/actions
/opt/actions/bin/installdependencies.sh
systemctl daemon-reload
systemctl start --no-block research-job.service
