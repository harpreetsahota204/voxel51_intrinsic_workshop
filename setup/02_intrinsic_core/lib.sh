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
EXIT_UNHEALTHY=40   # set up, but not working: run the fixes status.sh prints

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

# Health checks, run by status.sh once every step is done. Installed is not the
# same as working: after a restart a pod can be up but stuck. Each check only
# reads state and prints one line; on failure, that line has the fix command.

NAMESPACE="app-resources"
BRIDGE_POD="rs-flowstate-ros-bridge-0"
PE_POD="rs-nvidia-pose-estimator-service-0"

health_ok() { echo "[health] $1: ok, $2"; }
health_bad() { echo "[health] $1: NOT ok, $2"; }

# Every pod Running with all its containers Ready (a finished one-off pod,
# phase Succeeded, also counts). Which pods exist depends on the OMTS version,
# so none are listed here. The pose estimator has its own check.
health_pods() {
  local pods bad
  pods=$(kubectl get pods -n "$NAMESPACE" --no-headers -o \
    custom-columns='NAME:.metadata.name,PHASE:.status.phase,READY:.status.containerStatuses[*].ready' \
    2>/dev/null | grep -v nvidia-pose-estimator) || true
  if [[ -z "$pods" ]]; then
    health_bad pods "no pods in $NAMESPACE. Fix: ./setup.sh"
    return 1
  fi
  # $3 lists each container's Ready flag, e.g. "true,true" or "<none>".
  bad=$(awk '$2 != "Succeeded" && ($2 != "Running" || $3 !~ /^true(,true)*$/) {print $1}' <<<"$pods")
  if [[ -z "$bad" ]]; then
    health_ok pods "$(wc -l <<<"$pods") pods up in $NAMESPACE (pose estimator: below)"
    return 0
  fi
  local pod
  for pod in $bad; do
    health_bad pods "$pod isn't Running and Ready. Fix: wait a minute (pods restart on their own) and rerun ./status.sh; if it stays, kubectl -n $NAMESPACE delete pod $pod"
  done
  return 1
}

# The bridge copies the simulation's state to ROS (/tf, /joint_states). After a
# restart it can come up stuck: Running and Ready, but publishing nothing. A
# working bridge logs "tf translation time" every few seconds.
health_ros_bridge() {
  local logs
  logs=$(kubectl logs -n "$NAMESPACE" "$BRIDGE_POD" --since=30s 2>/dev/null) || true
  if grep -q 'tf translation time' <<<"$logs"; then
    health_ok ros_bridge "publishing /tf"
    return 0
  fi
  health_bad ros_bridge "stuck, publishing nothing on /tf. Fix: kubectl -n $NAMESPACE delete pod $BRIDGE_POD, wait 30 s, rerun ./status.sh"
  return 1
}

# True once step 04 (perception) has installed the pose estimator's 3 models.
pose_models_installed() {
  [[ "$(inctl asset list --address="$GATEWAY" 2>/dev/null |
    grep -cE '^ai\.intrinsic\.nvidia_pose_estimator\.(sam3|foundationstereo|foundationpose)_models$')" -eq 3 ]]
}

# The pose estimator loads its models each time it starts, which takes 1 to 2
# minutes. Before step 04 it has no models, so there is nothing to check yet.
health_pose_estimator() {
  if ! pose_models_installed; then
    health_ok pose_estimator "skipped: perception (step 04) isn't set up yet"
    return 0
  fi
  local logs
  logs=$(kubectl logs -n "$NAMESPACE" "$PE_POD" 2>/dev/null) || true
  if grep -q 'Initialized perception pipeline' <<<"$logs"; then
    health_ok pose_estimator "models loaded"
    return 0
  fi
  health_bad pose_estimator "models not loaded. Fix: wait 2 minutes (it loads them after every restart) and rerun ./status.sh; if it stays, rerun perception.sh from step 04"
  return 1
}
