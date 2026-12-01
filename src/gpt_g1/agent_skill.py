"""Locally advancing pick/place skill. No model calls, code generation or SDK."""
from __future__ import annotations

import math
import threading
import time
import uuid

from .agent_backend import Backend
from .agent_contracts import Action, AgentError, PreparedPlan, SkillRequest, WorldState
from .agent_trajectory import interpolate

STAGES = ("approach", "close_and_verify", "lift_and_transport", "place_and_support",
          "release", "withdraw_and_verify", "return_to_start")


def prepare(request: SkillRequest, world: WorldState, session_id: str) -> PreparedPlan:
    world.require_fresh(time.monotonic())
    if world.identity.validation_scope != "simulation_only":
        raise AgentError("unsupported_backend", "Only synthetic scene planning is implemented")
    if world.held_object_id is not None:
        raise AgentError("precondition_failed", "This skill must start with an empty gripper")
    obj, target = world.entity(request.object_id), world.entity(request.target_id)
    if obj.kind != "graspable" or target.kind != "container":
        raise AgentError("invalid_target", "Expected a graspable object and a container")
    if any(a >= b for a, b in zip(obj.size_m, target.size_m)):
        raise AgentError("invalid_target", "Synthetic object does not fit the container")
    grasp, place = obj.position_m, target.position_m
    pregrasp = (grasp[0], grasp[1], grasp[2] + .10)
    height = max(grasp[2], place[2]) + .18
    lifted = (grasp[0], grasp[1], height)
    preplace = (place[0], place[1], height)
    withdraw = (place[0], place[1], height + .05)

    def move(name, points, hold=False):
        return Action(name, "move", interpolate(points), hold)

    actions = [Action("open", "open"), move("approach", [world.tcp_position_m, pregrasp, grasp]),
               Action("close", "close"), move("transport", [grasp, lifted, preplace], True),
               move("place", [preplace, place], True), Action("release", "release", require_hold=True),
               move("withdraw", [place, withdraw])]
    if request.constraints.return_to_start:
        actions.extend([move("return", [withdraw, world.tcp_position_m]),
                        Action("restore_gripper", "restore_gripper")])
    return PreparedPlan("plan_" + uuid.uuid4().hex, session_id, request, world,
                        time.monotonic(), tuple(actions))


def execute(plan: PreparedPlan, backend: Backend, cancel: threading.Event, emit) -> None:
    """All command and detector calls run on the single executor thread.

    Resampling ambiguous evidence is bounded; no automatic regrasp, release or
    motion replay is attempted. New trajectories require a new prepared plan.
    """
    constraints = plan.request.constraints
    object_id = plan.request.object_id
    actions = {action.name: action for action in plan.actions}
    latest_sequence = 0

    def check_cancel():
        if cancel.is_set():
            raise AgentError("cancelled", "Cancellation requested")

    def validate(feedback, *, hold=False):
        nonlocal latest_sequence
        check_cancel()
        feedback.require_valid(time.monotonic())
        if feedback.sequence <= latest_sequence:
            raise AgentError("repeated_feedback", "Feedback source did not advance")
        latest_sequence = feedback.sequence
        if hold and feedback.held_object_id != object_id:
            raise AgentError("grasp_lost", "Object is no longer held; dependent motion stopped")

    def verify(predicate, name, initial=None, hold=False):
        for attempt in range(1, constraints.verification_attempts + 1):
            check_cancel()
            feedback = initial if attempt == 1 and initial is not None else backend.feedback()
            # perform() returns a new sample after its last guard call.
            validate(feedback, hold=hold)
            if predicate(feedback):
                emit(name, {"feedback_sequence": feedback.sequence, "attempt": attempt})
                return feedback
            emit("verification_pending", {"predicate": name, "attempt": attempt})
            if attempt < constraints.verification_attempts:
                cancel.wait(.005)
        raise AgentError("predicate_failed", f"Evidence not confirmed: {name}")

    def action(name):
        item = actions[name]
        # Guard dependencies immediately before dispatch, as well as in motion.
        validate(backend.feedback(), hold=item.require_hold)
        emit("command_requested", {"action": name})
        result = backend.perform(item, cancel, constraints.action_timeout_s,
                                 lambda f: validate(f, hold=item.require_hold),
                                 lambda data: emit("command_sent", data))
        emit("command_returned", {"action": name, "feedback_sequence": result.sequence})
        return result

    def move(name):
        result = action(name)
        endpoint = actions[name].path.waypoints[-1]
        return verify(lambda f: math.dist(f.tcp_position_m, endpoint) <= 1e-5,
                      "target_reached", result, hold=actions[name].require_hold)

    def stage(name, fn):
        check_cancel()
        emit("stage_started", {"stage": name})
        fn()
        check_cancel()
        emit("stage_completed", {"stage": name})

    def approach():
        verify(lambda f: f.gripper_open, "gripper_open_verified", action("open"))
        reached = move("approach")
        if not reached.aligned:
            raise AgentError("predicate_failed", "Grasp alignment not verified")
        emit("alignment_verified", {"feedback_sequence": reached.sequence})

    def close():
        verify(lambda f: f.held_object_id == object_id and not f.gripper_open,
               "grasp_verified", action("close"))

    def place():
        move("place")
        verify(lambda f: f.supported, "object_supported", hold=True)

    def release():
        # Support must still be present at release time.
        verify(lambda f: f.supported, "support_rechecked", hold=True)
        verify(lambda f: f.released and f.gripper_open and f.held_object_id is None,
               "release_verified", action("release"))

    def withdraw():
        move("withdraw")
        verify(lambda f: f.inside_target and f.stable and f.released and f.held_object_id is None,
               "task_verified")

    def restore():
        move("return")
        verify(lambda f: f.gripper_open == plan.world.gripper_open,
               "initial_gripper_restored", action("restore_gripper"))
        verify(lambda f: f.inside_target and f.stable and f.held_object_id is None,
               "task_verified")

    backend.begin(plan)
    stage("approach", approach)
    stage("close_and_verify", close)
    stage("lift_and_transport", lambda: move("transport"))
    stage("place_and_support", place)
    stage("release", release)
    stage("withdraw_and_verify", withdraw)
    if constraints.return_to_start:
        stage("return_to_start", restore)
