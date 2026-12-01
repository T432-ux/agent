import os

from apex_backend.config_models import normalize_gento_model

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import (
    DeclareLaunchArgument,
    GroupAction,
    IncludeLaunchDescription,
    OpaqueFunction,
)
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node, PushRosNamespace


GENTO_BRINGUP_BY_MODEL = {
    'Gento_luna_v2': ('robot_param_luna_v2.yaml', 'description_only_GentoLunaV2.launch.py'),
    'Gento_luna_v3_615': ('robot_param_luna_v3_615.yaml', 'description_only_GentoLunaV3_615.launch.py'),
    'Gento_luna_v3_680': ('robot_param_luna_v3_680.yaml', 'description_only_GentoLunaV3_680.launch.py'),
    'Gento_luna_v3_750': ('robot_param_luna_v3_750.yaml', 'description_only_GentoLunaV3_750.launch.py'),
    'Gento_skye_v2_920': ('robot_param_skye_v2_920.yaml', 'description_only_GentoSkyeV2_920.launch.py'),
    'Gento_skye_v1': ('robot_param_skye_v1.yaml', 'description_only_GentoSkyeV1.launch.py'),
}




def _include_robot_launch(package_name, launch_file, arguments):
    return IncludeLaunchDescription(
        PythonLaunchDescriptionSource(
            os.path.join(
                get_package_share_directory(package_name),
                'launch',
                launch_file,
            )
        ),
        launch_arguments=arguments.items(),
    )


def _split_pro_robot_model(robot_model):
    parts = robot_model.split('_')
    if len(parts) < 4 or parts[0] != 'pro':
        raise RuntimeError(
            'Pro robot_model must use pro_<arm_model>_<base_model>, '
            'for example pro_m6s_696_new'
        )
    return parts[-1], '_'.join(parts[1:-1])


def _gento_robot_bringup(robot_model, namespace, use_rviz):
    selected = GENTO_BRINGUP_BY_MODEL.get(robot_model)
    if selected is None:
        raise RuntimeError(
            f'Unsupported Gento robot_model {robot_model!r}; expected one of {sorted(GENTO_BRINGUP_BY_MODEL)}'
        )
    config_name, description_launch = selected
    control_share = get_package_share_directory('marvin_ros_control')
    parameters = [os.path.join(control_share, 'config', config_name)]
    generated_config = os.environ.get('APEX_ROBOT_CONFIG_FILE', '').strip()
    if generated_config:
        if not os.path.isfile(generated_config):
            raise RuntimeError(
                f'APEX_ROBOT_CONFIG_FILE does not exist: {generated_config}'
            )
        # ROS applies later parameter files last. Fixed joint names and control
        # mode topology remain in the selected Gento factory YAML.
        parameters.append(generated_config)
    return GroupAction(actions=[
        PushRosNamespace(namespace),
        Node(
            package='marvin_ros_control',
            executable='marvin_robot_node',
            name='marvin_robot_node',
            parameters=parameters,
            output='screen',
            arguments=['--ros-args', '--log-level', 'INFO'],
        ),
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(os.path.join(
                get_package_share_directory('marvin_description'),
                'launch',
                description_launch,
            )),
            launch_arguments={'use_rviz': use_rviz}.items(),
        ),
    ])


def _launch_setup(context):
    robot_platform = (
        LaunchConfiguration('robot_platform').perform(context).strip().lower()
    )
    robot_model = (
        LaunchConfiguration('robot_model').perform(context).strip().lower()
    )
    robot_model = normalize_gento_model(robot_model)
    use_rviz = LaunchConfiguration('use_rviz')

    if robot_platform == 'gento':
        robot_bringup = _gento_robot_bringup(
            robot_model,
            LaunchConfiguration('apex_ros_namespace'),
            use_rviz,
        )
    elif robot_platform == 'pro':
        base_model, arm_model = _split_pro_robot_model(robot_model)
        # bringup_byconfig reads APEX_ROS_NAMESPACE from apex.env. Do not pass
        # ros_namespace here: it is a launch_ros context key and doing so can
        # double-apply the namespace as /tj/tj.
        robot_bringup = _include_robot_launch(
            'marvin_ros_control',
            'bringup_byconfig.launch.py',
            {
                'base_model': base_model,
                'arm_model': arm_model,
                'use_rviz': use_rviz,
            },
        )
    else:
        raise RuntimeError(
            f'Unsupported robot_platform {robot_platform!r}; '
            'expected gento or pro'
        )

    log_recorder_config = os.path.join(
        get_package_share_directory('log_recorder_nodes_py'),
        'config',
        'log_recorder.yaml',
    )
    recorder = Node(
        package='log_recorder_nodes_py',
        executable='all_topic_log_recorder',
        name='all_topic_log_recorder',
        output='screen',
        parameters=[log_recorder_config, {
            'ros_namespace': LaunchConfiguration('apex_ros_namespace'),
            'buffer_duration_sec': 300.0,
            'segment_duration_sec': 10,
            'max_log_bags': 10,
        }],
        sigterm_timeout='45',
        sigkill_timeout='5',
    )
    return [robot_bringup, recorder]


def generate_launch_description():
    default_platform = (
        os.environ.get('APEX_ROBOT_PLATFORM', 'gento').strip().lower()
        or 'gento'
    )
    model_default = 'Gento_luna_v2' if default_platform == 'gento' else 'pro_m6s_696_new'
    default_model = (
        os.environ.get('APEX_ROBOT_MODEL', model_default).strip().lower()
        or model_default
    )

    if default_platform == "gento":
        default_model = normalize_gento_model(default_model)

    return LaunchDescription([
        DeclareLaunchArgument(
            'robot_platform',
            default_value=default_platform,
            choices=['gento', 'pro'],
        ),
        DeclareLaunchArgument(
            'robot_model',
            default_value=default_model,
        ),
        DeclareLaunchArgument(
            'apex_ros_namespace',
            default_value=(
                os.environ.get('APEX_ROS_NAMESPACE', 'tj').strip().strip('/')
            ),
        ),
        DeclareLaunchArgument(
            'use_rviz',
            default_value='false',
            choices=['true', 'false'],
        ),
        OpaqueFunction(function=_launch_setup),
    ])
