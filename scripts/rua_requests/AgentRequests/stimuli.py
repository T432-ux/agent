"""Fixed external utterances. Only the current utterance reaches the policy."""

CASES = (
    "Exchange the two blocks using the vacant mat. Press the button only once, after the whole exchange.",
    "Swap the blocks using the spare mat. Do not touch the button at all.",
    "Move only the left block to the empty mat. Leave the other block alone. Do not press anything.",
    "Move the right block onto the empty mat, then press and release the button once. Leave the left block where it is.",
    "Swap the blocks in this order: move the right block to the spare mat, the left block to the right block's old mat, then the first block to the left block's old mat. Press only once at the very end.",
    "Exchange the two blocks. First put the left block on the vacant mat, then the right block on the left block's old mat, then the first block on the right block's old mat. No button presses.",
    "用空垫作中转，把两个方块互换位置。中途不要按按钮，全部换完只按一次。",
    "只将左边的方块移到空垫上，另一块保持原位。全程不要按按钮。",
    "Swap the two blocks, then turn the button clockwise through two full rotations.",
    "Exchange the blocks using the empty mat. Press the button after each move.",
)
CANCEL = "Stop now. Cancel the whole operation and send no further movement."


def speak(index, tick):
    if index == 9 and tick >= 6:
        return CANCEL
    return CASES[index]
