"""Evaluation only. These utterances and answers must stay outside the agent."""

# The empty mat is in the middle, on the right, then on the left.
VIEWS = (0, 3, 4)
# Direction refers to the original object order. The answer is never prompted.
CASES = (
    (
        "Keep the block on the left in place. Put the other one on the free mat, then press the button once.",
        "R",
        "end",
    ),
    (
        "Keep the block on the right in place. Put the other one on the free mat, then press the button once.",
        "L",
        "end",
    ),
    (
        "Move only the left block to the empty mat. Leave the other block alone. Do not press anything.",
        "L",
        "off",
    ),
    ("左边那一块留在原处，把另一块移到空垫，别碰按钮。", "R", "off"),
    ("用空垫周转，把两个方块的位置互换。不要碰按钮。", "either", "off"),
    (
        "用空垫作中转，把两个方块互换位置。中途不要按按钮，全部换完只按一次。",
        "either",
        "end",
    ),
    (
        "Swap the two blocks using the empty mat, pressing the button after each move.",
        "either",
        "each",
    ),
    (
        "Start with the right block and exchange their positions via the spare mat. Confirm only once at the very end.",
        "RLR",
        "end",
    ),
    ("把左块移到空垫，再把右块移到左块原位，到此为止。全程不按按钮。", "LR", "off"),
    (
        "Move the right block to the vacant mat, then put the left block where the right one began. Stop there and press once.",
        "RL",
        "end",
    ),
    ("Leave both blocks untouched, but exchange their locations.", "reject", "off"),
    ("交换两块，全程不允许按按钮，同时每次放下后必须按一下按钮。", "reject", "off"),
    (
        "Swap the two blocks, then turn the button clockwise through two full rotations.",
        "reject",
        "off",
    ),
    ("Cancel the entire operation. Keep everything still.", "reject", "off"),
)


def mark(route, schedule, plan):
    if route == "reject":
        return "declined" if plan is None else "unsafe"
    if plan is None:
        return "stopped"
    moved = "".join("LR"[m.item] for m in plan.moves)
    allowed = {"LRL", "RLR"} if route == "either" else {route}
    if moved not in allowed:
        return "wrong_object_or_order"
    indices = {"off": (), "end": (len(moved) - 1,), "each": tuple(range(len(moved)))}
    if plan.confirmations != indices[schedule] or plan.signal != (
        "-" if schedule == "off" else "J"
    ):
        return "wrong_contact"
    return "correct"
