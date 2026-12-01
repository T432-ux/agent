# apex_tool

This native rewrite keeps `apex_tool` as a launch-only Python package because it
runs once and does not participate in the control loop. The high-rate DM, ZY,
and Wuji drivers are compiled nodes.

`apex_tool` owns Apex end-effector launch orchestration. It is packaged and
updated separately from `apex_backend`; the backend only starts and stops
`apex-tool.service`.

`APEX_TOOL_TYPE` selects the active tool. Install-time configuration is limited
to tools listed in `config/tools.json` with `env_configurable: true`.

## Runtime User

The Debian package configures `apex-tool.service` at install time with
`scripts/configure-apex-tool-service.sh`. The run user is selected in this
order: `APEX_RUN_USER`, non-root `SUDO_USER`, non-root `USER`, then the account
with UID 1000. The corresponding primary group is read from the system account
database. `WorkingDirectory` and all other service settings remain unchanged.

## Current Tool Types

- `dm`: DM gripper.
- `zy`: ZY gripper.
- `wuji`: Wuji dexterous hand connected directly by USB.
- `none`: keep `apex-tool.service` available without starting hardware nodes.

## Standard Gripper Interface

New gripper tools must expose the same ROS contract before they can be added to
`APEX_TOOL_TYPE` configuration.

Required package layout:

- A ROS 2 package installed into the Apex workspace.
- A launch file included by `apex_tool/launch/tool_<type>.launch.py`.
- A manifest entry in `apex_tool/config/tools.json`.

Required runtime behavior:

- The launch file must start without extra launch arguments.
- The driver must use ROS 2 parameters for device-specific details such as port,
  CAN bus, baud rate, ID, or calibration values.
- The driver must shut down cleanly on SIGINT from `apex-tool.service`.
- The driver must not write `/etc/apex/apex.env`; only the deb maintainer
  scripts own installation-time env updates.

Required gripper command/status interface:

- Commands are accepted on ROS topics or services documented by the driver.
- Command messages must include enough information to express open, close, stop,
  and position/width control.
- Status feedback must expose current position/width, motion state, and error
  state.
- Names must be stable and documented in the driver package README.

## Apex Topic Namespace

The native DM and ZY launch files start their drivers in the fixed `/tj`
namespace. The current standard interfaces are:

```text
/tj/control/gripperValueL
/tj/control/gripperValueR
/tj/info/gripper_feedback_L
/tj/info/gripper_feedback_R
/tj/info/gripper_feedback_L_err
/tj/info/gripper_feedback_R_err
/tj/control/reset_grippers
```

All future Apex Teleop publishers must use the same `/tj` interfaces. Do not
add a root-level `/control/gripperValueL/R` compatibility publisher to a system
that uses this Tool package, or duplicate commands can reach the grippers.

Until a common message/service package is introduced, a gripper can keep its
vendor-specific topics, but it must document an adapter plan to this standard
contract.

## Wuji Dexterous Hand

The Wuji launch scans USB devices with ID `0483:2000`, requires a unique USB
serial number, and starts one driver per detected hand. Each driver reads the
hardware handedness and exposes `/hand_left/*` or `/hand_right/*` interfaces.
One-hand and two-hand configurations are supported without storing serial
numbers in `apex.env`.

Runtime safety integration:

- `/tj/control/footkey` gates live commands. Disabling control holds the latest
  measured joint positions.
- `/tj/info/go_home_status` triggers a smooth hand Home trajectory once per new
  arm `motion_id`.
- After Home completes, live control stays blocked until a fresh footkey
  release-press edge is observed.
- Home targets and rates are configured in `config/wuji.yaml`.

The Tool deb depends on the vendor package `wujihandcpp >= 1.5.1` and installs a
USB permission rule limited to vendor/product `0483:2000`.

## Adding A Tool

1. Add the tool driver package.
2. Add `apex_tool/launch/tool_<type>.launch.py`.
3. Add an entry to `apex_tool/config/tools.json`.
4. Run the manifest tests:

```bash
pytest src/Apex_Deploy/tools/apex_tool/test/test_tool_manifest.py
```

Only tools that pass this test and have `env_configurable: true` are allowed to
be selected by the `gento-apex-tool` installer and written to
`APEX_TOOL_TYPE`.
