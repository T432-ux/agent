from __future__ import annotations

import asyncio
import json
import math
import os
import time
from contextlib import aclosing, asynccontextmanager
from typing import Any, Optional, Union

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse
from pydantic import BaseModel

from apex_backend.config_manager import ConfigManager, ConfigManagerError
from apex_backend.config_models import ARM_AXIS_OFFSETS_M, normalize_gento_model, stand_geometry
from apex_backend.config_routes import create_config_router
from apex_backend.module_config_routes import create_module_config_router
from apex_backend.host_control import HostControlError
from apex_backend.ros_state import TELEOP_MOTION_MODE_NAMES, ApexStateNode, RosStateRuntime
from apex_backend.service_manager import ServiceManager, ServiceManagerError
from apex_backend.topic_bridge import TopicBridge, TopicBridgeClient


class ModeRequest(BaseModel):
    mode: int


class SpeedFactorRequest(BaseModel):
    speed_factor: float


class InputRequest(BaseModel):
    input: int


class TeleopMotionModeRequest(BaseModel):
    mode: str


class BaseModeRequest(BaseModel):
    mode: int


class BackendConnectRequest(BaseModel):
    client_id: Optional[str] = None
    client_name: Optional[str] = None
    client_version: Optional[str] = None
    capabilities: Optional[Union[dict[str, Any], list[str]]] = None


class PlaybackControlRequest(BaseModel):
    command: str
    params: Optional[dict[str, Any]] = None


class RecordStartRequest(BaseModel):
    topics: Optional[list[str]] = None


def _replay_ros_payload(request: PlaybackControlRequest) -> dict[str, Any]:
    params = request.params or {}
    command = request.command
    payload: dict[str, Any] = {"type": command}

    if command == "load":
        bag_path = params.get("path") or params.get("bag_path")
        if not bag_path:
            raise HTTPException(status_code=400, detail="load requires params.path")
        payload["bag_path"] = bag_path
    elif command == "seek":
        payload["timestamp"] = params.get("time", params.get("timestamp", 0.0))
    elif command == "set_rate":
        payload["rate"] = params.get("rate", 1.0)
    elif command not in {"play", "pause", "stop"}:
        raise HTTPException(status_code=400, detail=f"Unsupported replay command: {command}")

    return payload


service_manager = ServiceManager()
config_manager = ConfigManager()
config_manager.context_dependents = service_manager.context_dependents
ros_runtime = RosStateRuntime()
state_node: ApexStateNode | None = None
topic_bridge: TopicBridge | None = None
footkey_publisher: Any | None = None
footkey_publisher_node: ApexStateNode | None = None
APEX_ENV_FILE = "/etc/apex/apex.env"
STAND_OPTIONS = ("legacy", "new", "m6stand", "m6litestand", "user")
DEFAULT_CONFIG_MAX_BODY_BYTES = 2 * 1024 * 1024
DEFAULT_CORS_ALLOWED_ORIGINS = ("*",)


def _positive_int_env(name: str, default: int) -> int:
    try:
        value = int(os.environ.get(name, str(default)))
    except ValueError:
        return default
    return value if value > 0 else default


def _cors_origins() -> list[str]:
    configured = os.environ.get(
        "APEX_CORS_ALLOWED_ORIGINS", ",".join(DEFAULT_CORS_ALLOWED_ORIGINS)
    )
    values = [
        item.strip()
        for item in configured.split(",")
        if item.strip()
    ]
    return values or list(DEFAULT_CORS_ALLOWED_ORIGINS)


class ConfigBodyLimitMiddleware:
    def __init__(self, app: Any, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if (
            scope.get("type") != "http"
            or not (scope.get("path", "").startswith("/api/v1/config")
                    or (scope.get("path", "").startswith("/api/v1/modules/")
                        and "/config" in scope.get("path", "")))
            or scope.get("method") not in {"POST", "PATCH", "PUT"}
        ):
            await self.app(scope, receive, send)
            return

        body = bytearray()
        while True:
            message = await receive()
            if message.get("type") != "http.request":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > self.max_bytes:
                payload = json.dumps({
                    "detail": {
                        "code": "payload_too_large",
                        "message": "Configuration request body exceeds the allowed size",
                        "limit_bytes": self.max_bytes,
                    }
                }).encode("utf-8")
                await send({
                    "type": "http.response.start",
                    "status": 413,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(payload)).encode("ascii")),
                    ],
                })
                await send({"type": "http.response.body", "body": payload})
                return
            body.extend(chunk)
            if not message.get("more_body", False):
                break

        delivered = False

        async def replay_receive() -> dict[str, Any]:
            nonlocal delivered
            if delivered:
                return {"type": "http.request", "body": b"", "more_body": False}
            delivered = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self.app(scope, replay_receive, send)


@asynccontextmanager
async def lifespan(_: FastAPI):
    global state_node, topic_bridge
    try:
        state_node = ros_runtime.start()
        topic_bridge = TopicBridge(state_node)

        # A revision is applied only after the new process has imported the
        # activated runtime and its ROS state/TopicBridge are both ready.  If
        # DDS or ROS initialization fails, Backend stays pending and systemd /
        # Compose may restart it without falsely clearing the UI state.
        runtime_revision = os.environ.get("APEX_CONFIG_REVISION", "").strip()
        if runtime_revision.isdigit():
            snapshot = config_manager.read()
            if (
                "backend" in snapshot["pending_restart"]
                and snapshot["revision"] == int(runtime_revision)
            ):
                # Backend-deferred revisions are committed atomically: the
                # route intentionally leaves the complete affected batch
                # pending until this process has initialized ROS/bridges.
                # A state/config write error must fail startup so apexctl can
                # recover the applied runtime instead of staying healthy with
                # a permanently pending revision.
                config_manager.mark_applied(
                    int(runtime_revision), list(snapshot["pending_restart"])
                )
        yield
    finally:
        try:
            if topic_bridge is not None:
                topic_bridge.stop()
                topic_bridge = None
        finally:
            ros_runtime.stop()
            state_node = None


app = FastAPI(
    title="Apex Unified Backend",
    version="0.1.0",
    description="REST and WebSocket entrypoint for Apex module management.",
    lifespan=lifespan,
)
app.add_middleware(
    ConfigBodyLimitMiddleware,
    max_bytes=_positive_int_env("APEX_CONFIG_MAX_BODY_BYTES", DEFAULT_CONFIG_MAX_BODY_BYTES),
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(RequestValidationError)
async def config_request_validation_error(request: Request, exc: RequestValidationError) -> Any:
    if not request.url.path.startswith("/api/v1/config"):
        return await request_validation_exception_handler(request, exc)
    errors = [
        {
            "path": ".".join(str(part) for part in item.get("loc", ()) if part != "body"),
            "message": item.get("msg", "Invalid request"),
            "code": item.get("type", "request_validation"),
        }
        for item in exc.errors()
    ]
    return JSONResponse(
        status_code=422,
        content={
            "detail": {
                "code": "invalid_request",
                "message": "Request validation failed",
                "errors": errors,
            }
        },
    )


def _apply_config_modules(modules: list[str]) -> dict[str, Any]:
    """Apply generated configuration in a fixed, safety-oriented order."""
    requested = list(dict.fromkeys(modules))
    applied: list[str] = []
    failed: list[dict[str, str]] = []
    deferred: list[str] = []
    skipped: list[dict[str, str]] = []
    previously_active: list[str] = []
    teleop_was_stopped = False

    # New storage requires directory setgid initialization outside the
    # restricted controller. Fail inside the existing apply transaction.
    if "backend" in requested:
        try:
            service_manager.prepare_recording_storage()
        except ServiceManagerError as exc:
            return {
                "applied": [],
                "failed": [{"module": "backend", "stage": "storage_prepare", "error": str(exc)}],
                "deferred": [], "skipped": [], "previously_active": [],
            }

    # When robot parameters change, stop command generation before restarting
    # the hardware process. Teleop is started again after robot is healthy.
    teleop_was_active = False
    if "robot" in requested:
        try:
            teleop_status = service_manager.get_status("teleop")
            teleop_was_active = teleop_status.get("active_state") == "active"
            if teleop_was_active:
                previously_active.append("teleop")
                service_manager.stop("teleop")
                teleop_was_stopped = True
        except (KeyError, ServiceManagerError) as exc:
            failed.append({"module": "teleop", "stage": "pre_stop", "error": str(exc)})

    for module in dict.fromkeys(["robot", "teleop", "tool", *requested]):
        if module == "backend":
            continue
        if module not in requested or (module == "teleop" and teleop_was_stopped):
            continue
        if module == "robot" and any(
            item["module"] == "teleop" and item["stage"] == "pre_stop"
            for item in failed
        ):
            failed.append({
                "module": "robot",
                "stage": "safety_guard",
                "error": "Robot restart skipped because Teleop could not be stopped",
            })
            continue
        try:
            status = service_manager.get_status(module)
            if status.get("active_state") == "active" and module not in previously_active:
                previously_active.append(module)
            if status.get("load_state") == "not-found":
                skipped.append({"module": module, "reason": "service_not_installed"})
                applied.append(module)
                continue
            if status.get("active_state") != "active":
                skipped.append({"module": module, "reason": "service_inactive"})
                applied.append(module)
                continue
            service_manager.restart(module)
            applied.append(module)
        except (KeyError, ServiceManagerError) as exc:
            failed.append({"module": module, "stage": "restart", "error": str(exc)})

    if teleop_was_active and teleop_was_stopped and not any(item["module"] == "robot" for item in failed):
        try:
            service_manager.start("teleop")
            if "teleop" in requested:
                applied.append("teleop")
        except (KeyError, ServiceManagerError) as exc:
            failed.append({"module": "teleop", "stage": "start", "error": str(exc)})

    # Restarting the process serving this HTTP request would cut off the
    # response. Keep backend pending and let the frontend call the existing
    # module/service restart flow after it has received this result.
    if "backend" in requested:
        deferred.append("backend")
    return {
        "applied": applied,
        "failed": failed,
        "deferred": deferred,
        "skipped": skipped,
        "previously_active": previously_active,
    }


def _recover_config_modules(
    modules: list[str], previous_result: dict[str, Any]
) -> dict[str, Any]:
    """Restore the pre-apply active modules after reverting current runtime."""
    requested = list(dict.fromkeys(modules))
    previously_active = set(previous_result.get("previously_active", []))
    recovered: list[str] = []
    failed: list[dict[str, str]] = []
    skipped: list[dict[str, str]] = []

    # Keep Teleop stopped while Robot is restored to avoid command generation
    # against a partially reverted controller.
    if "robot" in requested and "teleop" in previously_active:
        try:
            if service_manager.get_status("teleop").get("active_state") == "active":
                service_manager.stop("teleop")
        except (KeyError, ServiceManagerError) as exc:
            failed.append({"module": "teleop", "stage": "recovery_stop", "error": str(exc)})

    for module in dict.fromkeys(["robot", "tool", *requested]):
        if module in {"backend", "teleop"}:
            continue
        if module not in requested or module not in previously_active:
            continue
        try:
            status = service_manager.get_status(module)
            if status.get("load_state") == "not-found":
                skipped.append({"module": module, "reason": "service_not_installed"})
                continue
            if status.get("active_state") == "active":
                service_manager.restart(module)
            else:
                service_manager.start(module)
            recovered.append(module)
        except (KeyError, ServiceManagerError) as exc:
            failed.append({"module": module, "stage": "recovery", "error": str(exc)})

    robot_failed = any(item["module"] == "robot" for item in failed)
    if (
        "teleop" in previously_active
        and ("robot" in requested or "teleop" in requested)
        and not robot_failed
    ):
        try:
            status = service_manager.get_status("teleop")
            if status.get("load_state") == "not-found":
                skipped.append({"module": "teleop", "reason": "service_not_installed"})
            elif status.get("active_state") == "active":
                service_manager.restart("teleop")
                recovered.append("teleop")
            else:
                service_manager.start("teleop")
                recovered.append("teleop")
        except (KeyError, ServiceManagerError) as exc:
            failed.append({"module": "teleop", "stage": "recovery", "error": str(exc)})

    return {
        "recovered": recovered,
        "failed": failed,
        "skipped": skipped,
        "previously_active": sorted(previously_active),
    }


def _config_apply_safety(modules: list[str]) -> dict[str, Any]:
    requested = list(dict.fromkeys(modules))
    blockers: list[dict[str, str]] = []
    details: dict[str, Any] = {}
    try:
        blockers.extend(service_manager.configuration_readiness(requested))
    except (ServiceManagerError, HostControlError, KeyError) as exc:
        blockers.append({"code": "provider_unavailable", "message": str(exc)})

    if "tool" in requested:
        try:
            tool_status = service_manager.get_status("tool")
            details["tool_service_active"] = tool_status.get("active_state") == "active"
            if details["tool_service_active"]:
                blockers.append({
                    "code": "tool_service_active",
                    "message": "Stop the Tool service before applying Tool configuration",
                })
        except (KeyError, ServiceManagerError) as exc:
            blockers.append({"code": "tool_state_unavailable", "message": str(exc)})

    if not {"robot", "teleop"}.intersection(requested):
        return {
            "ready": not blockers,
            "blockers": blockers,
            "checked_modules": requested,
            "state": details,
        }

    try:
        robot_status = service_manager.get_status("robot")
    except (KeyError, ServiceManagerError) as exc:
        blockers.append({"code": "robot_service_state_unavailable", "message": str(exc)})
        return {"ready": False, "blockers": blockers, "checked_modules": requested, "state": details}

    details["robot_service_active"] = robot_status.get("active_state") == "active"
    if not details["robot_service_active"]:
        return {
            "ready": not blockers,
            "blockers": blockers,
            "checked_modules": requested,
            "state": details,
        }
    if robot_status.get("error"):
        blockers.append({"code": "robot_service_error", "message": "Robot service reports an error"})

    if state_node is None:
        blockers.append({"code": "safety_state_unavailable", "message": "ROS safety state is unavailable"})
        return {"ready": False, "blockers": blockers, "checked_modules": requested, "state": details}

    control = state_node.snapshot()
    details.update({
        key: control.get(key)
        for key in (
            "control_state_healthy",
            "current_mode",
            "current_input_mode",
            "current_ik_input_source",
            "joint_state_healthy",
            "max_joint_velocity_rad_s",
            "stationary_duration_sec",
            "required_stationary_sec",
            "max_safe_joint_velocity_rad_s",
            "motion_stationary",
            "go_home_status",
            "playback_status",
        )
    })
    if not control.get("control_state_healthy"):
        blockers.append({"code": "control_state_stale", "message": "Robot control state is unavailable or stale"})
    if control.get("current_mode") != 0:
        blockers.append({"code": "robot_mode_not_idle", "message": "Set Robot mode to 0 before apply"})
    if control.get("current_input_mode") != 0:
        blockers.append({"code": "joint_input_not_idle", "message": "Set joint input source to idle before apply"})
    if control.get("current_ik_input_source") != 0:
        blockers.append({"code": "ik_input_not_idle", "message": "Set IK input source to idle before apply"})
    if control.get("go_home_status", {}).get("active"):
        blockers.append({"code": "go_home_active", "message": "Wait for Go Home to finish before apply"})
    if control.get("playback_status", {}).get("is_playing"):
        blockers.append({"code": "playback_active", "message": "Stop playback before apply"})
    if not control.get("joint_state_healthy"):
        blockers.append({"code": "joint_state_stale", "message": "Joint velocity feedback is unavailable or stale"})
    elif not control.get("motion_stationary"):
        blockers.append({"code": "robot_moving", "message": "Robot joint velocity has not remained below the safety threshold"})
    return {
        "ready": not blockers,
        "blockers": blockers,
        "checked_modules": requested,
        "state": details,
    }


app.include_router(
    create_config_router(
        config_manager,
        _apply_config_modules,
        lambda: service_manager.restart_backend(),
        _config_apply_safety,
        _recover_config_modules,
    )
)
app.include_router(create_module_config_router(service_manager._host_control))


@app.post("/api/v1/backend_connect")
def backend_connect(request: BackendConnectRequest | None = None) -> dict[str, Any]:
    robot = _robot_snapshot()
    robot.setdefault("stand_arm_mount_center_distance_m", None)
    for key in ("source", "config_file", "configured", "robot_info_received"):
        robot.pop(key, None)
    return ok(
        {
            "connected": True,
            "backend": {
                "name": "apex_backend",
                "api_version": "v1",
                "server_time_sec": time.time(),
            },
            "robot": robot,
        }
    )


@app.get("/api/v1/modules")
def list_modules() -> dict[str, Any]:
    return ok(service_manager.list_modules())


@app.get("/api/v1/modules/{module_id}/status")
def module_status(module_id: str) -> dict[str, Any]:
    return ok(_module_status(module_id))


@app.post("/api/v1/modules/{module_id}/start")
def start_module(module_id: str) -> dict[str, Any]:
    _validate_teleop_start(module_id)
    return ok(_module_action("start", service_manager.start, module_id))


@app.post("/api/v1/modules/{module_id}/stop")
def stop_module(module_id: str) -> dict[str, Any]:
    return ok(_module_action("stop", service_manager.stop, module_id))


@app.post("/api/v1/modules/{module_id}/restart")
def restart_module(module_id: str) -> dict[str, Any]:
    _validate_teleop_start(module_id)
    return ok(_module_action("restart", service_manager.restart, module_id))


@app.get("/api/v1/modules/{module_id}/logs")
def module_logs(module_id: str, lines: int = Query(default=200, ge=1, le=2000)) -> dict[str, Any]:
    return ok(_service_action(service_manager.get_logs, module_id, lines))


@app.get("/api/v1/modules/{module_id}/health")
def module_health(module_id: str) -> dict[str, Any]:
    return ok(_service_action(service_manager.get_health, module_id))


@app.get("/api/v1/system/health")
def system_health() -> dict[str, Any]:
    modules = service_manager.list_modules()
    control = _state().snapshot()
    unhealthy = [module for module in modules if module["error"]]
    return ok(
        {
            "healthy": not unhealthy and not control["control_error"],
            "modules": modules,
            "control": control,
        }
    )


@app.get("/api/v1/system/services")
def system_services() -> dict[str, Any]:
    return ok(service_manager.list_modules())


@app.get("/api/v1/system/permissions")
def system_permissions() -> dict[str, Any]:
    return ok(service_manager.get_permissions())


@app.get("/api/v1/system/errors")
def system_errors(lines: int = Query(default=100, ge=1, le=1000)) -> dict[str, Any]:
    return ok(_service_action(service_manager.get_system_errors, lines))


@app.get("/api/v1/robot/status")
def robot_status_v1() -> dict[str, Any]:
    return ok(_state().snapshot())


@app.post("/api/v1/robot/mode")
def set_robot_mode_v1(request: ModeRequest) -> dict[str, Any]:
    return ok(_robot_action(lambda: _state().set_mode(request.mode)))


@app.post("/api/v1/robot/clear_fault")
def clear_robot_fault_v1() -> dict[str, Any]:
    return ok(_robot_action(lambda: _state().clear_fault()))


@app.get("/api/v1/robot/faults")
def get_robot_faults_v1() -> dict[str, Any]:
    return ok(_robot_action(lambda: _state().get_faults()))


@app.post("/api/v1/robot/ready")
def set_robot_ready_v1() -> dict[str, Any]:
    return ok(_robot_action(lambda: _state().set_ready()))


@app.post("/api/v1/robot/speed")
def set_speed_factor_v1(request: SpeedFactorRequest) -> dict[str, Any]:
    return ok(_robot_action(lambda: _state().set_vel_ratio(request.speed_factor)))


@app.post("/api/v1/robot/reset")
def reset_robot_v1() -> dict[str, Any]:
    return ok(_robot_action(lambda: _state().home_arm()))


@app.get("/api/v1/robot/reset/status")
def reset_robot_status_v1() -> dict[str, Any]:
    return ok(_state().get_reset_status())


@app.post("/api/v1/robot/go_home")
def go_home_v1() -> dict[str, Any]:
    return ok(_robot_action(lambda: _state().go_home()))


@app.get("/api/v1/robot/go_home/status")
def go_home_status_v1() -> dict[str, Any]:
    return ok(_state().get_go_home_status())


@app.post("/api/v1/gripper/restart")
def restart_gripper_v1() -> dict[str, Any]:
    return ok(_robot_action(lambda: _state().reset_grippers()))


# Legacy endpoints kept to avoid breaking the existing frontend while it migrates.
@app.post("/set_mode")
def set_robot_mode(request: ModeRequest) -> dict[str, Any]:
    return _legacy_result(lambda: _state().set_mode(request.mode))


@app.get("/get_current_mode")
def get_current_mode() -> dict[str, Any]:
    snapshot = _state().snapshot()
    return {"status": "success", "mode": snapshot["current_mode"]}


@app.get("/get_robot_status")
def get_robot_status() -> dict[str, Any]:
    snapshot = _state().snapshot()
    return {
        "status": "success",
        "robot_started": snapshot["control_ready"],
        "robot_error": snapshot["control_error"],
        "last_error_time": None,
        "error_message": snapshot["control_error_message"],
    }


@app.post("/set_ready")
def set_ready() -> dict[str, Any]:
    return _legacy_result(lambda: _state().set_ready())


@app.post("/set_vel_ratio")
def set_vel_ratio(request: SpeedFactorRequest) -> dict[str, Any]:
    return _legacy_result(lambda: _state().set_vel_ratio(request.speed_factor))


@app.get("/get_speed_factor")
def get_speed_factor() -> dict[str, Any]:
    return {"status": "success", "speed_factor": _state().snapshot()["speed_factor"]}


@app.post("/api/robot/reset")
def reset_robot_legacy() -> dict[str, Any]:
    return _legacy_result(lambda: _state().home_arm())


@app.post("/control/go_home")
def go_home_legacy() -> dict[str, Any]:
    return _legacy_result(lambda: _state().go_home())


@app.post("/api/gripper/restart")
def restart_gripper_legacy() -> dict[str, Any]:
    return _legacy_result(lambda: _state().reset_grippers())


@app.websocket("/ws/v1/modules")
async def module_status_ws(websocket: WebSocket) -> None:
    await websocket.accept()
    try:
        while True:
            modules = await asyncio.to_thread(service_manager.list_modules)
            await websocket.send_json({"type": "module_status", "data": modules})
            await asyncio.sleep(1.0)
    except WebSocketDisconnect:
        return


@app.websocket("/ws/v1/logs/{module_id}")
async def module_logs_ws(websocket: WebSocket, module_id: str) -> None:
    await websocket.accept()
    try:
        config = service_manager.get_config(module_id)
    except KeyError as exc:
        await websocket.send_json({"type": "error", "message": str(exc)})
        await websocket.close(code=1008)
        return

    try:
        if getattr(service_manager, "host_control_enabled", False):
            async def pump_logs() -> None:
                async with aclosing(service_manager.follow_logs(module_id, lines=50)) as logs:
                    async for line in logs:
                        await websocket.send_json({
                            "type": "log", "module": module_id,
                            "service": config.service, "line": line,
                        })

            async def wait_disconnect() -> None:
                while (await websocket.receive())["type"] != "websocket.disconnect":
                    pass

            tasks = [asyncio.create_task(pump_logs()), asyncio.create_task(wait_disconnect())]
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
            return
        command = [
            "journalctl",
            "-fu",
            config.service,
            "-n",
            "50",
            "--no-pager",
            "-o",
            "short-iso",
        ]
        if os.geteuid() != 0:
            command = ["sudo", "-n", *command]
        process = await asyncio.create_subprocess_exec(
            *command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except WebSocketDisconnect:
        return
    except (OSError, ServiceManagerError) as exc:
        await websocket.send_json({"type": "error", "message": str(exc)})
        await websocket.close(code=1011)
        return
    try:
        assert process.stdout is not None
        while True:
            line = await process.stdout.readline()
            if not line:
                break
            await websocket.send_json(
                {
                    "type": "log",
                    "module": module_id,
                    "service": config.service,
                    "line": line.decode("utf-8", errors="replace").rstrip(),
                }
            )
    except WebSocketDisconnect:
        return
    finally:
        if process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                process.kill()


@app.websocket("/ws/v1/events")
async def events_ws(websocket: WebSocket) -> None:
    await websocket.accept()
    last_payload = ""
    try:
        while True:
            payload = {
                "modules": await asyncio.to_thread(service_manager.list_modules),
                "control": _state().snapshot(),
            }
            encoded = json.dumps(payload, sort_keys=True, default=str)
            if encoded != last_payload:
                await websocket.send_json({"type": "system_event", "data": payload})
                last_payload = encoded
            await asyncio.sleep(1.0)
    except WebSocketDisconnect:
        return


@app.websocket("/ws/v1/topics")
async def topics_ws(websocket: WebSocket) -> None:
    await websocket.accept()
    client = _topic_bridge().add_client()
    sender = asyncio.create_task(_send_topic_messages(websocket, client))
    receiver = asyncio.create_task(_drain_topic_client_messages(websocket))
    try:
        done, pending = await asyncio.wait({sender, receiver}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        for task in done:
            task.result()
    except WebSocketDisconnect:
        return
    finally:
        _topic_bridge().remove_client(client)


@app.websocket("/ws/v1/teleop/control")
async def teleop_control_ws(websocket: WebSocket) -> None:
    await websocket.accept()
    try:
        while True:
            payload = await websocket.receive_json()
            if not isinstance(payload, dict):
                await websocket.send_json({"type": "error", "message": "Unsupported teleop control message"})
                continue

            if payload.get("type") == "teleop_motion_mode":
                try:
                    mode_value = _teleop_motion_mode_value(payload.get("mode"))
                    result = await asyncio.to_thread(_state().set_teleop_motion_mode, mode_value)
                except HTTPException as exc:
                    await websocket.send_json({"type": "error", "message": exc.detail})
                    continue
                if not result.get("success"):
                    await websocket.send_json(
                        {"type": "error", "message": result.get("error", "Teleop mode switch failed")}
                    )
                    continue
                await websocket.send_json({"type": "teleop_motion_mode", **result})
                continue

            if payload.get("type") == "ik_input":
                input_id = payload.get("input")
                if not isinstance(input_id, int) or isinstance(input_id, bool):
                    await websocket.send_json(
                        {"type": "error", "message": "ik_input.input must be 0, 1, 2, or 3"}
                    )
                    continue
                try:
                    result = await asyncio.to_thread(_state().set_ik_input, input_id)
                except (RuntimeError, TimeoutError) as exc:
                    await websocket.send_json({"type": "error", "message": str(exc)})
                    continue
                if not result.get("success"):
                    await websocket.send_json(
                        {
                            "type": "error",
                            "message": result.get("error", "IK input switch failed"),
                        }
                    )
                    continue
                await websocket.send_json({"type": "ik_input", **result})
                continue

            if payload.get("type") != "footkey":
                await websocket.send_json({"type": "error", "message": "Unsupported teleop control message"})
                continue

            pressed = payload.get("pressed")
            if not isinstance(pressed, bool):
                await websocket.send_json({"type": "error", "message": "footkey.pressed must be boolean"})
                continue

            _publish_footkey(pressed)
            await websocket.send_json({"type": "footkey", "pressed": pressed})
    except WebSocketDisconnect:
        return
    finally:
        _publish_footkey(False)


def ok(data: Any) -> dict[str, Any]:
    return {"ok": True, "data": data}


def _state() -> ApexStateNode:
    if state_node is None:
        raise HTTPException(status_code=503, detail="ROS state node is not ready")
    return state_node


def _topic_bridge() -> TopicBridge:
    if topic_bridge is None:
        raise HTTPException(status_code=503, detail="Topic bridge is not ready")
    return topic_bridge


def _publish_footkey(pressed: bool) -> None:
    from std_msgs.msg import Bool

    _footkey_publisher().publish(Bool(data=pressed))


def _footkey_publisher() -> Any:
    global footkey_publisher, footkey_publisher_node

    node = _state()
    if footkey_publisher is None or footkey_publisher_node is not node:
        from std_msgs.msg import Bool

        footkey_publisher = node.create_publisher(Bool, "control/footkey", 10)
        footkey_publisher_node = node
    return footkey_publisher


def _robot_info_snapshot() -> dict[str, Any]:
    state = _state()
    snapshot = getattr(state, "robot_info_snapshot", None)
    if callable(snapshot):
        return snapshot()
    if topic_bridge is not None:
        return topic_bridge.robot_info_snapshot()
    return {
        "robot_type": "unknown",
        "controller_version": None,
        "controller_version_text": "unknown",
        "stamp_ns": None,
        "age_sec": None,
        "received": False,
    }


def _robot_snapshot() -> dict[str, Any]:
    robot_info = _robot_info_snapshot()
    robot_config = _robot_config_snapshot()
    if not robot_config["configured"]:
        robot_info["source"] = "robot_info" if robot_info.get("received") else "unknown"
        robot_info["robot_info_received"] = bool(robot_info.get("received"))
        return robot_info

    robot = dict(robot_info)
    robot.update(robot_config)
    robot["received"] = True
    robot["robot_info_received"] = bool(robot_info.get("received"))
    return robot


def _robot_config_snapshot() -> dict[str, Any]:
    config_file = _apex_env_file()
    try:
        if not config_manager.config_file.exists():
            raise FileNotFoundError
        unified = config_manager.read()["config"]["deployment"]
        stand = unified["stand"]
        config = {
            "APEX_ROBOT_PLATFORM": str(unified["robot_platform"]),
            "APEX_COMPUTE_PLATFORM": str(unified["compute_platform"]),
            "APEX_ROBOT_MODEL": str(unified["robot_model"]),
            "APEX_STAND_SHOULDER_WIDTH_M": str(stand["shoulder_width_m"]),
            "APEX_STAND_HEIGHT_M": str(stand["height_m"]),
            "APEX_TELEOP_MODE": str(unified["teleop_mode"]),
        }
        config_file = str(config_manager.config_file)
    except (ConfigManagerError, OSError, KeyError, TypeError):
        # Keep the old handshake available if a damaged customer config needs
        # to be repaired through the deployment tools.
        config = _apex_env_values()
    robot_platform = config.get("APEX_ROBOT_PLATFORM", "").strip().lower()
    compute_platform = config.get("APEX_COMPUTE_PLATFORM", "").strip().lower()
    robot_model = _normalize_robot_model(config.get("APEX_ROBOT_MODEL", "").strip())
    base_model, arm_model = _split_robot_model(robot_model)
    stand_shoulder_width_m, stand_height_m = _configured_stand_dimensions(
        base_model, arm_model, config
    )
    try:
        stand_arm_mount_center_distance_m = stand_geometry(
            robot_model, stand_shoulder_width_m, stand_height_m
        )["arm_mount_center_distance_m"]
    except (KeyError, TypeError, ValueError):
        stand_arm_mount_center_distance_m = None
    from apex_backend.tool_context import read_tool_context
    tool_context = read_tool_context()
    tool_type = tool_context.get("APEX_TOOL_TYPE", "none").strip().lower()
    teleop_mode = config.get("APEX_TELEOP_MODE", "").strip().lower() or "controller"

    return {
        "robot_type": robot_model or "unknown",
        "robot_platform": robot_platform or "unknown",
        "compute_platform": compute_platform or None,
        "robot_model": robot_model or "unknown",
        "base_model": base_model,
        "arm_model": arm_model,
        "stand_shoulder_width_m": stand_shoulder_width_m,
        "stand_arm_mount_center_distance_m": stand_arm_mount_center_distance_m,
        "stand_height_m": stand_height_m,
        "stand_options": list(STAND_OPTIONS),
        "tool_type": tool_type,
        "teleop_mode": teleop_mode,
        "source": "config" if robot_platform or robot_model else "unknown",
        "config_file": config_file,
        "configured": bool(robot_platform or robot_model),
    }


def _apex_env_values() -> dict[str, str]:
    values = _read_env_file(_apex_env_file())
    for key in (
        "APEX_ROBOT_PLATFORM",
        "APEX_COMPUTE_PLATFORM",
        "APEX_ROBOT_MODEL",
        "APEX_STAND_SHOULDER_WIDTH_M",
        "APEX_STAND_HEIGHT_M",
        "APEX_TOOL_TYPE",
        "APEX_TELEOP_MODE",
    ):
        if key in os.environ:
            values[key] = os.environ[key]
    return values


def _apex_env_file() -> str:
    return os.environ.get("APEX_ENV_FILE", APEX_ENV_FILE)


def _read_env_file(path: str) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        with open(path, encoding="utf-8") as env_file:
            for raw_line in env_file:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                values[key.strip()] = _strip_env_value(value.strip())
    except FileNotFoundError:
        pass
    return values


def _strip_env_value(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[1:-1]
    return value


def _normalize_robot_model(robot_model: str) -> str:
    return normalize_gento_model(robot_model)


def _split_robot_model(robot_model: str) -> tuple[str | None, str | None]:
    parts = robot_model.split("_")
    if len(parts) < 4 or parts[0] != "pro":
        return None, None
    base_model = parts[-1]
    arm_model = "_".join(parts[1:-1])
    return base_model or None, arm_model or None


def _optional_positive_float(value: str | None) -> float | None:
    try:
        result = float(value or "")
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) and result > 0.0 else None


def _configured_stand_dimensions(
    base_model: str | None,
    arm_model: str | None,
    config: dict[str, str],
) -> tuple[float | None, float | None]:
    if base_model == "m6stand":
        return 0.443, 1.121
    if base_model == "m6litestand":
        return 0.4112, 1.121
    if base_model == "user":
        return (
            _optional_positive_float(config.get("APEX_STAND_SHOULDER_WIDTH_M")),
            _optional_positive_float(config.get("APEX_STAND_HEIGHT_M")),
        )
    axis_offset = ARM_AXIS_OFFSETS_M.get(arm_model or "")
    if base_model in {"legacy", "new"} and axis_offset is not None:
        return 2.0 * (0.026 + axis_offset), 1.121
    return None, None


def _module_status(module_id: str) -> dict[str, Any]:
    try:
        status = service_manager.get_status(module_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if module_id == "robot":
        status["control"] = _state().snapshot()
    return status


def _module_action(action: str, handler: Any, module_id: str) -> dict[str, Any]:
    try:
        status = _service_action(handler, module_id)
    except HTTPException as exc:
        if isinstance(exc.detail, dict):
            exc.detail = {
                **exc.detail,
                "module": module_id,
                "action": action,
                "status_url": f"/api/v1/modules/{module_id}/status",
                "logs_url": f"/api/v1/modules/{module_id}/logs?lines=80",
            }
        raise
    return {
        "action": action,
        "module": module_id,
        "service": status["service"],
        "status": status,
    }


def _validate_teleop_start(module_id: str) -> None:
    if module_id != "teleop":
        return
    robot_status = _module_status("robot")
    allowed, reason = _state().require_robot_service_active(robot_status)
    if not allowed:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Teleop start rejected",
                "reason": reason,
                "robot": robot_status,
                "control": _state().snapshot(),
            },
        )
    from apex_backend.tool_context import tool_glove_mode
    try:
        tool_glove_mode()
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail={
            "code": "tool_capability_unavailable", "message": str(exc),
        }) from exc


def _service_action(action: Any, *args: Any) -> Any:
    try:
        return action(*args)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ServiceManagerError as exc:
        if exc.detail is not None:
            raise HTTPException(status_code=exc.returncode or 500, detail=exc.detail) from exc
        if exc.returncode in {75, 76, 409, 423}:
            raise HTTPException(status_code=423 if exc.returncode in {76, 423} else 409, detail={
                "code": "lifecycle_operation_blocked", "message": str(exc),
            }) from exc
        raise HTTPException(status_code=500, detail=str(exc)) from exc


def _robot_action(action: Any) -> Any:
    try:
        return action()
    except (RuntimeError, TimeoutError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _teleop_motion_mode_value(mode: Any) -> int:
    # Names and values come from the single mapping in ros_state so the REST /
    # WebSocket surface and the ROS service cannot drift apart when a motion
    # scope is added.
    values = {name: value for value, name in TELEOP_MOTION_MODE_NAMES.items()}
    if not isinstance(mode, str) or mode not in values:
        supported = ", ".join(f"'{name}'" for name in sorted(values, key=values.get))
        raise HTTPException(status_code=400, detail=f"mode must be one of {supported}")
    return values[mode]


@app.post("/api/v1/control/teleop_motion_mode")
def set_teleop_motion_mode_v1(request: TeleopMotionModeRequest) -> dict[str, Any]:
    mode_value = _teleop_motion_mode_value(request.mode)
    result = _robot_action(lambda: _state().set_teleop_motion_mode(mode_value))
    if not result.get("success"):
        raise HTTPException(status_code=503, detail=result.get("error", "Teleop mode switch failed"))
    return ok(result)


@app.get("/api/v1/control/base_mode")
def get_base_mode_v1() -> dict[str, Any]:
    snapshot = _state().snapshot()
    return ok({"mode": snapshot["base_mode"], "mode_name": snapshot["base_mode_name"]})


@app.post("/api/v1/control/base_mode")
def set_base_mode_v1(request: BaseModeRequest) -> dict[str, Any]:
    if request.mode not in (0, 1, 2):
        raise HTTPException(
            status_code=400,
            detail="mode must be 0=no_base, 1=joystick, or 2=whole_body",
        )
    result = _robot_action(lambda: _state().set_base_mode(request.mode))
    if not result.get("success"):
        raise HTTPException(status_code=503, detail=result.get("error", "Base mode switch failed"))
    return ok(result)


def _recorder_command(command: dict[str, Any]) -> dict[str, Any]:
    try:
        result = _state().recorder_control(command)
    except (RuntimeError, TimeoutError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if result.get("status") == "error":
        raise HTTPException(status_code=503, detail=result.get("error_message", "Recorder control failed"))
    return result


def _legacy_result(action: Any) -> dict[str, Any]:
    try:
        result = action()
        return {"status": "success", "result": result}
    except Exception as exc:
        return {"status": "error", "message": str(exc)}


@app.post("/api/v1/control/set_input")
def set_robot_input_v1(request: InputRequest) -> dict[str, Any]:
    return ok(_robot_action(lambda: _state().set_input(request.input)))


@app.post("/api/v1/control/set_ik_input")
def set_robot_ik_input_v1(request: InputRequest) -> dict[str, Any]:
    result = _robot_action(lambda: _state().set_ik_input(request.input))
    if not result.get("success"):
        raise HTTPException(
            status_code=400,
            detail=result.get("error", "IK input switch failed"),
        )
    return ok(result)


if _apex_env_values().get("APEX_ROBOT_PLATFORM", "").strip().lower() == "pro":

    @app.get("/api/v1/replay/status")
    def replay_status_v1() -> dict[str, Any]:
        return ok(_state().get_playback_status())

    @app.post("/api/v1/replay/control")
    def replay_control_v1(request: PlaybackControlRequest) -> dict[str, Any]:
        payload = _replay_ros_payload(request)
        try:
            result = _state().playback_control(payload)
        except (RuntimeError, TimeoutError) as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        if result.get("status") == "error":
            raise HTTPException(status_code=503, detail=result.get("error_message", "Playback control failed"))
        return ok({"command": request.command, "result": result})

    @app.get("/api/v1/replay/bags")
    def replay_bags_v1() -> dict[str, Any]:
        return ok(_state().get_bag_files())

    @app.get("/api/v1/replay/bags/info")
    def replay_bag_info_v1(
        path: str = Query(..., description="Absolute path to the bag directory"),
        fast_mode: bool = Query(default=True),
    ) -> dict[str, Any]:
        info = _state().get_bag_info(path, fast_mode=fast_mode)
        if info is None:
            raise HTTPException(status_code=404, detail=f"Bag not found or unreadable: {path}")
        return ok(info)

    @app.post("/api/v1/record/start")
    def record_start_v1(request: RecordStartRequest | None = None) -> dict[str, Any]:
        command: dict[str, Any] = {"action": "start"}
        if request is not None and request.topics is not None:
            command["topics"] = request.topics
        return ok(_recorder_command(command))

    @app.post("/api/v1/record/stop")
    def record_stop_v1() -> dict[str, Any]:
        return ok(_recorder_command({"action": "stop"}))

    @app.get("/api/v1/record/status")
    def record_status_v1() -> dict[str, Any]:
        return ok(_recorder_command({"action": "status"}))

    @app.get("/api/v1/record/topics")
    def record_topics_v1() -> dict[str, Any]:
        return ok(_recorder_command({"action": "get_topics"}))

    @app.get("/api/v1/storage/status")
    def storage_status_v1() -> dict[str, Any]:
        return ok(_recorder_command({"action": "storage_status"}))

    @app.post("/api/v1/storage/clear_error")
    def storage_clear_error_v1() -> dict[str, Any]:
        return ok(_recorder_command({"action": "clear_storage_error"}))


async def _send_topic_messages(websocket: WebSocket, client: TopicBridgeClient) -> None:
    while True:
        await websocket.send_text(await client.queue.get())


async def _drain_topic_client_messages(websocket: WebSocket) -> None:
    while True:
        await websocket.receive_text()


def main() -> None:
    host = os.environ.get("APEX_BACKEND_HOST", "0.0.0.0")
    port = int(os.environ.get("APEX_BACKEND_PORT", "8080"))
    uvicorn.run("apex_backend.backend:app", host=host, port=port, access_log=False)


if __name__ == "__main__":
    main()
