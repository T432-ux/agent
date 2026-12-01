"""Launch: up to 4 configurable CSI/V4L2 cameras + 1 MosaicComponent."""

import copy
import math
import fcntl
import os
import re
import stat
import struct
import subprocess
import time
from pathlib import Path

import yaml

from launch import LaunchDescription
from launch.actions import (
    DeclareLaunchArgument,
    EmitEvent,
    IncludeLaunchDescription,
    LogInfo,
    OpaqueFunction,
    SetEnvironmentVariable,
    TimerAction,
)
from launch.events import Shutdown
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node, ComposableNodeContainer
from launch_ros.descriptions import ComposableNode
from ament_index_python.packages import get_package_share_directory

STAGGER = [1.0, 1.3, 1.6, 1.9]
CAMERA_SLOTS = [
    ("head_left", "left_eye"),
    ("head_right", "right_eye"),
    ("wrist_left", "left_wrist"),
    ("wrist_right", "right_wrist"),
]
AUXILIARY_CAMERA_FIELDS = {
    "head_depth", "shared_argus_pipeline", "group_csi_capture", "device_wait_timeout_s",
}


def _is_thor():
    """Use the package runtime contract, then the host SoC identity."""
    if os.environ.get("APEX_COMPUTE_PLATFORM", "").strip().lower() == "thor":
        return True
    try:
        return b"nvidia,tegra264" in Path(
            "/proc/device-tree/compatible"
        ).read_bytes().split(b"\0")
    except OSError:
        return False


def _group_csi_capture(active_configs, shared_argus, enabled=True):
    # Like the vendor's four-camera gst-launch script, start every source in
    # one top-level GstPipeline. Keep the legacy false setting's per-camera
    # publishers, codecs, QoS and timestamps independent of mosaic selection.
    return (
        enabled
        and not shared_argus
        and _is_thor()
        and len(active_configs) > 1
        and all(c["source_uri"].startswith("csi://")
                for _, _, c in active_configs)
    )
CSI_URI_PATTERN = re.compile(r"csi://([0-9]+)")
V4L2_DEVICE_PATTERN = re.compile(r"/dev/[A-Za-z0-9_.:@+-]+(?:/[A-Za-z0-9_.:@+-]+)*")
V4L2_IO_MODES = {"auto", "rw", "mmap", "userptr", "dmabuf", "dmabuf-import"}
PACKED_FORMATS = {"UYVY", "YUYV", "YUY2"}
ARGUS_AE_ANTIBANDING_MODES = {0, 1, 2, 3}
ARGUS_WB_MODES = set(range(10))
CSI_MODELS = {"sh5", "s56", "zedx_mini", "zedx_one_s_fisheye"}
V4L2_MODELS = {"sh3", "d405", "d435"}
PER_CAMERA_MODELS = CSI_MODELS | V4L2_MODELS
FIT_MODES = {"contain", "stretch"}
CALIBRATION_FIELDS = (
    "fx", "fy", "cx", "cy",
    "k1", "k2", "k3", "k4", "k5", "k6", "p1", "p2",
)
CAMERA_PROFILE_FIELDS = {
    "model", "input_width", "input_height", "h264_output_width",
    "h264_output_height", "fps", "fit_mode", "csi", "v4l2", "depth",
    "calibration",
}
DEFAULT_CALIBRATION = {
    "fx": 974.7508164114,
    "fy": 975.2351776072,
    "cx": 1278.0756357403,
    "cy": 995.0912971747,
    "k1": 0.6933816749,
    "k2": 0.3649263406,
    "k3": 0.0098392884,
    "k4": 0.7918527853,
    "k5": 0.5006966367,
    "k6": 0.0620797063,
    "p1": -0.0000399129,
    "p2": -0.0000587533,
}
DEFAULT_RECOVERY = {
    "max_attempts": 2,
    "operation_timeout_s": 30.0,
    "low_fps_ratio": 0.5,
    "low_fps_window_s": 10.0,
    "exit_container_on_failure": True,
    "container_restart_delay_s": 5.0,
    "container_max_restarts": 3,
    "container_restart_window_s": 300.0,
    "container_backoff_multiplier": 2.0,
    "container_max_restart_delay_s": 30.0,
    "argus_restart_enabled": True,
    "argus_restart_after_container_failures": 1,
    "argus_restart_max_attempts": 1,
    "argus_restart_timeout_s": 20.0,
    "argus_restart_settle_s": 3.0,
    "argus_restart_command": [
        "/usr/bin/sudo", "-n", "/usr/bin/systemctl", "restart",
        "nvargus-daemon.service",
    ],
}
DEFAULT_DIAGNOSTICS = {
    "capture_fps_log_interval_s": 0.0,
}
DEFAULT_OUTPUTS = {
    "publish_raw_nv12": False,
    "publish_undistorted_nv12": False,
    "publish_depth_raw": False,
    "camera_stream_codec": "mjpeg",
    "publish_only_with_subscribers": True,
    "mjpeg_quality": 55,
    "publish_h264_undistorted": False,
    "h264_bitrate": 8000000,
    "h264_gop": 30,
}
CAMERA_STREAM_CODECS = {"disabled", "h264", "mjpeg"}


def _resolve_params_path(value):
    """Expand a user-relative launch argument into a filesystem path."""
    return os.path.expanduser(value)


def _load_ros_parameters(params_path):
    """Load the quad_csi_quickview ROS parameter mapping once."""
    try:
        with open(params_path, "r", encoding="utf-8") as stream:
            document = yaml.safe_load(stream) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise RuntimeError(
            f"failed to read camera parameters from {params_path}: {exc}"
        ) from exc

    try:
        parameters = document["quad_csi_quickview"]["ros__parameters"]
    except (KeyError, TypeError) as exc:
        raise RuntimeError(
            f"{params_path} must contain "
            "quad_csi_quickview.ros__parameters"
        ) from exc
    if not isinstance(parameters, dict):
        raise RuntimeError(
            f"quad_csi_quickview.ros__parameters in {params_path} "
            "must be a mapping"
        )
    return parameters


def _deep_merge(base, overrides):
    """Return ``base`` recursively updated with per-slot overrides."""
    merged = copy.deepcopy(base)
    for key, value in overrides.items():
        if (
            isinstance(value, dict)
            and isinstance(merged.get(key), dict)
        ):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def _load_merged_parameters(params_path, override_params_path=""):
    """Load factory wiring/profile settings plus an optional customer override."""
    parameters = _load_ros_parameters(params_path)
    if not override_params_path:
        return parameters
    return _deep_merge(parameters, _load_ros_parameters(override_params_path))


def _load_recovery_settings(parameters, params_path):
    """Validate process-level recovery settings shared by all cameras."""
    configured = parameters.get("recovery", {})
    if configured is None:
        configured = {}
    if not isinstance(configured, dict):
        raise RuntimeError(f"recovery in {params_path} must be a mapping")
    unknown = set(configured) - set(DEFAULT_RECOVERY)
    if unknown:
        raise RuntimeError(
            f"recovery in {params_path} contains unsupported fields: "
            f"{sorted(unknown)}"
        )
    settings = {**DEFAULT_RECOVERY, **configured}
    if os.environ.get("APEX_CAMERA_EXECUTION") == "docker":
        settings["argus_restart_enabled"] = False
    max_attempts = settings["max_attempts"]
    if (
        isinstance(max_attempts, bool)
        or not isinstance(max_attempts, int)
        or max_attempts < 1
    ):
        raise RuntimeError(
            f"recovery.max_attempts in {params_path} must be a positive "
            "integer"
        )
    timeout = settings["operation_timeout_s"]
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, (int, float))
        or timeout < 5
    ):
        raise RuntimeError(
            f"recovery.operation_timeout_s in {params_path} must be at least 5"
        )
    ratio = settings["low_fps_ratio"]
    if (
        isinstance(ratio, bool)
        or not isinstance(ratio, (int, float))
        or ratio <= 0
        or ratio > 1
    ):
        raise RuntimeError(
            f"recovery.low_fps_ratio in {params_path} must be in (0, 1]"
        )
    low_fps_window = settings["low_fps_window_s"]
    if (
        isinstance(low_fps_window, bool)
        or not isinstance(low_fps_window, (int, float))
        or low_fps_window < 5
    ):
        raise RuntimeError(
            f"recovery.low_fps_window_s in {params_path} must be at least 5"
        )
    exit_container = settings["exit_container_on_failure"]
    if type(exit_container) is not bool:
        raise RuntimeError(
            f"recovery.exit_container_on_failure in {params_path} must be "
            "true or false"
        )
    restart_delay = settings["container_restart_delay_s"]
    if (
        isinstance(restart_delay, bool)
        or not isinstance(restart_delay, (int, float))
        or restart_delay < 0
    ):
        raise RuntimeError(
            f"recovery.container_restart_delay_s in {params_path} must be "
            "non-negative"
        )
    settings["operation_timeout_s"] = float(timeout)
    settings["low_fps_ratio"] = float(ratio)
    settings["low_fps_window_s"] = float(low_fps_window)
    settings["container_restart_delay_s"] = float(restart_delay)

    positive_integers = (
        "container_max_restarts",
        "argus_restart_after_container_failures",
        "argus_restart_max_attempts",
    )
    for field in positive_integers:
        value = settings[field]
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise RuntimeError(
                f"recovery.{field} in {params_path} must be a positive integer"
            )

    numeric_minimums = {
        "container_restart_window_s": 30.0,
        "container_backoff_multiplier": 1.0,
        "container_max_restart_delay_s": 0.0,
        "argus_restart_timeout_s": 1.0,
        "argus_restart_settle_s": 0.0,
    }
    for field, minimum in numeric_minimums.items():
        value = settings[field]
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or value < minimum
        ):
            raise RuntimeError(
                f"recovery.{field} in {params_path} must be at least {minimum:g}"
            )
        settings[field] = float(value)
    if settings["container_max_restart_delay_s"] < restart_delay:
        raise RuntimeError(
            "recovery.container_max_restart_delay_s in "
            f"{params_path} must not be less than container_restart_delay_s"
        )

    argus_enabled = settings["argus_restart_enabled"]
    if type(argus_enabled) is not bool:
        raise RuntimeError(
            f"recovery.argus_restart_enabled in {params_path} must be true or false"
        )
    command = settings["argus_restart_command"]
    if (
        not isinstance(command, list)
        or not command
        or any(not isinstance(item, str) or not item for item in command)
    ):
        raise RuntimeError(
            f"recovery.argus_restart_command in {params_path} must be a "
            "non-empty string list"
        )
    return settings


def _load_diagnostics_settings(parameters, params_path):
    """Validate low-overhead, in-process camera diagnostics settings."""
    configured = parameters.get("diagnostics", {})
    if configured is None:
        configured = {}
    if not isinstance(configured, dict):
        raise RuntimeError(f"diagnostics in {params_path} must be a mapping")
    unknown = set(configured) - set(DEFAULT_DIAGNOSTICS)
    if unknown:
        raise RuntimeError(
            f"diagnostics in {params_path} contains unsupported fields: "
            f"{sorted(unknown)}"
        )
    settings = {**DEFAULT_DIAGNOSTICS, **configured}
    interval = settings["capture_fps_log_interval_s"]
    if (
        isinstance(interval, bool)
        or not isinstance(interval, (int, float))
        or interval < 0
        or (0 < interval < 1)
    ):
        raise RuntimeError(
            "diagnostics.capture_fps_log_interval_s in "
            f"{params_path} must be 0 or at least 1 second"
        )
    settings["capture_fps_log_interval_s"] = float(interval)
    return settings


def _run_argus_restart(command, timeout_s):
    """Run the configured privileged Argus restart without a shell."""
    try:
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired:
        return False, f"command timed out after {timeout_s:.1f}s"
    except OSError as exc:
        return False, f"could not execute command: {exc}"

    detail = (completed.stderr or completed.stdout or "").strip()
    if completed.returncode != 0:
        if not detail:
            detail = "no diagnostic output"
        return False, f"exit code {completed.returncode}: {detail}"
    return True, detail or "service restart command completed"


def _prune_recovery_window(recovery_state, now, window_s):
    cutoff = now - window_s
    recovery_state["container_failures"] = [
        value for value in recovery_state["container_failures"]
        if value >= cutoff
    ]
    recovery_state["argus_restarts"] = [
        value for value in recovery_state["argus_restarts"]
        if value >= cutoff
    ]


def _load_output_settings(parameters, params_path):
    """Validate global per-camera ROS image/video publication settings."""
    configured = parameters.get("outputs", {})
    if configured is None:
        configured = {}
    if not isinstance(configured, dict):
        raise RuntimeError(f"outputs in {params_path} must be a mapping")
    # publish_h264 is the v0.1.5 compatibility switch. Old configurations that
    # only set it retain their old disabled/H.264 behavior.
    unknown = set(configured) - (set(DEFAULT_OUTPUTS) | {"publish_h264"})
    if unknown:
        raise RuntimeError(
            f"outputs in {params_path} contains unsupported fields: "
            f"{sorted(unknown)}"
        )
    settings = {
        **DEFAULT_OUTPUTS,
        **{
            field: value for field, value in configured.items()
            if field != "publish_h264"
        },
    }
    if "publish_h264" in configured:
        legacy_value = configured["publish_h264"]
        if type(legacy_value) is not bool:
            raise RuntimeError(
                f"outputs.publish_h264 in {params_path} must be true or false"
            )
        if "camera_stream_codec" in configured:
            raise RuntimeError(
                f"outputs in {params_path} must not combine legacy "
                "publish_h264 with camera_stream_codec"
            )
        settings["camera_stream_codec"] = (
            "h264" if legacy_value else "disabled"
        )
    for field in (
        "publish_raw_nv12", "publish_undistorted_nv12",
        "publish_depth_raw", "publish_h264_undistorted",
        "publish_only_with_subscribers",
    ):
        if type(settings[field]) is not bool:
            raise RuntimeError(
                f"outputs.{field} in {params_path} must be true or false"
            )
    codec = settings["camera_stream_codec"]
    if not isinstance(codec, str) or codec.lower() not in CAMERA_STREAM_CODECS:
        raise RuntimeError(
            f"outputs.camera_stream_codec in {params_path} must be one of "
            f"{sorted(CAMERA_STREAM_CODECS)}"
        )
    settings["camera_stream_codec"] = codec.lower()
    for field in ("h264_bitrate", "h264_gop"):
        value = settings[field]
        if type(value) is not int or value <= 0 or value > 0xFFFFFFFF:
            raise RuntimeError(
                f"outputs.{field} in {params_path} must be a positive "
                "uint32 integer"
            )
    quality = settings["mjpeg_quality"]
    if type(quality) is not int or quality < 1 or quality > 100:
        raise RuntimeError(
            f"outputs.mjpeg_quality in {params_path} must be an integer "
            "from 1 through 100"
        )
    return settings


def _load_camera_profiles(parameters, params_path):
    """Load named, device-independent camera profiles from YAML files."""
    definitions = parameters.get("camera_profiles", {})
    if definitions is None:
        definitions = {}
    if not isinstance(definitions, dict):
        raise RuntimeError(
            f"camera_profiles in {params_path} must be a mapping"
        )

    profiles = {}
    params_dir = os.path.dirname(os.path.abspath(params_path))
    for name, configured_path in definitions.items():
        if (
            not isinstance(name, str)
            or not name.strip()
            or name != name.strip()
        ):
            raise RuntimeError(
                f"camera profile names in {params_path} must be non-empty "
                "strings"
            )
        if not isinstance(configured_path, str) or not configured_path.strip():
            raise RuntimeError(
                f"camera_profiles.{name} in {params_path} must be a file path"
            )

        profile_path = os.path.expanduser(configured_path.strip())
        if not os.path.isabs(profile_path):
            profile_path = os.path.join(params_dir, profile_path)
        try:
            with open(profile_path, "r", encoding="utf-8") as stream:
                document = yaml.safe_load(stream) or {}
        except (OSError, yaml.YAMLError) as exc:
            raise RuntimeError(
                f"failed to read camera profile {name!r} from "
                f"{profile_path}: {exc}"
            ) from exc

        if (
            not isinstance(document, dict)
            or set(document) != {"camera_profile"}
        ):
            raise RuntimeError(
                f"camera profile {name!r} in {profile_path} must contain only "
                "the camera_profile mapping"
            )
        profile = document["camera_profile"]
        if not isinstance(profile, dict):
            raise RuntimeError(
                f"camera_profile in {profile_path} must be a mapping"
            )
        if "source" in profile:
            raise RuntimeError(
                f"camera profile {name!r} in {profile_path} must not set "
                "source; configure it in the slot"
            )
        depth = profile.get("depth")
        if isinstance(depth, dict) and "source" in depth:
            raise RuntimeError(
                f"camera profile {name!r} in {profile_path} must not set "
                "depth.source; configure it in the slot"
            )
        unknown_fields = set(profile) - CAMERA_PROFILE_FIELDS
        if unknown_fields:
            raise RuntimeError(
                f"camera profile {name!r} in {profile_path} has unknown "
                f"keys: {sorted(unknown_fields)}"
            )
        profiles[name] = profile
    return profiles


def _normalize_camera_source(value, params_path, parameter_name):
    """Normalize one CSI/V4L2 source; ``none`` disables its slot."""
    if not isinstance(value, str):
        raise RuntimeError(
            f"{parameter_name} in {params_path} must be a csi://N, "
            "/dev/videoN, /dev/gmslcamN, or none"
        )
    source = value.strip()
    if source.lower() == "none":
        return None
    csi_match = CSI_URI_PATTERN.fullmatch(source.lower())
    if csi_match:
        return f"csi://{int(csi_match.group(1))}"
    device = source[7:] if source[:7].lower() == "v4l2://" else source
    if (V4L2_DEVICE_PATTERN.fullmatch(device)
            and not any(p in {".", ".."} for p in device.split("/"))):
        return f"v4l2://{device}"
    raise RuntimeError(
        f"unsupported {parameter_name}={value!r} in {params_path}; expected "
        "csi://N, a canonical /dev/... path (optionally v4l2://), or none"
    )


def _validate_v4l2_devices(sources):
    """Runtime-only validation; logical paths are retained for every reopen."""
    seen = {}
    for label, path in sources:
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        except OSError as exc:
            raise RuntimeError(f"{label}: cannot open {path}: {exc}") from exc
        try:
            info = os.fstat(fd)
            if not stat.S_ISCHR(info.st_mode):
                raise RuntimeError(f"{label}: {path} is not a character device")
            if info.st_rdev in seen:
                raise RuntimeError(
                    f"device identity conflict: {label} ({path}) and "
                    f"{seen[info.st_rdev]} refer to the same device"
                )
            seen[info.st_rdev] = f"{label} ({path})"
            cap = bytearray(104)
            fcntl.ioctl(fd, 0x80685600, cap)  # VIDIOC_QUERYCAP
            caps, device_caps = struct.unpack_from("=II", cap, 84)
            caps = device_caps if caps & 0x80000000 else caps
            if not (caps & (1 | 0x1000)) or not (caps & 0x04000000):
                raise RuntimeError(f"{label}: {path} is not a streaming video capture device (metadata excluded)")
        except OSError as exc:
            raise RuntimeError(f"{label}: V4L2 validation failed for {path}: {exc}") from exc
        finally:
            os.close(fd)


def _wait_for_v4l2_devices(configs, timeout_s=15.0):
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or not 0 <= timeout_s <= 120:
        raise RuntimeError("camera.device_wait_timeout_s must be between 0 and 120")
    sources = []
    for key, config in configs.items():
        source = config["source_uri"]
        if source and source.startswith("v4l2://"):
            sources.append((key + ".source", source[7:]))
            if config["depth"]["enabled"]:
                sources.append((key + ".depth", config["depth"]["source_uri"][7:]))
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            _validate_v4l2_devices(sources)
            return
        except RuntimeError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(min(0.2, max(0, deadline - time.monotonic())))


def _load_per_camera_configs(parameters, params_path):
    """Validate camera.<slot> settings and return normalized values."""
    profiles = _load_camera_profiles(parameters, params_path)
    camera = parameters.get("camera")
    if not isinstance(camera, dict):
        raise RuntimeError(f"camera in {params_path} must be a mapping")
    expected = {key for key, _ in CAMERA_SLOTS}
    missing = expected - set(camera)
    unknown = set(camera) - expected - AUXILIARY_CAMERA_FIELDS
    if missing:
        raise RuntimeError(
            f"camera in {params_path} is missing slots: {sorted(missing)}"
        )
    if unknown:
        raise RuntimeError(
            f"camera in {params_path} has unknown keys: {sorted(unknown)}"
        )
    head_depth = camera.get("head_depth", False)
    if type(head_depth) is not bool:
        raise RuntimeError(
            f"camera.head_depth in {params_path} must be true or false"
        )
    shared_argus_pipeline = camera.get("shared_argus_pipeline", False)
    if type(shared_argus_pipeline) is not bool:
        raise RuntimeError(
            f"camera.shared_argus_pipeline in {params_path} must be true "
            "or false"
        )

    mosaic = parameters.get("mosaic", {})
    if not isinstance(mosaic, dict):
        raise RuntimeError(f"mosaic in {params_path} must be a mapping")
    mosaic_fps = mosaic.get("fps", 30)
    if type(mosaic_fps) is not int or mosaic_fps <= 0:
        raise RuntimeError(
            f"mosaic.fps in {params_path} must be a positive integer"
        )
    mosaic_show_timestamp = mosaic.get("show_timestamp", True)
    if type(mosaic_show_timestamp) is not bool:
        raise RuntimeError(
            f"mosaic.show_timestamp in {params_path} must be true or false"
        )

    configs = {}
    used_sources = set()
    for key, _ in CAMERA_SLOTS:
        section = camera[key]
        prefix = f"camera.{key}"
        if not isinstance(section, dict):
            raise RuntimeError(f"{prefix} in {params_path} must be a mapping")

        profile_name = section.get("profile")
        depth_source = section.get("depth_source")
        if profile_name is not None:
            if not isinstance(profile_name, str) or not profile_name.strip():
                raise RuntimeError(
                    f"{prefix}.profile in {params_path} must be a non-empty "
                    "string"
                )
            profile_name = profile_name.strip()
            if profile_name not in profiles:
                raise RuntimeError(
                    f"{prefix}.profile in {params_path} references unknown "
                    f"profile {profile_name!r}; available profiles: "
                    f"{sorted(profiles)}"
                )
            overrides = {
                field: value for field, value in section.items()
                if field not in {"profile", "depth_source"}
            }
            section = _deep_merge(profiles[profile_name], overrides)
        elif "depth_source" in section:
            section = {
                field: copy.deepcopy(value)
                for field, value in section.items()
                if field != "depth_source"
            }

        # depth_source describes physical wiring, while depth.enabled belongs
        # to the selected profile.  A stale depth_source is intentionally
        # ignored when switching the slot to a profile without depth support.
        depth = section.get("depth")
        if (
            depth_source is not None
            and isinstance(depth, dict)
            and depth.get("enabled", False) is True
        ):
            if "source" in depth and depth["source"] != depth_source:
                raise RuntimeError(
                    f"{prefix} in {params_path} sets conflicting depth_source "
                    "and depth.source values"
                )
            depth["source"] = depth_source

        source = _normalize_camera_source(
            section.get("source"), params_path, f"{prefix}.source"
        )
        if source is None:
            configs[key] = {
                "model": None,
                "source_uri": None,
                "input_width": 0,
                "input_height": 0,
                "h264_output_width": 0,
                "h264_output_height": 0,
                "fps": 0,
                "flip_method": 0,
                "fit_mode": "stretch",
                "argus_ae_antibanding": 0,
                "argus_wb_mode": 1,
                "argus_ae_lock": False,
                "argus_ae_lock_delay_s": 5.0,
                "argus_awb_lock": False,
                "argus_awb_lock_delay_s": 5.0,
                "v4l2_backend": "gstreamer",
                "v4l2_io_mode": "auto",
                "v4l2_request_format": "",
                "v4l2_decode_format": "",
                "depth": {"enabled": False},
                "calibration_enabled": False,
                "calibration": dict(DEFAULT_CALIBRATION),
            }
            continue
        if source in used_sources:
            raise RuntimeError(
                f"{prefix}.source in {params_path} duplicates {source}"
            )
        used_sources.add(source)

        model = section.get("model")
        if (
            not isinstance(model, str)
            or model.lower() not in PER_CAMERA_MODELS
        ):
            raise RuntimeError(
                f"{prefix}.model in {params_path} must be one of "
                f"{sorted(PER_CAMERA_MODELS)}"
            )
        model = model.lower()

        is_csi = source.startswith("csi://")
        if model in CSI_MODELS and not is_csi:
            raise RuntimeError(
                f"{prefix}.model={model} requires a csi:// source"
            )
        if model in V4L2_MODELS and is_csi:
            raise RuntimeError(
                f"{prefix}.model={model} requires a V4L2 source"
            )

        dimensions = {}
        dimension_defaults = {
            "input_width": None,
            "input_height": None,
            # Backward-compatible inline/profile configurations keep their
            # native resolution unless an H.264 output size is specified.
            "h264_output_width": section.get("input_width"),
            "h264_output_height": section.get("input_height"),
        }
        for field, default in dimension_defaults.items():
            value = section.get(field, default)
            if type(value) is not int or value <= 0 or value % 2:
                raise RuntimeError(
                    f"{prefix}.{field} in {params_path} must be a positive "
                    "even integer"
                )
            dimensions[field] = value

        fps = section.get("fps")
        if type(fps) is not int or fps <= 0:
            raise RuntimeError(
                f"{prefix}.fps in {params_path} must be a positive integer"
            )

        flip = section.get("flip_method", False)
        if type(flip) is not bool:
            raise RuntimeError(
                f"{prefix}.flip_method in {params_path} must be a boolean"
            )
        fit_mode = section.get("fit_mode", "stretch")
        if not isinstance(fit_mode, str) or fit_mode.lower() not in FIT_MODES:
            raise RuntimeError(
                f"{prefix}.fit_mode in {params_path} must be one of "
                f"{sorted(FIT_MODES)}"
            )
        fit_mode = fit_mode.lower()

        csi = section.get("csi", {}) or {}
        if not isinstance(csi, dict):
            raise RuntimeError(
                f"{prefix}.csi in {params_path} must be a mapping"
            )
        if not is_csi and csi:
            raise RuntimeError(
                f"{prefix}.csi in {params_path} is only valid for CSI sources"
            )
        csi_fields = {
            "ae_antibanding", "wb_mode", "ae_lock", "ae_lock_delay_s",
            "awb_lock", "awb_lock_delay_s",
        }
        unknown_csi_fields = set(csi) - csi_fields
        if unknown_csi_fields:
            raise RuntimeError(
                f"{prefix}.csi in {params_path} has unknown keys: "
                f"{sorted(unknown_csi_fields)}"
            )
        antibanding = csi.get("ae_antibanding", 0)
        if (
            type(antibanding) is not int
            or antibanding not in ARGUS_AE_ANTIBANDING_MODES
        ):
            raise RuntimeError(
                f"{prefix}.csi.ae_antibanding in {params_path} must be "
                "0=off, 1=auto, 2=50Hz, or 3=60Hz"
            )
        wb_mode = csi.get("wb_mode", 1)
        if type(wb_mode) is not int or wb_mode not in ARGUS_WB_MODES:
            raise RuntimeError(
                f"{prefix}.csi.wb_mode in {params_path} must be an integer "
                "from 0 through 9"
            )
        ae_lock = csi.get("ae_lock", False)
        if type(ae_lock) is not bool:
            raise RuntimeError(
                f"{prefix}.csi.ae_lock in {params_path} must be true or false"
            )
        ae_lock_delay = csi.get("ae_lock_delay_s", 5.0)
        if type(ae_lock_delay) not in (int, float) or ae_lock_delay < 0:
            raise RuntimeError(
                f"{prefix}.csi.ae_lock_delay_s in {params_path} must be "
                "a non-negative number"
            )
        awb_lock = csi.get("awb_lock", False)
        if type(awb_lock) is not bool:
            raise RuntimeError(
                f"{prefix}.csi.awb_lock in {params_path} must be true or false"
            )
        awb_lock_delay = csi.get("awb_lock_delay_s", 5.0)
        if type(awb_lock_delay) not in (int, float) or awb_lock_delay < 0:
            raise RuntimeError(
                f"{prefix}.csi.awb_lock_delay_s in {params_path} must be "
                "a non-negative number"
            )

        v4l2 = section.get("v4l2", {}) or {}
        if not isinstance(v4l2, dict):
            raise RuntimeError(
                f"{prefix}.v4l2 in {params_path} must be a mapping"
            )
        if is_csi and v4l2:
            raise RuntimeError(
                f"{prefix}.v4l2 in {params_path} is only valid for V4L2 "
                "sources"
            )
        default_backend = "direct" if model == "d405" else "gstreamer"
        backend = v4l2.get("backend", default_backend)
        if not isinstance(backend, str) or backend.lower() not in (
            "direct", "gstreamer"
        ):
            raise RuntimeError(
                f"{prefix}.v4l2.backend in {params_path} must be direct or "
                "gstreamer"
            )
        backend = backend.lower()
        if model == "d405" and backend != "direct":
            raise RuntimeError(f"{prefix}.model=d405 requires backend=direct")
        io_mode = v4l2.get("io_mode", "auto")
        if (
            not isinstance(io_mode, str)
            or io_mode.lower() not in V4L2_IO_MODES
        ):
            raise RuntimeError(
                f"{prefix}.v4l2.io_mode in {params_path} must be one of "
                f"{sorted(V4L2_IO_MODES)}"
            )
        io_mode = io_mode.lower()
        formats = {}
        format_defaults = {
            "request_format": "UYVY" if model == "d405" else "",
            "decode_format": "YUYV" if model == "d405" else "",
        }
        for field, default in format_defaults.items():
            value = v4l2.get(field, default)
            if not isinstance(value, str) or (
                value and value.upper() not in PACKED_FORMATS
            ):
                raise RuntimeError(
                    f"{prefix}.v4l2.{field} in {params_path} must be one of "
                    f"{sorted(PACKED_FORMATS)}"
                )
            formats[field] = value.upper()
        if backend == "direct" and not all(formats.values()):
            raise RuntimeError(
                f"{prefix}.v4l2 direct backend requires request_format and "
                "decode_format"
            )

        depth = section.get("depth", {}) or {}
        if not isinstance(depth, dict):
            raise RuntimeError(
                f"{prefix}.depth in {params_path} must be a mapping"
            )
        depth_fields = {
            "enabled", "source", "request_format", "publish_raw",
            "png_level",
        }
        unknown_depth_fields = set(depth) - depth_fields
        if unknown_depth_fields:
            raise RuntimeError(
                f"{prefix}.depth in {params_path} has unknown keys: "
                f"{sorted(unknown_depth_fields)}; compressed depth is "
                "published automatically when depth.enabled=true"
            )
        depth_enabled = depth.get("enabled", False)
        if type(depth_enabled) is not bool:
            raise RuntimeError(
                f"{prefix}.depth.enabled in {params_path} must be a boolean"
            )
        depth_settings = {"enabled": depth_enabled}
        if depth_enabled:
            if model != "d405" or backend != "direct":
                raise RuntimeError(
                    f"{prefix}.depth in {params_path} requires a direct D405"
                )
            depth_source = _normalize_camera_source(
                depth.get("source"), params_path, f"{prefix}.depth.source"
            )
            if not depth_source or not depth_source.startswith("v4l2://"):
                raise RuntimeError(
                    f"{prefix}.depth.source in {params_path} must be a V4L2 "
                    "device"
                )
            if depth_source in used_sources:
                raise RuntimeError(
                    f"{prefix}.depth.source in {params_path} duplicates "
                    f"{depth_source}"
                )
            used_sources.add(depth_source)
            request_format = depth.get("request_format", "UYVY")
            if not isinstance(request_format, str) or (
                request_format.upper() not in PACKED_FORMATS
            ):
                raise RuntimeError(
                    f"{prefix}.depth.request_format in {params_path} must be "
                    f"one of {sorted(PACKED_FORMATS)}"
                )
            publish_raw = depth.get("publish_raw", True)
            if type(publish_raw) is not bool:
                raise RuntimeError(
                    f"{prefix}.depth.publish_raw in {params_path} must be a "
                    "boolean"
                )
            png_level = depth.get("png_level", 1)
            if type(png_level) is not int or not 0 <= png_level <= 9:
                raise RuntimeError(
                    f"{prefix}.depth.png_level in {params_path} must be "
                    "an integer in the range 0..9"
                )
            depth_settings.update({
                "source_uri": depth_source,
                "request_format": request_format.upper(),
                "publish_raw": publish_raw,
                "png_level": png_level,
            })

        calibration = section.get("calibration", {}) or {}
        if not isinstance(calibration, dict):
            raise RuntimeError(
                f"{prefix}.calibration in {params_path} must be a mapping"
            )
        calibration_enabled = calibration.get("enabled", False)
        if type(calibration_enabled) is not bool:
            raise RuntimeError(
                f"{prefix}.calibration.enabled in {params_path} must be a "
                "boolean"
            )
        calibration_values = dict(DEFAULT_CALIBRATION)
        if calibration_enabled:
            missing_fields = [
                field for field in CALIBRATION_FIELDS
                if field not in calibration
            ]
            if missing_fields:
                raise RuntimeError(
                    f"{prefix}.calibration in {params_path} is missing: "
                    f"{missing_fields}"
                )
        for field in CALIBRATION_FIELDS:
            if field not in calibration:
                continue
            value = calibration[field]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise RuntimeError(
                    f"{prefix}.calibration.{field} in {params_path} must be "
                    "numeric"
                )
            calibration_values[field] = float(value)

        configs[key] = {
            "model": model,
            "source_uri": source,
            **dimensions,
            "fps": fps,
            "flip_method": 2 if flip else 0,
            "fit_mode": fit_mode,
            "argus_ae_antibanding": antibanding,
            "argus_wb_mode": wb_mode,
            "argus_ae_lock": ae_lock,
            "argus_ae_lock_delay_s": float(ae_lock_delay),
            "argus_awb_lock": awb_lock,
            "argus_awb_lock_delay_s": float(awb_lock_delay),
            "v4l2_backend": backend,
            "v4l2_io_mode": io_mode,
            "v4l2_request_format": formats["request_format"],
            "v4l2_decode_format": formats["decode_format"],
            "depth": depth_settings,
            "calibration_enabled": calibration_enabled,
            "calibration": calibration_values,
        }
    if not used_sources:
        raise RuntimeError(
            f"camera in {params_path} disables all slots; at least one source "
            "must not be none"
        )
    master_slot=mosaic.get("master_slot",0)
    if type(master_slot) is not int or not 0<=master_slot<4:
        raise RuntimeError("mosaic.master_slot must be an integer in 0..3")
    if configs[CAMERA_SLOTS[master_slot][0]]["source_uri"] is None:
        raise RuntimeError("mosaic.master_slot must select an enabled camera")
    policy=mosaic.get("sync_policy","latest")
    if policy not in ("latest","nearest"):
        raise RuntimeError("mosaic.sync_policy must be latest or nearest")
    depth=mosaic.get("sync_queue_size",2)
    if type(depth) is not int or depth not in (2,3):
        raise RuntimeError("mosaic.sync_queue_size must be 2 or 3")
    wait=mosaic.get("sync_wait_ms",0.0)
    master_fps=configs[CAMERA_SLOTS[master_slot][0]]["fps"]
    if type(wait) not in (int,float) or not math.isfinite(wait) or not 0<=wait<=500/master_fps:
        raise RuntimeError("mosaic.sync_wait_ms must be finite and within half a master frame period")
    return configs, mosaic_fps


def _make_per_camera_container(
    parameters, params_path, generation=0, recovery_state=None
):
    configs, mosaic_fps = _load_per_camera_configs(parameters, params_path)
    sync_settings=parameters.get("mosaic",{})
    sync_policy=sync_settings.get("sync_policy","latest")
    sync_depth=sync_settings.get("sync_queue_size",2)
    capture_pool_size=4+2*sync_depth if sync_policy=="nearest" else 4
    mosaic_show_timestamp = parameters.get("mosaic", {}).get(
        "show_timestamp", True
    )
    recovery = _load_recovery_settings(parameters, params_path)
    diagnostics = _load_diagnostics_settings(parameters, params_path)
    outputs = _load_output_settings(parameters, params_path)
    if recovery_state is None:
        recovery_state = {
            "container_failures": [],
            "argus_restarts": [],
        }
    ordered_keys = sorted(
        (
            key for key, _ in CAMERA_SLOTS
            if configs[key]["source_uri"] is not None
        ),
        key=lambda key: not configs[key]["source_uri"].startswith("csi://"),
    )
    init_order = {key: order for order, key in enumerate(ordered_keys)}
    init_count = len(ordered_keys)
    nodes = []
    contain_mask = 0
    shared_argus = parameters["camera"].get(
        "shared_argus_pipeline", False
    )
    active_configs = [
        (idx, key, config)
        for idx, (key, _) in enumerate(CAMERA_SLOTS)
        for config in [configs[key]]
        if config["source_uri"] is not None
    ]
    group_csi_capture = parameters["camera"].get("group_csi_capture", True)
    if type(group_csi_capture) is not bool:
        raise RuntimeError("camera.group_csi_capture must be a boolean")
    grouped_csi = _group_csi_capture(active_configs, shared_argus, group_csi_capture)
    if shared_argus and any(
        not config["source_uri"].startswith("csi://")
        for _, _, config in active_configs
    ):
        raise RuntimeError(
            "camera.shared_argus_pipeline=true only supports CSI sources"
        )
    for idx, (key, name) in enumerate(CAMERA_SLOTS):
        config = configs[key]
        source_uri = config["source_uri"]
        if source_uri is None:
            continue
        source_kind = "csi" if source_uri.startswith("csi://") else "v4l2"
        if config["fit_mode"] == "contain":
            contain_mask |= 1 << idx
        component_parameters = {
            "external_nvmm_input": grouped_csi,
            "source_uri": source_uri,
            "v4l2_backend": config["v4l2_backend"],
            "v4l2_io_mode": config["v4l2_io_mode"],
            "init_delay_s": STAGGER[idx],
            "init_order": init_order[key],
            "init_count": init_count,
            "topic_name": f"/camera/{name}/image_nv12",
            "publish_raw_nv12": outputs["publish_raw_nv12"],
            "h264_topic_name": f"/camera/{name}/image_h264",
            "mjpeg_topic_name": f"/camera/{name}/image_raw/compressed",
            # Retain the component's v0.1.5 master switch for direct users.
            "publish_h264": outputs["camera_stream_codec"] != "disabled",
            "camera_stream_codec": outputs["camera_stream_codec"],
            "publish_only_with_subscribers": outputs[
                "publish_only_with_subscribers"
            ],
            "mjpeg_quality": outputs["mjpeg_quality"],
            "h264_bitrate": outputs["h264_bitrate"],
            "h264_gop": outputs["h264_gop"],
            "h264_output_width": config["h264_output_width"],
            "h264_output_height": config["h264_output_height"],
            "frame_id": f"{source_kind}_{name}",
            "width": config["input_width"],
            "height": config["input_height"],
            "fps": config["fps"],
            "flip_method": config["flip_method"],
            "channel_slot": idx,
            "capture_buffer_pool_size": capture_pool_size,
            "recovery.max_attempts": recovery["max_attempts"],
            "recovery.operation_timeout_s": recovery["operation_timeout_s"],
            "recovery.low_fps_ratio": recovery["low_fps_ratio"],
            "recovery.low_fps_window_s": recovery["low_fps_window_s"],
            "recovery.exit_container_on_failure": recovery[
                "exit_container_on_failure"
            ],
            "diagnostics.capture_fps_log_interval_s": diagnostics[
                "capture_fps_log_interval_s"
            ],
        }
        if source_kind == "csi":
            component_parameters["argus_ae_antibanding"] = config[
                "argus_ae_antibanding"
            ]
            component_parameters["argus_wb_mode"] = config[
                "argus_wb_mode"
            ]
            component_parameters["argus_ae_lock"] = config[
                "argus_ae_lock"
            ]
            component_parameters["argus_ae_lock_delay_s"] = config[
                "argus_ae_lock_delay_s"
            ]
            component_parameters["argus_awb_lock"] = config[
                "argus_awb_lock"
            ]
            component_parameters["argus_awb_lock_delay_s"] = config[
                "argus_awb_lock_delay_s"
            ]
        else:
            component_parameters.update({
                "v4l2_request_format": config["v4l2_request_format"],
                "v4l2_decode_format": config["v4l2_decode_format"],
            })
        depth = config["depth"]
        if depth["enabled"]:
            component_parameters.update({
                "depth_source_uri": depth["source_uri"],
                "depth_request_format": depth["request_format"],
                "depth_topic_name": f"/camera/{name}/depth/image_raw",
                "depth_frame_id": f"v4l2_{name}_depth",
                "publish_depth_raw": (
                    outputs["publish_depth_raw"] and depth["publish_raw"]
                ),
                "depth_png_level": depth["png_level"],
            })
        if not shared_argus:
            nodes.append(ComposableNode(
                package="gmsl_quadcam",
                plugin="gmsl_quadcam::CameraComponent",
                name=f"{source_kind}_{name}",
                parameters=[component_parameters],
                extra_arguments=[{"use_intra_process_comms": True}],
            ))

    if shared_argus or grouped_csi:
        nodes.append(ComposableNode(
            package="gmsl_quadcam",
            plugin="gmsl_quadcam::SharedArgusCameraComponent",
            name="shared_argus_camera",
            parameters=[{
                "independent_outputs": grouped_csi,
                "capture_buffer_pool_size": capture_pool_size,
                "sensor_ids": [
                    int(config["source_uri"].split("//", 1)[1])
                    for _, _, config in active_configs
                ],
                "channel_slots": [
                    idx for idx, _, _ in active_configs
                ],
                "widths": [
                    config["input_width"]
                    for _, _, config in active_configs
                ],
                "heights": [
                    config["input_height"]
                    for _, _, config in active_configs
                ],
                "fps": [
                    config["fps"] for _, _, config in active_configs
                ],
                "flip_methods": [
                    config["flip_method"]
                    for _, _, config in active_configs
                ],
                "ae_antibanding": [
                    config["argus_ae_antibanding"]
                    for _, _, config in active_configs
                ],
                "wb_modes": [
                    config["argus_wb_mode"]
                    for _, _, config in active_configs
                ],
                "ae_locks": [
                    int(config["argus_ae_lock"]) if grouped_csi else 0
                    for _, _, config in active_configs
                ],
                "awb_locks": [
                    int(config["argus_awb_lock"]) if grouped_csi else 0
                    for _, _, config in active_configs
                ],
                "ae_lock_delays_s": [
                    float(config["argus_ae_lock_delay_s"])
                    for _, _, config in active_configs
                ],
                "awb_lock_delays_s": [
                    float(config["argus_awb_lock_delay_s"])
                    for _, _, config in active_configs
                ],
            }],
            extra_arguments=[{"use_intra_process_comms": True}],
        ))

    generated = {
        "mosaic.fps": mosaic_fps,
        "mosaic.master_slot": parameters.get("mosaic",{}).get("master_slot",0),
        "mosaic.sync_policy": sync_policy,
        "mosaic.sync_queue_size": sync_depth,
        "mosaic.sync_wait_ms": float(sync_settings.get("sync_wait_ms",0.0)),
        "mosaic.contain_mask": contain_mask,
        "mosaic.show_timestamp": mosaic_show_timestamp,
        "outputs.publish_undistorted_nv12": outputs[
            "publish_undistorted_nv12"
        ],
        "outputs.publish_h264_undistorted": outputs[
            "publish_h264_undistorted"
        ],
        "outputs.h264_bitrate": outputs["h264_bitrate"],
        "outputs.h264_gop": outputs["h264_gop"],
        "calibration.undistort_enabled": [
            1 if configs[key]["calibration_enabled"] else 0
            for key, _ in CAMERA_SLOTS
        ],
        "camera.input_widths": [
            configs[key]["input_width"] for key, _ in CAMERA_SLOTS
        ],
        "camera.input_heights": [
            configs[key]["input_height"] for key, _ in CAMERA_SLOTS
        ],
        "camera.input_fps": [configs[key]["fps"] for key,_ in CAMERA_SLOTS],
    }
    for field in CALIBRATION_FIELDS:
        generated[f"calibration.{field}_values"] = [
            configs[key]["calibration"][field]
            for key, _ in CAMERA_SLOTS
        ]
    nodes.append(ComposableNode(
        package="gmsl_quadcam",
        plugin="QuadCsiQuickviewNode",
        name="quad_csi_quickview",
        parameters=[params_path, {
            f"camera.sources.{key}": configs[key]["source_uri"] or "none"
            for key, _ in CAMERA_SLOTS
        }, generated],
        extra_arguments=[{"use_intra_process_comms": True}],
    ))

    has_csi = any(
        config["source_uri"] is not None
        and config["source_uri"].startswith("csi://")
        for config in configs.values()
    )

    def restart_container(context):
        if context.is_shutdown:
            return []
        return _make_per_camera_container(
            _load_ros_parameters(params_path),
            params_path,
            generation + 1,
            recovery_state,
        )

    def handle_container_exit(context):
        if context.is_shutdown:
            return []

        now = time.monotonic()
        _prune_recovery_window(
            recovery_state, now, recovery["container_restart_window_s"]
        )
        recovery_state["container_failures"].append(now)
        failure_count = len(recovery_state["container_failures"])
        max_restarts = recovery["container_max_restarts"]

        if failure_count > max_restarts:
            reason = (
                "camera recovery circuit breaker opened: "
                f"container failed {failure_count} times within "
                f"{recovery['container_restart_window_s']:.1f}s; "
                f"maximum rebuilds={max_restarts}. Launch is shutting down "
                "instead of starting another recovery container"
            )
            return [
                LogInfo(msg=reason),
                EmitEvent(event=Shutdown(reason=reason)),
            ]

        argus_message = None
        argus_due = (
            has_csi
            and recovery["argus_restart_enabled"]
            and failure_count >= recovery[
                "argus_restart_after_container_failures"
            ]
            and len(recovery_state["argus_restarts"])
            < recovery["argus_restart_max_attempts"]
        )
        if argus_due:
            recovery_state["argus_restarts"].append(now)
            success, detail = _run_argus_restart(
                recovery["argus_restart_command"],
                recovery["argus_restart_timeout_s"],
            )
            if success:
                argus_message = (
                    "Argus recovery command succeeded before container "
                    f"rebuild: {detail}"
                )
            else:
                argus_message = (
                    "Argus recovery command failed; configure the documented "
                    f"NOPASSWD sudo rule. Detail: {detail}"
                )

        exponent = max(0, failure_count - 1)
        restart_delay_s = min(
            recovery["container_restart_delay_s"]
            * recovery["container_backoff_multiplier"] ** exponent,
            recovery["container_max_restart_delay_s"],
        )
        if argus_due:
            restart_delay_s = max(
                restart_delay_s, recovery["argus_restart_settle_s"]
            )
        actions = []
        if argus_message:
            actions.append(LogInfo(msg=argus_message))
        actions.extend([
            LogInfo(msg=(
                "camera container exited; bounded rebuild "
                f"{failure_count}/{max_restarts} after "
                f"{restart_delay_s:.1f}s"
            )),
            TimerAction(
                period=restart_delay_s,
                actions=[OpaqueFunction(function=restart_container)],
            ),
        ])
        return actions

    container_name = "gmsl_pipeline_container" if generation == 0 else (
        f"gmsl_pipeline_container_recovery_{generation}"
    )
    return _make_supervised_container(
        nodes,
        handle_container_exit,
        container_name,
    )


def _make_supervised_container(nodes, exit_callback, container_name):
    """Create a container governed by the bounded recovery supervisor."""
    return [ComposableNodeContainer(
        name=container_name,
        namespace="",
        package="rclcpp_components",
        executable="component_container_mt",
        composable_node_descriptions=nodes,
        output="screen",
        on_exit=[OpaqueFunction(function=exit_callback)],
    )]


def _make_container(
    context, params_file, override_params_file, rgbd_config_file
):
    # Launch arguments such as params_file:=~/ros_ws/... reach Python with a
    # literal '~' because it is not at the beginning of the shell word.
    params_path = _resolve_params_path(params_file.perform(context))
    override_path = _resolve_params_path(
        override_params_file.perform(context)
    )
    parameters = _load_merged_parameters(params_path, override_path)
    configs, _ = _load_per_camera_configs(parameters, params_path)
    _wait_for_v4l2_devices(configs, parameters["camera"].get("device_wait_timeout_s", 15.0))
    actions = _make_per_camera_container(parameters, params_path)
    if parameters["camera"].get("head_depth", False):
        package_share = get_package_share_directory("gmsl_quadcam")
        rgbd_launch = os.path.join(
            package_share, "launch", "rgbd_cameras.launch.py"
        )
        rgbd_config_path = _resolve_params_path(
            rgbd_config_file.perform(context)
        )
        actions.extend([
            LogInfo(msg=(
                "camera.head_depth=true; starting D435 from "
                f"{rgbd_config_path}"
            )),
            IncludeLaunchDescription(
                PythonLaunchDescriptionSource(rgbd_launch),
                launch_arguments={
                    "config_file": rgbd_config_path,
                }.items(),
            ),
        ])
    else:
        actions.append(LogInfo(
            msg="camera.head_depth=false; D435 is disabled"
        ))
    return actions


def generate_launch_description():
    params_file = LaunchConfiguration("params_file")
    override_params_file = LaunchConfiguration("override_params_file")
    rgbd_config_file = LaunchConfiguration("rgbd_config_file")
    signal_host = LaunchConfiguration("signal_host")
    signal_port = LaunchConfiguration("signal_port")

    package_share = get_package_share_directory("gmsl_quadcam")
    default_params = os.path.join(package_share, "config",
                                  "quad_quickview.yaml")

    signal_server = Node(
        package="gmsl_quadcam",
        executable="webrtc_signal_server.py",
        name="webrtc_signal_server",
        output="screen",
        parameters=[{"host": signal_host, "port": signal_port}],
        # Apex exports PYTHONNOUSERSITE=1.  On source-workspace deployments
        # that hides the compatible websockets wheel installed for this user
        # and exposes Ubuntu's Python-3.10-incompatible websockets 9.1.
        # Limit the override to the signaling process; packaged deployments
        # still prefer their private runtime through PYTHONPATH.
        additional_env={"PYTHONNOUSERSITE": ""},
    )

    return LaunchDescription([
        # rmw_fastrtps defaults to synchronous publication.  Large fragmented
        # H.264 samples can then make a slow cross-host reader block the
        # camera process.  Async publication keeps network I/O off publisher
        # threads; the mosaic publisher also uses an application-side
        # latest-frame queue so stale video cannot grow without bound.
        SetEnvironmentVariable(
            "RMW_FASTRTPS_PUBLICATION_MODE", "ASYNCHRONOUS"
        ),
        DeclareLaunchArgument("params_file", default_value=default_params),
        DeclareLaunchArgument(
            "override_params_file",
            default_value="",
            description=(
                "Optional customer YAML merged after the factory camera "
                "configuration"
            ),
        ),
        DeclareLaunchArgument(
            "rgbd_config_file",
            default_value=os.path.join(
                package_share, "config", "rgbd_cameras.yaml"
            ),
            description=(
                "D435 configuration used when camera.head_depth is true"
            ),
        ),
        DeclareLaunchArgument("signal_host", default_value="0.0.0.0"),
        DeclareLaunchArgument("signal_port", default_value="8554"),
        OpaqueFunction(
            function=_make_container,
            args=[params_file, override_params_file, rgbd_config_file],
        ),
        signal_server,
    ])
