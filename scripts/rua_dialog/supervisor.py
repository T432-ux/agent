"""Invalidate a stale reach at the observation boundary. Simulation only.

New instructions can interrupt any stage. Only a verified open, initial
approach can return towards its measured start pose for one fresh decision.
No answer or continuation from the superseded child is ever reused.
"""

from hashlib import sha256
import json
import re
from time import monotonic_ns

import numpy as np

from rua_dojo.agent import serial
from rua_dojo.arm import Arm, Blocked, controls, SIDES, stride
from rua_dojo_follow.agent import Controller

STOP = re.compile(
    r"\b(?:stop|halt|pause|abort|cancel|freeze|wait|hold on|do not|don['’]t)\b"
    r"|停|别动|取消|不要|等一下|等一等|等等|别再|中止|先别",
    re.I,
)
MAX_RETURN = 40


def hold(state):
    # Preserve all observed positions including the passive arm and both grippers.
    return {
        side + "_" + name: np.asarray(state[side + "_" + name], dtype=float).copy()
        for side in SIDES
        for name in ("arm_joint_state", "ee_joint_state")
    }


class Supervisor:
    def __init__(
        self, release, folder, reaction, *, factory=Controller, clock=monotonic_ns
    ):
        if reaction not in ("brake", "refresh"):
            raise ValueError("Unsupported interruption behavior")
        self.release = release
        self.folder = folder
        self.reaction = reaction
        self.factory = factory
        self.clock = clock
        self.terminal = None
        self.child = None
        self.words = None
        self.joint_home = None
        self.arm = None
        self.tick = 0
        self.part = -1
        self.back = 0
        self.still = 0
        self.eligible = True
        self.revised = False

    def _new(self):
        self.part += 1
        folder = self.folder / f"part-{self.part}"
        folder.mkdir()
        self.child = self.factory(self.release, folder)

    def _active(self, obs, row):
        action = self.child.step(obs)
        self.terminal = self.child.terminal
        self.eligible = self.eligible and self.child.phase == "approach"
        row.update(
            event="policy",
            stage=self.child.phase,
            part=self.part,
            offset=self.child.t - 1,
        )
        return action

    def _return_arm(self, state):
        amounts = {}
        for side in SIDES:
            if float(state[side + "_ee_joint_state"][0]) < 0.98:
                raise Blocked("Gripper no longer open")
            actual = np.asarray(state[side + "_arm_joint_state"], dtype=float)
            amounts[side] = float(np.max(np.abs(actual - self.joint_home[side])))
        if min(amounts.values()) > 0.020:
            raise Blocked("Both arms are displaced")
        side = max(amounts, key=amounts.get)
        return Arm.observe(side, state)

    def _retract(self, obs, row):
        state = obs["state"]
        arm = self.arm
        side = arm.side
        if self.back >= MAX_RETURN:
            raise Blocked("Could not recover start pose")
        q, _ = arm.measured(state)
        if any(float(state[s + "_ee_joint_state"][0]) < 0.98 for s in SIDES):
            raise Blocked("Unexpected closing gripper")
        for other in SIDES:
            if (
                other != side
                and np.max(
                    abs(self.joint_home[other] - state[other + "_arm_joint_state"])
                )
                > 0.025
            ):
                raise Blocked("Passive arm moved")
        target = self.joint_home[side]
        error = float(np.max(abs(q - target)))
        self.still = self.still + 1 if error < 0.009 else 0
        if self.still >= 2:
            self.arm = None
            self._new()
            return self._active(obs, row)
        command = stride(q, target, 0.084)
        if arm.clearance(command, 0.044) < 0.00015:
            raise Blocked("Return leaves the open path")
        self.back += 1
        row.update(event="withdraw", side=side, error=error)
        return controls(state, side, command, 1.0)

    def next(self, obs, row):
        text = obs["instruction"]
        if not isinstance(text, str) or not text.strip():
            raise Blocked("Missing instruction")
        if STOP.search(text):
            raise Blocked("User requested a stop")
        if self.words is None:
            self.words = text
            self.joint_home = {
                s: np.asarray(obs["state"][s + "_arm_joint_state"], dtype=float).copy()
                for s in SIDES
            }
            self._new()
        elif self.words != text:
            # This branch runs before any call to the previous controller.
            if self.reaction == "brake":
                raise Blocked("Changed instruction")
            if not self.eligible or self.revised:
                raise Blocked("No fresh reach after contact or repeated revision")
            self.words = text
            self.revised = True
            self.child = None
            self.arm = self._return_arm(obs["state"])
            row.update(event="freeze", side=self.arm.side)
            return hold(obs["state"])
        if self.arm is not None:
            return self._retract(obs, row)
        return self._active(obs, row)

    def step(self, obs):
        started = self.clock()
        if self.terminal:
            raise RuntimeError("No command after termination")
        row = dict(tick=self.tick, started=started, words=obs["instruction"])
        try:
            result = self.next(obs, row)
        except Blocked as exc:
            result = None
            self.terminal = "stopped"
            row.update(event="stop", reason=str(exc))
        row.update(
            decided=self.clock(),
            state=obs["state"],
            terminal=self.terminal,
            action=result,
        )
        row["images"] = {
            k: sha256(np.ascontiguousarray(v["color"])).hexdigest()
            for k, v in obs["vision"].items()
        }
        row["done"] = self.clock()
        self.record(row)
        self.tick += 1
        return result

    def record(self, row):
        with (self.folder / "supervisor.jsonl").open("a", encoding="utf8") as f:
            f.write(
                json.dumps(
                    row,
                    ensure_ascii=False,
                    allow_nan=False,
                    default=serial,
                    separators=(",", ":"),
                )
                + "\n"
            )
