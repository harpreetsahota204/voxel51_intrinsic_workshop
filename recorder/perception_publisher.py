"""Publish the pose estimator's per-request results onto ROS as structured labels.

Intrinsic's pose estimator (SAM 3 finds the block from the text prompt, then
FoundationPose fits its 3D model) only puts overlay *pictures* on ROS. With its
debug dump on (``pose_debug_dump.py enable``) it writes one folder per request,
and ``sync_perception_dumps.sh`` copies each finished folder to
``recordings/perception/``. This node watches that directory and, for every new
folder, publishes:

- ``/perception/image`` (``sensor_msgs/CompressedImage``): the exact frame SAM 3
  segmented.
- ``/perception/detections`` (``vision_msgs/Detection2DArray``): one box per
  SAM 3 proposal (class ``block``, SAM 3 score) and one per FoundationPose
  candidate (class ``pose_kept`` or ``pose_rejected``, its score, and its 6D
  pose in the camera frame), so Voxel51 draws real boxes on that frame.
- ``/perception/masks`` (``sensor_msgs/Image``, mono8): every proposal's mask in
  one image, each in its own grey spread over 0-255 so it is visible: with
  ``n`` proposal indices, pixel value ``255 * (i + 1) // n`` belongs to proposal ``i``.
- ``/perception/depth`` (``sensor_msgs/Image``, 32FC1, metres): the depth frame
  the estimator used, aligned to the colour image; ``inf`` marks no reading.
- ``/perception/summary`` (``std_msgs/String``): the request's ``summary.json``
  (prompt, threshold, counts, any error), for filtering.

All five messages share one stamp: the time the folder is published, which is
when the estimate finished (about 15 s after its capture).

Until the next folder arrives, the image, detections, masks and summary are sent
again once a second, unchanged, so the episode player's tiles stay filled between
estimates. Their header stamp stays at the estimate time; only the time the
recorder logs them moves. Depth is sent once per folder: a frame is about 4 MB,
which would add about 600 MB to an episode at 1 Hz.
"""

import io
import json
import os
import time
from pathlib import Path

import numpy as np
import rclpy
from geometry_msgs.msg import Pose
from PIL import Image as PilImage
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.publisher import Publisher
from scipy.spatial.transform import Rotation
from sensor_msgs.msg import CompressedImage, Image
from std_msgs.msg import Header, String
from vision_msgs.msg import Detection2D, Detection2DArray, ObjectHypothesisWithPose

# Where sync_perception_dumps.sh writes, as mounted into the container.
WATCH_DIR = Path(os.environ.get("PERCEPTION_DIR", "/recordings/perception"))
FRAME_ID = "orbbec_camera/rgb"  # SAM 3 sees the colour sensor's image
# Label for SAM 3 boxes when a dump has no "prompt" (the text OMTS gave SAM 3).
DEFAULT_SAM3_CLASS = "part"
POLL_SEC = 1.0  # also how often the latest result is sent again
JPEG_QUALITY = 90

# A message that is sent again until the next result arrives (all but depth).
Repeated = CompressedImage | Detection2DArray | Image | String


def box_detection(
    header: Header, box_xyxy: list[float], class_id: str, score: float, ident: str
) -> Detection2D:
    """Return a 2D detection for an ``[x0, y0, x1, y1]`` pixel box."""
    x0, y0, x1, y1 = box_xyxy[:4]
    detection = Detection2D(header=header, id=ident)
    detection.bbox.center.position.x = (x0 + x1) / 2.0
    detection.bbox.center.position.y = (y0 + y1) / 2.0
    detection.bbox.size_x = x1 - x0
    detection.bbox.size_y = y1 - y0
    hypothesis = ObjectHypothesisWithPose()
    hypothesis.hypothesis.class_id = class_id
    hypothesis.hypothesis.score = float(score)
    detection.results.append(hypothesis)
    return detection


def pose_from_row_major(matrix: list[float]) -> Pose:
    """Return a ROS pose for a row-major 4x4 camera-frame transform in metres."""
    transform = np.asarray(matrix, dtype=np.float64).reshape(4, 4)
    pose = Pose()
    pose.position.x, pose.position.y, pose.position.z = transform[:3, 3]
    x, y, z, w = Rotation.from_matrix(transform[:3, :3]).as_quat()
    pose.orientation.x, pose.orientation.y = x, y
    pose.orientation.z, pose.orientation.w = z, w
    return pose


class PerceptionPublisher(Node):
    """Publishes each new pose-estimator dump folder, in arrival order.

    Between folders it sends the latest result again on every poll, depth
    excepted. ``main`` creates it and calls ``poll`` once every ``POLL_SEC``.
    """

    def __init__(self) -> None:
        super().__init__("perception_publisher")
        # Depth 5: requests arrive seconds apart, so nothing should queue up.
        self._image = self.create_publisher(CompressedImage, "/perception/image", 5)
        self._detections = self.create_publisher(
            Detection2DArray, "/perception/detections", 5
        )
        self._masks = self.create_publisher(Image, "/perception/masks", 5)
        self._depth = self.create_publisher(Image, "/perception/depth", 5)
        self._summary = self.create_publisher(String, "/perception/summary", 5)
        WATCH_DIR.mkdir(parents=True, exist_ok=True)
        # Folders already there were from earlier runs; publish only new ones.
        self._seen = {p.name for p in WATCH_DIR.iterdir()}
        # The latest folder's messages, each with its publisher, to send again.
        self._latest: list[tuple[Publisher, Repeated]] = []
        self.get_logger().info(f"watching {WATCH_DIR} for pose-estimator results")

    def poll(self) -> None:
        """Publish every complete folder that appeared since the last poll.

        When none did, send the latest folder's messages again instead.
        """
        published = False
        for folder in sorted(WATCH_DIR.iterdir()):
            # The sync script copies under a hidden name, then renames.
            if folder.name in self._seen or folder.name.startswith("."):
                continue
            self._seen.add(folder.name)
            self.publish_folder(folder)
            published = True
        # Keep the player's tiles filled until the next estimate arrives.
        if not published:
            for publisher, message in self._latest:
                publisher.publish(message)

    def publish_folder(self, folder: Path) -> None:
        """Publish one request's image, boxes, masks, depth and summary.

        All but depth are kept in ``self._latest`` for ``poll`` to send again.

        Args:
            folder: a finished dump folder holding ``summary.json``
        """
        summary = json.loads((folder / "summary.json").read_text())
        header = Header(stamp=self.get_clock().now().to_msg(), frame_id=FRAME_ID)
        # Replaces self._latest only once the whole folder has been published.
        latest: list[tuple[Publisher, Repeated]] = []

        rgb_path = folder / "detection_view_rgb.png"
        if rgb_path.exists():
            jpeg = io.BytesIO()
            PilImage.open(rgb_path).convert("RGB").save(
                jpeg, format="JPEG", quality=JPEG_QUALITY
            )
            image = CompressedImage(header=header, format="jpeg", data=jpeg.getvalue())
            self._image.publish(image)
            latest.append((self._image, image))

        detections = Detection2DArray(header=header)
        sam3 = summary.get("sam3", {})
        # Label boxes with the part's own text prompt, so any part works.
        sam3_class = summary.get("prompt") or DEFAULT_SAM3_CLASS
        for i, (box, score) in enumerate(
            zip(sam3.get("boxes_xyxy", []), sam3.get("scores", []))
        ):
            detections.detections.append(
                box_detection(header, box, sam3_class, score, f"sam3_{i}")
            )
        for candidate in summary.get("selection_results") or []:
            box = candidate.get("render_box_xyxy")
            if not box:
                continue  # FoundationPose failed on this mask; nothing to draw
            class_id = "pose_kept" if candidate["kept"] else "pose_rejected"
            detection = box_detection(
                header,
                box,
                class_id,
                candidate.get("score") or 0.0,
                f"pose_{candidate['index']}",
            )
            if candidate.get("pose_row_major"):
                detection.results[0].pose.pose = pose_from_row_major(
                    candidate["pose_row_major"]
                )
            detections.detections.append(detection)
        self._detections.publish(detections)
        latest.append((self._detections, detections))

        # sam3_mask_<i>.png holds proposal i's mask as 0/255.
        masks = sorted(
            (int(path.stem.rsplit("_", 1)[1]), path)
            for path in folder.glob("sam3_mask_*.png")
        )
        if masks:
            labels = None
            count = masks[-1][0] + 1  # highest index, so values stay <= 255
            for index, path in masks:
                mask = np.asarray(PilImage.open(path)) > 0
                if labels is None:
                    labels = np.zeros(mask.shape, np.uint8)
                # Spread the greys so masks show; plain index + 1 looks black.
                labels[mask] = 255 * (index + 1) // count
            rows, cols = labels.shape
            mask_image = Image(
                header=header,
                height=rows,
                width=cols,
                encoding="mono8",
                step=cols,
                data=labels.tobytes(),
            )
            self._masks.publish(mask_image)
            latest.append((self._masks, mask_image))

        # The estimator's depth in metres (float32), aligned to the RGB frame.
        # Sent once only: at 4 MB a frame it is too large to repeat.
        depth_path = folder / "depth_metric.npy"
        if depth_path.exists():
            depth = np.load(depth_path).astype("<f4", copy=False)
            rows, cols = depth.shape
            self._depth.publish(
                Image(
                    header=header,
                    height=rows,
                    width=cols,
                    encoding="32FC1",
                    step=cols * 4,
                    data=depth.tobytes(),
                )
            )

        summary_message = String(data=json.dumps(summary))
        self._summary.publish(summary_message)
        latest.append((self._summary, summary_message))
        self._latest = latest
        self.get_logger().info(
            f"published {folder.name}: {len(sam3.get('scores', []))} SAM 3 proposals,"
            f" {len(summary.get('estimates', []))} pose estimates"
        )


def main() -> None:
    """Watch and publish until interrupted."""
    rclpy.init()
    node = PerceptionPublisher()
    try:
        while rclpy.ok():
            node.poll()
            time.sleep(POLL_SEC)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass  # a normal stop: Ctrl-C or podman stop
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
