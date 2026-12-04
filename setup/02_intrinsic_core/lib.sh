# shellcheck shell=bash
# Shared settings and per-step checks for setup.sh and status.sh.
#
# Each setup step has a check_<step> function that returns 0 when the step is
# already done. setup.sh runs a step only when its check fails, which makes the
# whole setup safe to rerun (after a preemption, a dropped SSH session, or a
# failure). status.sh runs only the checks, so it never changes the machine.
#
# Sourced, not executed: callers set `set -euo pipefail` themselves.

# The settings below are read by the scripts that source this file.
# shellcheck disable=SC2034

# Versions released together: OMTS 20261102.0 pins exactly Intrinsic Core
# 20261022.0, which is also the runtime release. Override only on purpose.
CORE_TAG="${CORE_TAG:-20261022.0}"
OMTS_TAG="${OMTS_TAG:-20261102.0}"

CORE_DIR="$HOME/intrinsic-core"
OMTS_DIR="$HOME/intrinsic-omts"
# Large downloads and Bazel's temp files go here: /tmp can be too small.
WORK_TMP="$HOME/tmp"
STATE_DIR="$HOME/omts_setup"
LOG_DIR="$STATE_DIR/logs"
GATEWAY="localhost:17080"
BUILD_SESSION="omts_build"

# Exit codes shared by setup.sh and status.sh, so an agent can branch on them.
EXIT_OK=0
EXIT_FAILED=1
EXIT_RECONNECT=10   # group membership changed: reconnect over SSH, then rerun
EXIT_IN_PROGRESS=20 # the OMTS build is running: rerun later

export DEBIAN_FRONTEND=noninteractive # keep apt from prompting

# Succeeds if a namespace has pods and every one is Running or Completed.
# Pods whose lines match the optional regex in $2 are ignored.
pods_ready() {
  local namespace="$1" ignore="${2:-^$}"
  local pods
  pods=$(kubectl get pods -n "$namespace" --no-headers 2>/dev/null |
    grep -Ev "$ignore") || return 1
  [[ -n "$pods" ]] || return 1
  ! awk '$3 != "Running" && $3 != "Completed" {found=1} END {exit !found}' \
    <<<"$pods"
}

# True in the first 10 minutes after boot, while k3s is still bringing pods back.
booted_recently() { (($(cut -d. -f1 /proc/uptime) < 600)); }

# True when $1 is in the current session's groups, not just in /etc/group.
# A group added with usermod only takes effect after logging in again.
in_session_group() { id -nG | tr ' ' '\n' | grep -qx "$1"; }

# Step 1: base packages, plus the adm group that setup_k3s.sh expects (the first
# user on Ubuntu Desktop has it; a cloud machine's user doesn't).
check_packages() {
  command -v git >/dev/null && command -v git-lfs >/dev/null &&
    command -v curl >/dev/null && command -v tmux >/dev/null &&
    dpkg -s util-linux-extra >/dev/null 2>&1 && in_session_group adm
}

# Step 2: both repos cloned at the pinned release tags.
repo_at_tag() {
  local dir="$1" tag="$2"
  [[ -d "$dir/.git" ]] &&
    [[ "$(git -C "$dir" rev-parse HEAD 2>/dev/null)" == \
      "$(git -C "$dir" rev-parse "$tag^{commit}" 2>/dev/null)" ]]
}
check_sources() {
  repo_at_tag "$CORE_DIR" "$CORE_TAG" && repo_at_tag "$OMTS_DIR" "$OMTS_TAG"
}

# Step 3: the k3s cluster, plus the containerd group its setup script adds.
check_k3s() {
  systemctl is-active --quiet k3s && kubectl get nodes >/dev/null 2>&1 &&
    in_session_group containerd
}

# Step 4: the NVIDIA driver works and k3s can schedule pods on the GPU.
check_nvidia() {
  nvidia-smi >/dev/null 2>&1 || return 1
  local gpus
  gpus=$(kubectl get nodes \
    -o jsonpath='{.items[0].status.allocatable.nvidia\.com/gpu}' 2>/dev/null)
  [[ "${gpus:-0}" -gt 0 ]]
}

# Step 5: the Intrinsic Core runtime pods are up and inctl is installed.
check_runtime() {
  command -v inctl >/dev/null && pods_ready app-intrinsic-base
}

# Step 6: OMTS is deployed in simulation. The pose estimator is ignored here: it
# keeps restarting until the perception step (04) installs its model files.
check_omts() {
  inctl asset list --address="$GATEWAY" 2>/dev/null |
    grep -qx ai.intrinsic.gazebo_simulator &&
    pods_ready app-resources 'nvidia-pose-estimator'
}
