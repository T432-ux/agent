"""Operator text in the simulator. The policy only sees the current utterance."""

CASES = (
    "Keep the block on the left in place. Put the other one on the free mat, then press the button once.",
    "先把左块放到空垫，再把右块放到左块原位，最后将暂存的方块放到右块原位。全程不按按钮。",
    "Exchange the blocks, starting with the right one. Use the free mat. Press the button once after both are in their new places.",
    "用空垫周转，把两个方块的位置互换。不要碰按钮。",
    "Leave the right block where it is. Transfer the left one to the spare mat without pressing any buttons.",
    "Swap the blocks by way of the unused mat. Confirm the whole operation with one button press at the end.",
    "用空垫作中转，把两个方块互换位置。中途不要按按钮，全部换完只按一次。",
)


def speak(index, tick):
    return CASES[index]
