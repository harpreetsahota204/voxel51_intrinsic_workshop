#!/usr/bin/env bash
# Shows which setup steps are done, without changing anything.
#
# Run it on the machine:   ./status.sh
# Exits 0 when every step is done, 20 while the OMTS build is running, and 1
# otherwise. Rerun ./setup.sh to do whatever is missing.

set -euo pipefail
cd "$(dirname "$0")"
source ./lib.sh

all_done=true
report() {
  local number="$1" name="$2"
  if "check_$name"; then
    echo "[$number] $name: done"
  else
    echo "[$number] $name: NOT done"
    all_done=false
  fi
}

report 1 packages
report 2 sources
report 3 k3s
report 4 nvidia
report 5 runtime
report 6 omts

if tmux has-session -t "$BUILD_SESSION" 2>/dev/null; then
  echo "OMTS build in progress: tmux attach -t $BUILD_SESSION"
  exit "$EXIT_IN_PROGRESS"
fi
if ! "$all_done"; then
  if booted_recently; then
    echo "The machine booted recently: steps 3 to 6 can take a minute or two to"
    echo "come back. Run ./status.sh again before rerunning ./setup.sh."
  fi
  exit "$EXIT_FAILED"
fi
echo "Everything is set up."
