"""Persistent subprocess JSONL client; isolates RPent from the native SDK ABI."""
from __future__ import annotations

from collections import deque
import json
import os
from pathlib import Path
import subprocess
import threading
import time
import uuid

from .agent_contracts import AgentError, TERMINAL


class ServiceClient:
    def __init__(self, project_root, data_dir, *, backend="mock", python=None, cameras=True, rgbd=False, depth_cameras=None, geometry=None, perception=None, timeout_s=25):
        if backend not in {"mock", "g1-readonly", "g1-control", "gento-readonly", "gento-control"}:
            raise AgentError("invalid_backend", "Choose mock, g1-readonly/control or gento-readonly/control")
        root, self.data_dir = Path(project_root).resolve(), Path(data_dir).resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        executable = str(python or root / ".venv/bin/python")
        command = [executable, "-B", "-m", "gpt_g1", "agent-serve", "--backend", backend,
                   "--data-dir", str(self.data_dir)]
        if not cameras:
            command.append("--no-cameras")
        if rgbd:
            command.append("--rgbd")
        if depth_cameras is not None:
            if (not rgbd or not cameras or isinstance(depth_cameras, str) or not depth_cameras
                    or any(c not in ('head', 'hand_left', 'hand_right') for c in depth_cameras)
                    or len(set(depth_cameras)) != len(depth_cameras)):
                raise AgentError('invalid_camera_options', 'Choose distinct depth cameras with RGB-D enabled')
            command.extend(['--depth-cameras', *depth_cameras])
        if geometry is not None:
            command.extend(["--geometry", str(Path(geometry).resolve())])
        if perception is not None:
            command.extend(["--perception", str(Path(perception).resolve())])
        environment = dict(os.environ, PYTHONPATH=os.pathsep.join([str(root / "src"), str(root / "vendor/python")]),
                           PYTHONDONTWRITEBYTECODE="1", PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION="python",
                           OPENBLAS_NUM_THREADS="1")
        self._cv, self._writes = threading.Condition(), threading.Lock()
        self._responses, self._pending, self._terminal = {}, set(), {}
        self.events = deque(maxlen=4096)
        self.ready = None
        self._eof, self._closed = False, False
        self._stderr = (self.data_dir / "service.stderr.log").open("a")
        self._stdout_log = (self.data_dir / "service.native.stdout.log").open("a")
        try:
            self.process = subprocess.Popen(command, cwd=root, env=environment, stdin=subprocess.PIPE,
                                            stdout=subprocess.PIPE, stderr=self._stderr, text=True, bufsize=1)
            self._reader = threading.Thread(target=self._read, name="g1-jsonl-client", daemon=True)
            self._reader.start()
            with self._cv:
                if not self._cv.wait_for(lambda: self.ready is not None or self._eof, timeout_s) or self.ready is None:
                    raise AgentError("service_start_failed", "G1 service did not announce readiness; inspect local service logs")
        except BaseException:
            self.close()
            raise

    def _read(self):
        try:
            for line in self.process.stdout:
                try:
                    value = json.loads(line)
                except ValueError:
                    value = None
                # Native DDS boot logs share stdout. Only explicit protocol envelopes count.
                if not isinstance(value, dict) or value.get("type") not in {"ready", "response", "event", "runtime_error"}:
                    self._stdout_log.write(line)
                    self._stdout_log.flush()
                    continue
                with self._cv:
                    if value["type"] == "ready":
                        self.ready = value
                    elif value["type"] == "response" and value.get("id") in self._pending:
                        self._responses[value["id"]] = value
                    elif value["type"] == "event":
                        event = value["event"]
                        self.events.append(event)
                        if event["kind"] in TERMINAL:
                            self._terminal[event["execution_id"]] = event
                    self._cv.notify_all()
        finally:
            with self._cv:
                self._eof = True
                self._cv.notify_all()

    def call(self, tool, arguments=None, *, timeout_s=30):
        request_id = uuid.uuid4().hex
        with self._cv:
            if self._closed or self._eof:
                raise AgentError("service_closed", "G1 service disconnected")
            self._pending.add(request_id)
        try:
            with self._writes:
                self.process.stdin.write(json.dumps({"id": request_id, "tool": tool, "arguments": arguments or {}}, allow_nan=False) + "\n")
                self.process.stdin.flush()
            with self._cv:
                self._cv.wait_for(lambda: request_id in self._responses or self._eof, timeout_s)
                response = self._responses.pop(request_id, None)
            if response is None:
                raise AgentError("rpc_outcome_unknown", "No response; do not resubmit an action under a new request ID")
            if not response["ok"]:
                raise AgentError(response["error"]["code"], response["error"]["message"])
            return response["result"]
        finally:
            with self._cv:
                self._pending.discard(request_id)

    def wait_task(self, execution_id, *, timeout_s=300, cancel_check=None):
        deadline = time.monotonic() + timeout_s
        try:
            while True:
                if cancel_check:
                    cancel_check()
                with self._cv:
                    if execution_id in self._terminal:
                        break
                    if self._eof:
                        raise AgentError("service_closed", "Service exited before a terminal event")
                    remaining = deadline-time.monotonic()
                    if remaining <= 0:
                        raise AgentError("task_wait_timeout", "Task did not finish within the client budget")
                    self._cv.wait(min(.1, remaining))
        except BaseException:
            # Cancellation is handled by the same command owner as the action.
            if not self._eof:
                self.call("cancel_task", {"execution_id": execution_id})
            raise
        return self.call("get_task_status", {"execution_id": execution_id})

    def close(self):
        if self._closed:
            return
        self._closed = True
        if hasattr(self, "process"):
            if self.process.stdin and not self.process.stdin.closed:
                self.process.stdin.close()
            try:
                self.process.wait(timeout=7)
            except subprocess.TimeoutExpired:
                self.process.terminate()
                try:
                    self.process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=3)
            if hasattr(self, "_reader"):
                self._reader.join(timeout=2)
            self.process.stdout.close()
        self._stderr.close()
        self._stdout_log.close()

    def __enter__(self):
        return self

    def stop(self, timeout=15):
        """RPent owned-daemon cleanup contract; EOF never resets the robot."""
        self.close()

    def __exit__(self, *args):
        self.close()
