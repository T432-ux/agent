# Camera runtime and control API contract

Document version1.2; date2026-10-16. Applies to Camera1.0.0 candidate and Core
APIv1 with config schema3. The existing upstream baseline is Apex_backend
`docs/API.md` at16dede3effac63122a7717c85fc9628c5bd043e8; this Camera-owned document
covers optional executor semantics only. No Core route, request, response,
authentication or WS frame is changed. Host-native remains default.

See the self-contained [2026-10-15 update](api_updates/API_UPDATE_20261015_optional_camera_runtime.md)
for implemented source behavior, synchronous errors, readiness/finalize,
reconnection and explicitly unvalidated integration. Operational configuration,
mount boundaries and build commands are in
[Camera Runtime README](../packaging/runtime/README.md).

## Recorder metadata counter backport (engineering)

The Jazzy Camera Runtime dependency rosbag2_cpp 0.26.11 receives the upstream
per-file message counter fix; no Camera service or Core HTTP schema changes.
Existing r6 still has the defect and is not relabelled. See the separate
[metadata contract update](api_updates/API_UPDATE_20261015_recorder_metadata_counts.md)
for scope, exact schemas, finalize behavior and verification boundaries.

Optional Camera executor selection preserves every existing module field except `execution`; see [20261015 selection contract](api_updates/API_UPDATE_20261015_camera_executor_selection.md).

Clean Docker Camera stop preserves real unit status and all errors; see [20261015 clean-stop contract](api_updates/API_UPDATE_20261015_camera_clean_docker_stop.md).

Camera Host isolation is enforced at the systemd ExecStart boundary, after EnvironmentFile has been read, with `/usr/bin/env APEX_WS_SETUP=/dev/null`. The unchanged Camera launcher skips a second apex.env read when invoking the shared helper; generated runtime.env cannot override this setup selector. Required platform ROS/Camera setup errors still fail. See [EnvironmentFile override correction](api_updates/API_UPDATE_20261016_camera_host_environment_override.md). The older [isolation update](api_updates/API_UPDATE_20261015_camera_host_underlay_isolation.md) is historical: its unit Environment assignment alone was insufficient on N1100. r5/r7 Runtime inputs are unchanged; updated engineering Camera Debs and isolated systemd tests do not replace installed Host hardware retests.

## Health selection clarification (2026-10-16)

Executor selection changes only `execution`; it preserves the existing manifest
`health.command`, including the default host `camera-health` command. Docker
unit readiness separately uses `camera-docker-health` inside the container.
The earlier optional-runtime update's container-health description applies to
that readiness probe, not an automatic rewrite of the public health endpoint.
No runtime behavior or wire schema changes in this review. See the self-contained
[health clarification](api_updates/API_UPDATE_20261016_camera_health_selection_clarification.md).

## Camera active configuration contract (1016)

The Camera package prepares read-only traversal and generated-config ACLs at the
Host systemd boundary and in Docker preparation. The non-root launcher validates
the active runtime.env and Camera parameters before ROS setup/Argus startup,
then verifies the loaded revision, recording root and parameter path. Missing,
unreadable or inconsistent configured data is a real startup/health failure
(exit 78), never permission to launch factory recording defaults. Shared Core
configuration, frontend routes/frames, recording finalization and underlay
isolation are unchanged. See
[20261016 Camera active config](api_updates/API_UPDATE_20261016_camera_active_config.md).

N1100 Host Camera also consumes the approved private rosbag2_cpp backport under
`/opt/kernelmind/apex_camera/lib`, ahead of its Jazzy underlay. Host ROS and Core
are unchanged. This closes the same zero-cache per-file metadata-count defect
already fixed in the Camera Runtime; MCAP contents/finalize remain unchanged.

The merged active Camera YAML now reaches the QuadCsiQuickview component,
including recorder directory and limits, and remains selected during container
recovery. Previously only selected computed fields reached that component.
See [active component parameters](api_updates/API_UPDATE_20261016_camera_component_active_parameters.md).

Camera executor selection switches both the executor and Camera-owned health
command. Host-control health resolves the site config root as data when no unit
environment is inherited, checks readability as apex-camera, and keeps the
Camera ROS/overlay isolated. Camera HOME is its writable state directory after
shared config selection. See
[health boundary](api_updates/API_UPDATE_20261016_camera_health_executor_boundary.md).

Host-control rejected a direct switch to Camera's host UID. The Camera-owned read-only health oneshot delegates that fixed check
to PID1 as apex-camera; no Core sandbox setting is changed and no Camera
capture/Argus/physical module is started. See the health-boundary update.

The direct-UID-switch health implementation failed in the installed host-control
context (runuser EPERM). The current implementation delegates only the fixed
read-only check to Camera-owned apex-camera-health.service via PID1; see
[service identity](api_updates/API_UPDATE_20261016_camera_health_service_identity.md).
The previous update's namespace attribution is superseded: target PrivateUsers=no.


## Next-version recording group reuse (2026-10-16)

Camera account setup reuses an existing nonzero apex-recording GID, including a group initialized by Core first.
It does not renumber that group or create Core's deployment account. Camera's own system UID/primary group, locked password,
allowed memberships and minimal config/storage access remain unchanged. Fixed1016 source/artifacts and Runtime images are not replaced.
See [API_UPDATE_20261016_recording_group_reuse.md](api_updates/API_UPDATE_20261016_recording_group_reuse.md).

## Independent Camera Deb and Runtime revisions (1017)

Camera Deb1.0.1 can retain the frozen matching-platform Runtime1.0.0 using
`CAMERA_IMAGE` in the formal Deb builder. The package and build manifest record
the selected image; no retag or Runtime rebuild is implied. HTTP/WS contracts
are unchanged. See [1017 Runtime pairing](api_updates/API_UPDATE_20261017_camera_deb_runtime_pairing.md).
