"""Republish the simulator's ground-truth transforms under their own frame names.

Intrinsic's ROS bridge publishes two transform trees with the same frame names:
``/tf`` is where the robot *believes* everything is, and ``/tf_sim`` is where the
simulator says it *really* is. A viewer that reads both draws two poses for one
frame name and flips between them, which looks like the block spinning.

This node renames every ``/tf_sim`` frame ``X`` to ``sim/X`` and publishes the
result on ``/sim/tf``, so belief and reality draw side by side. ``root`` keeps its
name, because both trees hang from the same world origin. Run the odograph bridge
with ``--exclude /tf_sim`` so only the renamed copy is recorded.

Usage (inside a ROS 2 environment that can reach the sim's graph)::

    python3 sim_tf_relay.py
"""

import rclpy
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from tf2_msgs.msg import TFMessage

SOURCE = "/tf_sim"
TARGET = "/sim/tf"
PREFIX = "sim/"
SHARED_FRAMES = {"root"}  # the world origin both trees hang from


def renamed(frame: str) -> str:
    """Return the sim copy's name for ``frame``; shared frames keep theirs."""
    return frame if frame in SHARED_FRAMES else PREFIX + frame


class SimTfRelay(Node):
    """Relays ``/tf_sim`` to ``/sim/tf`` with every non-shared frame prefixed."""

    def __init__(self) -> None:
        super().__init__("sim_tf_relay")
        # Depth 100 holds about 2 s of the sim's 50 Hz transforms if a reader stalls.
        self._publisher = self.create_publisher(TFMessage, TARGET, 100)
        self.create_subscription(TFMessage, SOURCE, self._relay, 100)
        self.get_logger().info(
            f"relaying {SOURCE} -> {TARGET} with frames prefixed '{PREFIX}'"
        )

    def _relay(self, message: TFMessage) -> None:
        """Rename both ends of every transform in place and republish it."""
        for transform in message.transforms:
            transform.header.frame_id = renamed(transform.header.frame_id)
            transform.child_frame_id = renamed(transform.child_frame_id)
        self._publisher.publish(message)


def main() -> None:
    """Run the relay until interrupted."""
    rclpy.init()
    node = SimTfRelay()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass  # a normal stop: Ctrl-C or podman stop
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
