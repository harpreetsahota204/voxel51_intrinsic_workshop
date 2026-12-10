#!/usr/bin/env bash
# Copy each new pose-estimator debug folder out of its pod into recordings/perception/.
#
# pose_debug_dump.py makes the service write one folder per request to
# /tmp/pose_debug inside its pod, where our containers can't see it. This loop
# copies every finished folder (summary.json is written last) to the host, where
# perception_publisher.py picks it up. A folder lands under a hidden name first
# and is renamed when complete, so the publisher never reads a partial copy.
set -euo pipefail

namespace=app-resources
pod=rs-nvidia-pose-estimator-service-0
remote=/tmp/pose_debug
local_dir="${1:-$HOME/workspace/intrinsic_workshop/recordings/perception}"
mkdir -p "$local_dir"

echo "copying finished folders from $pod:$remote to $local_dir"
while true; do
  # Folders that hold summary.json, one name per line. The folder only exists
  # after the first request, so a missing one means "nothing yet", not an error.
  finished=$(kubectl -n "$namespace" exec "$pod" -- \
    sh -c "cd $remote 2>/dev/null || exit 0; ls -d */summary.json 2>/dev/null | cut -d/ -f1" || true)
  for name in $finished; do
    [ -e "$local_dir/$name" ] && continue
    partial="$local_dir/.$name"
    rm -rf "$partial"
    mkdir -p "$partial"
    kubectl -n "$namespace" exec "$pod" -- tar -C "$remote/$name" -cf - . | tar -C "$partial" -xf -
    mv "$partial" "$local_dir/$name"
    echo "copied $name"
  done
  sleep 2
done
