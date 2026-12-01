import os
#!/usr/bin/env python3

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import EnvironmentVariable, LaunchConfiguration, PathJoinSubstitution
from launch_ros.actions import Node
from launch_ros.substitutions import FindPackageShare


def generate_launch_description():
    default_config = PathJoinSubstitution(
        [FindPackageShare("apex_tool"), "config", "dm_gripper.yaml"]
    )
    config_file = LaunchConfiguration("config_file")
    config_argument = DeclareLaunchArgument(
        "config_file",
        default_value=EnvironmentVariable(
            "APEX_DM_GRIPPER_CONFIG", default_value=default_config
        ),
        description="DM gripper ROS parameter YAML file.",
    )
    node = Node(
        package="dm_gripper_py",
        executable="dm_motor_test",
        name="dm_gripper_motor_node",
        namespace=os.environ.get("APEX_ROS_NAMESPACE", "tj"),
        output="screen",
        parameters=[config_file],
    )
    return LaunchDescription([config_argument, node])
