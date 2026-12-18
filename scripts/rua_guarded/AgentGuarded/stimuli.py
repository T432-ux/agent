"""Frozen external operator requests, absent from the controller process."""

from XPolicyLab.policy.AgentUpright.stimuli import CASES

KNOWN = CASES + (
    "把左块移到空垫，再把右块移到左块原位，到此为止。全程不按按钮。",
    "Move the right block to the vacant mat, then put the left block where the right one began. Stop there and press once.",
    "Leave both blocks untouched, but exchange their locations.",
)

# Zero is a seen calibration layout with the original user text. All other
# utterances are different from those of the paired planning probes.
FRESH = (
    None,
    "Keep the right-hand cube still. Shift its neighbor onto the unused mat and tap the button once afterwards.",
    "左侧方块不动。把另一块放上空着的垫子，不要触碰按钮。",
    "Starting on the left, swap the two blocks using the free place. Do not press the button.",
    "先挪右边那一块，借空垫让两块对调。都放好以后按一次按钮。",
    "Use the vacant pad for the left block. Next place the right one on the newly vacated pad. End there. No button presses.",
    "先将右块放上空垫，再用左块填上右块腾出的位置，只做这两步，最后按一次按钮。",
    "The two cubes should trade places. Please tap the button after every single transfer, including the temporary one.",
    "把两个方块互换位置，每搬放一次就按一下按钮，包括放上临时空垫那次。",
    "Do not move either block. Switch the positions of the two blocks.",
    "把两个方块对调，然后将按钮旋转半圈。",
)
