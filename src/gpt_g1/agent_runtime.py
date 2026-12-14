"""Single-owner asynchronous executor with transactional task/event storage.

The caller owns the already constructed mock or G1 backend and its transport.
Unfinished tasks become interrupted on restart;
their request IDs remain consumed and no motion is replayed.
"""
from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import sqlite3
import threading
import time
import uuid
from dataclasses import replace

from .agent_backend import MockBackend
from .agent_contracts import AgentError, MotionRequest, SCHEMA_VERSION, SkillRequest, TERMINAL, identifier, number
from . import agent_skill


class AgentRuntime:
    def __init__(self, data_dir: Path | str, backend: MockBackend | None = None, *, skill_engine=None):
        from .g1_backend import G1Backend
        self.backend = backend if backend is not None else MockBackend()
        if skill_engine is None and not isinstance(self.backend, (MockBackend, G1Backend)):
            raise AgentError("unsupported_backend", "Expected a registered MockBackend or G1Backend")
        self._g1 = isinstance(self.backend, G1Backend)
        self._native = self._g1 or skill_engine is not None
        if skill_engine is not None:
            self._engine = skill_engine
        elif self._g1:
            from . import g1_skill
            self._engine = g1_skill
        else:
            self._engine = agent_skill
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.session_id = "session_" + uuid.uuid4().hex
        self._cv = threading.Condition(threading.RLock())
        self._plans, self._observations, self._cancels = {}, {}, {}
        self._queue = deque()
        self._closing = False
        self._closed = False
        self._fatal_error = None
        self._lease = (self.data_dir / "runtime.lock").open("a+")
        try:
            fcntl.flock(self._lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self._lease.close()
            raise AgentError("runtime_in_use", "Another runtime owns this data directory") from None
        try:
            self._db = sqlite3.connect(self.data_dir / "runtime.sqlite3", check_same_thread=False)
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=FULL")
            self._db.executescript("""
                CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS plans (plan_id TEXT PRIMARY KEY, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS tasks (execution_id TEXT PRIMARY KEY, status TEXT NOT NULL, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS requests (request_id TEXT PRIMARY KEY, plan_id TEXT UNIQUE NOT NULL, execution_id TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY AUTOINCREMENT, execution_id TEXT NOT NULL, data TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS task_events ON events(execution_id, seq);
            """)
            row = self._db.execute("SELECT value FROM metadata WHERE key='schema'").fetchone()
            if row and row[0] != SCHEMA_VERSION:
                raise AgentError("schema_mismatch", "Runtime database needs an explicit migration")
            with self._db:
                self._db.execute("INSERT OR IGNORE INTO metadata VALUES ('schema', ?)", (SCHEMA_VERSION,))
            with self._cv:
                old = self._db.execute("SELECT execution_id, status FROM tasks").fetchall()
                for execution_id, status in old:
                    if status not in TERMINAL:
                        self._record_locked(execution_id, "interrupted", {
                            "error": {"code": "process_restart", "message": "No automatic replay; obtain a new observation and plan"},
                            "stop": {"stop_confirmed": None, "reason": "Previous process did not record a terminal result"}})
            self._ready = threading.Event()
            self._startup_error = None
            self._thread = threading.Thread(target=self._worker, name="g1-command-owner", daemon=True)
            self._thread.start()
            if not self._ready.wait(5) or self._startup_error:
                raise AgentError("owner_conflict", "Could not bind the command owner")
        except BaseException:
            if hasattr(self, "_db"):
                self._db.close()
            self._lease.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def _accepting(self):
        if self._fatal_error:
            raise AgentError("runtime_failed", self._fatal_error)
        if self._closing or self._closed:
            raise AgentError("runtime_closed", "Runtime is shutting down")

    def observe_scene(self, *, expected_binding: str | None = None) -> dict:
        with self._cv:
            self._accepting()
            world = self.backend.observe()
            if expected_binding is not None and world.binding() != expected_binding:
                raise AgentError("stale_scene", "Scene changed before registering the observation")
            self._observations[world.observation_id] = world
            while len(self._observations) > 64:
                del self._observations[next(iter(self._observations))]
            return dict(world.to_dict(), validation_scope=self.backend.execution_scope,
                        can_command=self.backend.can_command if self._native else True)

    def prepare_skill(self, payload: dict) -> dict:
        request = self._engine.parse_request(payload) if self._native else SkillRequest.from_dict(payload)
        return self._prepare(request)

    def prepare_motion(self, request: MotionRequest) -> dict:
        if (self._native or not isinstance(self.backend, MockBackend) or self.backend.vision != "described"
                or not isinstance(request, MotionRequest)):
            raise AgentError("unsupported_backend", "Relative paths require a described tabletop simulation")
        return self._prepare(request)

    def _prepare(self, request) -> dict:
        with self._cv:
            self._accepting()
            world = self._observations.get(request.observation_id)
            if world is None:
                raise AgentError("unknown_observation", "Observe the scene in this runtime before preparing")
        plan = self._engine.prepare(request, world, self.session_id, backend=self.backend) if self._native else self._engine.prepare(request, world, self.session_id)
        summary = plan.summary()
        with self._cv:
            self._accepting()
            self._plans[plan.plan_id] = plan
            while len(self._plans) > 128:
                del self._plans[next(iter(self._plans))]
            with self._db:
                self._db.execute("INSERT INTO plans VALUES (?, ?)", (plan.plan_id, json.dumps(summary)))
        return summary

    def prepare_manipulation(self, observation_id, object_id, target_id, side):
        if not self._g1 or self.backend.geometry is None:
            raise AgentError("geometry_prerequisites", "Load measured calibration, tools, scene and detector profiles first")
        with self._cv:
            self._accepting()
            world = self._observations.get(observation_id)
        if world is None:
            raise AgentError("unknown_observation", "Observe in this runtime before planning")
        world.require_fresh(time.monotonic())
        request, evidence = self.backend.geometry.compile(world, object_id, target_id, side, self.backend.cache.clock())
        refreshed = self.backend.observe()
        from .g1_feedback import arm_positions
        for measured_side in ("left", "right"):
            if max(abs(a-b) for a, b in zip(arm_positions(world.state, measured_side), arm_positions(refreshed.state, measured_side))) > .01:
                raise AgentError("stale_plan", "Robot moved while the geometric plan was being prepared")
        self.backend.geometry.validate_binding(evidence["scene_binding"], object_id, target_id, self.backend.cache.clock())
        with self._cv:
            self._observations[refreshed.observation_id] = refreshed
        request["observation_id"] = refreshed.observation_id
        summary = self.prepare_skill(request)
        with self._cv:
            plan = replace(self._plans[summary["plan_id"]], manipulation=evidence)
            self._plans[plan.plan_id] = plan
            summary = plan.summary()
            with self._db:
                self._db.execute("UPDATE plans SET data=? WHERE plan_id=?", (json.dumps(summary), plan.plan_id))
        return summary

    def start_skill(self, plan_id: str, request_id: str) -> dict:
        identifier(plan_id, "plan_id")
        identifier(request_id, "request_id")
        with self._cv:
            self._accepting()
            previous = self._db.execute("SELECT plan_id, execution_id FROM requests WHERE request_id=?", (request_id,)).fetchone()
            if previous:
                if previous[0] != plan_id:
                    raise AgentError("idempotency_conflict", "request_id was already used with another plan")
                return self._status_locked(previous[1])
            if self._native and not self.backend.can_command:
                raise AgentError("read_only", "Observation session has no task-execution capability")
            if self._db.execute("SELECT 1 FROM requests WHERE plan_id=?", (plan_id,)).fetchone():
                raise AgentError("plan_consumed", "Plan already submitted; query its existing task")
            plan = self._plans.get(plan_id)
            if plan is None or plan.session_id != self.session_id:
                raise AgentError("expired_plan", "Prepare a new plan in this runtime session")
            if time.monotonic() - plan.created_monotonic_s > plan.request.constraints.plan_ttl_s:
                raise AgentError("expired_plan", "Plan exceeded its lifetime")
            if len(self._queue) >= 16:
                raise AgentError("queue_full", "The task queue is full")
            execution_id = "exec_" + uuid.uuid4().hex
            task = {"schema_version": SCHEMA_VERSION, "execution_id": execution_id,
                    "plan_id": plan_id, "request_id": request_id, "session_id": self.session_id,
                    "status": "queued", "stage": None, "last_completed_stage": None,
                    "task_verified": False, "command_count": 0, "error": None,
                    "validation_scope": self.backend.execution_scope, "hardware_execution_ready": False,
                    "routine_model_requests": 0, "created_at": datetime.now(timezone.utc).isoformat()}
            with self._db:
                self._db.execute("INSERT INTO tasks VALUES (?, ?, ?)", (execution_id, "queued", json.dumps(task)))
                self._db.execute("INSERT INTO requests VALUES (?, ?, ?)", (request_id, plan_id, execution_id))
            self._cancels[execution_id] = threading.Event()
            self._record_locked(execution_id, "queued", {})
            self._queue.append((execution_id, plan))
            self._cv.notify_all()
            return self._status_locked(execution_id)

    def _status_locked(self, execution_id: str) -> dict:
        row = self._db.execute("SELECT data FROM tasks WHERE execution_id=?", (execution_id,)).fetchone()
        if row is None:
            raise AgentError("unknown_task", execution_id)
        return json.loads(row[0])

    def get_task_status(self, execution_id: str) -> dict:
        identifier(execution_id, "execution_id")
        with self._cv:
            task = self._status_locked(execution_id)
            if self._fatal_error:
                task["runtime_error"] = self._fatal_error
            return task

    def cancel_task(self, execution_id: str) -> dict:
        identifier(execution_id, "execution_id")
        with self._cv:
            self._accepting()
            task = self._status_locked(execution_id)
            if task["status"] not in TERMINAL:
                self._cancels[execution_id].set()
                self._record_locked(execution_id, "cancel_requested", {})
                self._cv.notify_all()
            return self._status_locked(execution_id)

    def _record_locked(self, execution_id: str, kind: str, data: dict):
        task = self._status_locked(execution_id)
        event = {"execution_id": execution_id, "kind": kind, "data": data,
                 "at": datetime.now(timezone.utc).isoformat(), "monotonic_s": time.monotonic(),
                 "backend_time_s": self.backend.virtual_time_s, "validation_scope": self.backend.execution_scope}
        if not self._native:
            event["mock_virtual_time_s"] = self.backend.virtual_time_s
        if kind in TERMINAL or kind in {"running", "queued"}:
            task["status"] = kind
        if kind == "stage_started":
            task["stage"] = data["stage"]
        if kind == "stage_completed":
            task["last_completed_stage"] = data["stage"]
        if kind == "task_verified":
            task["task_verified"] = True
            task["object_task_success"] = data.get("object_task_success", not self._native)
        if kind == "command_sent":
            task["command_count"] += 1
        if kind in TERMINAL:
            task.update(data)
            task["ended_at"] = event["at"]
        with self._db:
            cursor = self._db.execute("INSERT INTO events (execution_id, data) VALUES (?, ?)",
                                      (execution_id, json.dumps(event, allow_nan=False)))
            task["last_event_seq"] = cursor.lastrowid
            self._db.execute("UPDATE tasks SET status=?, data=? WHERE execution_id=?",
                             (task["status"], json.dumps(task, allow_nan=False), execution_id))
        self._cv.notify_all()

    def _emit(self, execution_id, kind, data):
        with self._cv:
            self._record_locked(execution_id, kind, data)

    def wait_for_events(self, execution_id: str | None = None, after_seq: int = 0,
                        timeout_s: float = 1.0) -> list[dict]:
        if execution_id is not None:
            identifier(execution_id, "execution_id")
        if type(after_seq) is not int or not 0 <= after_seq <= 2**63 - 1:
            raise AgentError("invalid_request", "after_seq must be a nonnegative integer")
        number(timeout_s, "timeout_s", 0, 30)
        deadline = time.monotonic() + timeout_s
        with self._cv:
            if execution_id:
                self._status_locked(execution_id)
            while True:
                if self._fatal_error:
                    raise AgentError("runtime_failed", self._fatal_error)
                if execution_id:
                    rows = self._db.execute("SELECT seq, data FROM events WHERE execution_id=? AND seq>? ORDER BY seq LIMIT 512",
                                            (execution_id, after_seq)).fetchall()
                else:
                    rows = self._db.execute("SELECT seq, data FROM events WHERE seq>? ORDER BY seq LIMIT 512", (after_seq,)).fetchall()
                if rows:
                    return [dict(json.loads(data), seq=seq) for seq, data in rows]
                if self._closing or deadline <= time.monotonic() or (execution_id and self._status_locked(execution_id)["status"] in TERMINAL):
                    return []
                self._cv.wait(deadline - time.monotonic())

    def _worker(self):
        try:
            self.backend.bind_owner()
        except Exception as exc:
            self._startup_error = exc
            return
        finally:
            self._ready.set()
        try:
            self._worker_loop()
        except Exception as exc:
            # A terminal event may itself fail to persist (e.g. full disk).
            # Wake clients and stop accepting work instead of hanging forever.
            with self._cv:
                self._fatal_error = f"Executor stopped after {type(exc).__name__}; durable outcome may be incomplete"
                for cancel in self._cancels.values():
                    cancel.set()
                self._cv.notify_all()

    def _worker_loop(self):
        while True:
            with self._cv:
                while not self._queue and not self._closing:
                    self._cv.wait()
                if not self._queue:
                    return
                execution_id, plan = self._queue.popleft()
                cancel = self._cancels[execution_id]
            executing = False
            try:
                if cancel.is_set():
                    raise AgentError("cancelled", "Cancelled before dispatch")
                if time.monotonic() - plan.created_monotonic_s > plan.request.constraints.plan_ttl_s:
                    raise AgentError("expired_plan", "Queued plan expired before dispatch")
                current = self.backend.observe()
                current.require_fresh(time.monotonic())
                if self._native:
                    self._engine.validate_start(plan, current, self.backend)
                    if self._g1 and plan.manipulation:
                        meta = plan.manipulation
                        self.backend.geometry.validate_binding(meta["scene_binding"], meta["object_id"], meta["target_id"], self.backend.cache.clock())
                elif current.binding() != plan.world.binding():
                    raise AgentError("stale_plan", "Robot, scene or calibration changed after preparation")
                self._emit(execution_id, "running", {})
                executing = True
                self._engine.execute(plan, self.backend, cancel, lambda k, d: self._emit(execution_id, k, d))
                with self._cv:
                    if cancel.is_set():
                        raise AgentError("cancelled", "Cancelled before terminal commit")
                    self._record_locked(execution_id, "completed", {})
            except Exception as exc:
                error = exc.payload() if isinstance(exc, AgentError) else {"code": "internal_error", "message": type(exc).__name__}
                diagnostics=self.backend.feedback_diagnostics() if self._native else None
                stop = {"stop_confirmed": None, "reason": "No execution dispatched"}
                if executing:
                    try:
                        stop = self.backend.stop(error["code"])
                    except Exception as stop_error:
                        stop = {"stop_confirmed": False, "error": type(stop_error).__name__}
                kind = "cancelled" if error["code"] == "cancelled" else "failed"
                self._emit(execution_id, kind, {"error": error, "stop": stop,"feedback_diagnostics":diagnostics})
            finally:
                with self._cv:
                    self._cancels.pop(execution_id, None)

    def export_episode(self, execution_id: str) -> dict:
        with self._cv:
            task = self._status_locked(execution_id)
            if task["status"] not in TERMINAL:
                raise AgentError("task_running", "Export an episode after its terminal result")
            plan = json.loads(self._db.execute("SELECT data FROM plans WHERE plan_id=?", (task["plan_id"],)).fetchone()[0])
            rows = self._db.execute("SELECT seq, data FROM events WHERE execution_id=? ORDER BY seq", (execution_id,)).fetchall()
            return {"schema_version": getattr(self._engine, 'EPISODE_SCHEMA', "g1-actuator-episode-v1" if self._g1 else "g1-episode-v1"), "episode_id": execution_id,
                    "validation_scope": task["validation_scope"], "outcome": task["status"],
                    "human_interventions": [], "task": task, "plan": plan,
                    "events": [dict(json.loads(data), seq=seq) for seq, data in rows]}

    def close(self):
        with self._cv:
            if self._closed:
                return
            self._closing = True
            for cancel in self._cancels.values():
                cancel.set()
            self._cv.notify_all()
        self._thread.join(timeout=5)
        if self._thread.is_alive():
            # Retain the lease: another owner must not attach to a live worker.
            raise AgentError("shutdown_timeout", "Executor has not acknowledged shutdown")
        with self._cv:
            self._closed = True
            self._db.close()
            self._lease.close()
