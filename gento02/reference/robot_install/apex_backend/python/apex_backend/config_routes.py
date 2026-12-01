from __future__ import annotations

import hmac
import os
import re
import threading
from typing import Any, Callable

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException
from pydantic import BaseModel, Field

from apex_backend.config_manager import ConfigManager, ConfigManagerError
from apex_backend.config_models import CONFIG_API_VERSION, CURRENT_SCHEMA_VERSION
from apex_backend.config_schema import config_patch_schema


class ConfigPatchRequest(BaseModel):
    base_revision: int = Field(ge=0)
    expected_robot_model: str
    schema_version: int | None = None
    patch: dict[str, Any]


class ConfigApplyRequest(BaseModel):
    revision: int = Field(ge=1)
    confirm: bool = False


class ConfigRollbackRequest(BaseModel):
    target_revision: int = Field(ge=1)
    base_revision: int = Field(ge=1)


ApplyModules = Callable[[list[str]], dict[str, Any]]
RecoverModules = Callable[[list[str], dict[str, Any]], dict[str, Any]]
RestartBackend = Callable[[], None]
CheckApplySafety = Callable[[list[str]], dict[str, Any]]
MOTION_SENSITIVE_MODULES = frozenset({"robot", "teleop", "tool"})
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43,128}")


def _unsecured_writes_allowed() -> bool:
    return os.environ.get("APEX_CONFIG_ALLOW_UNSECURED_WRITES", "1").strip().lower() in {
        "1", "true", "yes", "on",
    }


def _configured_write_token() -> str:
    value = os.environ.get("APEX_CONFIG_API_TOKEN", "")
    return value if TOKEN_PATTERN.fullmatch(value) else ""


def _ok(data: Any) -> dict[str, Any]:
    return {"ok": True, "data": data}


def _raise_manager_error(exc: ConfigManagerError) -> None:
    detail: dict[str, Any] = {
        "code": exc.code,
        "message": str(exc),
        "errors": exc.details if isinstance(exc.details, list) else [],
    }
    if exc.details is not None and not isinstance(exc.details, list):
        detail["context"] = exc.details
    raise HTTPException(
        status_code=exc.status_code,
        detail=detail,
    ) from exc


def _raise_error(status_code: int, code: str, message: str, **details: Any) -> None:
    raise HTTPException(
        status_code=status_code,
        detail={"code": code, "message": message, **details},
    )


def create_config_router(
    manager: ConfigManager,
    apply_modules: ApplyModules,
    restart_backend: RestartBackend | None = None,
    check_apply_safety: CheckApplySafety | None = None,
    recover_modules: RecoverModules | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1/config", tags=["configuration"])
    write_lock = threading.Lock()

    def require_write_token(x_apex_config_token: str | None = Header(default=None)) -> None:
        if _unsecured_writes_allowed():
            return
        expected = _configured_write_token()
        if not expected:
            _raise_error(
                503,
                "security_not_configured",
                "Configuration writes are disabled because APEX_CONFIG_API_TOKEN is missing or invalid",
            )
        if x_apex_config_token is None or not hmac.compare_digest(expected, x_apex_config_token):
            _raise_error(401, "unauthorized", "Missing or invalid X-Apex-Config-Token")

    def safety_status(modules: list[str]) -> dict[str, Any]:
        if not MOTION_SENSITIVE_MODULES.intersection(modules):
            return {"ready": True, "blockers": [], "checked_modules": modules}
        if check_apply_safety is None:
            return {
                "ready": False,
                "blockers": [{
                    "code": "safety_state_unavailable",
                    "message": "No configuration apply safety provider is available",
                }],
                "checked_modules": modules,
            }
        return check_apply_safety(modules)

    def acquire_write_lock() -> None:
        if not write_lock.acquire(blocking=False):
            _raise_error(409, "config_operation_in_progress", "Another configuration write is in progress")

    @router.get("")
    def get_config() -> dict[str, Any]:
        try:
            return _ok(manager.read())
        except ConfigManagerError as exc:
            _raise_manager_error(exc)

    @router.get("/schema")
    def get_schema() -> dict[str, Any]:
        try:
            snapshot = manager.read()
            security = (
                "unsecured"
                if _unsecured_writes_allowed()
                else ("token" if _configured_write_token() else "writes-disabled")
            )
            return _ok({
                "api_version": CONFIG_API_VERSION,
                "schema_version": CURRENT_SCHEMA_VERSION,
                "security_mode": security,
                "schema": config_patch_schema(
                    snapshot["active"]["robot_platform"], snapshot["active"]["robot_model"]
                ),
            })
        except ConfigManagerError as exc:
            _raise_manager_error(exc)

    @router.post("/validate", dependencies=[])
    def validate_config(request: ConfigPatchRequest) -> dict[str, Any]:
        # Validation is read-only and intentionally does not require the write token.
        try:
            return _ok(manager.validate_patch(
                request.patch,
                request.base_revision,
                request.expected_robot_model,
                request.schema_version,
            ))
        except ConfigManagerError as exc:
            _raise_manager_error(exc)

    @router.patch("")
    def patch_config(
        request: ConfigPatchRequest,
        x_apex_config_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        require_write_token(x_apex_config_token)
        acquire_write_lock()
        try:
            return _ok(manager.save_patch(
                request.patch,
                request.base_revision,
                request.expected_robot_model,
                request.schema_version,
            ))
        except ConfigManagerError as exc:
            _raise_manager_error(exc)
        finally:
            write_lock.release()

    @router.get("/apply-readiness")
    def apply_readiness() -> dict[str, Any]:
        try:
            snapshot = manager.read()
            modules = list(snapshot["pending_restart"])
            return _ok({
                "revision": snapshot["revision"],
                "modules": modules,
                **safety_status(modules),
            })
        except ConfigManagerError as exc:
            _raise_manager_error(exc)

    @router.post("/apply")
    def apply_config(
        request: ConfigApplyRequest,
        background_tasks: BackgroundTasks,
        x_apex_config_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        require_write_token(x_apex_config_token)
        if not request.confirm:
            _raise_error(400, "confirmation_required", "confirm=true is required to restart affected modules")
        acquire_write_lock()
        try:
            snapshot = manager.read()
            if request.revision != snapshot["revision"]:
                _raise_error(
                    409,
                    "revision_conflict",
                    "Requested revision is not current",
                    current_revision=snapshot["revision"],
                )
            modules = list(snapshot["pending_restart"])
            safety = safety_status(modules)
            if not safety.get("ready", False):
                _raise_error(
                    423,
                    "robot_busy",
                    "Robot is not in a verified safe state for configuration apply",
                    safety=safety,
                )
            manager.activate_for_apply(request.revision)
            result = apply_modules(modules)
            failed = result.get("failed", [])
            if failed:
                restored_revision = manager.restore_applied_runtime()
                recovery = (
                    recover_modules(modules, result)
                    if recover_modules is not None
                    else apply_modules(modules)
                )
                raise HTTPException(
                    status_code=503,
                    detail={
                        "code": "apply_failed",
                        "message": "Module restart failed; previous runtime configuration restored",
                        "failed": failed,
                        "restored_revision": restored_revision,
                        "recovery": recovery,
                    },
                )
            applied_modules = list(result.get("applied", modules))
            deferred = list(result.get("deferred", []))
            if "backend" in deferred and restart_backend is not None:
                background_tasks.add_task(restart_backend)
                result["scheduled_after_response"] = ["backend"]
            # A revision that changes Backend (notably DDS/Domain) is one
            # atomic runtime transaction. Keep every affected module pending
            # until the new Backend process proves ROS state + TopicBridge are
            # ready; its lifespan then acknowledges the complete batch.
            state_modules = [] if "backend" in deferred else applied_modules
            state = manager.mark_applied(request.revision, state_modules)
            return _ok({"revision": request.revision, "modules": modules, "result": result, "state": state})
        except ConfigManagerError as exc:
            _raise_manager_error(exc)
        finally:
            write_lock.release()

    @router.get("/history")
    def config_history() -> dict[str, Any]:
        try:
            return _ok(manager.history())
        except ConfigManagerError as exc:
            _raise_manager_error(exc)

    @router.post("/rollback")
    def rollback_config(
        request: ConfigRollbackRequest,
        x_apex_config_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        require_write_token(x_apex_config_token)
        acquire_write_lock()
        try:
            return _ok(manager.rollback(request.target_revision, request.base_revision))
        except ConfigManagerError as exc:
            _raise_manager_error(exc)
        finally:
            write_lock.release()

    return router
