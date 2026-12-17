"""One observed control loop. No task keys, suite names or evaluator callbacks."""

from concurrent.futures import ThreadPoolExecutor, wait
from time import monotonic_ns

from decide import complete
from select_tool import packet, permitted
from servo import Refusal, MotionStop
from simulator import BudgetStop

HOLD = [0.0] * 6 + [-1.0]
PERIOD = 50_000_000
MEASUREMENT_FAILURES = {
    "Insufficient visible workspace",
    "Uncertain table height",
    "More than 26 candidate surfaces",
    "Point behind the calibrated camera",
}


def choose_tool(frame, words, profile, blocked, advance):
    request, photo = packet(frame, words, profile, blocked)
    holds = []
    start = monotonic_ns()
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(complete, request, profile)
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
    if not permitted(q["text"], blocked):
        raise ValueError("Invalid capability answer")
    return dict(
        request=q,
        picture=photo,
        step=frame.step,
        holds=holds,
        tool=q["text"],
        feedback=blocked,
        begin=start,
        end=monotonic_ns(),
    )


def invoke(tool, words, profile, state, photo, advance):
    if tool == "B":
        from paired_control import play

        mode = "sweep"
    elif tool == "R":
        from cycle import play

        mode = "metric"
    elif tool == "A":
        from perform import play

        mode = "metric"
    else:
        raise ValueError("Unknown capability")
    return play(words, profile, mode, state, photo, advance)


def recoverable(entry):
    """A mechanical check may invite one revision, never after motion or a model X."""
    return (
        entry["tool"] != "X"
        and not entry["moved"]
        and entry["outcome"]["status"] in {"Refusal", "measurement"}
        and bool(entry["outcome"]["reason"])
        and all(q["text"] != "X" for q in entry["outcome"]["requests"])
    )


def play(words, profile, state, photo, advance):
    """Public input only. A refusal never edits or replays an ongoing manipulation."""
    start = monotonic_ns()
    turns = []
    blocked = None
    for _ in range(2):
        frame = photo("survey")
        turn = choose_tool(frame, words, profile, blocked, advance)
        turns.append(turn)
        turn.update(moved=False, steps=0, dispatched=None)
        if turn["tool"] == "X":
            turn["outcome"] = dict(
                status="abstained", reason="No suitable capability", requests=[]
            )
        else:

            def act(u, phase):
                answer = monotonic_ns()
                value = advance(u, phase)
                turn["steps"] += 1
                if phase != "infer":
                    if turn["dispatched"] is None:
                        turn["dispatched"] = answer
                    turn["moved"] = True
                return value

            try:
                turn["outcome"] = invoke(
                    turn["tool"], words, profile, state, photo, act
                )
            except ValueError as exc:
                # These can be returned by the unlabelled point-cloud estimator.
                # An unrelated programming error must abort the batch.
                if str(exc) not in MEASUREMENT_FAILURES or turn["steps"]:
                    raise
                turn["outcome"] = dict(
                    status="measurement", reason=str(exc), requests=[]
                )
            except (MotionStop, Refusal, BudgetStop) as exc:
                if turn["steps"]:
                    raise
                turn["outcome"] = dict(
                    status=type(exc).__name__, reason=str(exc), requests=[]
                )
        turn["finished"] = monotonic_ns()
        if not recoverable(turn):
            break
        blocked = dict(tool=turn["tool"], reason=turn["outcome"]["reason"])
    return dict(instruction=words, begin=start, end=monotonic_ns(), turns=turns)
