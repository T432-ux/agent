"""Vessel pickup with one language request, fresh rebinding and a visual landing check."""

from concurrent.futures import ThreadPoolExecutor, wait
from time import monotonic_ns
from contact import Pinch, choose, evidence
from resolve import infer, match, selection
from rings import detect
from servo import Refusal, MotionStop
from simulator import BudgetStop

INTERVAL = 50_000_000
HOLD = [0.0] * 6 + [-1.0]


def observe(frame):
    table, items = detect(frame)
    return (
        table,
        items,
        dict(
            table=table, step=frame.step, items={k: v.dump() for k, v in items.items()}
        ),
    )


def play(language, profile, mode, state, photo, advance, *, decision=infer):
    rec = dict(
        instruction=language,
        begin=monotonic_ns(),
        holds=[],
        requests=[],
        marks=[],
        status="abstained",
        reason=None,
        evidence=None,
        closed={},
        current=None,
        route=None,
        refs=None,
        proprio=None,
        dispatched=None,
    )
    try:
        f = photo("detail")
        height, labels, rec["initial"] = observe(f)
        if len(labels) < 2:
            raise Refusal("Fewer than two visible rims")
        start = rec["submitted"] = monotonic_ns()
        with ThreadPoolExecutor(max_workers=1) as pool:
            job = pool.submit(decision, f, height, labels, language, profile, mode)
            while not job.done():
                delta = (
                    start + (len(rec["holds"]) + 1) * INTERVAL - monotonic_ns()
                ) * 1e-9
                if delta > 0 and wait([job], timeout=delta).done:
                    break
                if job.done():
                    break
                t = monotonic_ns()
                advance(HOLD, "infer")
                rec["holds"].append([t, monotonic_ns()])
            q = job.result()
            rec["requests"].append(q)
        rec["answer"] = monotonic_ns()
        chosen = selection(q["text"], labels)
        if chosen:
            active = photo("detail")
            plane, now, rec["current"] = observe(active)
            if abs(plane - height) > 0.003:
                raise Refusal("Support estimate changed")
            source, target = [match(now, obj)[0] for obj in chosen]
            rec["refs"] = [source, target]
            hand = state()
            rec["proprio"] = hand.tolist()
            route = choose(active, plane, now, source, target, hand)
            rec["route"] = route.dump()
            policy = Pinch(state, advance, photo, witness=rec["closed"])
            rec["marks"] = policy.marks
            rec["dispatched"] = monotonic_ns()
            policy.run(route)
            check = rec["evidence"] = evidence(
                photo("detail"), now[source], now[target]
            )
            rec["status"] = "verified" if check["confirmed"] else "unconfirmed"
    except (MotionStop, BudgetStop, Refusal) as exc:
        rec.update(status=type(exc).__name__, reason=str(exc))
    rec["end"] = monotonic_ns()
    return rec
