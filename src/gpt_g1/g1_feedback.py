"""Thread-safe, timestamp-aware G1 feedback cache; no SDK or network imports."""
from __future__ import annotations

from collections import deque
import copy
from dataclasses import dataclass
import math
import threading
import time

from .agent_contracts import AgentError

ARM_NAMES = tuple(f"{side}_arm_joint{i}" for side in ("left", "right") for i in range(1, 8))


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def stamp_ns(message):
    stamp = message.get("header", {}).get("stamp", {})
    try:
        sec, nano = int(stamp.get("sec", 0)), int(stamp.get("nanosec", 0))
    except (TypeError, ValueError):
        return None
    return sec * 10**9 + nano if sec >= 0 and 0 <= nano < 10**9 and sec + nano > 0 else None


class FeedbackCache:
    def __init__(self, clock=time.monotonic, history_size=256):
        self.clock = clock
        self.condition = threading.Condition(threading.RLock())
        self.generation = 0
        self._latest, self._history = {}, {}
        self.history_size = history_size
        self.errors = deque(maxlen=32)
        self.closed = False

    def ingest(self, topic: str, message: dict, *, received_s=None, source_ns=None):
        received = self.clock() if received_s is None else received_s
        if not isinstance(message, dict) or not finite(received):
            raise AgentError("invalid_feedback", "Expected a finite receipt time and message object")
        source = stamp_ns(message) if source_ns is None else source_ns
        with self.condition:
            if self.closed:
                return
            old = self._latest.get(topic)
            if old and received < old["received_monotonic_s"]:
                raise AgentError("receipt_regression", topic)
            changed = source is not None and (old is None or source != old["source_stamp_ns"])
            regressed = source is not None and old and old["source_stamp_ns"] is not None and source < old["source_stamp_ns"]
            self.generation += 1
            record = {"message": copy.deepcopy(message), "received_monotonic_s": received,
                      "source_stamp_ns": source, "sequence": self.generation,
                      "distinct_stamps": (old["distinct_stamps"] if old else 0) + int(changed),
                      "regressions": (old["regressions"] if old else 0) + int(bool(regressed)),
                      "receipt_gap_s": received-old['received_monotonic_s'] if old else 0.,
                      "maximum_receipt_gap_s": max(old.get('maximum_receipt_gap_s',0.),received-old['received_monotonic_s']) if old else 0.,
                      "last_source_advance_s": received if changed else (old["last_source_advance_s"] if old else None),
                      "callback_count": (old["callback_count"] if old else 0) + 1}
            self._latest[topic] = record
            self._history.setdefault(topic, deque(maxlen=self.history_size)).append(record)
            self.condition.notify_all()

    def snapshot(self, required=(), *, max_age_s=.35, allow_receipt_only=("motion",)):
        with self.condition:
            now = self.clock()
            result = copy.deepcopy(self._latest)
        for key, row in result.items():
            row["age_s"] = now - row["received_monotonic_s"]
            advance = row["last_source_advance_s"]
            row["advance_age_s"] = now - advance if advance is not None else None
            row["clock_evidence"] = "source_advancement_and_local_receipt" if row["source_stamp_ns"] else "local_receipt_only"
        for key in required:
            row = result.get(key)
            if row is None or not 0 <= row["age_s"] <= max_age_s:
                raise AgentError("stale_feedback", f"Missing or stale {key} feedback")
            if row["regressions"]:
                raise AgentError("source_regression", key)
            if row["source_stamp_ns"] is None and key in allow_receipt_only:
                continue  # Deployed MotionControlStatus has a zero source stamp.
            if row["distinct_stamps"] < 2 or row["advance_age_s"] is None or row["advance_age_s"] > max_age_s:
                raise AgentError("repeated_feedback", f"Source clock is missing or not advancing: {key}")
        return result

    def wait_after(self, generation, timeout_s=.02):
        with self.condition:
            self.condition.wait_for(lambda: self.generation > generation or self.closed, timeout_s)
            return self.generation

    def history(self, key):
        with self.condition:
            return copy.deepcopy(list(self._history.get(key, ())))

    def diagnostics(self):
        with self.condition:
            now=self.clock()
            return {'captured_monotonic_s':now,'freshness_limit_s':.35,
                'topics':{key:{'age_s':now-row['received_monotonic_s'],
                    'advance_age_s':now-row['last_source_advance_s'] if row['last_source_advance_s'] is not None else None,
                    'maximum_receipt_gap_s':row.get('maximum_receipt_gap_s'),
                    'receipt_gap_s':row.get('receipt_gap_s'), 'source_stamp_ns':row['source_stamp_ns'],
                    'callback_count':row['callback_count']} for key,row in self._latest.items()},
                'recent_errors':list(self.errors)}

    def close(self):
        with self.condition:
            self.closed = True
            self.condition.notify_all()


def arm_positions(state, side):
    if side not in ("left", "right"):
        raise AgentError("invalid_part", side)
    message = state.get("arms", {}).get("message", {})
    names, values = message.get("name"), message.get("position")
    sdk_names = tuple(f"Joint{i}_{s}" for s in ("l", "r") for i in range(1, 8))
    if (not isinstance(names, list) or len(names) != 14 or len(set(names)) != 14
            or not isinstance(values, list) or len(values) != 14 or not all(map(finite, values))):
        raise AgentError("invalid_joint_feedback", "Expected 14 named finite positions")
    if set(names) == set(ARM_NAMES):
        ordered = ARM_NAMES
    elif set(names) == set(sdk_names):
        ordered = sdk_names
    else:
        raise AgentError("invalid_joint_feedback", "Unknown joint names")
    indices = range(7) if side == "left" else range(7, 14)
    return tuple(float(values[names.index(ordered[i])]) for i in indices)


def validate_parts(cache: FeedbackCache, side: str, *, arm=False, gripper=False, expected_mode=1):
    if side not in ("left", "right"):
        raise AgentError("invalid_part", side)
    required = ["body"] + (["arms", "motion"] if arm else []) + ([side] if gripper else [])
    state = cache.snapshot(required)
    body = state["body"]["message"]
    if body.get(f"{side}_arm_estop") is not False:
        raise AgentError("actuator_estop", f"{side} arm emergency stop unknown or active")
    if arm:
        arm_positions(state, side)
        if body.get(f"{side}_arm_error") != 0 or body.get(f"{side}_arm_control") is not True:
            raise AgentError("actuator_fault", f"{side} arm unavailable")
        motion = state["motion"]["message"]
        if motion.get("mode") != expected_mode or motion.get("error_code") != 0:
            raise AgentError("motion_unavailable", "Unexpected motion mode/error; no automatic mode switching")
        if any(motion.get(key) for key in ("collision_pairs", "collision_pairs_1", "collision_pairs_2")):
            raise AgentError("motion_collision", "Controller reports collision pairs")
    if gripper:
        message = state[side]["message"]
        motors = message.get("end_state", [])
        if (body.get(f"{side}_end_error") != 0 or body.get(f"{side}_end_model") != "omnipicker"
                or message.get("controlled") is not True or message.get("name") != [f"{side}_gripper_joint1"]
                or len(motors) != 1 or motors[0].get("enable") is not True
                or motors[0].get("err_code") not in (None, 0) or motors[0].get("status") not in (0, 1, 2)
                or not finite(motors[0].get("position"))):
            raise AgentError("actuator_fault", f"{side} gripper feedback unavailable")
    # Other-part alarms remain visible in state; no global alarm gate.
    return state


@dataclass(frozen=True)
class DetectorEvidence:
    predicate: str
    value: bool | None
    object_id: str
    target_id: str | None
    captured_monotonic_s: float
    source: str
    calibration_id: str
    frame: str = "base_link"


class EvidenceStore:
    """Results supplied by independent detectors; gripper closure is not a grasp."""
    def __init__(self, clock=time.monotonic):
        self.clock, self._lock, self._items = clock, threading.Lock(), {}

    def update(self, evidence: DetectorEvidence):
        if ((evidence.value is not None and type(evidence.value) is not bool)
                or not finite(evidence.captured_monotonic_s) or not evidence.source or not evidence.calibration_id):
            raise AgentError("invalid_evidence", "Invalid detector value/time")
        with self._lock:
            key = (evidence.predicate, evidence.object_id, evidence.target_id)
            previous = self._items.get(key)
            if previous and evidence.captured_monotonic_s < previous.captured_monotonic_s:
                raise AgentError("evidence_regression", "Old detector results cannot overwrite newer evidence")
            self._items[key] = evidence

    def require(self, predicate, object_id, target_id, calibration_id, max_age_s=.5):
        with self._lock:
            evidence = self._items.get((predicate, object_id, target_id))
        if (evidence is None or evidence.calibration_id != calibration_id or evidence.frame != "base_link"
                or not 0 <= self.clock() - evidence.captured_monotonic_s <= max_age_s or evidence.value is not True):
            raise AgentError("evidence_missing", f"Fresh independent {predicate} evidence is required")
        return evidence
