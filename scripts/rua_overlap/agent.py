"""Early vision and an optional independent text check, before the first motion."""

from concurrent.futures import ThreadPoolExecutor, wait
from time import monotonic_ns, sleep

from controller import HOLD, PERIOD, MEASUREMENT_FAILURES, invoke, recoverable
from decide import complete
from rua_desk import point
from rua_palette.controls import affordances, interpret
from rua_preview.session import Preview
from rua_scope import contract
from rua_scope.reader import reader
from servo import MotionStop, Refusal
from simulator import BudgetStop

LEAD = 300_000_000
MAX_AGE = 2_500_000_000
CONFLICT = "The destination check cannot certify that type of receiver with this picker"
STALE = "The visual decision is too old"


def reason(tool, scope, expired):
    if tool == "X":
        return None
    if expired:
        return STALE
    if scope is not None and contract.mismatch(tool, scope["text"]):
        return CONFLICT
    return None


def initial(
    frame,
    state,
    words,
    profile,
    advance,
    *,
    check=True,
    visual=complete,
    classify=reader.ask,
    lead=LEAD,
):
    # A fixed utterance lead simulates language arriving during visual computation.
    # Frozen at this stage. After release, holds advance the 20 Hz simulator.
    stamp = monotonic_ns()
    with Preview(profile, max_age_ns=MAX_AGE) as ui:
        ui.show(frame, state(), 0, captured=stamp)
        remaining = stamp + lead - monotonic_ns()
        if remaining > 0:
            sleep(remaining / 1e9)
        start = monotonic_ns()
        sequence = ui.say(words)

        def query():
            packet = ui.take(sequence, timeout=5)
            ready = monotonic_ns()
            return packet, ready, visual(packet.body, profile)

        holds = []
        with ThreadPoolExecutor(max_workers=2) as pool:
            text = (
                pool.submit(classify, contract.packet(words, reader.ALIAS))
                if check
                else None
            )
            vision = pool.submit(query)
            jobs = [vision, text] if text is not None else [vision]
            while any(not job.done() for job in jobs):
                left = start + PERIOD * (len(holds) + 1) - monotonic_ns()
                if left > 0:
                    wait(jobs, timeout=left / 1e9)
                if all(job.done() for job in jobs):
                    break
                then = monotonic_ns()
                advance(HOLD, "select")
                holds.append([then, monotonic_ns()])
            packet, ready, reply = vision.result()
            scope = text.result() if text is not None else None
            if scope is not None and scope["text"] not in tuple(contract.LETTERS):
                raise ValueError("Invalid destination class")
        verified_at = monotonic_ns()
        current = ui.finish(packet)
        accepted = monotonic_ns()
        extra = dict(
            stamp=stamp,
            ready=ready,
            verified_at=verified_at,
            accepted=accepted,
            expired=not current,
            scope=scope,
        )
    raw = reply["text"]
    tool = {"X": "X", "bin": "B", "rim": "R"}.get(raw, "A")
    scene = packet.scene
    code = (
        interpret(raw, affordances(scene.items, scene.table)) if tool == "A" else None
    )
    turn = dict(
        request=reply,
        picture=packet.meta["image_sha256"],
        notes=packet.meta["notes"],
        step=frame.step,
        holds=holds,
        measured=scene.dump(),
        failure=packet.failure,
        tool=tool,
        code=code,
        feedback=None,
        begin=start,
        end=monotonic_ns(),
        moved=False,
        steps=0,
        dispatched=None,
    )
    return scene, turn, extra


def execute(turn, scene, words, profile, state, photo, advance, refusal):
    def act(u, phase):
        now = monotonic_ns()
        value = advance(u, phase)
        turn["steps"] += 1
        if phase != "infer":
            turn["moved"] = True
            if turn["dispatched"] is None:
                turn["dispatched"] = now
        return value

    if refusal:
        return dict(status="Refusal", reason=refusal, requests=[])
    try:
        if turn["tool"] == "X":
            return dict(
                status="abstained", reason="No suitable capability", requests=[]
            )
        if turn["tool"] == "A":
            return point.action(turn, scene, state, photo, act)
        return invoke(turn["tool"], words, profile, state, photo, act)
    except (MotionStop, Refusal, BudgetStop) as exc:
        if turn["steps"]:
            raise
        return dict(status=type(exc).__name__, reason=str(exc), requests=[])
    except ValueError as exc:
        if str(exc) not in MEASUREMENT_FAILURES or turn["steps"]:
            raise
        return dict(status="measurement", reason=str(exc), requests=[])


def play(words, profile, state, photo, advance, *, start=initial):
    begin = monotonic_ns()
    scene, turn, details = start(photo("initial"), state, words, profile, advance)
    turns = [turn]
    for i in range(2):
        if i:
            blocked = dict(
                tool=turn["request"]["text"], reason=turn["outcome"]["reason"]
            )
            scene, turn = point.choose(
                photo("initial"), state, words, profile, blocked, advance
            )
            turns.append(turn)
        rejected = reason(turn["tool"], details["scope"], not i and details["expired"])
        result = execute(turn, scene, words, profile, state, photo, advance, rejected)
        turn.update(outcome=result, finished=monotonic_ns())
        if not recoverable(turn):
            break
    return dict(
        instruction=words, begin=begin, end=monotonic_ns(), turns=turns, preview=details
    )
