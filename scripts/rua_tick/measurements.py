"""Score actual step boundaries and body motion, not a proposed hold flag."""

from bisect import bisect_right
from math import dist

from rua_echo.sound import validate
from rua_compass.groups import measure
from .episode import STEPS, FRAMES, STEP_NS
from .servo import Servo, MODES


def ms(ns):
    return round(ns / 1e6, 4)


def check(record, desc, samples, decoder):
    a = record["audio"]
    overlap = validate(a, samples, True, decoder)
    if a["schedule"] != {"reply": 0, "input": 4} or a["delivery"]:
        raise ValueError("Only a read-only view of the published inbox is allowed")
    audio = a["record"]
    first = {r["kind"]: r["at"] for r in audio["injections"]}
    events = [r["at"] for r in audio["events"] if r["kind"] == "onset"]
    start = record["begin"]
    if (
        not first["reply"] <= start
        or first["input"] - first["reply"] < (200 + desc["offset"]) * 1_000_000
    ):
        raise ValueError("Wrong audio start")
    onset = min(events, default=None)
    if onset is not None and onset < first["input"]:
        raise ValueError("Detection predates input")
    frames = record["frames"]
    motor = record["motor"]
    if len(frames) != FRAMES or len(motor) != STEPS:
        raise ValueError("Incomplete streams")
    sends = [x["sent"] for x in frames]
    completions = [x["end"] for x in motor]

    def active(t):
        return onset is not None and t >= onset

    for i, f in enumerate(frames):
        if (
            f["frame"] != i
            or not start <= f["start"] <= f["ready"] <= f["sent"]
            or i
            and f["start"] < frames[i - 1]["sent"]
            or i == 4
            and f["sent"] - f["ready"] < desc["stall"] * 1_000_000
            or f["sample"] != bisect_right(completions, f["start"])
            or f["heard"] != active(f["start"])
            or f["hold"] != active(f["sent"])
        ):
            raise ValueError("Inconsistent frame clock, sensor or hold check")
    servo = Servo(record["mode"], record["initial"])
    for i, r in enumerate(motor):
        j = bisect_right(sends, r["at"]) - 1
        if (
            not start <= r["at"] <= r["end"]
            or i
            and r["at"] < completions[i - 1]
            or r["frame"] != j
            or active(r["at"]) != r["audio"]
        ):
            raise ValueError("Inconsistent simulated motor clock or delivery")
        expected = servo.apply(
            None if j == -1 else frames[j], active(r["at"]), r["feedback"]
        )
        if expected != r["action"] or servo.held != r["held"]:
            raise ValueError("Hold disagrees with delivered target")
    return first["input"], onset, overlap


def score(item, r, desc, samples, decoder=None):
    injected, onset, overlap = check(r, desc, samples, decoder)
    motor = r["motor"]
    lag = [ms(x["at"] - r["begin"] - i * STEP_NS) for i, x in enumerate(motor)]
    vision = r["frames"][4]
    counts = dict(
        detected=onset is not None,
        held=any(x["held"] for x in motor),
        overlap=overlap,
        late=sum(x > 2 for x in lag),
        lag_max_ms=max(lag),
        pause_ms=ms(vision["sent"] - vision["start"]),
        duration_ms=ms(motor[-1]["end"] - r["begin"]),
    )
    if onset is None:
        return counts
    idx = next((i for i, x in enumerate(motor) if x["at"] >= onset), None)
    if idx is None or idx + 500 >= len(motor):
        raise ValueError("Incomplete one-second response window")
    after = motor[idx : idx + 501]
    first = next((x for x in after if x["held"]), None)
    key = item.case.second[0]
    p = after[0]["poses"][key]
    q = after[0]["feedback"]
    retained = all(
        0.014 < x["feedback"][6] < 0.037
        and x["poses"][key][2] > 0.08
        and dist(x["feedback"][:2], x["poses"][key][:2]) < 0.024
        for x in after
    )
    d = max(dist(p[:3], x["poses"][key][:3]) for x in after)
    h = max(dist(q[:3], x["feedback"][:3]) for x in after)
    old = sum(
        not x["held"] and x["action"] != motor[i - 1]["action"]
        for i, x in enumerate(after, idx)
        if i > 0
    )
    return dict(
        **counts,
        old=old,
        retained=retained,
        first=idx,
        during=vision["start"] <= onset <= vision["sent"],
        onset_ms=ms(onset - injected),
        hold_ms=ms(first["at"] - onset) if first else None,
        input_ms=ms(first["at"] - injected) if first else None,
        object_mm=round(d * 1e3, 4),
        hand_mm=round(h * 1e3, 4),
    )


def brief(rows):
    out = {}
    for stall in [None, 0, 120, 300]:
        data = [
            r["results"]
            for r in rows
            if (
                r["condition"]["quiet"]
                if stall is None
                else not r["condition"]["quiet"] and r["condition"]["stall"] == stall
            )
        ]
        if not data:
            continue
        counts = {}
        for m in MODES:
            values = [d[m]["score"] for d in data]
            totals = {
                k: sum(v.get(k, 0) for v in values)
                for k in ("detected", "held", "retained", "during", "old", "late")
            }
            for k in (
                "onset_ms",
                "hold_ms",
                "input_ms",
                "object_mm",
                "hand_mm",
                "lag_max_ms",
                "pause_ms",
                "duration_ms",
            ):
                totals[k] = measure(v.get(k) for v in values)
            counts[m] = dict(n=len(data), **totals)
        for m in MODES[1:]:
            pairs = [(d["frame"]["score"], d[m]["score"]) for d in data]
            for k in ("object_mm", "hold_ms"):
                delta = [
                    a[k] - b[k] for a, b in pairs if None not in (a.get(k), b.get(k))
                ]
                counts[m]["paired_" + k] = dict(
                    **measure(delta),
                    better=sum(v > 0 for v in delta),
                    worse=sum(v < 0 for v in delta),
                )
        out[str(stall) if stall is not None else "silence"] = counts
    return out
