from __future__ import annotations

import subprocess
import os
import getpass
import shutil
from dataclasses import dataclass
from typing import Any, AsyncIterator

from apex_backend.host_control import HostControlClient, HostControlError
from apex_backend.module_lifecycle import (
    LifecycleError,
    ManifestError,
    ModuleLifecycle,
    ModuleManifest,
    ModuleRegistry,
)


@dataclass(frozen=True)
class ModuleConfig:
    module_id: str
    display_name: str
    service: str
    description: str
    manifest: ModuleManifest | None = None


MODULES: dict[str, ModuleConfig] = {
    "camera": ModuleConfig(
        module_id="camera",
        display_name="Camera",
        service="apex-camera.service",
        description="GMSL quad camera and WebRTC stream.",
    ),
    "robot": ModuleConfig(
        module_id="robot",
        display_name="Robot Control",
        service="apex-robot.service",
        description="Marvin ROS control and robot state publisher.",
    ),
    "teleop": ModuleConfig(
        module_id="teleop",
        display_name="Teleop + Replay",
        service="apex-teleop.service",
        description="Teleoperation, IK, planner, command mux and replay nodes.",
    ),
    "dnsmasq": ModuleConfig(
        module_id="dnsmasq",
        display_name="DNSMasq DHCP",
        service="apex-dnsmasq.service",
        description="DHCP service for automatic robot-side IP assignment.",
    ),
    "tool": ModuleConfig(
        module_id="tool",
        display_name="Tool",
        service="apex-tool.service",
        description="End-effector tool module for DM gripper, ZY gripper, or Wuji hands.",
    ),
}


class ServiceManagerError(RuntimeError):
    def __init__(self, message: str, returncode: int | None = None, detail: dict[str, Any] | None = None):
        super().__init__(message)
        self.returncode = returncode
        self.detail = detail


class ServiceManager:
    STATUS_PROPERTIES = (
        "Id",
        "LoadState",
        "ActiveState",
        "SubState",
        "UnitFileState",
        "Result",
        "ExecMainPID",
        "ExecMainStatus",
        "FragmentPath",
        "ActiveEnterTimestamp",
        "InactiveEnterTimestamp",
        "StateChangeTimestamp",
    )

    def __init__(self, modules: dict[str, ModuleConfig] | None = None) -> None:
        self.modules = dict(modules) if modules is not None else dict(MODULES)
        try:
            self._registry = ModuleRegistry.from_directory(
                os.environ.get("APEX_MODULES_DIR", "/etc/apex/modules.d")
            )
        except ManifestError as exc:
            raise ServiceManagerError(str(exc)) from exc
        if modules is None:
            for module_id, manifest in self._registry.items():
                current = self.modules.get(module_id)
                self.modules[module_id] = ModuleConfig(
                    module_id=module_id,
                    display_name=manifest.display_name,
                    service=(
                        manifest.execution.unit
                        or (current.service if current else f"apex-{module_id}.service")
                    ),
                    description=manifest.description or (current.description if current else ""),
                    manifest=manifest,
                )
        self._lifecycle = ModuleLifecycle(self._registry)
        socket_path = os.environ.get("APEX_HOST_CONTROL_SOCKET", "").strip()
        self._host_control = HostControlClient(socket_path) if socket_path else None

    @property
    def host_control_enabled(self) -> bool:
        return self._host_control is not None

    def configuration_providers(self) -> list[dict[str, Any]]:
        if self._host_control is None:
            return []
        try:
            return self._host_control.request(
                {"op": "module_config", "action": "discover"}, timeout=10
            )["provider_result"]["data"]
        except (HostControlError, KeyError) as exc:
            raise ServiceManagerError(str(exc)) from exc

    def context_dependents(self, paths: list[str]) -> list[str]:
        if not any(path.startswith("deployment.ros.") or path == "storage.bag_storage_root"
                   for path in paths):
            return []
        try:
            return [entry["module"] for entry in self.configuration_providers()
                    if any(path.startswith(prefix) for prefix in entry.get("restart_on_context", []) for path in paths)]
        except ServiceManagerError as exc:
            from apex_backend.config_manager import ConfigManagerError
            raise ConfigManagerError("Unable to discover shared-context dependencies: " + str(exc)) from exc

    def configuration_readiness(self, modules: list[str]) -> list[dict[str, str]]:
        blockers = []
        for provider in self.configuration_providers():
            module = provider["module"]
            if module not in modules:
                continue
            result = self._host_control.request(
                {"op": "module_config", "module": module, "action": "readiness"}, timeout=40
            )["provider_result"]
            if not result.get("ok"):
                blockers.append({"code": "provider_unavailable", "message": str(result.get("detail"))})
            else:
                blockers.extend(result["data"].get("blockers", []))
        return blockers

    def list_modules(self) -> list[dict[str, Any]]:
        return [self.get_status(module_id) for module_id in self.modules]

    def get_config(self, module_id: str) -> ModuleConfig:
        try:
            return self.modules[module_id]
        except KeyError as exc:
            raise KeyError(f"Unknown module '{module_id}'") from exc

    def get_status(self, module_id: str) -> dict[str, Any]:
        config = self.get_config(module_id)
        if self._host_control is not None:
            return self._get_container_status(config)
        if config.manifest is not None:
            try:
                return self._lifecycle.status(module_id)
            except LifecycleError as exc:
                raise ServiceManagerError(str(exc), exc.returncode) from exc
        props = self._show(config.service)
        active_state = props.get("ActiveState", "unknown")
        load_state = props.get("LoadState", "unknown")
        result = props.get("Result", "")
        exec_status = props.get("ExecMainStatus", "")
        failed = active_state == "failed" or result not in ("", "success")
        return {
            "id": config.module_id,
            "name": config.display_name,
            "description": config.description,
            "service": config.service,
            "state": _systemd_state(load_state, active_state),
            "load_state": load_state,
            "unit_file_state": props.get("UnitFileState", "unknown"),
            "active_state": active_state,
            "sub_state": props.get("SubState", "unknown"),
            "result": result,
            "exec_main_pid": _to_int(props.get("ExecMainPID")),
            "exec_main_status": _to_int(exec_status),
            "fragment_path": props.get("FragmentPath", ""),
            "active_enter_timestamp": props.get("ActiveEnterTimestamp", ""),
            "inactive_enter_timestamp": props.get("InactiveEnterTimestamp", ""),
            "state_change_timestamp": props.get("StateChangeTimestamp", ""),
            "healthy": load_state == "loaded" and active_state == "active" and not failed,
            "error": failed,
            "runtime": "systemd",
            "runtime_service": config.service,
        }

    def _get_container_status(self, config: ModuleConfig) -> dict[str, Any]:
        try:
            result = self._host_module("status", config.module_id, timeout=25)
            module_status = result.get("module_status")
            if isinstance(module_status, dict):
                return {
                    **module_status,
                    "id": config.module_id,
                    "name": config.display_name,
                    "description": config.description,
                    "service": config.service,
                }
            container = result.get("container") or {}
        except HostControlError as exc:
            return {
                "id": config.module_id,
                "name": config.display_name,
                "description": config.description,
                "service": config.service,
                "state": "unknown",
                "load_state": "unknown",
                "unit_file_state": "compose",
                "active_state": "unknown",
                "sub_state": "control-error",
                "result": "compose-status-failed",
                "exec_main_pid": None,
                "exec_main_status": None,
                "fragment_path": "",
                "active_enter_timestamp": "",
                "inactive_enter_timestamp": "",
                "state_change_timestamp": "",
                "healthy": False,
                "error": True,
                "runtime": "docker-compose",
                "runtime_service": config.module_id,
                "container_name": f"apex-{config.module_id}",
                "message": str(exc),
            }
        state = container.get("State", {}) if isinstance(container, dict) else {}
        running = bool(state.get("Running", False))
        docker_status = str(state.get("Status", "not-created"))
        # Docker retains the last Health.Status after a container stops.  That
        # value describes the former process, not the current inactive state,
        # so expose container health only while the container is running.
        health = (
            state.get("Health", {})
            if running and isinstance(state.get("Health"), dict)
            else {}
        )
        health_status = str(health.get("Status", ""))
        healthy = (
            running
            and docker_status == "running"
            and health_status not in {"starting", "unhealthy"}
        )
        exit_code = state.get("ExitCode")
        failed = (
            not running
            and (
                docker_status == "dead"
                or (docker_status == "exited" and exit_code not in {None, 0})
            )
        )
        if running:
            sub_state = health_status or docker_status
        elif docker_status in {"dead", "exited"}:
            sub_state = "exited"
        else:
            sub_state = docker_status
        name = str(container.get("Name", "")).lstrip("/") or f"apex-{config.module_id}"
        return {
            "id": config.module_id,
            "name": config.display_name,
            "description": config.description,
            # Compatibility field retained for existing frontends.
            "service": config.service,
            "state": _docker_state(docker_status, running, exit_code),
            "load_state": "loaded" if container else "not-found",
            "unit_file_state": "compose",
            "active_state": "active" if running else "inactive",
            "sub_state": sub_state,
            "result": "exit-code" if failed else "success",
            "exec_main_pid": _to_int(str(state.get("Pid") or "")),
            "exec_main_status": _to_int(str(exit_code)) if exit_code is not None else None,
            "fragment_path": str(
                container.get("Config", {}).get("Labels", {}).get(
                    "com.docker.compose.project.config_files", ""
                )
            ),
            "active_enter_timestamp": str(state.get("StartedAt", "")),
            "inactive_enter_timestamp": str(state.get("FinishedAt", "")),
            "state_change_timestamp": str(
                state.get("StartedAt") if running else state.get("FinishedAt", "")
            ),
            "healthy": healthy,
            "error": failed or (running and health_status == "unhealthy"),
            "runtime": "docker-compose",
            "runtime_service": config.module_id,
            "container_name": name,
            "container_health": health_status or None,
        }

    def start(self, module_id: str) -> dict[str, Any]:
        config = self.get_config(module_id)
        if self._host_control is not None:
            self._compose("start", config.module_id, timeout=70)
        elif config.manifest is not None:
            self._lifecycle_action("start", module_id)
        else:
            self._legacy_systemctl("start", config, timeout=45)
        return self.get_status(module_id)

    def stop(self, module_id: str) -> dict[str, Any]:
        config = self.get_config(module_id)
        if self._host_control is not None:
            self._compose("stop", config.module_id, timeout=70)
        elif config.manifest is not None:
            self._lifecycle_action("stop", module_id)
        else:
            self._legacy_systemctl("stop", config, timeout=45)
        return self.get_status(module_id)

    def restart(self, module_id: str) -> dict[str, Any]:
        config = self.get_config(module_id)
        if self._host_control is not None:
            self._compose("restart", config.module_id, timeout=90)
        elif config.manifest is not None:
            self._lifecycle_action("restart", module_id)
        else:
            self._legacy_systemctl("restart", config, timeout=60)
        return self.get_status(module_id)

    def prepare_recording_storage(self) -> None:
        """Prepare only the configured filesystem before any module restarts."""
        if self._host_control is not None:
            self._compose("prepare_storage", "backend", timeout=55)
        else:
            self._systemctl(["start", "apex-recording-storage.service"], timeout=55)

    def restart_backend(self) -> None:
        """Restart this API service after the current HTTP response is sent."""
        if self._host_control is not None:
            self._compose("restart_async", "backend", timeout=10)
        else:
            self._systemctl(["restart", "apex-backend.service"], timeout=60)

    def get_logs(self, module_id: str, lines: int = 200) -> dict[str, Any]:
        config = self.get_config(module_id)
        safe_lines = max(1, min(lines, 2000))
        if self._host_control is not None:
            try:
                result = self._host_control.compose_logs(config.module_id, safe_lines)
            except HostControlError as exc:
                raise ServiceManagerError(str(exc)) from exc
            return {
                "module": module_id,
                "service": config.service,
                "lines": safe_lines,
                "logs": str(result.get("stdout", "")).splitlines(),
            }
        if config.manifest is not None:
            try:
                return self._lifecycle.logs(module_id, safe_lines)
            except LifecycleError as exc:
                raise ServiceManagerError(str(exc), exc.returncode) from exc
        if self.get_status(module_id)["state"] == "not_installed":
            raise ServiceManagerError(f"Module '{module_id}' is not installed")
        result = self._run(
            self._journalctl_args(
                [
                    "-u",
                    config.service,
                    "-n",
                    str(safe_lines),
                    "--no-pager",
                    "-o",
                    "short-iso",
                ]
            ),
            timeout=20,
        )
        return {
            "module": module_id,
            "service": config.service,
            "lines": safe_lines,
            "logs": result.stdout.splitlines(),
        }

    def get_health(self, module_id: str) -> dict[str, Any]:
        config = self.get_config(module_id)
        if self._host_control is not None:
            try:
                result = self._host_module("health", module_id, timeout=40)
            except HostControlError as exc:
                raise ServiceManagerError(str(exc)) from exc
            health = result.get("health")
            if not isinstance(health, dict):
                raise ServiceManagerError("Host control returned invalid module health")
            return health
        if config.manifest is None:
            return {
                "module": module_id,
                "process_state": self.get_status(module_id).get("state", "unknown"),
                "state": "unknown",
                "healthy": None,
                "message": "No health check configured",
            }
        try:
            return self._lifecycle.health(module_id)
        except LifecycleError as exc:
            raise ServiceManagerError(str(exc), exc.returncode) from exc

    def get_system_errors(self, lines: int = 100) -> dict[str, Any]:
        safe_lines = max(1, min(lines, 1000))
        permissions = self.get_permissions()
        if self._host_control is not None:
            try:
                result = self._host_control.compose_logs("backend", safe_lines)
                errors = str(result.get("stdout", "")).splitlines()
            except HostControlError as exc:
                errors = [str(exc)]
            if not permissions["ready"]:
                errors.append(permissions["message"])
            return {"lines": safe_lines, "errors": errors, "permissions": permissions}
        args = self._journalctl_args(["-p", "err..alert", "-n", str(safe_lines), "--no-pager", "-o", "short-iso"])
        result = self._run(args, timeout=20, check=False)
        errors = result.stdout.splitlines()
        if result.returncode != 0:
            message = _permission_error_message(args, result) or result.stderr.strip() or result.stdout.strip()
            if message:
                errors.append(message)
        if not permissions["ready"]:
            errors.append(permissions["message"])
        return {"lines": safe_lines, "errors": errors, "permissions": permissions}

    def get_permissions(self) -> dict[str, Any]:
        if self._host_control is not None:
            try:
                result = self._host_control.permissions()
                checks = []
                for config in self.modules.values():
                    for action in ("start", "stop", "restart"):
                        checks.append(
                            {
                                "label": f"docker compose {action} {config.module_id}",
                                "command": ["apexctl", action, config.module_id],
                                "allowed": True,
                                "returncode": 0,
                                "error": "",
                            }
                        )
                checks.append(
                    {
                        "label": "docker compose module logs",
                        "command": ["apexctl", "logs", "robot", "1"],
                        "allowed": True,
                        "returncode": 0,
                        "error": "",
                    }
                )
                return {
                    "user": getpass.getuser(),
                    "euid": os.geteuid(),
                    "root": os.geteuid() == 0,
                    "ready": bool(result.get("ready", False)),
                    "mode": result.get("mode", "compose-control-socket"),
                    "socket": result.get("socket", ""),
                    "checks": checks,
                    "message": "Apex backend host control permissions are ready.",
                }
            except HostControlError as exc:
                return {
                    "user": getpass.getuser(),
                    "euid": os.geteuid(),
                    "root": os.geteuid() == 0,
                    "ready": False,
                    "mode": "host-control-socket",
                    "socket": self._host_control.socket_path,
                    "checks": [],
                    "message": str(exc),
                }
        systemctl_path = shutil.which("systemctl") or "/usr/bin/systemctl"
        journalctl_path = shutil.which("journalctl") or "/usr/bin/journalctl"
        is_root = os.geteuid() == 0
        checks: list[dict[str, Any]] = []

        for config in self.modules.values():
            for action in ("start", "stop", "restart"):
                command = [systemctl_path, action, config.service]
                checks.append(self._sudo_permission_check(f"systemctl {action} {config.service}", command, is_root))

        journal_command = [journalctl_path, "-u", MODULES["robot"].service, "-n", "1", "--no-pager"]
        checks.append(self._sudo_permission_check("journalctl module logs", journal_command, is_root))

        missing = [check for check in checks if not check["allowed"]]
        return {
            "user": getpass.getuser(),
            "euid": os.geteuid(),
            "root": is_root,
            "ready": not missing,
            "checks": checks,
            "message": (
                "Apex backend sudo permissions are ready."
                if not missing
                else "Apex backend sudo permissions are missing. Run install_systemd_services.sh from a terminal."
            ),
        }

    def _show(self, service: str) -> dict[str, str]:
        args = ["show", service]
        for prop in self.STATUS_PROPERTIES:
            args.extend(["--property", prop])
        result = self._systemctl(args, timeout=15, check=False)
        if result.returncode != 0:
            return {
                "Id": service,
                "LoadState": "not-found",
                "ActiveState": "unknown",
                "SubState": "unknown",
                "Result": "systemctl-show-failed",
                "ExecMainStatus": str(result.returncode),
            }
        props: dict[str, str] = {}
        for line in result.stdout.splitlines():
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            props[key] = value
        return props

    def _legacy_systemctl(
        self, action: str, config: ModuleConfig, timeout: int
    ) -> None:
        if self.get_status(config.module_id)["state"] == "not_installed":
            raise ServiceManagerError(f"Module '{config.module_id}' is not installed")
        self._systemctl([action, config.service], timeout=timeout)

    def _systemctl(
        self,
        args: list[str],
        timeout: int,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        if self._host_control is not None:
            if not args or args[0] not in {"show", "start", "stop", "restart"}:
                raise ServiceManagerError("Unsupported host systemctl request")
            action = args[0]
            if len(args) < 2:
                raise ServiceManagerError("Host systemctl request is missing a service")
            service = args[1]
            properties: list[str] = []
            index = 2
            while index < len(args):
                if args[index] != "--property" or index + 1 >= len(args):
                    raise ServiceManagerError("Unsupported host systemctl arguments")
                properties.append(args[index + 1])
                index += 2
            try:
                result = self._host_control.systemctl(
                    action, service, properties=properties, timeout=timeout
                )
            except HostControlError as exc:
                if check:
                    raise ServiceManagerError(str(exc)) from exc
                return subprocess.CompletedProcess(args, 1, "", str(exc))
            completed = subprocess.CompletedProcess(
                args,
                int(result.get("returncode", 0)),
                str(result.get("stdout", "")),
                str(result.get("stderr", "")),
            )
            if check and completed.returncode != 0:
                raise ServiceManagerError(
                    completed.stderr.strip()
                    or completed.stdout.strip()
                    or "systemctl command failed",
                    completed.returncode,
                )
            return completed
        command = ["systemctl", *args]
        if os.geteuid() != 0 and args and args[0] in {"start", "stop", "restart"}:
            command = ["sudo", "-n", *command]
        return self._run(command, timeout=timeout, check=check)

    async def follow_logs(self, module_id: str, lines: int = 50) -> AsyncIterator[str]:
        config = self.get_config(module_id)
        if self._host_control is None:
            raise ServiceManagerError("Host control socket mode is not enabled")
        try:
            async for line in self._host_control.follow_compose_logs(
                config.module_id, lines
            ):
                yield line
        except HostControlError as exc:
            raise ServiceManagerError(str(exc)) from exc

    def _compose(self, action: str, service: str, timeout: int) -> dict[str, Any]:
        assert self._host_control is not None
        try:
            return self._host_module(action, service, timeout)
        except HostControlError as exc:
            raise ServiceManagerError(str(exc), exc.returncode, exc.detail) from exc

    def _host_module(self, action: str, service: str, timeout: int) -> dict[str, Any]:
        assert self._host_control is not None
        operation = getattr(self._host_control, "module", None)
        if operation is None:
            operation = self._host_control.compose
        return operation(action, service, timeout=timeout)

    def _lifecycle_action(self, action: str, module_id: str) -> None:
        try:
            getattr(self._lifecycle, action)(module_id)
        except LifecycleError as exc:
            raise ServiceManagerError(str(exc), exc.returncode, exc.detail) from exc

    def _journalctl_args(self, args: list[str]) -> list[str]:
        command = ["journalctl", *args]
        if os.geteuid() != 0:
            command = ["sudo", "-n", *command]
        return command

    def _run(
        self,
        args: list[str],
        timeout: int,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        try:
            result = subprocess.run(
                args,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ServiceManagerError(f"Command timed out: {' '.join(args)}") from exc
        if check and result.returncode != 0:
            message = _permission_error_message(args, result) or result.stderr.strip() or result.stdout.strip() or "systemctl command failed"
            raise ServiceManagerError(message, result.returncode)
        return result

    def _sudo_permission_check(self, label: str, command: list[str], is_root: bool) -> dict[str, Any]:
        if is_root:
            return {"label": label, "command": command, "allowed": True, "returncode": 0, "error": ""}
        sudo_command = ["sudo", "-n", "-l", *command]
        result = subprocess.run(sudo_command, capture_output=True, text=True, timeout=10, check=False)
        return {
            "label": label,
            "command": command,
            "allowed": result.returncode == 0,
            "returncode": result.returncode,
            "error": (result.stderr or result.stdout).strip(),
        }


def _to_int(value: str | None) -> int | None:
    if not value:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _systemd_state(load_state: str, active_state: str) -> str:
    if load_state == "not-found":
        return "not_installed"
    return {
        "active": "running",
        "inactive": "stopped",
        "activating": "starting",
        "deactivating": "stopping",
        "failed": "failed",
    }.get(active_state, "unknown")


def _docker_state(status: str, running: bool, exit_code: Any) -> str:
    if running:
        return "starting" if status in {"created", "restarting"} else "running"
    if status in {"not-created", "created"}:
        return "stopped" if status == "created" else "not_installed"
    if status in {"restarting", "starting"}:
        return "starting"
    if status == "dead":
        return "failed"
    if status == "exited":
        return "failed" if exit_code not in {None, 0} else "stopped"
    return "unknown"


def _permission_error_message(args: list[str], result: subprocess.CompletedProcess[str]) -> str | None:
    if not args or args[0] != "sudo":
        return None
    output = f"{result.stderr}\n{result.stdout}".lower()
    permission_markers = (
        "a password is required",
        "interactive authentication required",
        "not in the sudoers file",
        "not allowed to execute",
        "may not run sudo",
    )
    if not any(marker in output for marker in permission_markers):
        return None
    return (
        "Apex backend sudo permission is not installed for this command. "
        "Run /opt/kernelmind/apex/install/apex_backend/share/apex_backend/scripts/"
        "install_systemd_services.sh from a terminal, then restart apex-backend.service."
    )
