from __future__ import annotations

import copy
import fcntl
import json
import os
import shutil
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import yaml

from apex_backend.config_legacy import import_legacy_config
from apex_backend.config_migrations import ConfigMigrationError, migrate_config
from apex_backend.config_models import (
    CURRENT_SCHEMA_VERSION,
    active_profile_path,
    canonical_stand_dimensions,
    cloned_defaults,
    normalize_gento_model,
    split_pro_robot_model,
    stand_geometry,
)
from apex_backend.config_renderer import render_runtime
from apex_backend.config_validation import ConfigValidationError, normalize_runtime_floats, validate_config


class ConfigManagerError(RuntimeError):
    status_code = 500
    code = "config_error"

    def __init__(self, message: str, details: Any = None):
        super().__init__(message)
        self.details = details


class ConfigConflictError(ConfigManagerError):
    status_code = 409
    code = "revision_conflict"


class ConfigRequestError(ConfigManagerError):
    status_code = 400
    code = "invalid_request"


class ConfigOwnerMovedError(ConfigManagerError):
    status_code = 422
    code = "config_owner_moved"


ROOT_PATCH_KEYS = {
    "deployment", "active_profile", "storage", "recording",
    "extensions",
}
MAX_CONFIG_BYTES = 2 * 1024 * 1024


def _derived_geometry(config: dict[str, Any]) -> dict[str, Any]:
    deployment = config["deployment"]
    if deployment["robot_platform"] != "pro":
        return {"stand": None}
    stand = deployment["stand"]
    return {
        "stand": stand_geometry(
            deployment["robot_model"],
            stand["shoulder_width_m"],
            stand["height_m"],
        )
    }


def _deep_merge(target: dict[str, Any], patch: dict[str, Any], defaults: dict[str, Any] | None = None) -> None:
    for key, value in patch.items():
        if value is None:
            if isinstance(defaults, dict) and key in defaults:
                target[key] = copy.deepcopy(defaults[key])
            else:
                raise ConfigRequestError(f"Cannot reset unknown field '{key}'")
        elif isinstance(value, dict) and isinstance(target.get(key), dict):
            child_defaults = defaults.get(key) if isinstance(defaults, dict) else None
            _deep_merge(target[key], value, child_defaults)
        else:
            target[key] = copy.deepcopy(value)


def _changed_paths(before: Any, after: Any, prefix: str = "") -> list[str]:
    if isinstance(before, dict) and isinstance(after, dict):
        paths: list[str] = []
        for key in sorted(set(before) | set(after)):
            path = f"{prefix}.{key}" if prefix else key
            if key not in before or key not in after:
                paths.append(path)
            else:
                paths.extend(_changed_paths(before[key], after[key], path))
        return paths
    return [] if before == after else [prefix]


def affected_modules(paths: list[str]) -> list[str]:
    result: set[str] = set()
    for path in paths:
        if path.startswith("profiles.pro."):
            if ".robot_control." in path:
                result.add("robot")
            elif ".teleop." in path or ".qp_control." in path:
                result.add("teleop")
        elif path.startswith("profiles.gento."):
            result.add("robot")
        elif path.startswith("storage."):
            result.update(("teleop", "backend"))
        elif path.startswith("recording.pro."):
            result.add("teleop")
        elif path.startswith("deployment.ros."):
            result.update(("robot", "teleop", "backend"))
        elif path in {"deployment.robot_platform", "deployment.robot_model"} or path.startswith("deployment.stand."):
            result.update(("robot", "teleop"))
        elif path == "deployment.teleop_mode":
            result.add("teleop")
        elif path == "deployment.compute_platform":
            result.update(("backend",))
        elif path.startswith("deployment."):
            result.add("backend")
    order = ("robot", "teleop", "tool", "backend")
    return [module for module in order if module in result]


class ConfigManager:
    def __init__(
        self,
        config_file: str | Path | None = None,
        legacy_env_file: str | Path | None = None,
    ) -> None:
        if config_file is None:
            configured = os.environ.get("APEX_CONFIG_FILE", "").strip()
            config_dir = os.environ.get("APEX_CONFIG_DIR", "").strip()
            config_file = configured or (
                Path(config_dir) / "config.yaml"
                if config_dir
                else Path.home() / ".tj_config/apex-core/config.yaml"
            )
        self.config_file = Path(config_file).expanduser()
        if self.config_file.is_symlink() and not self.config_file.exists():
            raise ConfigManagerError(f"Configuration symlink target is missing: {self.config_file}")
        self.config_file = self.config_file.resolve()
        self.root = self.config_file.parent
        self.generated = self.root / "generated"
        self.revisions = self.generated / "revisions"
        self.current_link = self.generated / "current"
        self.history_dir = self.root / "history"
        self.lock_file = self.root / "config.lock"
        self.state_file = self.root / "state.json"
        self.legacy_env_file = Path(legacy_env_file) if legacy_env_file else None
        self._thread_lock = threading.RLock()
        self.context_dependents = lambda paths: []

    def _affected_modules(self, paths: list[str]) -> list[str]:
        return list(dict.fromkeys([*affected_modules(paths), *self.context_dependents(paths)]))

    @contextmanager
    def _locked(self) -> Iterator[None]:
        self.root.mkdir(parents=True, exist_ok=True, mode=0o750)
        self.history_dir.mkdir(parents=True, exist_ok=True, mode=0o750)
        self.revisions.mkdir(parents=True, exist_ok=True, mode=0o750)
        with self._thread_lock, self.lock_file.open("a+", encoding="utf-8") as stream:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)

    @staticmethod
    def _fsync_directory(path: Path) -> None:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    def _atomic_text(self, path: Path, text: str, mode: int = 0o640) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, mode)
            os.replace(temporary, path)
            self._fsync_directory(path.parent)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def _write_yaml(self, path: Path, value: dict[str, Any]) -> None:
        self._atomic_text(path, yaml.safe_dump(value, sort_keys=False, allow_unicode=True))

    def _read_yaml(self, path: Path) -> dict[str, Any]:
        try:
            if path.stat().st_size > MAX_CONFIG_BYTES:
                raise ConfigManagerError(
                    f"Configuration exceeds {MAX_CONFIG_BYTES} byte limit"
                )
            value = yaml.safe_load(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise ConfigManagerError(f"Configuration file not found: {path}") from exc
        except (OSError, yaml.YAMLError) as exc:
            raise ConfigManagerError(f"Cannot read configuration {path}: {exc}") from exc
        if not isinstance(value, dict):
            raise ConfigManagerError("Configuration root must be an object")
        return value

    def _read_state(self) -> dict[str, Any]:
        try:
            value = json.loads(self.state_file.read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _write_state(self, state: dict[str, Any]) -> None:
        self._atomic_text(self.state_file, json.dumps(state, ensure_ascii=False, indent=2) + "\n")

    def _activate_revision(self, revision: int) -> None:
        relative_target = Path("revisions") / f"{revision:06d}"
        temporary = self.generated / f".current.{os.getpid()}.{threading.get_ident()}"
        try:
            temporary.symlink_to(relative_target)
            os.replace(temporary, self.current_link)
            self._fsync_directory(self.generated)
            self._publish_public_context()
        finally:
            if temporary.is_symlink():
                temporary.unlink()

    def _render(self, config: dict[str, Any]) -> None:
        revision = int(config["revision"])
        target = self.revisions / f"{revision:06d}"
        if target.exists():
            raise ConfigManagerError(f"Generated revision already exists: {revision}")
        try:
            render_runtime(config, target)
            for path in target.iterdir():
                os.chmod(path, 0o640)
            self._fsync_directory(target)
        except Exception:
            if target.exists():
                shutil.rmtree(target)
            raise

    def _initialize_unlocked(self) -> tuple[dict[str, Any], list[str]]:
        if self.config_file.exists():
            return self._load_unlocked()
        try:
            config, notes = import_legacy_config(self.legacy_env_file)
        except (OSError, ValueError) as exc:
            raise ConfigManagerError(str(exc)) from exc
        config["revision"] = 1
        validate_config(config)
        normalize_runtime_floats(config)
        self._render(config)
        self._write_yaml(self.config_file, config)
        self._activate_revision(1)
        self._write_state({"applied_revision": 1, "pending_modules": [], "migration_notes": notes})
        return config, notes

    def _load_unlocked(self) -> tuple[dict[str, Any], list[str]]:
        raw = self._read_yaml(self.config_file)
        try:
            config, notes = migrate_config(raw)
            validate_config(config)
            normalize_runtime_floats(config)
        except (ConfigMigrationError, ConfigValidationError, ValueError) as exc:
            details = getattr(exc, "errors", None)
            raise ConfigManagerError(str(exc), details=details) from exc
        if int(raw.get("schema_version", 0)) < CURRENT_SCHEMA_VERSION:
            return self._upgrade_module_ownership_unlocked(raw, config, notes)
        revision_dir = self.revisions / f"{int(config['revision']):06d}"
        if not revision_dir.exists():
            self._render(config)
        state = self._read_state()
        applied_revision = int(state.get("applied_revision", 0))
        unapplied_candidate = (
            state.get("candidate_revision") == config["revision"]
            and applied_revision != int(config["revision"])
        )
        if not self.current_link.is_symlink():
            runtime_revision = int(config["revision"])
            if (
                unapplied_candidate
                and applied_revision > 0
                and (self.revisions / f"{applied_revision:06d}").is_dir()
            ):
                runtime_revision = applied_revision
            self._activate_revision(runtime_revision)
        else:
            current_runtime = self.current_link.resolve().name
            expected_runtime = f"{int(config['revision']):06d}"
            if current_runtime != expected_runtime and not unapplied_candidate:
                # Recover legacy/incomplete state only when no pending
                # candidate explains why runtime intentionally remains old.
                self._activate_revision(int(config["revision"]))
        return config, notes

    def _publish_public_context(self) -> None:
        destination = os.environ.get("APEX_PUBLIC_ROS_CONTEXT_FILE", "").strip()
        if not destination:
            return
        source = self.current_link / "module-runtime.env"
        if not source.is_file():
            raise ConfigManagerError("Applied public module context is missing")
        path, content = Path(destination), source.read_text()
        if not any(line.startswith("export BAG_STORAGE_ROOT=") for line in content.splitlines()):
            # Older schema-3 revisions published only ROS context. Read the
            # active runtime, never the potentially unapplied config.yaml.
            runtime = self.current_link / "runtime.env"
            try:
                runtime_lines = runtime.read_text().splitlines()
            except OSError as exc:
                raise ConfigManagerError("Cannot read applied recording storage context") from exc
            storage = next((line for line in runtime_lines
                            if line.startswith("export BAG_STORAGE_ROOT=")), None)
            if storage is None:
                raise ConfigManagerError("Applied recording storage context is missing")
            content = content.rstrip("\n") + "\n" + storage + "\n"
        if not path.is_file() or path.read_text() != content:
            self._atomic_text(path, content, mode=0o644)
        else:
            path.chmod(0o644)

    def _upgrade_module_ownership_unlocked(
        self, raw: dict[str, Any], config: dict[str, Any], notes: list[str]
    ) -> tuple[dict[str, Any], list[str]]:
        # Preserve the real applied files before removing any module-owned data.
        raw_revision = int(raw.get("revision", 0))
        source_version = max(1, int(raw.get("schema_version", 0)))
        archive = self.root / f"migrations/core-config-v{source_version}" / f"{raw_revision:06d}"
        archive.mkdir(parents=True, exist_ok=True, mode=0o750)
        if not (archive / "complete.json").exists():
            for name in ("config.yaml", "state.json", "history", "generated"):
                source = self.root / name
                target = archive / name
                if source.is_dir():
                    shutil.copytree(source, target, dirs_exist_ok=True)
                elif source.exists():
                    shutil.copy2(source, target)
            self._atomic_text(archive / "complete.json", json.dumps({"source": str(self.root)}))
        state = self._read_state()
        applied_revision = int(state.get("applied_revision", 0))
        if applied_revision <= 0:
            runtime_name = self.current_link.resolve().name
            applied_revision = int(runtime_name) if runtime_name.isdecimal() else raw_revision
        if applied_revision != raw_revision:
            applied, _ = migrate_config(self._read_yaml(
                self.history_dir / f"config-{applied_revision:06d}.yaml"
            ))
            validate_config(applied)
            normalize_runtime_floats(applied)
        else:
            applied = copy.deepcopy(config)
        next_revision = raw_revision + 1
        applied["revision"] = next_revision
        if not (self.revisions / f"{next_revision:06d}").exists():
            self._render(applied)
        self._write_yaml(self.history_dir / f"config-{next_revision:06d}.yaml", applied)
        config["revision"] = next_revision
        paths = _changed_paths(applied, config)
        pending = self._affected_modules(paths)
        if paths:
            config["revision"] += 1
            if not (self.revisions / f"{config['revision']:06d}").exists():
                self._render(config)
        notes = [*notes, f"Module configuration archived at {archive}"]
        new_state = {"applied_revision": next_revision, "pending_modules": pending,
                     "migration_notes": notes}
        if paths:
            new_state["candidate_revision"] = config["revision"]
        self._write_state(new_state)
        self._write_yaml(self.config_file, config)
        self._activate_revision(next_revision)
        return config, notes

    def read(self) -> dict[str, Any]:
        with self._locked():
            config, migration_notes = self._initialize_unlocked()
            self._publish_public_context()
            state = self._read_state()
            applied_revision = int(state.get("applied_revision", config["revision"]))
            if applied_revision != config["revision"]:
                # A module may register a new public-context dependency after
                # this candidate was saved, for example during Camera upgrade.
                applied = self._read_yaml(self.history_dir / f"config-{applied_revision:06d}.yaml")
                dependents = self.context_dependents(_changed_paths(applied, config))
                pending = list(dict.fromkeys([*state.get("pending_modules", []), *dependents]))
                if pending != state.get("pending_modules", []):
                    state["pending_modules"] = pending
                    self._write_state(state)
            platform, model = active_profile_path(config)
            return {
                "schema_version": config["schema_version"],
                "revision": config["revision"],
                "applied_revision": state.get("applied_revision", config["revision"]),
                "active": {
                    "robot_platform": platform,
                    "robot_model": config["deployment"]["robot_model"],
                    "arm_model": model,
                },
                "config": config,
                "derived_geometry": _derived_geometry(config),
                "active_profile": copy.deepcopy(config["profiles"][platform][model]),
                "pending_restart": state.get("pending_modules", []),
                "migration_notes": migration_notes,
            }

    def _prepare_patch(
        self,
        patch: dict[str, Any],
        base_revision: int,
        expected_robot_model: str,
        schema_version: int | None,
        *,
        allow_compute_platform_change: bool = False,
    ) -> tuple[dict[str, Any], dict[str, Any], list[str], list[str]]:
        if not isinstance(patch, dict) or not patch:
            raise ConfigRequestError("patch must be a non-empty object")
        deployment = patch.get("deployment")
        if "camera" in patch or (isinstance(deployment, dict) and "wrist_camera" in deployment):
            raise ConfigOwnerMovedError(
                "Camera configuration is owned by the independent Camera package",
                {"config_url": "/api/v1/modules/camera/config"},
            )
        if "tools" in patch or (isinstance(deployment, dict) and "tool_type" in deployment):
            raise ConfigOwnerMovedError(
                "Tool configuration is owned by the independent Tool package",
                {"config_url": "/api/v1/modules/tool/config"},
            )
        unknown = sorted(set(patch) - ROOT_PATCH_KEYS)
        if unknown:
            raise ConfigRequestError(f"Unsupported patch fields: {', '.join(unknown)}")
        current, _ = self._initialize_unlocked()
        deployment_patch = patch.get("deployment", {})
        if "active_profile" in patch and isinstance(deployment_patch, dict) and (
            "robot_model" in deployment_patch or "robot_platform" in deployment_patch
        ):
            raise ConfigRequestError(
                "Change robot_platform/robot_model first, reload configuration, "
                "then edit active_profile in a separate revision"
            )
        if current["revision"] != base_revision:
            raise ConfigConflictError(
                f"Revision changed from {base_revision} to {current['revision']}; reload configuration",
                {"current_revision": current["revision"]},
            )
        current_model = current["deployment"]["robot_model"]
        if current["deployment"]["robot_platform"] == "gento":
            expected_robot_model = normalize_gento_model(expected_robot_model)
        if expected_robot_model != current_model:
            raise ConfigConflictError(
                f"Robot model changed from {expected_robot_model!r} to {current_model!r}",
                {"current_robot_model": current_model},
            )
        if schema_version is not None and schema_version != CURRENT_SCHEMA_VERSION:
            raise ConfigConflictError(
                f"Frontend schema v{schema_version} does not match backend schema v{CURRENT_SCHEMA_VERSION}",
                {"current_schema_version": CURRENT_SCHEMA_VERSION},
            )
        if (
            isinstance(deployment_patch, dict)
            and "compute_platform" in deployment_patch
            and deployment_patch["compute_platform"]
            != current["deployment"]["compute_platform"]
            and not allow_compute_platform_change
        ):
            # The installed DEB/runtime image fixes the compute platform.  The
            # JSON Schema readOnly marker is advisory for frontends, so enforce
            # it here as well for direct API clients.
            raise ConfigRequestError(
                "deployment.compute_platform is read-only for the installed package"
            )

        candidate = copy.deepcopy(current)
        defaults = cloned_defaults(current["storage"]["bag_storage_root"])
        direct_patch = {key: value for key, value in patch.items() if key != "active_profile"}
        _deep_merge(candidate, direct_patch, defaults)
        if (candidate["deployment"]["robot_platform"] == "gento"
                and isinstance(candidate["deployment"].get("robot_model"), str)):
            candidate["deployment"]["robot_model"] = normalize_gento_model(
                candidate["deployment"]["robot_model"]
            )
        if candidate["deployment"]["robot_platform"] == "pro":
            try:
                arm_model, base_model = split_pro_robot_model(
                    candidate["deployment"]["robot_model"]
                )
            except ValueError:
                # The validator below returns the field-oriented error.
                arm_model = base_model = ""
            canonical_stand = (
                canonical_stand_dimensions(arm_model, base_model)
                if arm_model and base_model else None
            )
            if canonical_stand is not None:
                if isinstance(deployment_patch, dict) and "stand" in deployment_patch:
                    raise ConfigRequestError(
                        "Stand dimensions are read-only for named stands; "
                        "select a *_user robot_model to edit them"
                    )
                candidate["deployment"]["stand"] = canonical_stand
            elif (
                isinstance(deployment_patch, dict)
                and "robot_model" in deployment_patch
                and deployment_patch["robot_model"] != current_model
                and "stand" not in deployment_patch
            ):
                raise ConfigRequestError(
                    "Switching to a user stand requires shoulder_width_m and "
                    "height_m in the same deployment patch"
                )
        if "active_profile" in patch:
            platform, model = active_profile_path(current)
            profile_defaults = defaults["profiles"][platform][model]
            _deep_merge(candidate["profiles"][platform][model], patch["active_profile"], profile_defaults)
        candidate["schema_version"] = CURRENT_SCHEMA_VERSION
        candidate["revision"] = current["revision"]
        try:
            validate_config(candidate)
            normalize_runtime_floats(candidate)
        except ConfigValidationError as exc:
            raise ConfigRequestError("Configuration validation failed", exc.errors) from exc
        paths = _changed_paths(current, candidate)
        modules = self._affected_modules(paths)
        return current, candidate, paths, modules

    def validate_patch(
        self,
        patch: dict[str, Any],
        base_revision: int,
        expected_robot_model: str,
        schema_version: int | None = None,
    ) -> dict[str, Any]:
        with self._locked():
            _, candidate, paths, modules = self._prepare_patch(
                patch, base_revision, expected_robot_model, schema_version
            )
            platform, model = active_profile_path(candidate)
            return {
                "valid": True,
                "normalized_patch": patch,
                "derived_geometry": _derived_geometry(candidate),
                "active_profile": candidate["profiles"][platform][model],
                "changed_paths": paths,
                "affected_modules": modules,
                "restart_required": [f"apex-{module}.service" for module in modules],
                "warnings": [],
            }

    def save_patch(
        self,
        patch: dict[str, Any],
        base_revision: int,
        expected_robot_model: str,
        schema_version: int | None = None,
        *,
        allow_compute_platform_change: bool = False,
    ) -> dict[str, Any]:
        with self._locked():
            current, candidate, paths, modules = self._prepare_patch(
                patch,
                base_revision,
                expected_robot_model,
                schema_version,
                allow_compute_platform_change=allow_compute_platform_change,
            )
            if not paths:
                state = self._read_state()
                return {
                    "revision": current["revision"],
                    "changed_paths": [],
                    "affected_modules": [],
                    "pending_restart": list(state.get("pending_modules", [])),
                }
            candidate["revision"] = current["revision"] + 1
            validate_config(candidate)
            self._write_yaml(self.history_dir / f"config-{current['revision']:06d}.yaml", current)
            self._render(candidate)
            state = self._read_state()
            pending = list(dict.fromkeys([*state.get("pending_modules", []), *modules]))
            state.update({"pending_modules": pending, "candidate_revision": candidate["revision"]})
            # Persist the fail-safe state before exposing the new candidate in
            # config.yaml. A power loss between these two atomic writes can
            # cause an extra pending restart, but can never activate an
            # unconfirmed runtime revision.
            self._write_state(state)
            self._write_yaml(self.config_file, candidate)
            return {
                "revision": candidate["revision"],
                "changed_paths": paths,
                "affected_modules": modules,
                "pending_restart": pending,
            }

    def mark_applied(self, revision: int, modules: list[str]) -> dict[str, Any]:
        with self._locked():
            config, _ = self._initialize_unlocked()
            if revision != config["revision"]:
                raise ConfigConflictError(
                    f"Cannot apply revision {revision}; current revision is {config['revision']}"
                )
            state = self._read_state()
            remaining = [item for item in state.get("pending_modules", []) if item not in modules]
            state["pending_modules"] = remaining
            if not remaining:
                state["applied_revision"] = revision
                state.pop("candidate_revision", None)
            self._write_state(state)
            return state

    def activate_for_apply(self, revision: int) -> None:
        with self._locked():
            config, _ = self._initialize_unlocked()
            if revision != config["revision"]:
                raise ConfigConflictError(
                    f"Cannot apply revision {revision}; current revision is {config['revision']}"
                )
            if not (self.revisions / f"{revision:06d}").is_dir():
                raise ConfigManagerError(f"Generated files for revision {revision} are missing")
            self._activate_revision(revision)

    def restore_applied_runtime(self) -> int:
        with self._locked():
            state = self._read_state()
            revision = int(state.get("applied_revision", 0))
            if revision > 0 and (self.revisions / f"{revision:06d}").is_dir():
                self._activate_revision(revision)
                return revision
            raise ConfigManagerError("No previously applied runtime revision is available")

    def history(self) -> list[dict[str, Any]]:
        with self._locked():
            current, _ = self._initialize_unlocked()
            entries: list[dict[str, Any]] = []
            for path in sorted(self.history_dir.glob("config-*.yaml"), reverse=True):
                try:
                    value = self._read_yaml(path)
                    deployment = value.get("deployment", {})
                    model = deployment.get("robot_model")
                    if deployment.get("robot_platform") == "gento" and isinstance(model, str):
                        model = normalize_gento_model(model)
                    entries.append({
                        "revision": value.get("revision"),
                        "schema_version": value.get("schema_version"),
                        "robot_model": model,
                        "file": path.name,
                    })
                except ConfigManagerError:
                    continue
            entries.insert(0, {
                "revision": current["revision"],
                "schema_version": current["schema_version"],
                "robot_model": current["deployment"]["robot_model"],
                "current": True,
            })
            return entries

    def rollback(self, target_revision: int, base_revision: int) -> dict[str, Any]:
        with self._locked():
            current, _ = self._initialize_unlocked()
            if current["revision"] != base_revision:
                raise ConfigConflictError(
                    f"Revision changed from {base_revision} to {current['revision']}; reload configuration"
                )
            source = self.history_dir / f"config-{target_revision:06d}.yaml"
            target = self._read_yaml(source)
            target, _ = migrate_config(target)
            target["revision"] = current["revision"] + 1
            validate_config(target)
            normalize_runtime_floats(target)
            paths = _changed_paths(current, target)
            modules = self._affected_modules(paths)
            self._write_yaml(self.history_dir / f"config-{current['revision']:06d}.yaml", current)
            self._render(target)
            state = self._read_state()
            pending = list(dict.fromkeys([*state.get("pending_modules", []), *modules]))
            state.update({"pending_modules": pending, "candidate_revision": target["revision"]})
            self._write_state(state)
            self._write_yaml(self.config_file, target)
            return {
                "revision": target["revision"],
                "restored_from_revision": target_revision,
                "changed_paths": paths,
                "pending_restart": pending,
            }
