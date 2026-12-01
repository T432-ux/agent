"""Generic API gateway; module packages own all parameter semantics."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Header, HTTPException

from apex_backend.config_routes import _configured_write_token, _unsecured_writes_allowed
from apex_backend.host_control import HostControlClient, HostControlError


def create_module_config_router(client: HostControlClient | None) -> APIRouter:
    router = APIRouter(tags=["module-configuration"])

    def request(module, action, payload=None):
        if client is None:
            raise HTTPException(503, detail={"code": "provider_unavailable", "message": "Host control is unavailable"})
        try:
            response = client.request(
                {"op": "module_config", "module": module, "action": action, "payload": payload or {}},
                timeout=195 if action == "apply" else 40,
            )["provider_result"]
        except (HostControlError, KeyError) as exc:
            raise HTTPException(503, detail={"code": "provider_unavailable", "message": str(exc)}) from exc
        if not response.get("ok"):
            raise HTTPException(response.get("status_code", 503), detail=response.get("detail"))
        return response

    def authorize(token):
        import hmac
        if _unsecured_writes_allowed():
            return
        expected = _configured_write_token()
        if not expected:
            raise HTTPException(503, detail={"code": "security_not_configured", "message": "Configuration writes disabled"})
        if not token or not hmac.compare_digest(expected, token):
            raise HTTPException(401, detail={"code": "unauthorized", "message": "Configuration token required"})

    @router.get("/api/v1/module-configs")
    def discover():
        return request("", "discover")

    @router.get("/api/v1/modules/{module}/config")
    def read(module: str):
        return request(module, "read")

    @router.get("/api/v1/modules/{module}/config/{operation}")
    def get_operation(module: str, operation: str):
        actions = {"schema": "schema", "apply-readiness": "readiness", "history": "history", "runtime": "runtime"}
        if operation not in actions:
            raise HTTPException(404, detail="Unknown module configuration operation")
        result = request(module, actions[operation])
        if operation == "schema":
            result["data"]["security_mode"] = "unsecured" if _unsecured_writes_allowed() else (
                "token" if _configured_write_token() else "writes-disabled")
        return result

    @router.patch("/api/v1/modules/{module}/config")
    def patch(module: str, payload: dict[str, Any], x_apex_config_token: str | None = Header(default=None)):
        authorize(x_apex_config_token)
        return request(module, "patch", payload)

    @router.post("/api/v1/modules/{module}/config/{operation}")
    def post_operation(module: str, operation: str, payload: dict[str, Any],
                       x_apex_config_token: str | None = Header(default=None)):
        if operation not in {"validate", "apply", "rollback"}:
            raise HTTPException(404, detail="Unknown module configuration operation")
        if operation != "validate":
            authorize(x_apex_config_token)
        return request(module, operation, payload)

    return router
