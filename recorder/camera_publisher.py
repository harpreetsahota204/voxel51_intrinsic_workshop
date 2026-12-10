"""Publish Intrinsic's simulated wrist camera onto ROS as a JPEG stream.

The OMTS cell's camera is an Intrinsic service (``orbbec_camera``), not a ROS
topic, so the odograph bridge never sees it: the only pictures on ROS are the
single annotated frames on ``/detections`` and ``/poses`` at pose-estimation
time. This node calls the camera's gRPC ``Capture`` through the solution's
ingress (the address ``inctl`` uses), compresses each colour frame to JPEG and
publishes it as ``sensor_msgs/CompressedImage`` on ``/camera/rgb``, so the
bridge streams and records it like any other topic.

JPEG keeps the stream near 1 MB/s; the raw 1280x800 colour frames would be
about 20 MB/s at the camera's ~6 frames per second.

Run ``gen_protos.sh`` first; it writes the ``intrinsic_proto`` package next
to this file.
"""

import io
import os
import sys
import time

import grpc
import numpy as np
import rclpy
from PIL import Image
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from sensor_msgs.msg import CompressedImage

# The generated camera code lives in intrinsic_proto/; it must be on the path first.
sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "intrinsic_proto")
)
from intrinsic.perception.proto.v1 import (
    camera_config_pb2,
    camera_service_pb2,
    camera_service_pb2_grpc,
)

INGRESS = os.environ.get("INTRINSIC_INGRESS", "localhost:17080")
CAMERA = "orbbec_camera"
TOPIC = "/camera/rgb"
FRAME_ID = "orbbec_camera/rgb"  # the colour sensor's frame on /tf
RGB_SENSOR_ID = 1
MAX_HZ = 10.0
JPEG_QUALITY = 85
# The ingress routes a call to a resource by this header.
METADATA = (("x-resource-instance-name", CAMERA),)


class CameraPublisher(Node):
    """Captures colour frames from the Intrinsic camera and publishes them."""

    def __init__(self) -> None:
        super().__init__("camera_publisher")
        # Depth 2: a late frame is worth less than the next one.
        self._publisher = self.create_publisher(CompressedImage, TOPIC, 2)
        channel = grpc.insecure_channel(
            INGRESS, options=[("grpc.max_receive_message_length", -1)]
        )
        self._camera = camera_service_pb2_grpc.CameraServiceStub(channel)
        identifier = self._camera.ListAvailableCameras(
            camera_service_pb2.ListAvailableCamerasRequest(),
            metadata=METADATA,
            timeout=10,
        ).camera_identifiers[0]
        self._request = camera_service_pb2.CaptureRequest(
            camera_config=camera_config_pb2.CameraConfig(identifier=identifier),
            sensor_ids=[RGB_SENSOR_ID],
        )
        self.get_logger().info(f"publishing {CAMERA} colour frames on {TOPIC}")

    def publish_next(self) -> None:
        """Capture one colour frame and publish it as JPEG."""
        result = self._camera.Capture(self._request, metadata=METADATA, timeout=10)
        image = result.capture_result.sensor_images[0]
        rows, cols = image.buffer.dimensions.rows, image.buffer.dimensions.cols
        pixels = np.frombuffer(image.buffer.data, np.uint8).reshape(rows, cols, 3)
        jpeg = io.BytesIO()
        Image.fromarray(pixels).save(jpeg, format="JPEG", quality=JPEG_QUALITY)

        message = CompressedImage()
        # The camera's own acquisition time, so the frame lines up with /tf.
        message.header.stamp.sec = image.acquisition_time.seconds
        message.header.stamp.nanosec = image.acquisition_time.nanos
        message.header.frame_id = FRAME_ID
        message.format = "jpeg"
        message.data = jpeg.getvalue()
        self._publisher.publish(message)


def main() -> None:
    """Capture and publish until interrupted, at most ``MAX_HZ`` frames a second."""
    rclpy.init()
    node = CameraPublisher()
    period = 1.0 / MAX_HZ
    try:
        while rclpy.ok():
            started = time.monotonic()
            try:
                node.publish_next()
            except grpc.RpcError as error:
                # The sim restarts or resets the camera now and then; keep going.
                node.get_logger().warning(f"capture failed: {error.code().name}")
                time.sleep(1.0)
            time.sleep(max(0.0, period - (time.monotonic() - started)))
    except (KeyboardInterrupt, ExternalShutdownException):
        pass  # a normal stop: Ctrl-C or podman stop
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
