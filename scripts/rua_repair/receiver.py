"""One possible edit after an observed, pre-dispatch opening refusal.

The operator can keep the proposed pickup or abandon it. It cannot substitute
another source, retry after contact, or bypass the original geometric checks.
"""

from concurrent.futures import ThreadPoolExecutor, wait
from hashlib import sha256
import json
from time import monotonic_ns

from choose import parse
from decide import complete
from execute import IDLE, WAIT_STEP, rebind
from paired_control import Paired, payload, segment
from sensing import measure
from servo import MotionStop, Refusal, plan
from simulator import BudgetStop


def eligible(p):
    return bool(
        p["status"] == "Refusal"
        and p["reason"] == "Insufficient measured opening"
        and p["choice"]
        and len(p["choice"]) == 2
        and len(p["actions"]) == 1
        and p["actions"][0]["dispatched"] is None
        and not p["actions"][0]["marks"]
        and p["actions"][0]["step"] == 10 + len(p["holds"])
    )


def options(description, choice):
    widths = {v["ref"]: v["span_mm"][1] for v in description["objects"]}
    src, old = choice
    # Width is rounded to the nearest millimetre. Leave 1 mm beyond
    # the normal 15 mm margin. The full-precision check runs again later.
    return widths, [
        k for k, w in widths.items() if k not in choice and w >= widths[src] + 16
    ]


def amend(params, description, choice):
    sizes, allowed = options(description, choice)
    src, old = choice
    if not allowed:
        raise ValueError("No measured alternative")
    params["messages"][0]["content"] += (
        " You are reviewing a transfer rejected before any movement. "
        "The selected destination is too narrow. Only the destination may change. "
        "An area of sufficient width need not be a receptacle. Confirm the source "
        "AND identify the requested container visually. If either is wrong, "
        "uncertain or missing, answer X."
    )
    params["messages"][1]["content"][1]["text"] += (
        f"\nProposed {src}>{old}. Short dimensions in mm from the camera: "
        + ", ".join(f"{k}={w}" for k, w in sizes.items())
        + ". Candidates with enough width: "
        + ", ".join(allowed)
        + f". Reply {src}>destination or X."
    )
    params["grammar"] = (
        'root ::= "X" | '
        + " | ".join(json.dumps(src + ">" + x) for x in allowed)
        + "\n"
    )
    return params


def digest(params):
    return sha256(
        json.dumps(params, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def confirm(p, initial, check):
    """Verify the cause against a new exposure at the rejection step."""
    if not eligible(p):
        raise ValueError("Refusal is not editable")
    rec = p["actions"][0]
    if p["initial"] != initial.describe() or check.describe() != rec["before"]:
        raise ValueError("Sensor disagreement")
    a, b = p["choice"]
    src = rebind(initial.patches[a], check)
    dest = rebind(initial.patches[b], check, receiving=True)
    if [src, dest] != rec["refs"]:
        raise ValueError("Correspondence changed")
    try:
        plan(check, dict(source_ref=src, target_ref=dest, relation="inside"))
    except Refusal as exc:
        if str(exc) == p["reason"]:
            return
        raise
    raise ValueError("Original refusal was not reproduced")


def reask(p, first, detail, profile, infer):
    image, params = payload(first, detail, p["instruction"], profile)
    (q,) = p["requests"]
    h = sha256(image).hexdigest()
    if h != q["image_sha256"] or digest(params) != q["request_sha256"]:
        raise ValueError("Old decision doesn't match this camera packet")
    mapping = {k: k for k in first.patches}
    data = amend(params, p["initial"], p["choice"])
    result = infer(data, profile)
    if digest(data) != result["request_sha256"]:
        raise ValueError("Changed follow-up packet")
    decision = parse(result["text"], mapping, p["instruction"])
    _, allowed = options(p["initial"], p["choice"])
    if decision and (
        len(decision) != 2
        or decision[0] != p["choice"][0]
        or decision[1] not in allowed
    ):
        raise ValueError("Change outside the authorized field")
    return decision, dict(
        **result,
        variant=0,
        mapping=mapping,
        choice=decision,
        valid=True,
        image_sha256=h,
    )


def reconsider(p, frames, profile, state, photo, advance, infer=complete):
    if not eligible(p) or not options(p["initial"], p["choice"])[1]:
        return None
    started = monotonic_ns()
    first = Paired(**vars(measure(frames[0], 1)), side=frames[2])
    confirm(p, first, measure(frames[3], 2))
    holds = []
    with ThreadPoolExecutor(max_workers=1) as pool:
        submitted = monotonic_ns()
        job = pool.submit(reask, p, first, frames[1], profile, infer)
        while not job.done():
            delay = (submitted + (len(holds) + 1) * WAIT_STEP - monotonic_ns()) / 1e9
            if delay > 0 and wait([job], timeout=delay).done:
                break
            if job.done():
                break
            step = monotonic_ns()
            advance(IDLE, "infer")
            holds.append([step, monotonic_ns()])
        choice, request = job.result()
    answer = monotonic_ns()
    actions = []
    status, reason = "abstained", None
    if choice:
        try:
            ok = segment(first, choice, 0, actions, state, photo, advance, True)
            status = "verified" if ok else "unconfirmed"
        except (Refusal, MotionStop, BudgetStop) as exc:
            status, reason = type(exc).__name__, str(exc)
    return dict(
        instruction=p["instruction"],
        initial=p["initial"],
        begin=started,
        submitted=submitted,
        answer=answer,
        holds=holds,
        requests=[request],
        choice=choice,
        actions=actions,
        status=status,
        reason=reason,
        end=monotonic_ns(),
    )
