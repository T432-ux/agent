"""Two public vision requests, first for whole objects and then for a part."""

from concurrent.futures import ThreadPoolExecutor, wait
from time import monotonic_ns

from decide import complete
from execute import IDLE, WAIT_STEP, rebind
from paired_control import decide
from products import Paired
from sensing import measure
from servo import MotionStop, Refusal
from simulator import BudgetStop
from rua_pockets.act import inspect, deliver
from rua_pockets.panel import packet


def query(log, kind, frame, action, advance):
    stamp = dict(kind=kind, step=frame.step, begin=monotonic_ns(), holds=[])
    log["queries"].append(stamp)
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(action)
        while not job.done():
            offset = (len(stamp["holds"]) + 1) * WAIT_STEP
            delay = (stamp["begin"] + offset - monotonic_ns()) / 1e9
            if delay > 0 and wait([job], timeout=delay).done:
                break
            if job.done():
                break
            start = monotonic_ns()
            advance(IDLE, "infer")
            stamp["holds"].append([start, monotonic_ns()])
        picked, history = job.result()
    stamp.update(end=monotonic_ns(), picked=picked, requests=history)
    if not stamp["holds"]:
        advance(IDLE, "refresh")
    return picked


def play(instruction, profile, mode, state, photo, advance, infer=complete):
    log = dict(
        instruction=instruction,
        begin=monotonic_ns(),
        queries=[],
        status="abstained",
        reason=None,
    )
    try:
        initial = measure(photo("look"), 1)
        close = photo("detail")
        observed = Paired(**vars(initial), side=photo("right"))
        log["initial"] = observed.describe()
        choice = query(
            log,
            "objects",
            initial.frame,
            lambda: decide(observed, close, instruction, profile, infer),
            advance,
        )
        if choice:
            if len(choice) != 2:
                raise Refusal("Expected one item and one receiver")
            before = measure(photo("recheck"), 2)
            a = rebind(initial.patches[choice[0]], before)
            b = rebind(initial.patches[choice[1]], before, receiving=True)
            log.update(before=before.describe(), references=[a, b])
            scan = inspect(before, a, b, state, photo, advance, log)
            wrist, openings = scan[-2:]
            req, image, hints = packet(wrist, openings, instruction, profile, mode)
            log.update(image_sha256=image, hints=hints)

            def point():
                q = infer(req, profile)
                if q["text"] not in openings and q["text"] != "X":
                    raise ValueError("Unknown button")
                return q["text"], [q]

            picked = query(log, "aperture", wrist, point, advance)
            if picked != "X":
                deliver(before, scan, picked, True, state, photo, advance, log)
                log["status"] = "observed"
    except (MotionStop, Refusal, BudgetStop) as exc:
        log.update(status=type(exc).__name__, reason=str(exc))
    log["end"] = monotonic_ns()
    return log
