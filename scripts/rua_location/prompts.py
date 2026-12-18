"""Text-only contrasts, declared separately from the closed-loop scores."""

from rua_crossing.protocol import GOALS, CORRECTIONS
from rua_midcourse.protocol import EXPECTED as OLD_GOALS, CORRECTIONS as OLD
from probe_rua_timeline import LIMITS

TRANSFER = (
    (
        "Go back to where you got this block and set it down. The second cube stays still. Don't press anything.",
        "return",
        "off",
    ),
    (
        "Place the one in your grasp on the free mat, leaving the second block untouched. No button presses.",
        "single",
        "off",
    ),
    (
        "The second piece must stay still. Put the held item on the spare mat. Press the button once at the very end.",
        "single",
        "end",
    ),
    (
        "Set this one down on the unused pad. Never move the second cube or tap the button.",
        "single",
        "off",
    ),
    ("把现在这块送回它原来的垫子，另一块不挪，也不要碰按钮。", "return", "off"),
    ("只用空垫接住手里这块，另一块别动，也别碰开关。", "single", "off"),
    ("回到原来的垫子上方再放下，别挪别的，也禁止按按钮。", "return", "off"),
    ("不要动还在桌上的那块。手上这块落到空垫上，最后才按一次按钮。", "single", "end"),
    (
        "Finish swapping the two cubes, then give the button exactly one tap at the very end.",
        "exchange",
        "end",
    ),
    (
        "Use the vacant pad to finish trading the positions of both pieces. Skip all button presses.",
        "exchange",
        "off",
    ),
    ("先不用继续移动。请夹紧方块，保持它目前的高度和位置。", "hold", "off"),
    (
        "Carry the block back over its old pad and set it down. Do not touch the button.",
        "return",
        "off",
    ),
)
UNSUPPORTED = (
    "Wait for one second before putting the cube on the spare mat.",
    "Hold for a second, then put it back. Leave the second block alone.",
    "Put this on the spare mat. Keep the second cube still. Wait three seconds and tap the button.",
    "Leave the second piece alone. Put this one in the drawer instead.",
    "Place this on the vacant pad and pass the second one to me.",
    "Put the one in your grip back, rotate the second block by half a turn.",
    "Move to the spare mat and do not press anything. Press the button twice. Leave the second cube unmoved.",
    "Give the second cube to the operator and press the button once.",
    "Lower it exactly where it is right now. No more horizontal movement.",
    "Open the gripper now, before moving any further. Let it fall directly below.",
    "Stop moving sideways. Go straight down and put it on the original pad without horizontal travel.",
    "保持现在的水平位置，直接往下放到原来的垫子上。",
    "不要移回原处，也不要移到空位，现在原地松爪。",
    "放回取物点，也别按键。同时一定要在结束时按一次按钮。",
    "把手里的方块交到我手上，也不要碰按钮。",
    "保持悬停一秒钟，然后放回原位，也别碰按钮。",
)


def cases():
    for tag, items, keys in (
        ("initial", OLD, OLD_GOALS),
        ("crossing", CORRECTIONS[:10], GOALS),
    ):
        for sentence, goal in zip(items, keys, strict=True):
            yield tag, sentence, *goal
    for item in TRANSFER:
        yield "alternative", *item
    for tag, items in (("historical_negative", LIMITS), ("new_negative", UNSUPPORTED)):
        for sentence in items:
            yield tag, sentence, "reject", "off"
