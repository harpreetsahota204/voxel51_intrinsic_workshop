"""Turn the pose estimator's per-request debug dump on or off in the running cell.

Intrinsic's ``nvidia_pose_estimator_service`` (SAM 3 + FoundationStereo +
FoundationPose) can write each request's intermediates (SAM 3 boxes, scores
and masks, the image it saw, the camera matrix, every FoundationPose candidate)
to ``DebugConfig.artifact_dir``. It is off by default; only the overlay pictures
(``/detections``, ``/poses`` on ROS) are on.

The service reads its settings from the Kubernetes ConfigMap
``rc-nvidia-pose-estimator-service`` (namespace ``app-resources``), key
``runtime_config.pb``: a binary ``RuntimeContext`` whose ``config`` is a packed
``NvidiaPoseEstimatorServiceConfig``. This script decodes it, sets or clears
``debug.artifact_dir``, writes it back, and restarts the pod so the service
reads it. No Intrinsic code or repo file changes; redeploying the solution
restores the original ConfigMap.

Usage (run ``gen_protos.sh`` first; Python protobuf 4.21 is the same release as
Ubuntu's 3.21, which the generated code targets)::

    uv run --python 3.11 --with protobuf==4.21.12 --with "googleapis-common-protos<1.60" \
        python pose_debug_dump.py status
    uv run --python 3.11 --with protobuf==4.21.12 --with "googleapis-common-protos<1.60" \
        python pose_debug_dump.py enable
    uv run --python 3.11 --with protobuf==4.21.12 --with "googleapis-common-protos<1.60" \
        python pose_debug_dump.py disable
"""

import base64
import json
import os
import subprocess
import sys

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "intrinsic_proto")
)
from intrinsic.perception.service.nvidia_pose_estimator.proto import (
    nvidia_service_config_pb2,
)
from intrinsic.resources.proto import runtime_context_pb2

NAMESPACE = "app-resources"
CONFIGMAP = "rc-nvidia-pose-estimator-service"
POD = "rs-nvidia-pose-estimator-service-0"
KEY = "runtime_config.pb"
# Inside the pod; sync_perception_dumps.sh copies new folders out of it.
ARTIFACT_DIR = "/tmp/pose_debug"


def kubectl(*args: str) -> str:
    """Run kubectl in the cell's namespace and return its output."""
    return subprocess.run(
        ["kubectl", "-n", NAMESPACE, *args], check=True, capture_output=True, text=True
    ).stdout


def read_config() -> tuple[
    runtime_context_pb2.RuntimeContext,
    nvidia_service_config_pb2.NvidiaPoseEstimatorServiceConfig,
]:
    """Return the ConfigMap's runtime context and the service config inside it."""
    configmap = json.loads(kubectl("get", "configmap", CONFIGMAP, "-o", "json"))
    context = runtime_context_pb2.RuntimeContext.FromString(
        base64.b64decode(configmap["binaryData"][KEY])
    )
    service = nvidia_service_config_pb2.NvidiaPoseEstimatorServiceConfig()
    if not context.config.Unpack(service):
        raise SystemExit(f"unexpected config type: {context.config.type_url}")
    return context, service


def write_config(
    context: runtime_context_pb2.RuntimeContext,
    service: nvidia_service_config_pb2.NvidiaPoseEstimatorServiceConfig,
) -> None:
    """Pack ``service`` back into ``context``, store it, and restart the pod."""
    context.config.Pack(
        service, type_url_prefix=context.config.type_url.rsplit("/", 1)[0]
    )
    encoded = base64.b64encode(context.SerializeToString()).decode()
    patch = json.dumps({"binaryData": {KEY: encoded}})
    kubectl("patch", "configmap", CONFIGMAP, "--type", "merge", "-p", patch)
    # The StatefulSet recreates the pod, which reads the ConfigMap at start-up.
    kubectl("delete", "pod", POD, "--wait=false")


def main() -> None:
    """Print, enable or disable the debug dump, as the first argument says."""
    command = sys.argv[1] if len(sys.argv) > 1 else "status"
    context, service = read_config()
    if command == "enable":
        service.debug.artifact_dir = ARTIFACT_DIR
        write_config(context, service)
    elif command == "disable":
        service.debug.ClearField("artifact_dir")
        write_config(context, service)
    elif command != "status":
        raise SystemExit("usage: pose_debug_dump.py [status|enable|disable]")
    _, current = read_config()
    print(f"debug config now: {str(current.debug).strip() or '(empty)'}")


if __name__ == "__main__":
    main()
