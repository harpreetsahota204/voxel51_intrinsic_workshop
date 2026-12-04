#!/usr/bin/env bash
# Runs inside the viewer container: a virtual screen, a VNC server, noVNC to
# show it in a browser, and RViz connected to Intrinsic Core's ROS bridge.
set -euo pipefail

export DISPLAY=:1
Xvfb "$DISPLAY" -screen 0 1600x900x24 &
sleep 1
openbox &
# Both listen on localhost only: the machine has a public IP, and this desktop
# has no password. You reach it through an SSH port forward.
x11vnc -display "$DISPLAY" -localhost -rfbport 5900 -forever -shared -nopw -quiet &
websockify --web /usr/share/novnc 127.0.0.1:6080 127.0.0.1:5900 &

# ROS 2 setup scripts read unset variables, so relax `set -u` while sourcing.
set +u
# shellcheck source=/dev/null # exists only inside the container
source /opt/ros/lyrical/setup.bash
set -u
# Talk to the ROS bridge through Intrinsic Core's Zenoh router (port 17447).
export RMW_IMPLEMENTATION=rmw_zenoh_cpp
export ZENOH_CONFIG_OVERRIDE='mode="client";connect/endpoints=["tcp/127.0.0.1:17447"]'

# Reopen RViz if its window is closed, so the browser tab never goes blank.
while true; do
  rviz2 -d /config/omts.rviz || true
  sleep 2
done
