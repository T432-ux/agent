"""Host-side invocation of configuration providers installed by module packages."""
from __future__ import annotations

import json
import os
from pathlib import Path
import pwd
import re
import subprocess

LIMIT = 2 * 1024 * 1024
ACTIONS = {"read", "schema", "validate", "patch", "readiness", "apply", "history", "rollback", "runtime", "lifecycle"}


class ProviderRegistry:
    def __init__(self, root=None, uid=None):
        self.root = Path(root or os.environ.get("APEX_MODULE_CONFIG_DIR", "/usr/share/apex/module-config"))
        self.uid = int(uid if uid is not None else os.environ.get("APEX_HOST_CONTROL_UID", "1000"))

    def manifest(self, module):
        if not isinstance(module, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", module):
            raise ValueError("Invalid module name")
        path = self.root / module / "manifest.json"
        for entry in (self.root, path.parent, path):
            info = entry.stat()
            if info.st_uid != 0 or info.st_mode & 0o022:
                raise PermissionError(f"Provider registration must be root-owned and not writable: {entry}")
        value = json.loads(path.read_text())
        if value.get("module") != module:
            raise ValueError("Provider module identity mismatch")
        return value

    def invoke(self, module, action, payload=None):
        try:
            manifest = self.manifest(module)
        except FileNotFoundError:
            return error(404, "config_provider_unavailable", "Module configuration provider is not installed")
        if manifest.get("protocol_version") != 1:
            return error(503, "provider_protocol_unsupported", "Unsupported module configuration protocol")
        if action not in ACTIONS or action not in manifest.get("actions", []):
            return error(400, "invalid_operation", "Unsupported module configuration action")
        command = manifest.get("exec")
        if not isinstance(command, list) or not command or not all(isinstance(x, str) for x in command):
            raise ValueError("Provider exec must be an argument list")
        executable = Path(command[0])
        info = executable.stat()
        if not executable.is_absolute() or info.st_uid != 0 or info.st_mode & 0o022:
            raise PermissionError("Provider executable must be a root-owned absolute path")
        account = pwd.getpwuid(self.uid)
        env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "HOME": account.pw_dir,
               "USER": account.pw_name, "LANG": "C.UTF-8", "PYTHONNOUSERSITE": "1",
               "APEX_PROVIDER_UID": str(account.pw_uid), "APEX_PROVIDER_GID": str(account.pw_gid)}
        if 'APEX_RUNTIME_DIR' in os.environ:
            env['APEX_RUNTIME_DIR'] = os.environ['APEX_RUNTIME_DIR']
        encoded = json.dumps({"action": action, "payload": payload or {}})
        if len(encoded.encode()) > LIMIT:
            return error(413, "payload_too_large", "Provider request exceeds 2 MiB")
        # Trusted package providers drop effective identity for data operations and
        # retain host service control. sudo cannot elevate a runuser child of NNP.
        run = subprocess.run(
            command,
            input=encoded, capture_output=True, text=True, env=env,
            timeout=180 if action in {"apply", "lifecycle"} else 30, check=False,
        )
        if len(run.stdout.encode()) > LIMIT:
            return error(503, "provider_response_too_large", "Provider response exceeds 2 MiB")
        try:
            result = json.loads(run.stdout)
        except ValueError:
            return error(503, "provider_unavailable", run.stderr.strip() or "Invalid provider JSON response")
        if not isinstance(result, dict) or not isinstance(result.get("ok"), bool):
            return error(503, "provider_unavailable", "Invalid provider response envelope")
        return result

    def discover(self):
        entries = []
        for path in sorted(self.root.glob("*/manifest.json")):
            module = path.parent.name
            try:
                manifest = self.manifest(module)
                compatible = manifest.get("protocol_version") == 1
                entries.append({
                    "module": module, "provider_api_version": str(manifest.get("protocol_version")),
                    "state": "available" if compatible else "incompatible",
                    "provider_version": manifest.get("version", "unknown"),
                    "capabilities": manifest.get("actions", []),
                    "restart_on_context": manifest.get("restart_on_context", []),
                    "config_url": f"/api/v1/modules/{module}/config",
                    "schema_url": f"/api/v1/modules/{module}/config/schema",
                    "runtime_url": f"/api/v1/modules/{module}/config/runtime",
                })
            except (OSError, ValueError) as exc:
                entries.append({"module": module, "state": "unavailable", "message": str(exc)})
        return entries


def error(status, code, message):
    return {"ok": False, "status_code": status, "detail": {"code": code, "message": message}}
