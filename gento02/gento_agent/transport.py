"""HTTP over an authenticated SSH tunnel; never reconnect/replay a command."""
from __future__ import annotations

import json
import os
from pathlib import Path
import urllib.error
import urllib.request

from gpt_g1.agent_contracts import AgentError


class GentoTransport:
    def __init__(self, url=None, token_file=None, commands_enabled=False):
        self.url = (url or os.environ.get('GENTO_BRIDGE_URL', 'http://127.0.0.1:18765')).rstrip('/')
        token_file = token_file or os.environ.get('GENTO_BRIDGE_TOKEN_FILE')
        if not token_file:
            raise AgentError('bridge_config', 'Set GENTO_BRIDGE_TOKEN_FILE to the deployment token file')
        self.token = Path(token_file).read_text().strip()
        self.can_command = commands_enabled
        self.boot_id = None
        # Bypass ambient HTTP proxy settings for this local SSH tunnel.
        self.http = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(self, path, body=None, *, timeout=1.):
        request = urllib.request.Request(self.url + path,
            data=None if body is None else json.dumps(body, allow_nan=False).encode(),
            headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + self.token})
        try:
            with self.http.open(request, timeout=timeout) as response:
                result = json.load(response)
        except (OSError, ValueError, urllib.error.URLError) as exc:
            raise AgentError('transport_unavailable', 'Gento bridge unavailable; commands are never automatically retried') from exc
        if not result.get('ok'):
            error = result.get('error', {})
            raise AgentError(error.get('code', 'bridge_error'), error.get('message', 'Bridge rejected request'))
        value = result['result']
        if self.boot_id is not None and value.get('boot_id') != self.boot_id:
            raise AgentError('bridge_restarted', 'Bridge identity changed; reopen the session without replaying work')
        self.boot_id = value['boot_id']
        return value

    def snapshot(self):
        return self.request('/snapshot')

    def execute(self, request_id, steps, allowed_parts, initial):
        if not self.can_command:
            raise AgentError('read_only', 'This Gento session cannot issue commands')
        return self.request('/execute', dict(boot_id=self.boot_id, request_id=request_id,
            steps=steps, allowed_parts=allowed_parts, initial=initial))

    def task(self, request_id):
        # A POST is intentional: this request renews only this task's watchdog.
        return self.request('/task', {'request_id': request_id, 'boot_id': self.boot_id})

    def stop(self, request_id):
        return self.request('/stop', {'request_id': request_id, 'boot_id': self.boot_id}, timeout=3)

    def close(self):
        pass
