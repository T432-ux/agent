# Core-owned SDK 4.7.1 and SDK-free Common Runtime 1.0.4

Document version: 1.0. Date: 2026-10-17.
Applies: Core 1.1.7.2; Common Runtime 1.0.4 / Humble / Ubuntu22 / arm64;
Gento SDK 4.7.1 ABI4.7; marvin_msgs unchanged by this ownership migration.
Base contract: [Backend API](../API.md). Core build/packaging CLI paths below
refer to the integrating Apex_Deploy repository, not a standalone Backend checkout.

## Implemented contract and migration

The SDK runtime library is owned by each Core release, at
`/opt/kernelmind/apex/releases/1.1.7.2/sdk/lib/libGentoSDK.so`, with
`sdk/sdk-manifest.json`. It is mounted read-only at `/opt/kernelmind/apex/sdk`
inside Common service containers. The Core build validates SDK headers, actual
AArch64 library version and ABI, then stages only that library and metadata.
Headers/development sources and unverified collision resources are not shipped.
No SDK is installed to a host global library directory. No 696 fallback or
syntax-repaired collision resource is supported. sdk_interference_enable remains
false; physical Interference validation is NOT_RUN.

Runtime1.0.4 contains no Gento SDK library, headers, version executable or model
payload. Its metadata declares `gento_sdk_owner=core`, `gento_sdk_payload=absent`.
Existing SDK version/ABI compatibility fields identify the consumer build baseline;
they no longer mean a bundled SDK. General ROS/Python/native dependencies remain.
Runtime ABI stays humble-r2: general dependencies and module ABI1 are unchanged;
Tool2.0.0 accepts revision2 only. Ownership is a separate mandatory pairing gate.
This is not an SDK version/ABI upgrade and does not create metadata schema5.

Verified/release-target pairing: Core1.1.7.2 + Runtime1.0.4. Rollback must restore
Core1.1.7.1 + Runtime1.0.3 together, then restore both new components. New builders
require SDK ownership=core and reject bundled-SDK archives. Runtime1.0.4 rejects a
Core lacking release-owned SDK metadata/files. Old frozen Runtime1.0.3 predates the
ownership gate; manually combining new Core with it is unsupported. Do not infer
compatibility from a shared ABI string or change only a symlink for rollback.
Old releases/images and1016 deliveries remain retained.

## CLI endpoints

Authentication: existing local build permissions / deployment sudo / Docker
access. No new network authentication scheme. Content types: CLI arguments/env,
JSON manifests, Docker save tar, Debian ar package. HTTP headers and path/query
parameters do not apply. Existing REST/WS schemas and robot ROS commands remain.

### Build Common Runtime

Method/path: execute `packaging/build_runtime_image.sh <runtime-version>`.
Purpose: use existing dependency/identity builder with no SDK staging for Humble base.
Request: version positional argument; existing APEX_OUTPUT_DIR, APEX_RUNTIME_IMAGE,
APEX_RUNTIME_IMAGE_TAR_OUT, APEX_RUNTIME_ABI, ROS/platform and build-network env
options retain their meanings. Example:

```sh
APEX_OUTPUT_DIR=/path/output ./packaging/build_runtime_image.sh 1.0.4
```

Success: exit0, actual docker image/tag, saved tar, byte count and SHA256 printed.
Example output keys: artifact, size_bytes, sha256, image, runtime_abi=humble-r2.
Failure: nonzero exit with ERROR diagnostic for missing dependencies, bad identity,
SDK content in any ordered image layer, SDK-containing dependency rebase or failed
smoke. No automatic retry. Rebase may use only an already SDK-free dependency base;
removing SDK files in an upper layer of an old SDK-containing image is insufficient.

### Build Core

Method/path: execute `packaging/build_apex_deb.sh 1.1.7.2`.
Request: existing runtime tar and approved SHA, build SDK prefix and workspace.
Example (paths must refer to actual approved inputs):

```sh
GENTO_SDK_ROOT=/path/sdk-build-prefix APEX_WORKSPACE_DIR=/path/workspace \
APEX_RUNTIME_VERSION=1.0.4 APEX_RUNTIME_IMAGE_TAR=/path/runtime.tar \
APEX_RUNTIME_IMAGE_TAR_SHA256=<approved-sha256> \
./packaging/build_apex_deb.sh 1.1.7.2
```

Success: exit0 and formal Core Deb path/hash; SDK payload is release-owned alongside
install and runtime-image metadata. Request SDK prefix contains build headers and
lib; production payload includes only lib and sdk-manifest.json.
SDK manifest schema1: version=4.7.1, abi=4.7, owner=core,
collision_models=unverified_not_shipped, library=lib/libGentoSDK.so,
sha256=actual library digest. Runtime delivery metadata remains schema4; release
metadata remains schema3, adding gento_sdk_owner=core/gento_sdk_payload=present.
Errors: existing preflight failures plus ownership pairing mismatch, missing SDK,
wrong actual version/ABI, checksum mismatch or unexpected SDK resource. Nonzero
exit; no fallback to host SDK or unverified models.

### Verify archive and Core payload

Method/path: execute `packaging/verify_core_runtime.py` with existing required
--archive/--sha256/--image/--version/--abi/--ros/--platform/--sdk-version/--sdk-abi;
new optional `--sdk-owner core|runtime`. Core builders pass `--sdk-owner core`.
Optional --payload/--deb/--metadata retain their existing meaning.
Example:

```sh
python3 packaging/verify_core_runtime.py --archive runtime.tar --sha256 <sha256> \
 --image teleoperation-apex-runtime:1.0.4 --version 1.0.4 --abi humble-r2 \
 --ros humble --platform orin --sdk-version 4.7.1 --sdk-abi 4.7 --sdk-owner core
```

Success: exit0, JSON identity including gento_sdk_owner=core,
gento_sdk_payload=absent; config digest, ordered RootFS/content and approved archive
SHA remain hard gates. Core payload validation additionally requires the SDK
manifest/library and verifies its checksum/version/ABI/resource status. Failure:
exit2 `ERROR: ...`, including Runtime SDK ownership pairing mismatch. OCI envelope
regeneration remains acceptable when config and ordered RootFS content match;
no shell-byte equality gate is reintroduced.

### Container startup and install/rollback

Method/path: execute existing runtime-entrypoint command / install_stack.sh install
through standard package maintainer scripts. No new public URL. Inputs are existing
mounted release/runtime manifests and command argv. Each Common service gains a
read-only bind of the selected release's sdk directory with create_host_path=false.

Success: startup validates private SDK checksum/version/symbols, then sources the
normal ROS/Core/Tool overlays and puts only the selected private SDK first in
LD_LIBRARY_PATH. GENTO_SDK_ROOT and APEX_GENTO_SDK_DIR identify the fixed container
mount. A safe example command is `python3 -c 'import ctypes;
print(ctypes.CDLL("libGentoSDK.so").FX_L1_System_GetSDKVersion())'` inside a properly
mounted, network-isolated test container. No controller Link or control command is
part of this check. Existing Tool overlay retains its own distinct SDK ownership.

Errors: missing manifest/install exits78; incompatible SDK/release metadata raises
an initialization diagnostic and a nonzero process exit before the requested
process starts. Missing SDK bind fails Compose/container creation or startup.
No fallback to /usr/local, another Core release or a development SDK. A failed
startup must be corrected before retry/recreate; no unbounded reconnect loop.
All initialization is synchronous. Existing module lifecycle and health timeouts
remain; these SDK checks do not add a robot connection timeout.

Upgrade preinst preserves private SDK with the previous release and snapshots
apex-stack.env with Runtime identity. Postinst rollback restores both old release
and paired Runtime state. Same-version snapshots remain unique. Actual formal
package install/rollback validation is a separate Phase G gate; a library probe
alone is not an installed-product PASS.

## Verification scope

Checks include real SDK staging/version/symbols, hash/symlink/unexpected-model
refusal, true Docker-layer SDK absence, archive/config/RootFS/ABI regressions,
private dynamic loading with /proc/self/maps under UID1000, missing SDK refusal,
frozen Tool2.0.0 overlay, paired Runtime compatibility, and real maintainer snapshot/
rollback logic in isolated filesystems. Formal build/install evidence and device
results must be reported separately, never inferred from these engineering tests.
No physical Robot/Teleop/Replay/VLA/Tool or Interference validation is performed.
