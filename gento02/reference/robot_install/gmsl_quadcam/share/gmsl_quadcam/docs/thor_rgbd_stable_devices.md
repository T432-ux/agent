# Thor D405 fixed color/depth devices

Baseline: devel `30f544dd083f47c14b6ccfda1ac9335e22b2dfc6` (2026-09-29).
This deployment uses two CSI SHW5G heads and two GMSL D405 wrists. Keep
`camera.shared_argus_pipeline: false`. No topics, capture formats, resolution,
frame rate, timestamps, depth compression, or robot-control services change.

## Identity and evidence

On 6.6.7.130 the video nodes all share `platform:tegra-capture-vi`; there is
no unique USB serial in their udev properties. The vendor rs-enum.sh numbers
color/depth links in discovery order. Neither videoN, sysfs index, nor the
vendor link's -0/-1 suffix is used as permanent identity here.

The helper reads QUERYCAP and ENUM_FMT without starting capture. For this
vendor d4xx driver, capture nodes with the same `vi-output, DS5 mux BUS-ADDR`
card resolve to a real I2C device whose `of_node` identifies the hardware port.
The dynamic BUS is only a lookup key, never stored in the rule. The full OF
path is stored. Driver `d4xx`, capture driver `tegra-video`, streaming/capture
capability, and exact enumerated format signature must all match.

| Logical stream | Current node (diagnostic only) | Fixed OF port suffix | ENUM_FMT signature |
|---|---|---|---|
| left/color | video4 | i2c@1/d4m0@24 | YUYV |
| left/depth | video2 | i2c@1/d4m0@24 | Z16 |
| right/color | video11 | i2c@1/d4m0@28 | YUYV |
| right/depth | video9 | i2c@1/d4m0@28 | Z16 |

Full OF root: `/bus@0/i2c@810c6d0000/tca9546@70/`.
The media graphs corroborate D4XX rgb/depth streams and those DS5 mux ports;
they also contain all four sensor pads on each mux instance. We do not
infer a stream from entity IDs, matching names alone, or video ordering.
The observed per-node ENUM_FMT contract differentiates rgb/depth here; a
changed/ambiguous format list is rejected, not guessed. Metadata has driver
tegra-embedded and no VIDEO_CAPTURE capability. IR/IMU have GREY/Y8I/etc.

ENUM_FMT is **not** the vendor capture request protocol: the working D405
profile's UYVY request and YUYV color decode settings remain unchanged.
Ordinary USB RealSense devices deliberately do not match these Thor rules.
This implementation binds physical ports, not camera serial numbers. Moving
cables to different ports requires rebinding. Left/right follow the user's
confirmed current mapping; perform an occlusion check before delivery.

## Inspect and preview

Run from the package source directory, as the camera service user:

```bash
python3 scripts/inspect_rgbd_devices.py
python3 scripts/inspect_rgbd_devices.py --json
bash scripts/install_rgbd_rules.sh --bindings config/udev/thor-6.6.7.130-bindings.json
```

The last command only previews rules and checks that each of four bindings
selects exactly one device. Use a site-specific JSON for another machine;
do not copy the port mapping blindly. Inventory retains all video nodes,
including unmatched/metadata nodes, formats, capabilities and properties.
Use `media-ctl -d /dev/mediaN -p` on every media device when qualifying a new
driver. No SDK or long-running scan is executed inside udev.

## Install on the verified host

Close other capture tools and stop only the camera service for deployment:

```bash
sudo systemctl stop apex-camera.service
sudo bash scripts/install_rgbd_rules.sh --bindings config/udev/thor-6.6.7.130-bindings.json --install
sudo install -m 0644 config/udev/apex-camera-rgbd.conf.example /etc/systemd/system/apex-camera.service.d/rgbd.conf
sudo systemctl daemon-reload
python3 /usr/local/libexec/apex-rgbd-udev.py --bindings /etc/apex/rgbd-bindings.json --check --wait 15
```

The installer validates generated rules with `udevadm verify`, backs up
existing dedicated files in `/etc/apex/rgbd-backups/`, installs the helper and
bindings, reloads rules, triggers **change only on the four selected video
nodes**, and verifies their links after settle. It preserves all vendor rules
and permissions. The short (two-second limit) IMPORT helper reads one node;
udev owns link creation/removal. There is no extra background polling service.
The ExecStartPre check validates all four identities and aliases together,
with a 15-second wait, before starting any capture. Missing or ambiguous
wrists fail explicitly rather than selecting a chassis camera.

Change only source/depth_source in each existing wrist mapping:

```yaml
wrist_left:
  profile: d405
  source: /dev/rgbd_cam/left/color
  depth_source: /dev/rgbd_cam/left/depth
  flip_method: true
  h264_output_width: 1280
  h264_output_height: 720
wrist_right:
  profile: d405
  source: /dev/rgbd_cam/right/color
  depth_source: /dev/rgbd_cam/right/depth
  flip_method: true
  h264_output_width: 1280
  h264_output_height: 720
```

Retain all other config keys. A partial customer file may be passed as
`override_params_file`, not as the full `params_file`. Relative camera_profiles
paths still refer to the base configuration. Optional
`camera.device_wait_timeout_s` defaults to 15 (allowed 0..120).

Build for the host ROS distro (Jazzy on this Thor). Inspect `systemctl cat
apex-camera.service` and the launch wrapper first: this site sources
`/home/user/gmsl_ws/install/setup.bash`. A home build does not update a service
which instead uses `/opt/kernelmind/apex/install`.

```bash
cd /home/user/gmsl_ws
source /opt/ros/jazzy/setup.bash
source install/marvin_msgs/share/marvin_msgs/local_setup.bash
colcon build --symlink-install --packages-select gmsl_quadcam
sudo systemctl start apex-camera.service
source /etc/apex/apex_ros_env.sh
source /home/user/gmsl_ws/install/setup.bash
ros2 topic list -t
```

Check data, not just topic names: both wrist H264 messages must decode, both
compressed depth messages must contain the compressedDepth header and a
nonempty 16UC1 PNG, and the existing WebRTC rooms must publish. Depth remains
`/camera/{left_wrist,right_wrist}/depth/image_raw/compressed` with format
`16UC1; compressedDepth png`. Raw depth retains its two existing enable flags.

## Recovery and remaining hardware acceptance

Launch waits for V4L2 devices and rejects duplicate underlying character
devices across all active color/depth sources. C++ reopens the **logical**
alias on every recovery and validates capabilities and process-wide identity
claims. realpath is used only for a diagnostic log. GStreamer receives a
quoted, strictly validated device path. `src/cpp/network/URI.cpp` is not in
the four-camera input path and is unchanged.

Native add/remove events update the links; this does not prove capture
hot-recovery or cold-start ordering. On the customer hardware additionally:
confirm physical left/right by occlusion, power-cycle with all cameras,
add/remove chassis cameras in different enumeration order, and test a missing
wrist. GMSL cable operations must follow the vendor's power-off requirements.
Do not claim those physical tests from simulated renumbering tests. In Docker,
host-created aliases **and changing target devices** must be visible and
allowed; mapping only the first resolved videoN is insufficient.

## Rollback

Stop apex-camera.service. Restore the source/config and dereferenced install
backup created before this deployment (see DEPLOYMENT_RESULT.md), or rebuild
the saved original source. Restore any pre-existing dedicated rule/helper/
bindings from the installer's backup. If none existed, remove only
`/etc/udev/rules.d/99-apex-rgbd.rules`,
`/etc/systemd/system/apex-camera.service.d/rgbd.conf`,
`/usr/local/libexec/apex-rgbd-udev.py`, `/etc/apex/rgbd-bindings.json`, and the
four symlinks under `/dev/rgbd_cam/{left,right}/{color,depth}` created here.
Run `sudo udevadm control --reload-rules` and `sudo systemctl daemon-reload`,
then start the restored camera service. Do not remove vendor rules/video nodes
or change robot-control services.
