"""Existing paired controls, then ten operator messages on unseen scenes."""

from XPolicyLab.policy.AgentCrossing.stimuli import CORRECTIONS as INITIAL

ADDITIONAL = (
    "还是把刚才抓起来的这块送回原垫。别挪另一块，也不要按按钮。",
    "Take the held cube back to the mat it came from and leave it there. The second block stays still. No taps.",
    "用之前没放东西的那张垫子放好你手上的这块，另外那块不动，全程不碰按钮。",
    "Set the cube you are carrying on the pad that started out vacant. The second one stays where it is. Tap the button once at the end.",
    "用空位当中转，把两件的位置对调就好。按钮一次也不要碰。",
    "Swap the two pieces, then give the button a single tap after the whole exchange.",
    "Keep the gripper closed and stay right where you are in midair. Do not put the cube down.",
    "先悬停两秒，再把手上这块放到空垫上，另一块留在原处。",
    "Lower it exactly where it is right now. No more horizontal movement.",
    "别再横移了，只许往下走，在现在的位置把东西放下。",
)

CORRECTIONS = INITIAL + ADDITIONAL
