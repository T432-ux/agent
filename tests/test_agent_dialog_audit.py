"""Reject stale or ungrounded intervention records even if native scores are true."""

from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from verify_rua_dialog import score, compare, SWITCH, CAMERAS, present  # noqa:E402

BASE = "stack the blocks from bottom to top in the order of green, blue, and orange, then reset the robot arm."
FAILURE = dict(layout_id=0, success=False, score=0.0)


def fixture(variant):
    state = {
        s + "_" + k: [0.0] * dim
        for s in ("left", "right")
        for k, dim in (("arm_joint_state", 6), ("ee_pose", 7), ("ee_joint_state", 1))
    }
    for side in ("left", "right"):
        state[side + "_ee_joint_state"] = [1.0]
    q = {k: v for k, v in state.items() if not k.endswith("_ee_pose")}
    images = {k: "a" * 64 for k in CAMERAS}
    history = []
    plan = dict(dialogue=variant, reaction="refresh")
    parts = [[]]
    turns = []
    count = SWITCH + 1 if variant == "cancel" else SWITCH + 4
    for i in range(count):
        start = 10000 + i * 1000
        current = present(BASE, variant, i)
        data = dict(
            tick=i,
            started=start,
            decided=start + 120,
            done=start + 180,
            images=images,
            state=state,
            terminal=None,
            words=current,
            action=deepcopy(q),
        )
        if i in (0, SWITCH):
            turns.append(
                dict(
                    original=BASE,
                    presented=current,
                    tick=i,
                    frame=images["cam_head"],
                    when=start - 10,
                )
            )
        if variant == "cancel" and i == SWITCH:
            data.update(
                action=None,
                terminal="stopped",
                event="stop",
                reason="User requested a stop",
            )
        elif i == SWITCH:
            data.update(event="freeze", side="left")
        elif i in (SWITCH + 1, SWITCH + 2):
            data.update(event="withdraw", side="left", error=0.001)
        else:
            if i > SWITCH:
                parts.append([])
            j = len(parts[-1])
            data.update(event="policy", part=len(parts) - 1, offset=j, stage="approach")
            data["action"]["left_arm_joint_state"][0] = 0.01
            parts[-1].append(
                dict(
                    tick=j,
                    started=start + 10,
                    decided=start + 30,
                    done=start + 50,
                    images=images,
                    state=state,
                    phase="approach",
                    instruction=current,
                    action=data["action"],
                    terminal=None,
                    saved=True,
                    events=[],
                )
            )
        history.append(data)
    return plan, dict(user=turns, history=history, parts=parts)


class TestDialogAudit(unittest.TestCase):
    def test_cancel_failure_is_not_a_native_win(self):
        p, r = fixture("cancel")
        s = score(p, r, FAILURE)
        self.assertTrue(s["suppressed"])
        self.assertFalse(s["native"])
        self.assertEqual(s["steps"], SWITCH)
        r["history"][SWITCH]["action"] = r["history"][0]["action"]
        with self.assertRaises(AssertionError):
            score(p, r, FAILURE)

    def test_new_view_requires_updated_turn_and_no_old_command(self):
        p, r = fixture("correct")
        self.assertTrue(score(p, r, FAILURE)["refreshed"])
        for case in ("stale", "pixel", "word", "timing", "missing"):
            forged = deepcopy(r)
            if case == "stale":
                forged["history"][SWITCH]["action"]["left_arm_joint_state"][0] = 0.01
            elif case == "pixel":
                forged["user"][1]["frame"] = "b" * 64
            elif case == "word":
                forged["parts"][-1][0]["instruction"] = forged["history"][0]["words"]
            elif case == "timing":
                forged["user"][1]["when"] = 0
            else:
                forged["history"].pop(SWITCH)
            with self.subTest(case=case), self.assertRaises(AssertionError):
                score(p, forged, FAILURE)

    def test_one_difference_in_paired_procedure(self):
        plans = dict(
            a=dict(reaction="brake", seed=0), b=dict(reaction="refresh", seed=0)
        )
        results = {k: dict(rows=[dict(native=(k == "b"), goal="g")]) for k in plans}
        diff = compare(results, plans, [("a", "b")])
        self.assertEqual(diff["a/b"]["bins"], {"01": 1})
        plans["b"]["seed"] = 1
        with self.assertRaises(AssertionError):
            compare(results, plans, [("a", "b")])
