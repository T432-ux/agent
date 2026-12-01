from launch import LaunchDescription
from launch_ros.actions import Node
from launch_ros.substitutions import FindPackageShare
from launch.substitutions import PathJoinSubstitution


def generate_launch_description():
    config = PathJoinSubstitution([
        FindPackageShare("apex_can_bridge"),
        "config",
        "can_bridge.yaml",
    ])
    return LaunchDescription([
        Node(
            package="apex_can_bridge",
            executable="apex_can_bridge_node",
            name="apex_can_bridge_node",
            parameters=[config],
            output="screen",
        )
    ])
