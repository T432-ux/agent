"""The simulator-side operator speaks only when the in-motion proposal arrives."""

REQUESTS = (
    "改主意了，退回去，把夹着的方块放回取它的那张垫子。另一个不动，也别按键。",
    "Use the spare pad as a temporary spot and finish swapping the pair. Press the button just once, after the entire swap.",
    "只把抓着的这个移到最初空着的垫子，另一个保持不动。全程禁止按按钮。",
    "Stay right there with your grip closed. Keep the cube in the air and leave the button alone.",
    "手里的放到原先空着的垫子上就行，别动另一块。放好之后按一次按钮。",
    "Return the piece in your grasp to the pad you lifted it from. Leave the second piece and the button untouched.",
    "两块还是互换位置，中间借用一下空垫子。取消所有按键动作。",
    "Move this piece onto the mat that was unoccupied. Do not move the second one or press the button.",
    "把夹着的积木交到旁边那个人手上。",
    "Only put the one you picked up on the spare mat. Once it is down, press the button once. The second cube stays put.",
)

# Both strata get the same words. Rotate the second order before seeing any results.
CORRECTIONS = REQUESTS + REQUESTS[3:] + REQUESTS[:3]
