"""Veto inconsistent proposals using the project's coarse, public RGB appearance checks."""

import re
import time

import numpy as np

from gpt_g1.agent_policy import visual_conflict
from gpt_g1.g1_measure import _color_hint
from runtime import Controller, MAX_AGE_MS


def describe_pair(shot, pair):
    measured = []
    for key in pair:
        region = shot.regions[key]
        x, y, w, h = region.box
        # Use a central, visible patch to avoid the rim, shadows and outlines.
        block = shot.rgb[
            y + 3 * h // 8 : y + 5 * h // 8, x + 3 * w // 8 : x + 5 * w // 8
        ]
        samples = block.reshape(-1, 3)
        color = (
            _color_hint(samples, np.median(samples, axis=0).astype(int).tolist())
            if len(samples)
            else None
        )
        measured.append(
            dict(
                ref=key,
                role="container" if region.kind == "tray" else "graspable",
                color_hint=color,
            )
        )
    return measured


def conflict(query, pair):
    # Use only the latest explicit positive requirements. Do not reinterpret
    # negations, choose an alternate key, or consult private object identities.
    if len(query.instruction) != 1 or query.holding or not pair or pair == "XX":
        return None
    if not all(k in query.current.regions for k in pair):
        return None
    text = re.sub(r"\btray\b", "container", query.instruction[0], flags=re.I).replace(
        "托盘", "容器"
    )
    measured = describe_pair(query.current, pair)
    problem = visual_conflict(text, measured)
    if not problem or problem["code"] != "unmatched_appearance":
        return None
    return dict(selected=measured, conflict=problem)


class CheckedController(Controller):
    """One opportunity to correct a contradiction, then a distinct blocked stop."""

    evaluate = staticmethod(conflict)

    @staticmethod
    def correction(reason):
        return (
            "The proposed colors do not match the requested roles. Inspect again. "
            "Return XX when a required color is missing or uncertain."
        )

    def __init__(self, *args, guard=True, **kw):
        super().__init__(*args, **kw)
        self.guard = guard
        self.rejections = 0

    def accept(self, shot, actual):
        result = self.job.result()
        if (
            self.guard
            and result["epoch"] == self.epoch == self.query.epoch
            and result["captured"] == self.query.current.captured
            and result["holding"] == self.query.holding
            and (time.monotonic_ns() - result["captured"]) / 1e6 <= MAX_AGE_MS
        ):
            reason = self.evaluate(self.query, result["pair"])
            if reason:
                self.job = None
                self.requests.append(result)
                self.log(
                    "appearance_veto",
                    request=len(self.requests) - 1,
                    pair=result["pair"],
                    reason="Colors conflict with requested roles",
                    **reason,
                )
                self.rejections += 1
                if self.rejections > 1:
                    self.finish("vetoed", actual)
                else:
                    self.replace(actual, self.correction(reason))
                return
        super().accept(shot, actual)
