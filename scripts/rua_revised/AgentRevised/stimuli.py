"""Operator words supplied from the simulator side only."""

from XPolicyLab.policy.AgentMidcourse.stimuli import CORRECTIONS as PAIRED


CORRECTIONS = PAIRED + (
    "Put that cube in the drawer and close it.",
    "Just move this one to the mat that was free. Keep its partner where it is. No taps.",
    "先别放下，就这么悬着，保持夹紧。",
    "刚才夹起的那块直接放回原位，不动另外一块，不要按按钮。",
    "Use the empty pad for the one in your grasp, then press the button once. Leave the other piece alone.",
    "改成只把两个方块的位置对调。全程禁止按按钮。",
    "Finish trading their places, and give the button one tap after the entire exchange.",
)
