#!/usr/bin/env bash
# Starts RViz on the machine, viewable in your laptop's browser.
#
# Run it on the machine:   ./viewer.sh        (start, or restart)
#                          ./viewer.sh stop
# Rerun it after the machine restarts. The first run builds the image (~2 min).
#
# Uses podman, not Docker: Docker rewrites the firewall rules that k3s relies on.
set -euo pipefail
cd "$(dirname "$0")"

IMAGE=omts-viewer
NAME=omts-viewer

podman_installed() { command -v podman >/dev/null; }

if [[ "${1:-}" == stop ]]; then
  podman_installed && { podman rm -f "$NAME" >/dev/null 2>&1 || true; }
  echo "Viewer stopped."
  exit 0
fi

podman_installed || {
  sudo apt-get update
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y podman
}
# Without lingering, logging out of SSH stops all of this user's processes,
# including the viewer container.
loginctl show-user "$USER" --property=Linger | grep -q yes ||
  sudo loginctl enable-linger "$USER"
# Cached after the first build, so this takes seconds and picks up edits.
podman build -q -t "$IMAGE" . >/dev/null
podman rm -f "$NAME" >/dev/null 2>&1 || true
# Host networking: RViz reaches the Zenoh router on localhost:17447, and noVNC
# listens on localhost:6080. --oom-score-adj does what Intrinsic's `choom -n
# 1000` does: if memory runs out, the kernel stops RViz before the robot stack.
podman run -d --name "$NAME" --network host --oom-score-adj 1000 "$IMAGE" >/dev/null

echo "Viewer running. On your laptop:"
echo "  1. ssh -N -L 6080:localhost:6080 omts-sim"
echo "  2. Open http://localhost:6080/vnc.html?autoconnect=1&resize=scale"
