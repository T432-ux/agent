# Gento native Camera integration owned by Core

Date: 2026-10-15. Source change for Gento Humble and the independent
`kernelmind-gmsl-camera` 1.3.0 ARM64 package. No device acceptance claimed.

For this product, this update supersedes the package-ownership requirement in
`API_UPDATE_20261009_camera_service_ownership.md`. Camera implementation stays
outside Core. Core now installs the native Camera service, module manifest and
configuration launcher. Pro and Tool runtime selection are unchanged.

The existing `POST /api/v1/modules/camera/start` and other module endpoints remain
unchanged. Host control dispatches through the generic manifest executor to
`apex-camera.service`, running as the Core deployment UID/GID. The launcher reads
the active Core configuration environment. The Core helper `apex_camera_config.py`
deep-merges the independent Camera factory YAML and generated `camera.yaml`,
resolves factory profile paths to absolute paths, and atomically writes
`/run/apex-camera/camera-merged.yaml` (mode 0600). The service owns the mode-0700
runtime directory. The launcher calls `/usr/bin/gmsl-quadcam-launch` with
`params_file` pointing to this complete file. Missing
active configuration fails with exit 78 instead of using factory-only defaults.
The package wrapper loads its own overlay and private Python dependencies last.

Module YAML accepts an optional `required_paths` list of absolute paths, checked
on the execution host. Missing paths yield `state=not_installed` and
`detail.missing_paths`. Start/restart fail without executing the runtime; stop
remains available, and health remains unknown. Other manifest contracts are
unchanged. Camera package removal/install is detected on subsequent requests.

Core adds a narrowly scoped, visudo-validated sudoers rule for the Camera factory
CSI recovery command: the deployment UID may restart only
`nvargus-daemon.service`. Service logs use journald and ROS logs use
`/var/log/apex/ros/camera`. Existing recording ownership uses the deployment user;
available `video`, `render`, and `apex-recording` groups are supplementary groups.
For the Core-marked native adapter, storage preparation uses the deployment
user's primary GID and default ACLs, with no separate camera account required.
The existing storage oneshot initializes setgid on install and configuration
Apply; ownership and symlink checks remain enforced. Other deployments retain
the existing shared-camera group contract. Gento Core declares sudo and acl host
dependencies.

Installation does not start or enable Camera. Existing custom service, registry
or sudoers files are preserved. Core removes only its marked adapter files on
uninstall. Camera 1.3.0 and Common Runtime 1.0.3 require no rebuild for this change;
the Core Deb must be rebuilt. Hardware image/stream/recording and graceful-stop
acceptance remain pending on ARM.

Upgrade correction: an untracked legacy native service with the exact old Core
template and a missing `/etc/apex/apex-launch-camera.sh` is an orphan, not a
custom integration. Core backs it up under `/var/backups/apex-camera-migration.*`
before installing the adapter. Additional directives, a surviving launcher or
dpkg ownership preserve the existing integration. This correction follows a
confirmed installed ARM case where keeping the orphan left Camera unregistered.

Camera 1.3.0 correction: its launch reads `override_params_file` during sensor
parsing but passes the original factory file to the recording component and
reloads it during recovery. Passing a complete `params_file` makes all three
consumers use the same effective configuration without modifying Camera payload.
On vision, restarting only Camera and querying the live ROS parameter confirmed
`recorder.directory=/home/nvidia/gento_apex_package/recorded_bags`, matching the
latest externally applied revision 4. Backend remained healthy; Robot and Teleop
were not restarted by this correction. Image and recording-content acceptance
remain pending.

Core source separation (2026-10-16): the parent Gento repository no longer
tracks the GMSL Camera implementation submodule. Legacy configuration import
also drops its Camera source-tree fallback. Installed-package discovery remains
available; native launch continues to merge the independent Camera Deb's factory
settings on the host. The service, manifest and required-path checks remain owned
by Core.
