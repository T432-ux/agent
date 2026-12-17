"""One feedback-driven correction from the present state. No benchmark interface."""

from functools import partial
from hashlib import sha256
from io import BytesIO
import math
from time import monotonic_ns

from PIL import Image

from decide import complete
from perform import HOLD, play
from rua_palette.controls import select
from rua_inspector.inspect_goal import packet
from serve_models import endpoint
from simulator import BudgetStop

CONTEXT = (
    " The earlier manipulation ended. Camera review disputed the result. "
    "Inspect this NEW image and the original request. "
    "Only choose the remaining correction. Do not undo a satisfied requirement. "
    "Return X if already correct, unclear, or beyond the available controls."
)


def contradict(a, b):
    if a not in ("Y", "N", "X") or b not in ("Y", "N", "X"):
        raise ValueError("Unrecognized review")
    return "N" in (a, b) and "Y" not in (a, b)


def duration(answer):
    if not answer:
        return 0
    delta = answer["end"] - answer["sent"]
    if delta < 0:
        raise ValueError("Invalid wait")
    return math.ceil(delta / 50_000_000)


def select_again(frame, scene, words, profile, mode, infer):
    def request(body, name):
        body["messages"][0]["content"] += CONTEXT
        return infer(body, name)

    return select(frame, scene, words, profile, mode, complete=request)


def final(frame, words, profile, infer):
    image = BytesIO()
    Image.fromarray(frame.rgb).save(image, format="PNG", compress_level=3)
    data = image.getvalue()
    body, h = packet(words, {"last": data}, "still", endpoint(profile)[0])
    result = infer(body, profile)
    if result["text"] not in ("Y", "N", "X") or h != sha256(data).hexdigest():
        raise ValueError("Invalid final check")
    return dict(request=result, picture=h, step=frame.step)


def correct(words, reviews, profile, state, photo, advance, *, infer=complete):
    if not contradict(*(r["decision"] for r in reviews)):
        raise ValueError("No conflict to correct")
    wait = sum(duration(r["answer"]) for r in reviews)
    log = dict(
        begin=monotonic_ns(),
        delay=wait,
        status="disputed",
        action=None,
        confirmation=None,
    )
    try:
        # The two reviews saw the same end point. Replay their observed service
        # times in control periods before taking the new planning exposure.
        for _ in range(wait):
            advance(HOLD, "review")
        if state()[7] < 0.066:
            log["status"] = "closed_gripper"
        else:
            action = play(
                words,
                profile,
                "actions",
                state,
                photo,
                advance,
                decide=partial(select_again, infer=infer),
            )
            log.update(action=action, status=action["status"])
            if action["status"] == "verified":
                check = final(photo("after"), words, profile, infer)
                log["confirmation"] = check
                for _ in range(duration(check["request"])):
                    advance(HOLD, "confirm")
                log["status"] = (
                    "verified" if check["request"]["text"] == "Y" else "unconfirmed"
                )
    except BudgetStop:
        log["status"] = "BudgetStop"
    log["end"] = monotonic_ns()
    return log
