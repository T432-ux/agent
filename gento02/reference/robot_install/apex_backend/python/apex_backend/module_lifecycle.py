from __future__ import annotations

import json
import os
import re
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import yaml


MODULE_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
UNIT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@:-]{0,127}\.service$")
COMPOSE_SERVICE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
PROCESS_STATES = {
    "not_installed",
    "disabled",
    "stopped",
    "starting",
    "running",
    "stopping",
    "degraded",
    "failed",
    "unknown",
}


class ManifestError(ValueError):
    pass


class LifecycleError(RuntimeError):
    def __init__(self, message: str, returncode: int | None = None, detail: dict[str, Any] | None = None):
        super().__init__(message)
        self.returncode = returncode
        self.detail = detail


@dataclass(frozen=True)
class ExecutionConfig:
    type: str
    unit: str | None = None
    compose_file: str | None = None
    service: str | None = None


@dataclass(frozen=True)
class HealthConfig:
    type: str
    command: str


@dataclass(frozen=True)
class ModuleManifest:
    name: str
    enabled: bool
    execution: ExecutionConfig
    display_name: str
    description: str
    version: str | None = None
    compatibility: Mapping[str, Any] | None = None
    health: HealthConfig | None = None
    required_paths: tuple[str, ...] = ()


RunCommand = Callable[..., subprocess.CompletedProcess[str]]


def load_manifest(path: str | Path) -> ModuleManifest:
    manifest_path = Path(path)
    try:
        document = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ManifestError(f"Unable to read module manifest {manifest_path}: {exc}") from exc
    if not isinstance(document, dict):
        raise ManifestError(f"{manifest_path}: manifest must be a mapping")
    manifest = parse_manifest(document, source=str(manifest_path))
    if manifest_path.stem != manifest.name:
        raise ManifestError(
            f"{manifest_path}: filename must match module name {manifest.name!r}"
        )
    return manifest


def parse_manifest(document: Mapping[str, Any], source: str = "manifest") -> ModuleManifest:
    name = _required_string(document, "name", source)
    if not MODULE_NAME_RE.fullmatch(name):
        raise ManifestError(f"{source}: invalid module name {name!r}")

    enabled = document.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ManifestError(f"{source}: enabled must be a boolean")

    execution_document = document.get("execution")
    if not isinstance(execution_document, dict):
        raise ManifestError(f"{source}: execution must be a mapping")
    execution_type = _required_string(execution_document, "type", f"{source}.execution")
    if execution_type == "systemd":
        unit = _required_string(execution_document, "unit", f"{source}.execution")
        if not UNIT_NAME_RE.fullmatch(unit) or "/" in unit:
            raise ManifestError(f"{source}: invalid systemd unit {unit!r}")
        execution = ExecutionConfig(type=execution_type, unit=unit)
    elif execution_type == "docker_compose":
        compose_file = _required_string(
            execution_document, "compose_file", f"{source}.execution"
        )
        if not _is_clean_absolute_path(compose_file):
            raise ManifestError(f"{source}: compose_file must be an absolute path")
        service = _required_string(execution_document, "service", f"{source}.execution")
        if not COMPOSE_SERVICE_RE.fullmatch(service):
            raise ManifestError(f"{source}: invalid Compose service {service!r}")
        execution = ExecutionConfig(
            type=execution_type,
            compose_file=compose_file,
            service=service,
        )
    else:
        raise ManifestError(f"{source}: unsupported execution.type {execution_type!r}")

    required_paths = document.get("required_paths", [])
    if not isinstance(required_paths, list) or any(
        not isinstance(path, str) or not _is_clean_absolute_path(path)
        for path in required_paths
    ):
        raise ManifestError(f"{source}: required_paths must be a list of absolute paths")
    health = _parse_health(document.get("health"), source)
    version = document.get("version")
    if version is not None and not isinstance(version, (str, int, float)):
        raise ManifestError(f"{source}: version must be a string or number")
    compatibility = document.get("compatibility")
    if compatibility is not None and not isinstance(compatibility, dict):
        raise ManifestError(f"{source}: compatibility must be a mapping")

    display_name = document.get("display_name", name.replace("_", " ").title())
    description = document.get("description", "")
    if not isinstance(display_name, str) or not isinstance(description, str):
        raise ManifestError(f"{source}: display_name and description must be strings")
    return ModuleManifest(
        name=name,
        enabled=enabled,
        execution=execution,
        display_name=display_name,
        description=description,
        version=str(version) if version is not None else None,
        compatibility=compatibility,
        health=health,
        required_paths=tuple(required_paths),
    )


def _parse_health(value: Any, source: str) -> HealthConfig | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ManifestError(f"{source}: health must be a mapping")
    health_type = _required_string(value, "type", f"{source}.health")
    if health_type != "command":
        raise ManifestError(f"{source}: unsupported health.type {health_type!r}")
    command = _required_string(value, "command", f"{source}.health")
    if not _is_clean_absolute_path(command):
        raise ManifestError(f"{source}: health.command must be an absolute executable path")
    return HealthConfig(type=health_type, command=command)


def _required_string(document: Mapping[str, Any], key: str, source: str) -> str:
    value = document.get(key)
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ManifestError(f"{source}: {key} must be a non-empty string")
    return value


def _is_clean_absolute_path(value: str) -> bool:
    return Path(value).is_absolute() and not any(ord(character) < 32 for character in value)


class ModuleRegistry:
    def __init__(self, manifests: Mapping[str, ModuleManifest] | None = None) -> None:
        self._manifests = dict(manifests or {})

    @classmethod
    def from_directory(cls, directory: str | Path) -> "ModuleRegistry":
        root = Path(directory)
        if str(root) == "/etc/apex/modules.d":
            vendor = cls.from_directory("/usr/share/apex/modules.d")
            if root.exists():
                for path in sorted((*root.glob("*.yaml"), *root.glob("*.yml"))):
                    manifest = load_manifest(path)
                    vendor._manifests[manifest.name] = manifest
            return vendor
        if not root.exists():
            return cls()
        if not root.is_dir():
            raise ManifestError(f"Module registry is not a directory: {root}")
        manifests: dict[str, ModuleManifest] = {}
        paths = sorted((*root.glob("*.yaml"), *root.glob("*.yml")))
        for path in paths:
            manifest = load_manifest(path)
            if manifest.name in manifests:
                raise ManifestError(f"Duplicate module manifest: {manifest.name}")
            manifests[manifest.name] = manifest
        return cls(manifests)

    def get(self, name: str) -> ModuleManifest:
        try:
            return self._manifests[name]
        except KeyError as exc:
            raise KeyError(f"Unknown module '{name}'") from exc

    def items(self):
        return self._manifests.items()

    def __contains__(self, name: object) -> bool:
        return name in self._manifests


class Executor:
    def __init__(self, run: RunCommand = subprocess.run) -> None:
        self._run_command = run

    def _run(
        self, argv: Sequence[str], timeout: int, check: bool = True
    ) -> subprocess.CompletedProcess[str]:
        try:
            result = self._run_command(
                list(argv), capture_output=True, text=True, timeout=timeout, check=False
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise LifecycleError(f"Command failed: {argv[0]}: {exc}") from exc
        if check and result.returncode != 0:
            message = (result.stderr or result.stdout).strip() or f"{argv[0]} failed"
            raise LifecycleError(message, result.returncode)
        return result

    def follow_logs(self, module: ModuleManifest, lines: int) -> int:
        raise NotImplementedError


class SystemdExecutor(Executor):
    STATUS_PROPERTIES = (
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

    def start(self, module: ModuleManifest) -> None:
        self._run(["systemctl", "start", self._unit(module)], timeout=45)

    def stop(self, module: ModuleManifest) -> None:
        self._run(["systemctl", "stop", self._unit(module)], timeout=45)

    def restart(self, module: ModuleManifest) -> None:
        self._run(["systemctl", "restart", self._unit(module)], timeout=60)

    def status(self, module: ModuleManifest) -> dict[str, Any]:
        unit = self._unit(module)
        argv = ["systemctl", "show", unit, "--no-pager"]
        for prop in self.STATUS_PROPERTIES:
            argv.extend(["--property", prop])
        result = self._run(argv, timeout=15, check=False)
        properties = _parse_properties(result.stdout)
        active = properties.get("ActiveState", "unknown")
        load = properties.get("LoadState", "unknown")
        if result.returncode != 0 or load == "not-found":
            state = "not_installed"
        else:
            state = {
                "active": "running",
                "inactive": "stopped",
                "activating": "starting",
                "deactivating": "stopping",
                "failed": "failed",
            }.get(active, "unknown")
        return _status_payload(module, state, properties)

    def logs(self, module: ModuleManifest, lines: int) -> str:
        result = self._run(
            [
                "journalctl",
                "-u",
                self._unit(module),
                "-n",
                str(_bounded_lines(lines)),
                "--no-pager",
                "-o",
                "short-iso",
            ],
            timeout=20,
        )
        return result.stdout

    def follow_logs(self, module: ModuleManifest, lines: int) -> int:
        return subprocess.call(
            [
                "journalctl",
                "-fu",
                self._unit(module),
                "-n",
                str(_bounded_lines(lines)),
                "--no-pager",
                "-o",
                "short-iso",
            ]
        )

    @staticmethod
    def _unit(module: ModuleManifest) -> str:
        assert module.execution.unit is not None
        return module.execution.unit


class DockerComposeExecutor(Executor):
    def start(self, module: ModuleManifest) -> None:
        self._run([*self._base(module), "up", "-d", self._service(module)], timeout=70)

    def stop(self, module: ModuleManifest) -> None:
        self._run([*self._base(module), "stop", self._service(module)], timeout=70)

    def restart(self, module: ModuleManifest) -> None:
        self._run([*self._base(module), "restart", self._service(module)], timeout=90)

    def status(self, module: ModuleManifest) -> dict[str, Any]:
        compose_file = Path(self._compose_file(module))
        if not compose_file.is_file():
            return _status_payload(
                module,
                "not_installed",
                {"reason": "compose_file_missing", "compose_file": str(compose_file)},
            )
        result = self._run(
            [*self._base(module), "ps", "--all", "--format", "json", self._service(module)],
            timeout=20,
            check=False,
        )
        if result.returncode != 0:
            return _status_payload(
                module,
                "unknown",
                {"returncode": result.returncode, "error": (result.stderr or result.stdout).strip()},
            )
        containers = _parse_compose_ps(result.stdout)
        if not containers:
            return _status_payload(module, "stopped", {"containers": []})
        states = [_compose_container_state(container) for container in containers]
        state = _aggregate_states(states)
        return _status_payload(module, state, {"containers": containers})

    def logs(self, module: ModuleManifest, lines: int) -> str:
        result = self._run(
            [
                *self._base(module),
                "logs",
                "--tail",
                str(_bounded_lines(lines)),
                self._service(module),
            ],
            timeout=30,
        )
        return result.stdout

    def follow_logs(self, module: ModuleManifest, lines: int) -> int:
        return subprocess.call(
            [
                *self._base(module),
                "logs",
                "--follow",
                "--tail",
                str(_bounded_lines(lines)),
                self._service(module),
            ]
        )

    @staticmethod
    def _compose_file(module: ModuleManifest) -> str:
        assert module.execution.compose_file is not None
        return module.execution.compose_file

    @staticmethod
    def _service(module: ModuleManifest) -> str:
        assert module.execution.service is not None
        return module.execution.service

    def _base(self, module: ModuleManifest) -> list[str]:
        return ["docker", "compose", "-f", self._compose_file(module)]


def get_executor(execution_type: str, run: RunCommand = subprocess.run) -> Executor:
    executors: dict[str, type[Executor]] = {
        "systemd": SystemdExecutor,
        "docker_compose": DockerComposeExecutor,
    }
    try:
        return executors[execution_type](run=run)
    except KeyError as exc:
        raise ManifestError(f"Unsupported execution.type {execution_type!r}") from exc


class ModuleLifecycle:
    def __init__(
        self, registry: ModuleRegistry, run: RunCommand = subprocess.run
    ) -> None:
        self.registry = registry
        self._run = run

    def status(self, name: str) -> dict[str, Any]:
        module = self.registry.get(name)
        if not module.enabled:
            return _status_payload(module, "disabled", {})
        missing = self._missing_paths(module)
        if missing:
            return _status_payload(module, "not_installed", {"missing_paths": missing})
        return get_executor(module.execution.type, self._run).status(module)

    @staticmethod
    def _missing_paths(module: ModuleManifest) -> list[str]:
        return [path for path in module.required_paths if not Path(path).exists()]

    def start(self, name: str) -> dict[str, Any]:
        return self._change("start", name)

    def stop(self, name: str) -> dict[str, Any]:
        return self._change("stop", name)

    def restart(self, name: str) -> dict[str, Any]:
        return self._change("restart", name)

    def _change(self, action: str, name: str) -> dict[str, Any]:
        module = self.registry.get(name)
        if not module.enabled and action != "stop":
            raise LifecycleError(f"Module '{name}' is disabled")
        # Stop must remain available after an independent package is removed.
        if action != "stop" and (missing := self._missing_paths(module)):
            raise LifecycleError(f"Module '{name}' is not installed: {', '.join(missing)}")
        try:
            from apex_backend.module_config_provider import ProviderRegistry
        except ImportError:
            from module_config_provider import ProviderRegistry
        providers = ProviderRegistry()
        try:
            provider = providers.manifest(name)
        except FileNotFoundError:
            provider = {}
        if 'lifecycle' in provider.get('actions', []):
            result = providers.invoke(name, 'lifecycle', {'action': action})
            if not result.get('ok'):
                detail = result.get('detail', {})
                raise LifecycleError(detail.get('message', 'Module lifecycle failed'), result.get('status_code'), detail)
            return self.status(name)
        executor = get_executor(module.execution.type, self._run)
        getattr(executor, action)(module)
        return self.status(name)

    def logs(self, name: str, lines: int = 200) -> dict[str, Any]:
        module = self.registry.get(name)
        output = get_executor(module.execution.type, self._run).logs(module, lines)
        return {
            "module": name,
            "service": _compatibility_service(module),
            "lines": _bounded_lines(lines),
            "logs": output.splitlines(),
        }

    def health(self, name: str) -> dict[str, Any]:
        module = self.registry.get(name)
        base = {"module": name, "process_state": self.status(name)["state"]}
        if not module.enabled:
            return {**base, "state": "disabled", "healthy": None}
        if base["process_state"] == "not_installed":
            return {**base, "state": "unknown", "healthy": None,
                    "message": "Module is not installed"}
        if module.health is None:
            return {
                **base,
                "state": "unknown",
                "healthy": None,
                "message": "No health check configured",
            }
        result = Executor(self._run)._run(
            [module.health.command], timeout=15, check=False
        )
        healthy = result.returncode == 0
        return {
            **base,
            "state": "healthy" if healthy else "unhealthy",
            "healthy": healthy,
            "returncode": result.returncode,
            "output": (result.stdout or result.stderr).strip(),
        }

    def follow_logs(self, name: str, lines: int = 200) -> int:
        module = self.registry.get(name)
        executor = get_executor(module.execution.type, self._run)
        return executor.follow_logs(module, lines)


def _status_payload(
    module: ModuleManifest, state: str, detail: Mapping[str, Any]
) -> dict[str, Any]:
    if state not in PROCESS_STATES:
        raise AssertionError(f"Unsupported normalized state: {state}")
    active_state = {
        "running": "active",
        "starting": "activating",
        "stopping": "deactivating",
        "failed": "failed",
        "stopped": "inactive",
        "disabled": "inactive",
    }.get(state, "unknown")
    return {
        "id": module.name,
        "name": module.display_name,
        "description": module.description,
        "service": _compatibility_service(module),
        "state": state,
        "load_state": "not-found" if state == "not_installed" else "loaded",
        "unit_file_state": "disabled" if state == "disabled" else module.execution.type,
        "active_state": active_state,
        "sub_state": state,
        "result": "failed" if state in {"failed", "degraded"} else "success",
        "exec_main_pid": None,
        "exec_main_status": None,
        "fragment_path": module.execution.compose_file or "",
        "active_enter_timestamp": "",
        "inactive_enter_timestamp": "",
        "state_change_timestamp": "",
        "healthy": None,
        "error": state in {"failed", "degraded"},
        "runtime": module.execution.type.replace("_", "-"),
        "runtime_service": module.execution.unit or module.execution.service,
        "detail": dict(detail),
    }


def _compatibility_service(module: ModuleManifest) -> str:
    return module.execution.unit or f"apex-{module.name}.service"


def _parse_properties(output: str) -> dict[str, str]:
    properties: dict[str, str] = {}
    for line in output.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            properties[key] = value
    return properties


def _parse_compose_ps(output: str) -> list[dict[str, Any]]:
    text = output.strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return [parsed]
        if isinstance(parsed, list) and all(isinstance(item, dict) for item in parsed):
            return parsed
    except json.JSONDecodeError:
        pass
    containers: list[dict[str, Any]] = []
    for line in text.splitlines():
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise LifecycleError("docker compose ps returned invalid JSON") from exc
        if not isinstance(item, dict):
            raise LifecycleError("docker compose ps returned invalid JSON")
        containers.append(item)
    return containers


def _compose_container_state(container: Mapping[str, Any]) -> str:
    state = str(container.get("State", "")).lower()
    status = str(container.get("Status", "")).lower()
    if state in {"running"}:
        return "running"
    if state in {"restarting", "starting"} or "restarting" in status:
        return "starting"
    if state in {"created", "paused", "exited"}:
        exit_code = container.get("ExitCode")
        try:
            code = int(exit_code) if exit_code not in {None, ""} else 0
        except (TypeError, ValueError):
            code = 1
        return "failed" if state == "exited" and code != 0 else "stopped"
    if state == "dead":
        return "failed"
    return "unknown"


def _aggregate_states(states: Sequence[str]) -> str:
    for state in ("failed", "degraded", "starting", "running", "stopping", "unknown"):
        if state in states:
            return state
    return "stopped"


def _bounded_lines(lines: int) -> int:
    if isinstance(lines, bool) or not isinstance(lines, int):
        raise LifecycleError("lines must be an integer")
    return max(1, min(lines, 2000))


@contextmanager
def _lifecycle_lock(action: str, module: ModuleManifest):
    if action not in {"start", "restart"}:
        yield
        return
    import fcntl

    runtime_dir = Path(os.environ.get("APEX_RUNTIME_DIR", "/run/apex"))
    # A systemd unit may call legacy apexctl itself; holding its global writer
    # lock while waiting for that unit deadlocks both until systemctl times out.
    lock_name = (
        f"systemd-{module.execution.unit}.lock"
        if module.execution.type == "systemd" else "apexctl.lock"
    )
    try:
        runtime_dir.mkdir(parents=True, exist_ok=True, mode=0o755)
        lock = (runtime_dir / lock_name).open("a+", encoding="utf-8")
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        except OSError:
            lock.close()
            raise
    except OSError as exc:
        raise LifecycleError(f"Unable to acquire Apex lifecycle lock: {exc}") from exc
    with lock:
        yield


def cli_main(argv: Sequence[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="apex-module-lifecycle")
    parser.add_argument(
        "--modules-dir",
        default=os.environ.get("APEX_MODULES_DIR", "/etc/apex/modules.d"),
    )
    parser.add_argument(
        "action",
        choices=("start", "stop", "restart", "status", "health", "logs", "logs-follow"),
    )
    parser.add_argument("module")
    parser.add_argument("lines", nargs="?", type=int, default=200)
    args = parser.parse_args(argv)
    try:
        lifecycle = ModuleLifecycle(ModuleRegistry.from_directory(args.modules_dir))
        with _lifecycle_lock(args.action, lifecycle.registry.get(args.module)):
            if args.action == "logs":
                result = lifecycle.logs(args.module, args.lines)
                print("\n".join(result["logs"]))
            elif args.action == "logs-follow":
                return lifecycle.follow_logs(args.module, args.lines)
            else:
                result = getattr(lifecycle, args.action)(args.module)
                print(json.dumps(result, separators=(",", ":"), sort_keys=True))
    except (KeyError, ManifestError, LifecycleError) as exc:
        print(f"ERROR: {exc}", file=os.sys.stderr)
        if isinstance(exc, LifecycleError) and exc.detail is not None:
            # Keep the human-readable stderr while carrying provider diagnostics
            # through apexctl's stdout to the host controller.
            print(json.dumps({"ok": False, "status_code": exc.returncode, "detail": exc.detail}))
        if isinstance(exc, LifecycleError) and exc.returncode in {409, 423}:
            return 75 if exc.returncode == 409 else 76
        return 2 if isinstance(exc, (KeyError, ManifestError)) else 1
    return 0
