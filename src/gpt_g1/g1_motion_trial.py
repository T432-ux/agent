"""Fixed, sub-degree wrist commissioning through the persistent G1 skill runtime.

This is not a pick/place executor. No imported absolute targets, mode switching,
gripper commands or automatic retries. The optional stop probe cancels a hold
at the returned position; it does not validate braking during a loaded move.
"""
from __future__ import annotations

from contextlib import ExitStack
from datetime import datetime, timezone
import fcntl
import importlib
import json
from pathlib import Path
import signal
import threading
import time

import numpy as np

from .agent_contracts import AgentError, TERMINAL
from .agent_memory import timing_summary, write_json
from .agent_runtime import AgentRuntime
from .g1_backend import G1Backend
from .g1_collision import CollisionChecker
from .g1_feedback import FeedbackCache, arm_positions, validate_parts
from .g1_kinematics import G1Kinematics
from .g1_transport import NativeG1Transport

EXCURSION_RAD = .015
LIMITS = {"velocity": .01, "acceleration": .02, "jerk": .08}


def trial_request(world, *, hold=False):
    start = list(arm_positions(world["state"], "right"))
    goals = []
    for delta in ((0.,) if hold else (EXCURSION_RAD / 2, EXCURSION_RAD, 0.)):
        goal = list(start)
        goal[6] += delta
        goals.append({"kind": "joint_path", "waypoints_rad": [goal], "timeout_s": 2})
    return {"skill_id": "g1.sequence.right.v1", "observation_id": world["observation_id"],
            "constraints": {"allowed_parts": ["right_arm"], "plan_ttl_s": 10}, "steps": goals}


def preview_wrist(state, kinematics, srdf):
    positions = kinematics.positions_from_state(state)
    before = kinematics.forward(positions)
    checker = CollisionChecker(kinematics, srdf)
    baseline = checker.check(positions)
    if baseline["missing_geometry"]:
        raise AgentError("missing_geometry", "Cannot check the moving URDF links")
    end = dict(positions)
    name = kinematics.names["right"][6]
    end[name] += EXCURSION_RAD
    low, high = kinematics.limits("right")
    if not all(a <= positions[n] <= b for n, a, b in zip(kinematics.names["right"], low, high)) or end[name] > high[6]:
        raise AgentError("joint_limit", "The measured wrist or bounded endpoint is outside URDF limits")
    after = kinematics.forward(end)
    affected = {link for link in before if not np.allclose(before[link], after[link], atol=1e-10, rtol=0)}
    for delta in np.linspace(0, EXCURSION_RAD, 16):
        pose = dict(positions)
        pose[name] += float(delta)
        report = checker.check(pose)
        if any(affected.intersection(c["pair"]) for c in report["collisions"]):
            raise AgentError("wrist_collision_bound", "Moving wrist links intersect another URDF bound")
    return {"side": "right", "joint": 7, "max_excursion_rad": EXCURSION_RAD,
            "motion_limits": LIMITS, "moving_links": sorted(affected), "samples_checked": 16,
            "baseline_static_bound_overlaps": baseline["collisions"],
            "scope": "moving_URDF_links_only; external scene and installed gripper are not certified",
            "tcp_calibration_required_for_this_joint_trial": False,
            "pick_place_ready": False}


class WristTransport(NativeG1Transport):
    """Transport-level envelope remains enforced even if the plan is changed."""
    baseline = None

    def open(self, *, cameras=True):
        super().open(cameras=cameras)
        if self.can_command:
            # Establish both publishers before any movement or cancellation.
            for topic, module, name in (
                ("/wbc/joint_position_control", "genie_msgs_pb.msg.JointPositionControl_pb2", "JointPositionControl"),
                ("/wbc/motion_stop", "genie_msgs_pb.msg.MotionStop_pb2", "MotionStop"),
            ):
                cls = getattr(importlib.import_module(module), name)
                self._publishers[topic] = self._node.create_publisher(topic, cls, self._dds.qos(depth=1))
                self.publisher_count += 1

    def arm_target(self, side, positions, lifetime=.15):
        if side != "right" or self.baseline is None or len(positions) != 7:
            raise AgentError("trial_scope", "Only the measured right wrist trial is enabled")
        delta = np.asarray(positions) - np.asarray(self.baseline)
        if (not np.isfinite(delta).all() or np.max(np.abs(delta[:6])) > .001
                or not -.001 <= delta[6] <= EXCURSION_RAD + .001):
            raise AgentError("trial_scope", "Command exceeds the sub-degree wrist envelope")
        return super().arm_target(side, positions, lifetime)

    def gripper_target(self, side, target):
        raise AgentError("trial_scope", "The wrist trial cannot command a gripper")


class WristBackend(G1Backend):
    def __init__(self, cache, transport, kinematics, baseline, *, scope="hardware_motion_trial"):
        super().__init__(cache, transport, kinematics, scope=scope, motion_limits=LIMITS,
                         tracking_error_rad=.012, endpoint_error_rad=.001)
        self.baseline = {side: np.array(arm_positions(baseline, side)) for side in ("left", "right")}
        self.samples = []
        self.stop_probe = False

    def _guard(self):
        state = self.cache.snapshot(("arms", "motion"))
        measured = {side: np.array(arm_positions(state, side)) for side in ("left", "right")}
        delta = {side: measured[side] - self.baseline[side] for side in measured}
        self.samples.append({"monotonic_s": self.cache.clock(), "source_stamp_ns": state["arms"]["source_stamp_ns"],
                             "left_rad": measured["left"].tolist(), "right_rad": measured["right"].tolist()})
        if (np.max(np.abs(delta["left"])) > .004 or np.max(np.abs(delta["right"][:6])) > .004
                or not -.004 <= delta["right"][6] <= EXCURSION_RAD + .004):
            raise AgentError("trial_feedback_envelope", "Measured motion exceeded the wrist trial envelope")

    def move(self, side, path, timeout_s, cancel, emit, evidence_guard=None):
        if side != "right" or any(a > b for a, b in zip(path.derivative_limits, LIMITS.values())):
            raise AgentError("trial_scope", "Unexpected arm or derivative limits")
        def guard():
            self._guard()
            if evidence_guard:
                evidence_guard()
        def record(kind, data):
            emit(kind, data)
            if self.stop_probe and kind == "command_sent":
                cancel.set()  # Deterministic cancellation of a stationary hold.
        return super().move(side, path, timeout_s, cancel, record, guard)


def save_frames(transport, output):
    output.mkdir()
    metadata = {}
    for name, row in transport.camera_frames().items():
        row = dict(row)
        payload = row.pop("payload")
        suffix = "jpg" if row["encoding"] == "JPEG" else "bin"
        (output / f"{name}.{suffix}").write_bytes(payload)
        metadata[name] = row
    write_json(output / "frames.json", metadata)


def run_trial(config, root, output, *, execute=False):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    interrupted = threading.Event()
    old_handlers = {sig: signal.signal(sig, lambda *_: interrupted.set()) for sig in (signal.SIGINT, signal.SIGTERM)}
    report = {"schema_version": "g1-wrist-trial-v1", "started_at": datetime.now(timezone.utc).isoformat(),
              "execute_requested": execute, "ok": False, "model_requests_during_skill": 0,
              "hardware_execution_ready": False, "pick_place_executed": False}
    cache = FeedbackCache(history_size=1024)
    transport = WristTransport(config, cache, output / "native_logs", commands_enabled=execute)
    backend = None
    try:
        with ExitStack() as stack:
            lease = stack.enter_context((root / "runs" / "g1_wrist_trial.lock").open("a"))
            try:
                fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise AgentError("trial_in_use", "Another wrist trial owns the robot connection") from None
            stack.callback(cache.close)
            stack.callback(transport.close)
            transport.open()
            warmup = time.monotonic() + 1.0
            while time.monotonic() < warmup:
                if interrupted.wait(.02):
                    raise AgentError("cancelled", "Cancelled before any commands")
            state = validate_parts(cache, "right", arm=True)
            cache.snapshot(("head", "waist", "left", "right"))
            write_json(output / "initial_state.json", state)
            save_frames(transport, output / "before")
            kinematics = G1Kinematics(root / config["urdf"])
            report["preview"] = preview_wrist(state, kinematics, root / config["srdf"])
            write_json(output / "preview.json", report["preview"])
            if execute:
                transport.baseline = list(arm_positions(state, "right"))
                backend = WristBackend(cache, transport, kinematics, state)
                runtime = stack.enter_context(AgentRuntime(output / "runtime", backend))
                for phase, probe in (("roundtrip", False), ("stationary_stop_probe", True)):
                    if interrupted.is_set():
                        raise AgentError("cancelled", "Interrupted before next trial phase")
                    backend.stop_probe = probe
                    world = runtime.observe_scene()
                    plan = runtime.prepare_skill(trial_request(world, hold=probe))
                    task = runtime.start_skill(plan["plan_id"], phase)
                    execution_id, cursor = task["execution_id"], 0
                    deadline = time.monotonic() + 45
                    cancellation_requested = False
                    while task["status"] not in TERMINAL:
                        if (interrupted.is_set() or time.monotonic() > deadline) and not cancellation_requested:
                            runtime.cancel_task(execution_id)
                            cancellation_requested = True
                        events = runtime.wait_for_events(execution_id, cursor, .1)
                        if events:
                            cursor = events[-1]["seq"]
                        task = runtime.get_task_status(execution_id)
                    episode = runtime.export_episode(execution_id)
                    write_json(output / f"{phase}_episode.json", episode)
                    report[phase] = {"task": task, "timing": timing_summary(episode["events"], "hardware_motion_trial")}
                    if probe:
                        if task["status"] != "cancelled" or task.get("stop", {}).get("stop_confirmed") is not True:
                            raise AgentError("stop_not_confirmed", "Stationary hold cancellation did not confirm STOP")
                    elif task["status"] != "completed":
                        raise AgentError("trial_incomplete", json.dumps(task.get("error")))
                final = cache.snapshot(("arms", "motion"))
                report["final_right_error_rad"] = max(abs(a-b) for a, b in zip(arm_positions(final, "right"), transport.baseline))
                excursion = max(row["right_rad"][6] - transport.baseline[6] for row in backend.samples)
                report["observed_wrist_excursion_rad"] = excursion
                if excursion < .8 * EXCURSION_RAD or report["final_right_error_rad"] > .002:
                    raise AgentError("trial_motion_not_verified", "Measured excursion or return did not satisfy the trial")
            report["final_state"] = cache.snapshot()
            save_frames(transport, output / "after")
            report["ok"] = True
    except Exception as exc:
        report["error"] = exc.payload() if isinstance(exc, AgentError) else {"type": type(exc).__name__, "message": str(exc)}
    finally:
        if backend is not None:
            write_json(output / "motion_samples.json", backend.samples)
        report.update(commands_sent=transport.command_count, publishers_created=transport.publisher_count,
                      ended_at=datetime.now(timezone.utc).isoformat(), output=str(output))
        write_json(output / "report.json", report)
        for sig, handler in old_handlers.items():
            signal.signal(sig, handler)
    return report
