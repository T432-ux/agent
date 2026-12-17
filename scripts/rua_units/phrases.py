"""Hidden numeric references for a held-out speech-only check."""

from dataclasses import dataclass
import random

from .listening import number


@dataclass(frozen=True)
class Utterance:
    kind: str
    cm: int | None
    words: str
    speaker: int
    speed: float


def batch():
    tests = []
    rng = random.Random(698323)

    def add(category, value, phrase, i):
        tests.append(
            Utterance(
                category, value, phrase, i % 5, rng.choice((0.89, 0.98, 1.05, 1.14))
            )
        )

    for k in range(8, 31):
        cm = number(k)
        mm = number(10 * k)
        add("cm", k, f"沿着第一次运动的方向再走{cm}厘米。", k)
        add("spoken", k, f"以最后一次移动为准，放在{cm}公分处。", k + 1)
        add("mm", k, f"按最开始的方向，距离换成{mm}毫米。", k + 2)
        add("cm", k, f"要离开{cm}厘米，看它最后一次的运动。", k + 3)
        add("spoken", k, f"顺着它第一次滑动放{cm}公分。", k + 4)
        add("mm", k, f"离它{mm}毫米，方向看最后一次。", k)
    for i in range(10):
        k = 8 + 2 * i
        v = number(k)
        add("cancel", None, f"沿第一次运动走{v}厘米，不用了，取消。", i)
        add("uncertain", None, f"应该是{v}厘米，或者{number(k + 1)}厘米。", i + 1)
        add("missing", None, f"按最后一次的方向，距离改为{v}。", i + 2)
        add("range", None, f"沿它的方向放{number(k + 25)}公分。", i + 3)
    rng.shuffle(tests)
    return tests
