#!/usr/bin/env bash
# Shows which setup steps are done and whether the simulation is working,
# without changing anything.
#
# Run it on the machine:   ./status.sh
#
# Exit codes:
#   0   every step is done and the health checks pass
#   1   a step isn't done: rerun ./setup.sh
#   20  the OMTS build is running: rerun later
#   40  every step is done, but a health check failed (common after a restart):
#       run the fix printed on each "NOT ok" line, then rerun ./status.sh
#
# The health checks run only once every step is done. They catch pods that are
# up but stuck, which the step checks can't see.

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

healthy=true
for check in pods ros_bridge pose_estimator; do
  "health_$check" || healthy=false
done
if ! "$healthy"; then
  echo "Set up, but not working: run the fixes above, then ./status.sh again."
  exit "$EXIT_UNHEALTHY"
fi
echo "Everything is set up."
