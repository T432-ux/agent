"""Launch configurable Intel RealSense RGB-D cameras independently of GMSL."""

import os

import yaml
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.logging import get_logger
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def _positive_int(value, field, camera_name, path):
    if type(value) is not int or value <= 0:
        raise RuntimeError(
            f"{field} for {camera_name} in {path} must be a positive integer"
        )
    return value


def _profile(stream, camera_name, path):
    if not isinstance(stream, dict):
        raise RuntimeError(f"{camera_name}.{stream} in {path} must be a mapping")
    width = _positive_int(stream.get("width"), f"{camera_name}.{stream}.width", camera_name, path)
    height = _positive_int(stream.get("height"), f"{camera_name}.{stream}.height", camera_name, path)
    fps = _positive_int(stream.get("fps"), f"{camera_name}.{stream}.fps", camera_name, path)
    fmt = stream.get("format")
    if not isinstance(fmt, str) or not fmt:
        raise RuntimeError(f"{camera_name}.{stream}.format in {path} must be a string")
    return f"{width},{height},{fps}", fmt


def _load_devices(path):
    try:
        with open(path, "r", encoding="utf-8") as stream:
            document = yaml.safe_load(stream) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise RuntimeError(f"failed to read RGB-D config {path}: {exc}") from exc

    devices = document.get("rgbd_cameras")
    if not isinstance(devices, dict):
        raise RuntimeError(f"{path} must contain an rgbd_cameras mapping")
    return devices


def _make_nodes(context, config_file, log_level):
    path = config_file.perform(context)
    devices = _load_devices(path)
    nodes = []
    names = set()
    namespaces = set()
    logger = get_logger("rgbd_cameras")

    for device_id, cfg in devices.items():
        if not isinstance(device_id, str) or not device_id:
            raise RuntimeError(f"invalid RGB-D device name in {path}: {device_id!r}")
        if not isinstance(cfg, dict):
            raise RuntimeError(f"rgbd_cameras.{device_id} in {path} must be a mapping")
        if not cfg.get("enabled", False):
            logger.info(f"RGB-D camera {device_id} is disabled")
            continue

        camera_name = cfg.get("camera_name", device_id)
        camera_namespace = cfg.get("camera_namespace", "camera")
        if not isinstance(camera_name, str) or not camera_name:
            raise RuntimeError(f"camera_name for {device_id} must be non-empty")
        if not isinstance(camera_namespace, str) or not camera_namespace:
            raise RuntimeError(f"camera_namespace for {device_id} must be non-empty")
        identity = (camera_namespace.strip("/"), camera_name)
        if identity in names:
            raise RuntimeError(f"duplicate RGB-D camera name/namespace: {identity}")
        names.add(identity)
        namespace_key = camera_namespace.strip("/")
        if namespace_key in namespaces:
            logger.warning(
                f"multiple RGB-D cameras share namespace {camera_namespace!r}; "
                "camera_name must remain unique"
            )
        namespaces.add(namespace_key)

        color = cfg.get("color", {})
        depth = cfg.get("depth", {})
        if not isinstance(color, dict) or not isinstance(depth, dict):
            raise RuntimeError(
                f"color/depth configuration for {device_id} in {path} must be mappings"
            )
        color_enabled = bool(color.get("enabled", True))
        depth_enabled = bool(depth.get("enabled", True))
        if not color_enabled and not depth_enabled:
            raise RuntimeError(f"RGB-D camera {device_id} has no enabled stream")
        serial = cfg.get("serial_no", "")
        if not isinstance(serial, str):
            raise RuntimeError(f"serial_no for {device_id} must be a string")

        params = {
            "serial_no": serial,
            "enable_color": color_enabled,
            "enable_depth": depth_enabled,
            "enable_sync": bool(cfg.get("enable_sync", True)),
            "enable_rgbd": False,
            # D435 auxiliary streams are disabled unless explicitly enabled
            # in the per-device configuration.
            "enable_infra": bool(cfg.get("enable_infra", False)),
            "enable_infra1": bool(cfg.get("enable_infra1", False)),
            "enable_infra2": bool(cfg.get("enable_infra2", False)),
            "enable_gyro": bool(cfg.get("enable_gyro", False)),
            "enable_accel": bool(cfg.get("enable_accel", False)),
            "enable_motion": bool(cfg.get("enable_motion", False)),
            "align_depth.enable": bool(cfg.get("align_depth_to_color", False)),
            "publish_tf": bool(cfg.get("publish_tf", True)),
            "base_frame_id": str(cfg.get("base_frame_id", f"{device_id}_link")),
            "pointcloud.enable": bool(cfg.get("pointcloud", False)),
        }
        if color_enabled:
            color_profile, color_format = _profile(color, device_id, path)
            params["rgb_camera.color_profile"] = color_profile
            params["rgb_camera.color_format"] = color_format
            # Keep the color stream on the normal JPEG/PNG image transport.
            # Explicitly selecting publisher plugins also prevents the depth
            # transport plugin from being advertised for RGB images.
            params[f"{camera_name}.color.image_raw.enable_pub_plugins"] = [
                "image_transport/raw",
                "image_transport/compressed",
            ]
        if depth_enabled:
            depth_profile, depth_format = _profile(depth, device_id, path)
            params["depth_module.depth_profile"] = depth_profile
            params["depth_module.depth_format"] = depth_format
            # Z16 arrives in ROS as 16UC1.  The normal compressed transport is
            # intended for color/mono8 images and emits conversion errors for
            # this encoding.  compressedDepth preserves the 16-bit depth data
            # in its standard lossless PNG wire format.
            params[f"{camera_name}.depth.image_rect_raw.enable_pub_plugins"] = [
                "image_transport/raw",
                "image_transport/compressedDepth",
            ]
        logger.info(
            f"launching RGB-D camera {device_id}: "
            f"namespace=/{camera_namespace.strip('/')}, name={camera_name}, "
            f"serial={serial or '<auto>'}"
        )
        nodes.append(Node(
            package="realsense2_camera",
            executable="realsense2_camera_node",
            namespace=camera_namespace,
            name=camera_name,
            parameters=[params],
            arguments=["--ros-args", "--log-level", log_level.perform(context)],
            output="screen",
        ))

    if not nodes:
        logger.warning(f"no enabled RGB-D cameras in {path}")
    return nodes


def generate_launch_description():
    package_share = get_package_share_directory("gmsl_quadcam")
    default_config = os.path.join(package_share, "config", "rgbd_cameras.yaml")
    config_file = LaunchConfiguration("config_file")
    return LaunchDescription([
        DeclareLaunchArgument("config_file", default_value=default_config),
        DeclareLaunchArgument("log_level", default_value="info"),
        OpaqueFunction(function=_make_nodes, args=[config_file, LaunchConfiguration("log_level")]),
    ])
