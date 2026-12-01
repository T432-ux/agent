import os
from launch import LaunchDescription
from launch.actions import IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import PathJoinSubstitution
from launch_ros.substitutions import FindPackageShare


def generate_launch_description():
    return LaunchDescription(
        [
            IncludeLaunchDescription(
                PythonLaunchDescriptionSource(
                    PathJoinSubstitution(
                        [FindPackageShare("dm_gripper_py"), "launch", "dm_gripper.launch.py"]
                    )
                ),
                launch_arguments={"config_file": os.path.join(os.environ["APEX_TOOL_PARAMS_DIR"], "dm_gripper.yaml")}.items()
                    if os.environ.get("APEX_TOOL_PARAMS_DIR") else {},
            )
        ]
    )
