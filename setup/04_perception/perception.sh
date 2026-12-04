#!/usr/bin/env bash
# Sets up the robot's perception: installs the three models the pose estimator
# needs (SAM 3, FoundationStereo, FoundationPose) and registers the block it
# picks. Run it after step 02, on the machine:   ./perception.sh
# Rerun it as often as you like: finished steps are skipped.
#
# Exit codes (also printed as the last line):
#   0   perception is ready
#   1   a step failed; its log is printed and saved under ~/omts_setup/logs
#   30  log in to Hugging Face first:  hf auth login
#
# Steps, in order:
#   1 tools      uv and the Hugging Face CLI (hf)
#   2 models     export SAM 3 from Hugging Face, build and install the 3 models (~5 min)
#   3 service    restart the pose estimator so it loads them (~4 min the first time)
#   4 register   tell the pose estimator what the block looks like

# The step functions are called through run_logged's "$@".
# A directive before the first command applies to the whole file.
# shellcheck disable=SC2317

set -euo pipefail

OMTS_DIR="$HOME/intrinsic-omts"
WORK_TMP="$HOME/tmp"
STATE_DIR="$HOME/omts_setup"
LOG_DIR="$STATE_DIR/logs"
GATEWAY="localhost:17080"
MODELS_DIR="$HOME/.cache/intrinsic/nvidia_pose_estimator_models"
PE_TARGET="@intrinsic-core//intrinsic_perception/intrinsic/perception/service/nvidia_pose_estimator"
PE_BUNDLES="bazel-bin/external/intrinsic-core+/intrinsic_perception/intrinsic/perception/service/nvidia_pose_estimator"
PE_POD="rs-nvidia-pose-estimator-service-0"
ESTIMATOR_ID="ai.intrinsic.raw_stock_2x3x5_estimator_text" # the ID app_config.yaml uses
REGISTERED_FILE="$STATE_DIR/04_registered"

# Intrinsic's release README registers the block with the prompt "cuboid" at
# confidence 0.15. In simulation SAM 3 scores "cuboid" at most 0.12, so the
# robot finds nothing. OMTS later switched to "block" at 0.5 (intrinsic-omts
# commit 36b65f5); in our test that scored up to 0.96.
PROMPT="block"
THRESHOLD="0.5"

EXIT_OK=0
EXIT_FAILED=1
EXIT_NEEDS_LOGIN=30

export PATH="$HOME/.local/bin:$PATH" # where uv installs itself and its tools
export TMPDIR="$WORK_TMP"            # Bazel and the SAM 3 export need more than /tmp
mkdir -p "$LOG_DIR" "$WORK_TMP"

finish() { echo "RESULT: $2"; exit "$1"; }

# Runs a step's commands with output in a log file; on failure prints the
# log's last lines and stops.
run_logged() {
  local number="$1" name="$2"
  shift 2
  local log="$LOG_DIR/04_${number}_${name}.log"
  echo "[$number] $name: running (log: $log)"
  # Not `if ! "$@"`: bash ignores `set -e` inside a tested command, so a failed
  # export would not stop the build. Run it in a subshell with errexit on.
  local status=0
  set +e
  (set -e; "$@") >"$log" 2>&1
  status=$?
  set -e
  if [[ "$status" -ne 0 ]]; then
    echo "[$number] $name: FAILED. Last lines of $log:"
    tail -n 20 "$log"
    finish "$EXIT_FAILED" "failed at step $number ($name)"
  fi
  echo "[$number] $name: done"
}

models_installed() {
  [[ "$(inctl asset list --address="$GATEWAY" |
    grep -cE '^ai\.intrinsic\.nvidia_pose_estimator\.(sam3|foundationstereo|foundationpose)_models$')" -eq 3 ]]
}

# The pose estimator is up once its current pod logs that it is serving. The
# first start after the models change builds GPU engines for ~4 minutes.
service_ready() {
  kubectl logs -n app-resources "$PE_POD" 2>/dev/null | grep -q "Server listening"
}
wait_for_service() {
  for _ in $(seq 60); do
    service_ready && return 0
    sleep 10
  done
  return 1
}
restart_service() {
  kubectl delete pod -n app-resources "$PE_POD" --wait=true
  wait_for_service
}

installed_estimator() {
  inctl asset list --address="$GATEWAY" --output_type id_version |
    grep -F "$ESTIMATOR_ID." || true
}

# Step 1. uv installs itself to ~/.local/bin, then installs hf there as a tool.
install_tools() {
  command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh
  command -v hf >/dev/null || uv tool install huggingface_hub
}

# Step 2. The commands come from the OMTS release README, section 4.1, with
# its FoundationStereo path corrected (the README repeats a folder name).
install_models() {
  cd "$OMTS_DIR"
  "$(bazel info output_base)/external/intrinsic-core+/intrinsic_perception/intrinsic/perception/service/nvidia_pose_estimator/scripts/prepare_sam3_models.sh" \
    --output-dir "$MODELS_DIR" --venv-dir "$WORK_TMP/sam3_onnx_export_venv"
  bazel build --repo_env=NVIDIA_POSE_ESTIMATOR_MODELS_DIR="$MODELS_DIR" \
    "$PE_TARGET:foundationpose_model_data_asset" \
    "$PE_TARGET:foundationstereo_model_data_asset" \
    "$PE_TARGET:sam3_model_data_asset"
  local model
  for model in foundationpose foundationstereo sam3; do
    inctl asset install --address="$GATEWAY" \
      "$PE_BUNDLES/${model}_model_data_asset.bundle.tar"
  done
}

# Step 4. Registering doesn't train anything: it saves the block's CAD model,
# the text prompt, and the thresholds as an asset. Re-registering an ID that
# is already installed silently keeps the old asset, and the pose estimator
# caches the prompt per ID, so: uninstall, register, then restart the service.
register_block() {
  cd "$OMTS_DIR"
  if [[ -n "$(installed_estimator)" ]]; then
    inctl asset uninstall --address="$GATEWAY" "$ESTIMATOR_ID"
  fi
  bazel run @intrinsic-core//intrinsic_perception/intrinsic/perception/service/ioc_train_service/tools:register_using_ioc_train_service -- \
    --address="$GATEWAY" \
    --scene_object_id="ai.intrinsic.raw_stock_2x3x5" \
    --pose_estimator_id="$ESTIMATOR_ID" \
    --confidence_threshold="$THRESHOLD" \
    --visibility_threshold="$THRESHOLD" \
    --text_prompt="$PROMPT"
  restart_service
  # Remember what was registered, so a rerun can skip this step.
  echo "$PROMPT $THRESHOLD $(installed_estimator)" >"$REGISTERED_FILE"
}

if command -v uv >/dev/null && command -v hf >/dev/null; then
  echo "[1] tools: already done"
else
  run_logged 1 tools install_tools
fi
if ! hf auth whoami >/dev/null 2>&1; then
  echo "[1] tools: you're not logged in to Hugging Face."
  echo "    Run: hf auth login   (with access to https://huggingface.co/facebook/sam3)"
  finish "$EXIT_NEEDS_LOGIN" "log in to Hugging Face, then rerun ./perception.sh"
fi

models_were_installed=false
if models_installed; then
  echo "[2] models: already done"
else
  run_logged 2 models install_models
  models_were_installed=true
fi

if "$models_were_installed"; then
  # A pose estimator started before the models were installed never loads them.
  run_logged 3 service restart_service
elif service_ready; then
  echo "[3] service: already done"
else
  echo "[3] service: waiting for the pose estimator to start (up to 10 min)"
  wait_for_service || finish "$EXIT_FAILED" "the pose estimator didn't start; see: kubectl logs -n app-resources $PE_POD"
  echo "[3] service: done"
fi

if [[ -f "$REGISTERED_FILE" &&
  "$(cat "$REGISTERED_FILE")" == "$PROMPT $THRESHOLD $(installed_estimator)" ]]; then
  echo "[4] register: already done"
else
  run_logged 4 register register_block
fi

finish "$EXIT_OK" "perception is ready; run one cycle to see the robot use it (see README)"
