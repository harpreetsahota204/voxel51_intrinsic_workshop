#!/usr/bin/env bash
# Generate Python code for the Intrinsic protos our scripts use into recorder/intrinsic_proto/.
#
# - camera_service.proto: camera_publisher.py calls the camera's gRPC service
#   (the camera is not on ROS).
# - runtime_context.proto + nvidia_service_config.proto: pose_debug_dump.py
#   reads and edits the pose estimator's binary runtime config.
#
# The .proto files come from the local intrinsic-core checkout (read only).
# grpcio-tools is pinned to 1.51 so the generated code matches the protobuf
# 3.21 runtime that the bridge image's Ubuntu ships (it still imports
# pkg_resources, hence the older setuptools).
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
core="${INTRINSIC_CORE:-$HOME/workspace/intrinsic_workshop/intrinsic-core}"
roots=("$core/intrinsic_apis" "$core/intrinsic_perception")
out="$here/intrinsic_proto"

# The protos we use and every intrinsic/ proto they import, transitively,
# one path per line, relative to whichever root holds each one.
mapfile -t protos < <(python3 - "${roots[@]}" <<'EOF'
import os
import re
import sys

roots = sys.argv[1:]
todo = [
    "intrinsic/perception/proto/v1/camera_service.proto",
    "intrinsic/resources/proto/runtime_context.proto",
    "intrinsic/perception/service/nvidia_pose_estimator/proto/nvidia_service_config.proto",
]
seen = set()
while todo:
    path = todo.pop()
    if path in seen:
        continue
    found = [r for r in roots if os.path.exists(os.path.join(r, path))]
    if not found:
        continue
    seen.add(path)
    text = open(os.path.join(found[0], path)).read()
    imports = re.findall(r'^import\s+(?:public\s+)?"([^"]+)"', text, re.M)
    todo += [i for i in imports if i.startswith("intrinsic/")]
print("\n".join(sorted(seen)))
EOF
)

rm -rf "$out"
mkdir -p "$out"
# google/api/*.proto ship inside the googleapis-common-protos wheel.
uv run --quiet --python 3.11 --with grpcio-tools==1.51.1 --with "setuptools<81" \
  --with googleapis-common-protos python - "$out" "${roots[@]}" -- "${protos[@]}" <<'EOF'
import os
import sys

import google.api
from grpc_tools import protoc

split = sys.argv.index("--")
out, roots, protos = sys.argv[1], sys.argv[2:split], sys.argv[split + 1 :]
googleapis = os.path.dirname(os.path.dirname(google.api.__path__[0]))
grpc_include = os.path.join(os.path.dirname(protoc.__file__), "_proto")
includes = [f"-I{r}" for r in roots] + [f"-I{googleapis}", f"-I{grpc_include}"]
args = ["protoc", *includes, f"--python_out={out}", f"--grpc_python_out={out}", *protos]
sys.exit(protoc.main(args))
EOF
echo "generated $(find "$out" -name '*_pb2.py' | wc -l) modules into $out"
