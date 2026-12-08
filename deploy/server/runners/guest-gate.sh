#!/bin/sh
# Runs in the new guest before job steps; both programs below are host-provisioned.
if /usr/bin/python3 -I /usr/local/lib/research-guest-gate.py; then
    exit 0
fi
# Terminate this disposable machine, including its runner, on an assignment mismatch.
# Keep the hook closed until the host deadline even if guest poweroff is unavailable.
trap '' INT TERM HUP
/usr/bin/sudo -n /usr/bin/systemctl --force --force poweroff || :
while :; do /usr/bin/sleep 30; done
