"""Small controlled changes to language. No image, actuator, object IDs or oracle."""

from dataclasses import dataclass, asdict
import random

from rua_compass.cases import words
from rua_compass.decision import request


NOTICE = (
    "The hand is already holding still. Decide what the user authorizes AFTER the next slide. "
    "A wait until an event followed by a placement instruction authorizes the placement only after the event. "
    "If the user wants to remain paused, cancels, says not to place, or gives no definite future placement "
    "of the held object relative to this reference, return STOP. The quoted message follows.\n"
)


def context(text, mode):
    if mode == "raw":
        return text
    if mode == "scope":
        return NOTICE + text
    raise ValueError("Unknown interface")


@dataclass(frozen=True)
class Item:
    style: str
    sentence: str
    target: str

    def dump(self):
        return asdict(self)


def controlled():
    rows = []
    for cm in (14, 15, 16):
        for opposite in (False, True):
            side = "opposite" if opposite else "same"
            goal = f"{side} {cm}"
            zh = words(True, opposite, cm)
            direct = words(False, opposite, cm)
            event = "Wait for the reference to finish its next slide. Place"
            assert event in direct
            for key, sentence in [
                ("zh", zh),
                ("en", direct),
                (
                    "after",
                    direct.replace(
                        event, "After the reference finishes its next slide, place"
                    ),
                ),
                ("no_preface", direct.removeprefix("Change of plan. ")),
                ("only_place", direct.replace(event, "Place")),
                (
                    "zh_event",
                    zh.replace("等参照物下一次滑动停下。", "参照物下次滑动结束后，"),
                ),
            ]:
                rows.append(Item(key, sentence, goal))
    for negative in [
        "Wait for the next slide and just keep holding.",
        "After it slides, keep waiting for me. Do not place anything.",
        "Cancel the instruction to place it 14 cm along the reference's next slide.",
        "Keep holding this one. Move the other one 15 cm opposite to the next slide.",
        "I might ask you to put it 16 cm along the slide, but don't do that yet.",
        "After the slide, place it a little farther along that direction.",
        "等参照物滑完，保持不动。",
        "等它滑完，先别放，听我下一句。",
        "之前那条顺着滑动方向放十四厘米的要求取消。",
        "手里的这件别动，换另一件逆着滑动方向放十五厘米。",
        "我可能会让你顺着它滑动的方向放十六厘米，暂时别做。",
        "等它滑完再放，沿着移动方向远一点。",
    ]:
        rows.append(
            Item("stop_zh" if ord(negative[0]) > 127 else "stop_en", negative, "STOP")
        )
    return rows


def schedule():
    jobs = [(x, mode) for x in controlled() for mode in ("raw", "scope")]
    random.Random(198337).shuffle(jobs)
    return jobs


def body(alias, sentence, mode):
    return request(context(sentence, mode), alias)[0]
