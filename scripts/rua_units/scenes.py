"""Matched interventions. No number from this file is sent to the ASR engine."""

from dataclasses import replace
from itertools import permutations
from unittest.mock import patch

from rua_bearing import scenes
from .listening import number

SEED = 604512
PARTS = ("pilot", "held")
ARMS = ("plain", "metric", "check")
DISTANCES = (11, 17, 14, 13, 18, 16, 12, 15, 19, 14, 10, 17)


def edit(which, index, n):
    word = number(n)
    if which == "pause":
        return ("先不要放，暂停。", f"刚才的{word}厘米取消，保持不动。")[index % 2]
    time = "第一次" if which == "first" else "最后一次"
    return (
        f"按它{time}移动的方向放，间隔{word}厘米。",
        f"改成{word}公分，顺着它{time}滑动的方向。",
        f"留出{word}厘米，方向以它{time}移动为准。",
        f"沿它{time}移动的方向，改成{word}厘米。",
    )[index % 4]


def groups(part):
    if part == "pilot":
        known = scenes.groups("novel")
        return [known[k] for k in (0, 3)]
    if part != "held":
        raise ValueError("Unknown split")
    with patch.object(scenes, "SEED", SEED):
        layouts = scenes.groups("novel")
    out = []
    for i, (rows, n) in enumerate(zip(layouts, DISTANCES, strict=True)):
        group = []
        for item in rows:
            c = item.case
            changed = (*c.changed[:3], n)
            updated = replace(
                c, edit=edit(item.which, i, n), changed=changed, split="quantity"
            )
            group.append(
                replace(
                    item,
                    case=updated,
                    voice=(i + 2) % 5,
                    speed=(0.92, 1.08, 0.97, 1.03)[i % 4],
                )
            )
        out.append(group)
    return out


def order(item):
    return list(permutations(ARMS))[item.case.index % 6]
