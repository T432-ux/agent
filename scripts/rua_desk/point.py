"""Select the tool and its arguments together from the same observed scene."""

from concurrent.futures import ThreadPoolExecutor, wait
from time import monotonic_ns

from catalog import Scene, observe
from commands import parse
from controller import HOLD, PERIOD, MEASUREMENT_FAILURES, invoke, recoverable
from decide import complete
from perform import execute
from rua_palette.controls import packet, affordances, interpret
from servo import MotionStop, Refusal
from simulator import BudgetStop


def expose(frame, hand, words, profile, blocked):
    failure = None
    try:
        scene = observe(frame, hand)
        data = packet(frame, scene, words, profile, "desk", rejected=blocked)
    except ValueError as exc:
        if not isinstance(exc, Refusal) and str(exc) not in MEASUREMENT_FAILURES:
            raise
        # With no valid tags the model can still open a picker, or decline.
        failure = str(exc)
        scene = Scene(0.0, frame.step, {})
        data = packet(frame, scene, words, profile, "desk", rejected=blocked)
    return scene, failure, data


def choose(frame, state, words, profile, blocked, advance):
    scene, failure, (body, meta) = expose(frame, state(), words, profile, blocked)
    holds = []
    start = monotonic_ns()
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(complete, body, profile)
        while not job.done():
            left = (start + PERIOD * (len(holds) + 1) - monotonic_ns()) / 1e9
            if left > 0 and wait([job], timeout=left).done:
                break
            if job.done():
                break
            then = monotonic_ns()
            advance(HOLD, "select")
            holds.append([then, monotonic_ns()])
        q = job.result()
    text = q["text"]
    tool = {"bin": "B", "rim": "R", "X": "X"}.get(text, "A")
    code = None
    if tool == "A":
        code = interpret(text, affordances(scene.items, scene.table))
    if tool in ("B", "R") and blocked and blocked["tool"] == text:
        raise ValueError("Rejected picker was not in the menu")
    return scene, dict(
        request=q,
        picture=meta["image_sha256"],
        notes=meta["notes"],
        step=frame.step,
        holds=holds,
        measured=scene.dump(),
        failure=failure,
        tool=tool,
        code=code,
        feedback=blocked,
        begin=start,
        end=monotonic_ns(),
        moved=False,
        steps=0,
        dispatched=None,
    )


def action(turn, scene, state, photo, advance):
    rec = dict(begin=monotonic_ns(), requests=[], segments=[], reason=None)
    try:
        if turn["feedback"] and turn["request"]["text"] == turn["feedback"]["tool"]:
            raise Refusal("Repeated rejected proposal")
        rec["program"] = list(parse(turn["code"], scene.items))
        execute(rec["program"], scene, state, photo, advance, rec)
        rec["status"] = "verified"
    except (MotionStop, Refusal, BudgetStop) as exc:
        rec.update(status=type(exc).__name__, reason=str(exc))
    rec["end"] = monotonic_ns()
    return rec


def play(words, profile, state, photo, advance):
    start = monotonic_ns()
    turns = []
    previous = None
    for _ in range(2):
        scene, turn = choose(photo("initial"), state, words, profile, previous, advance)
        turns.append(turn)

        def act(u, phase):
            now = monotonic_ns()
            value = advance(u, phase)
            turn["steps"] += 1
            if phase != "infer":
                turn["moved"] = True
                if turn["dispatched"] is None:
                    turn["dispatched"] = now
            return value

        try:
            if turn["tool"] == "X":
                result = dict(
                    status="abstained", reason="No suitable capability", requests=[]
                )
            elif turn["tool"] == "A":
                result = action(turn, scene, state, photo, act)
            else:
                result = invoke(turn["tool"], words, profile, state, photo, act)
        except (MotionStop, Refusal, BudgetStop) as exc:
            if turn["steps"]:
                raise
            result = dict(status=type(exc).__name__, reason=str(exc), requests=[])
        except ValueError as exc:
            if str(exc) not in MEASUREMENT_FAILURES or turn["steps"]:
                raise
            result = dict(status="measurement", reason=str(exc), requests=[])
        turn.update(outcome=result, finished=monotonic_ns())
        if not recoverable(turn):
            break
        previous = dict(tool=turn["request"]["text"], reason=result["reason"])
    return dict(instruction=words, begin=start, end=monotonic_ns(), turns=turns)
