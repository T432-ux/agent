from __future__ import annotations

import copy
from typing import Any, Callable

from apex_backend.config_models import (
    CURRENT_SCHEMA_VERSION,
    GENTO_MODELS,
    cloned_defaults,
    normalize_gento_model,
)


class ConfigMigrationError(RuntimeError):
    pass


Migration = Callable[[dict[str, Any]], dict[str, Any]]
MIGRATIONS: dict[int, Migration] = {}


def register_migration(from_version: int) -> Callable[[Migration], Migration]:
    def decorator(function: Migration) -> Migration:
        MIGRATIONS[from_version] = function
        return function
    return decorator


def deep_fill_missing(value: Any, defaults: Any) -> Any:
    """Fill fields introduced by a newer backend without replacing customer values."""
    if not isinstance(value, dict) or not isinstance(defaults, dict):
        return value
    result = copy.deepcopy(value)
    for key, default_value in defaults.items():
        if key not in result:
            result[key] = copy.deepcopy(default_value)
        else:
            result[key] = deep_fill_missing(result[key], default_value)
    return result


def _stored_bag_root(config: dict[str, Any]) -> str | None:
    storage = config.get("storage", {})
    if not isinstance(storage, dict):
        raise ConfigMigrationError("storage must be an object")
    if "bag_storage_root" in storage and not isinstance(storage["bag_storage_root"], str):
        raise ConfigMigrationError("storage.bag_storage_root must be a string")
    return storage.get("bag_storage_root")


def migrate_config(config: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    if not isinstance(config, dict):
        raise ConfigMigrationError("config.yaml root must be an object")
    value = copy.deepcopy(config)
    try:
        version = int(value.get("schema_version", 0))
    except (TypeError, ValueError) as exc:
        raise ConfigMigrationError("schema_version must be an integer") from exc
    if version > CURRENT_SCHEMA_VERSION:
        raise ConfigMigrationError(
            f"Configuration schema v{version} is newer than backend schema "
            f"v{CURRENT_SCHEMA_VERSION}; upgrade Apex Backend before editing"
        )

    notes: list[str] = []
    while version < CURRENT_SCHEMA_VERSION:
        migration = MIGRATIONS.get(version)
        if migration is None:
            raise ConfigMigrationError(f"No migration registered for schema v{version}")
        value = migration(value)
        version += 1
        value["schema_version"] = version
        notes.append(f"schema_v{version - 1}_to_v{version}")

    deployment = value.get("deployment", {})
    if isinstance(deployment, dict) and deployment.get("robot_platform") == "gento":
        model = deployment.get("robot_model")
        if isinstance(model, str):
            canonical = normalize_gento_model(model)
            if canonical != model:
                deployment["robot_model"] = canonical
                notes.append(f"gento_model_renamed:{model}->{canonical}")
    profiles = value.get("profiles", {})
    gento = profiles.get("gento") if isinstance(profiles, dict) else None
    if isinstance(gento, dict):
        for old in list(gento):
            canonical = normalize_gento_model(old) if isinstance(old, str) else old
            if canonical not in GENTO_MODELS or canonical == old:
                continue
            previous = gento.pop(old)
            if canonical in gento:
                gento[canonical] = deep_fill_missing(gento[canonical], previous)
            else:
                gento[canonical] = previous
            notes.append(f"gento_profile_renamed:{old}->{canonical}")

    # Adding an optional field within a schema version is backward compatible.
    # Fill it from the installed backend defaults while retaining the on-disk
    # value and the complete extensions object.
    defaults = cloned_defaults(_stored_bag_root(value))
    value = deep_fill_missing(value, defaults)
    value["schema_version"] = CURRENT_SCHEMA_VERSION
    return value, notes


@register_migration(0)
def _legacy_unversioned_to_v1(config: dict[str, Any]) -> dict[str, Any]:
    """Preserve unrecognized legacy data instead of silently discarding it."""
    defaults = cloned_defaults(_stored_bag_root(config))
    recognized = {
        "deployment", "profiles", "storage", "recording", "camera", "tools",
        "extensions", "revision",
    }
    for key in recognized:
        if key in config:
            defaults[key] = copy.deepcopy(config[key])
    unknown = {
        key: copy.deepcopy(value)
        for key, value in config.items()
        if key not in recognized and key != "schema_version"
    }
    extensions = defaults.setdefault("extensions", {})
    if unknown:
        extensions.setdefault("legacy_unversioned", {}).update(unknown)
    defaults["schema_version"] = 1
    return defaults


@register_migration(1)
def _camera_owned_by_independent_package(config: dict[str, Any]) -> dict[str, Any]:
    value = copy.deepcopy(config)
    value.pop("camera", None)
    value.get("deployment", {}).pop("wrist_camera", None)
    return value


@register_migration(2)
def _tool_owned_by_independent_package(config: dict[str, Any]) -> dict[str, Any]:
    value = copy.deepcopy(config)
    value.pop("tools", None)
    value.get("deployment", {}).pop("tool_type", None)
    return value
