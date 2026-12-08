#!/bin/bash
# The single-use bootstrap is passed only to GitHub's job process in this VM.
set -euo pipefail
test "$(id -u)" -ne 0
token=$(cat /home/actions/jit)
rm /home/actions/jit
exec ./run.sh --jitconfig "$token"
