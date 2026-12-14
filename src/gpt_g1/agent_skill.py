"""Compose object-independent actions on the single-owner Cartesian simulator."""
from __future__ import annotations

import math
import threading
import time
import uuid

from .agent_backend import Backend
from .agent_contracts import Action, AgentError, MotionRequest, PreparedPlan, SkillRequest, WorldState
from .agent_motion import motion_evidence, motion_points
from .agent_placement import placement_evidence, placement_point
from .agent_trajectory import interpolate

STAGES = ("approach", "close_and_verify", "lift_and_transport", "place_and_support",
          "release", "withdraw_and_verify", "return_to_start")
MOTION_STAGES = ("approach", "close_and_verify", "follow_path", "check_support",
                 "release", "withdraw_and_verify", "return_to_start")


def _motion(name, *points, hold=False):
    return Action(name, "move", interpolate(list(points)), hold)


def approach_and_grasp(start, grasp):
    pregrasp = (grasp[0], grasp[1], grasp[2] + .10)
    return (Action("open", "open"), _motion("approach", start, pregrasp, grasp), Action("close", "close"))


def transfer_and_release(grasp, place):
    height = max(grasp[2], place[2]) + .18
    lift = (grasp[0], grasp[1], height)
    above = (place[0], place[1], height)
    return (_motion("transport", grasp, lift, above, hold=True),
            _motion("place", above, place, hold=True), Action("release", "release", require_hold=True))


def withdraw_and_restore(grasp, place, return_point=None):
    clear = (place[0], place[1], max(grasp[2], place[2]) + .18 + .05)
    actions = (_motion("withdraw", place, clear),)
    if return_point is not None:
        actions += (_motion("return", clear, return_point), Action("restore_gripper", "restore_gripper"))
    return actions


def prepare(request: SkillRequest | MotionRequest, world: WorldState, session_id: str) -> PreparedPlan:
    world.require_fresh(time.monotonic())
    if world.identity.validation_scope != "simulation_only":
        raise AgentError("unsupported_backend", "Only synthetic scene planning is implemented")
    if world.held_object_id is not None:
        raise AgentError("precondition_failed", "This skill must start with an empty gripper")
    grasp = world.entity(request.object_id).position_m
    start = world.tcp_position_m
    if isinstance(request, MotionRequest):
        points = motion_points(world, request)
        place = points[-1]
        # Each leg has two knots, so the interpolator stops exactly at every requested corner.
        transfer = tuple(_motion(f"move_by_{i}", a, b, hold=True)
                         for i, (a, b) in enumerate(zip(points, points[1:]), 1))
        transfer += (Action("release", "release", require_hold=True),)
    else:
        place = placement_point(world, request)
        transfer = transfer_and_release(grasp, place)
    actions = (approach_and_grasp(start, grasp)
               + transfer
               + withdraw_and_restore(grasp, place, start if request.constraints.return_to_start else None))
    return PreparedPlan("plan_" + uuid.uuid4().hex, session_id, request, world, time.monotonic(), actions)


class Manipulation:
    """Bound local operations share the feedback cursor, cancellation and motion guards."""

    def __init__(self, plan: PreparedPlan, backend: Backend, cancel: threading.Event, emit):
        self.plan = plan
        self.backend = backend
        self.cancel = cancel
        self.emit = emit
        self.constraints = plan.request.constraints
        self.actions = {action.name: action for action in plan.actions}
        self.latest_sequence = 0

    def check_cancel(self):
        if self.cancel.is_set():
            raise AgentError("cancelled", "Cancelled before dispatch")

    def validate(self, feedback, *, hold=False):
        self.check_cancel()
        feedback.require_valid(time.monotonic())
        if feedback.sequence <= self.latest_sequence:
            raise AgentError("repeated_feedback", "Feedback source did not advance")
        self.latest_sequence = feedback.sequence
        if hold and feedback.held_object_id != self.plan.request.object_id:
            raise AgentError("grasp_lost", "Object is no longer held; dependent motion stopped")

    def verify(self, predicate, name, initial=None, hold=False):
        attempts = self.constraints.verification_attempts
        for attempt in range(1, attempts + 1):
            self.check_cancel()
            feedback = initial if attempt == 1 and initial is not None else self.backend.feedback()
            self.validate(feedback, hold=hold)
            if predicate(feedback):
                self.emit(name, {"feedback_sequence": feedback.sequence, "attempt": attempt})
                return feedback
            self.emit("verification_pending", {"predicate": name, "attempt": attempt})
            if attempt < attempts:
                self.cancel.wait(.005)
        raise AgentError("predicate_failed", f"Evidence not confirmed: {name}")

    def action(self, name):
        item = self.actions[name]
        self.validate(self.backend.feedback(), hold=item.require_hold)
        self.emit("command_requested", {"action": name})
        result = self.backend.perform(item, self.cancel, self.constraints.action_timeout_s,
                                      lambda f: self.validate(f, hold=item.require_hold),
                                      lambda data: self.emit("command_sent", data))
        self.emit("command_returned", {"action": name, "feedback_sequence": result.sequence})
        return result

    def move(self, name):
        result = self.action(name)
        endpoint = self.actions[name].path.waypoints[-1]
        return self.verify(lambda f: math.dist(f.tcp_position_m, endpoint) <= 1e-5,
                           "target_reached", result, hold=self.actions[name].require_hold)

    def stage(self, name, fn):
        self.check_cancel()
        self.emit("stage_started", {"stage": name})
        fn()
        self.check_cancel()
        self.emit("stage_completed", {"stage": name})

    def approach(self):
        self.verify(lambda f: f.gripper_open, "gripper_open_verified", self.action("open"))
        reached = self.move("approach")
        if not reached.aligned:
            raise AgentError("predicate_failed", "Grasp alignment not verified")
        self.emit("alignment_verified", {"feedback_sequence": reached.sequence})

    def grasp(self):
        self.verify(lambda f: f.held_object_id == self.plan.request.object_id and not f.gripper_open,
                    "grasp_verified", self.action("close"))

    def transport(self):
        self.move("transport")

    def follow_path(self):
        request = self.plan.request
        for i, delta in enumerate(request.moves_mm, 1):
            name = f"move_by_{i}"
            feedback = self.move(name)
            observed = self.backend.observe()
            observed.require_fresh(time.monotonic())
            endpoint = self.actions[name].path.waypoints[-1]
            evidence = motion_evidence(self.plan.world, observed, request, endpoint, step=i, held=True)
            self.emit("motion_step", dict(evidence, index=i, delta_mm=list(delta),
                                          feedback_sequence=feedback.sequence))
            if not evidence["verified"]:
                raise AgentError("motion_mismatch", f"Body pose mismatch at move {i}")

    def place(self):
        self.move("place")
        self.check_support()

    def check_support(self):
        self.verify(lambda f: f.supported, "object_supported", hold=True)

    def release(self):
        self.verify(lambda f: f.supported, "support_rechecked", hold=True)
        self.verify(lambda f: f.released and f.gripper_open and f.held_object_id is None,
                    "release_verified", self.action("release"))

    def verify_result(self):
        def confirmed(feedback):
            current = self.backend.observe()
            current.require_fresh(time.monotonic())
            if isinstance(self.plan.request, MotionRequest):
                name = f"move_by_{len(self.plan.request.moves_mm)}"
                endpoint = self.actions[name].path.waypoints[-1]
                evidence = motion_evidence(self.plan.world, current, self.plan.request, endpoint,
                                           step=len(self.plan.request.moves_mm), held=False)
                self.emit("motion_checked", evidence)
                return (feedback.stable and feedback.released and feedback.held_object_id is None
                        and evidence["verified"])
            evidence = placement_evidence(self.plan.world, current, self.plan.request)
            self.emit("placement_checked", evidence)
            return (feedback.stable and feedback.released and feedback.held_object_id is None
                    and (self.plan.request.relation != "inside" or feedback.inside_target)
                    and evidence["verified"])

        self.verify(confirmed, "task_verified")

    def withdraw(self):
        self.move("withdraw")
        self.verify_result()

    def restore(self):
        self.move("return")
        self.verify(lambda f: f.gripper_open == self.plan.world.gripper_open,
                    "initial_gripper_restored", self.action("restore_gripper"))
        self.verify_result()


def execute(plan: PreparedPlan, backend: Backend, cancel: threading.Event, emit) -> None:
    """Keep a checked pick and release atomic across model turns."""
    op = Manipulation(plan, backend, cancel, emit)
    backend.begin(plan)
    motion = isinstance(plan.request, MotionRequest)
    middle = (op.follow_path, op.check_support) if motion else (op.transport, op.place)
    steps = (op.approach, op.grasp, *middle, op.release, op.withdraw, op.restore)
    stages = MOTION_STAGES if motion else STAGES
    for name, step in zip(stages, steps if op.constraints.return_to_start else steps[:-1]):
        op.stage(name, step)
