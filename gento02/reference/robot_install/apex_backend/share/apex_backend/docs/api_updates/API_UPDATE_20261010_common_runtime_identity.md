# Common Runtime version identity interface

Document version: 1.0
Date: 2026-10-10 (Asia/Shanghai)
Applicable software: remediated Humble Common Runtime builder based on
Apex_backend 6f900979 and Apex_Deploy d835fac8, not yet committed/frozen.
Applicable Runtime example: version 1.0.3, ABI humble-r2, arm64, Ubuntu 22.04,
ROS 2 Humble. Manifest schema remains 3 with an additive `runtime_version` field.
Base document: [API.md](../API.md).

## Change and availability

Implemented in source: propagate wrapper version to the Docker build, embed
version in the existing Apex image label namespace, image environment and
runtime manifest, and fail closed on missing/mismatched identities before
reporting build/export success. This change does not add an HTTP endpoint.
Formal build, installation and remote freeze are pending USER action; older
images are not retroactively upgraded by this source change.

Runtime ABI keeps its existing label/environment/manifest representation.
`org.opencontainers.image.version=22.04` remains the base Ubuntu label and
must not be interpreted as Apex Runtime version. Docker tags and tar names
are artifact locations, not authoritative embedded version identities.

## Compatibility and migration

Existing schema-3 consumers can ignore the additive version field. Common
image identity verification now requires version and ABI in labels and image
environment, plus manifest agreement in the builder's container smoke.
Old unversioned images fail this new delivery gate; build a new Runtime from
reviewed/frozen source rather than retagging an old image. Existing HTTP
installers/API behavior is unchanged; retrofitting all old installer gates
or Camera/Jazzy image contracts is unsupported in this update.
The version is independent of Apex application version (for example 1.1.7.1)
and Tool version. No exact application/Runtime version equality is introduced.

Direct Humble/base builder calls must now supply nonempty
APEX_RUNTIME_VERSION. The formal wrapper requires its positional version,
strips one optional leading `v`, and forwards that normalized value even if
the caller has a conflicting APEX_RUNTIME_VERSION environment value.
Allowed syntax: `[A-Za-z0-9][A-Za-z0-9_.+-]*`. The Dockerfiles have no default
Runtime version; direct builds without a version fail.

## Authentication, transport and timing

This is local CLI/file/Docker metadata, with no HTTP authentication, headers,
query/path parameters, status codes or request body. Docker inspect/run/load
requires ordinary local Docker daemon authorization. Reading the in-container
file requires ordinary filesystem permissions. Content type is application/json
for inspect/config/manifest; Docker save uses an archive, not an HTTP response.
All operations are synchronous. Builds wait for dependency installation and
smoke completion; no new timeout/reconnect/retry behavior is introduced.
Validation failure must be resolved before a successful artifact is declared.

## Interface: Runtime build

Method/path: CLI `packaging/build_runtime_image.sh <runtime-version>`.
Purpose: build/export dependency-only Humble Common Runtime.
Headers/path/query: not applicable. Request schema: one required version
argument and existing ABI/image/output/SDK environment settings.

```bash
APEX_RUNTIME_ABI=humble-r2 \
APEX_RUNTIME_IMAGE=local-common:validation \
APEX_RUNTIME_IMAGE_TAR_OUT=/tmp/common-validation.tar \
APEX_GENTO_SDK_DEB=/path/gento-sdk_4.7.1_arm64_ubuntu22.04.deb \
  ./packaging/build_runtime_image.sh 1.0.3
```

Success: process exit 0, image/tar generated and verified. Existing output
includes artifact path/size/SHA256/image/ABI; identity verifier prints:
`Runtime identity PASS: version=1.0.3 abi=humble-r2`.
Error: exit 2 for missing/invalid requested version, for example
`ERROR: invalid or empty Runtime version`. Delegated builder error:
`ERROR: APEX_RUNTIME_VERSION is required and must be a valid Runtime version`.
Docker/dependency/container-smoke errors propagate as nonzero process status;
no formal success may be inferred from a partial tar/image left by failure.

## Interface: in-image Runtime manifest

Method/path: FILE READ `/etc/apex-runtime-manifest.json` inside the image.
Purpose: inspect the embedded Runtime identity without trusting caller env.
Request/schema/example: no body; read the file via an entrypoint override.

```bash
docker run --rm --network=none --entrypoint=cat local-common:validation \
  /etc/apex-runtime-manifest.json
```

Success: exit 0; JSON object. Version and ABI are required nonempty strings
on newly remediated Humble Common images. Other existing schema-3 fields:

```json
{
  "schema_version": 3,
  "runtime_role": "base",
  "runtime_version": "1.0.3",
  "runtime_abi": "humble-r2",
  "module_api_abi": 1,
  "ros_distro": "humble",
  "supported_platforms": ["orin", "thor"],
  "architecture": "arm64",
  "python_version": "3.10",
  "gento_sdk_built_with": "4.7.1",
  "gento_sdk_abi": "4.7",
  "gento_sdk_compatible": ">=4.7.0,<4.8.0"
}
```

Error: ordinary file/Docker nonzero status, for example a missing file yields
`cat: /etc/apex-runtime-manifest.json: No such file or directory`.
No JSON error body, HTTP status or asynchronous completion is defined.
Runtime environment can be overridden at container creation, so manifest
and image labels remain the authoritative checks alongside image Config.Env.

## Interface: image inspection and offline archive verification

Method/path: CLI `docker image inspect <image>` and
`docker/verify_runtime_identity.py --version <version> --abi <abi>`.
The verifier reads inspect JSON on stdin, or a single-image Docker-save archive
when `--archive <path>` is supplied. Request headers/body: not applicable;
required arguments are expected version and ABI; optional archive is a local
path. It compares embedded labels and Config.Env, ignoring tag/filename.

```bash
docker image inspect local-common:validation | \
  python3 docker/verify_runtime_identity.py --version 1.0.3 --abi humble-r2
python3 docker/verify_runtime_identity.py --archive /tmp/common-validation.tar \
  --version 1.0.3 --abi humble-r2
```

Expected inspect Config fragment:

```json
{
  "Labels": {
    "com.kernelmind.apex.runtime": "true",
    "com.kernelmind.apex.runtime-version": "1.0.3",
    "com.kernelmind.apex.runtime-abi": "humble-r2"
  },
  "Env": ["APEX_RUNTIME_VERSION=1.0.3", "APEX_RUNTIME_ABI=humble-r2"]
}
```

Success: exit 0 and `Runtime identity PASS: version=1.0.3 abi=humble-r2`.
Identity, parse or archive error: exit 2 with text, for example
`ERROR: Runtime identity rejected: com.kernelmind.apex.runtime-version=None, expected '1.0.3'`.
Multi-image archives are rejected (`expected exactly one Runtime image in archive`).
The normal builder verifies inspect before container smoke and the saved archive
after export. Archive validation covers persisted image config; save/load/run
verification additionally checks the actual manifest after Docker load.

## Verification notes

Focused tests cover forwarding despite caller/tag disagreement, missing/empty
input, future versions, both Humble/rebase Dockerfiles, ABI/version disagreement,
and archives whose misleading filename/tag cannot override embedded identity.
Task evidence records actual validation-only build/save/load/inspect/container
checks and Common/Tool overlay regression results. Source/test PASS does not
imply a formal build, installed delivery or remote-frozen checkpoint.
