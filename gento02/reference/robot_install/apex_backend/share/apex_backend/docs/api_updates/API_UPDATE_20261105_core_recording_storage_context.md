# Core recording storage context (2026-11-05)

Core is the single configuration owner of the system recording root,
`storage.bag_storage_root`. Camera receives the session video output directory
through the existing `VideoCapture.save_dir` request. Camera Docker must consume
the public recording root to prepare its mounts rather than maintain a second
user-selected root.

## Public context addition

For the formal Core Stack deployment, `/etc/apex/module-runtime.env` now links to
`/var/lib/apex/module-context/module-runtime.env` and also publishes:

```bash
export BAG_STORAGE_ROOT='/home/nvidia/my recordings'
```

This is an additive environment contract. The existing six ROS fields remain.
Assignments use shell quoting; consumers must parse quoted values correctly.
The file is atomically published with mode `0644`; it contains no API token or
private robot configuration. The Backend uses `APEX_PUBLIC_ROS_CONTEXT_FILE` to
select its publication destination. Only Backend mounts the dedicated public
directory writable. Installers prepare the public directory but retain the known
legacy link into private generated files until production health, configuration
finalization and release publication all succeed; earlier failures keep the old
link usable for rollback. Installation smoke candidates use an isolated temporary
public directory. The legacy native Core Backend compatibility
mode retains its previous link behavior. This does not restrict Camera's choice
of host or Docker executor.

Publication follows the selected `generated/current` runtime: saving a candidate
does not publish it; Apply activation publishes the new root for module recreation;
failed Apply restores the previous root before module recovery. Backend restart
remains deferred and acknowledges the transaction after startup readiness.
Thus publication can precede final `applied_revision` acknowledgement during Apply.

Existing schema-3 generated public files without the storage field are supplemented
from the same active revision's `runtime.env`, without reading the pending
`config.yaml` or changing old generated files. Missing active storage context
fails explicitly rather than publishing a candidate or fallback path.

## Module dependency declaration

The configuration provider manifest may declare
`"restart_on_context": ["deployment.ros.", "storage.bag_storage_root"]`.
Core now discovers dependencies for storage-root changes as well as ROS changes.
Only registered dependents are added; Camera is not hard-coded into storage changes.
Providers must preserve existing dependencies when adding the storage field.
Pending candidates also refresh declared dependents against their applied revision
when read, so a Camera registration added after the candidate was saved still
participates in apply-readiness and Apply.

This affects `affected_modules`, `pending_restart` and Apply readiness for a
storage-root change when a provider declares that dependency. Existing provider
readiness can block recording-active changes. The existing Apply flow prepares
storage and restarts active modules; stopped or absent modules are not started.
Apply failure restores the old public context before recovering prior active modules.

## Compatibility and Camera handoff

There is no new HTTP endpoint, request field, authentication rule, Core schema
version or ROS IDL. System configuration writes still use the existing validate,
PATCH, apply-readiness and Apply APIs. Existing `VideoCapture` request and response
fields are unchanged.

This change is applied to the paired Gento Backend baseline `df44ac1`. It does
not introduce Unified RobotProfile resource dependencies or change Gento's
existing configuration-ownership migration algorithm.

Camera must add the dependency declaration, consume `BAG_STORAGE_ROOT` at controlled
start/recreation, remove the independent default recording-path UI/fallback, and
require an explicit nonempty `save_dir` when starting recording. Empty paths on stop
remain supported. Missing recording storage must be reported without making preview
depend on the obsolete default recording directory. Mount preparation and actual
write-access checks remain Camera responsibilities.

These Camera changes are not implemented in this Core checkout. Upgrading Core
alone does not fix an older Camera executor's `recording_parent` checks. Acceptance
requires paired packages and real preview/recording verification.
