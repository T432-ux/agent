"""Measure response, perception and recovery separately from the original clocks.

All rows stay in the denominators. Only successful, paired motions contribute
to time saved. The shared 20 Hz simulator clock does not time local replays.
"""

from collections import Counter, defaultdict
from hashlib import sha256
from itertools import groupby
from pathlib import Path
from statistics import median
import argparse
import json
import lzma
import sys

S = Path(__file__).resolve().parent
sys.path[:0] = [str(S / k) for k in ("rua_stream", "rua_transfer", "../src")]
from rua_runs import store  # noqa: E402
from rua_relative.protocol import digest, read, HERE  # noqa: E402
from rua_compass.groups import measure  # noqa: E402
from rua_compass.cases import generate  # noqa: E402
from rua_compass.judge import timing  # noqa: E402
from rua_echo.scenes import make  # noqa: E402

SPLITS = {"compass": ("test", "transfer"), "echo": ("new", "transfer")}
METHODS = {"compass": ("serial", "overlap"), "echo": ("film", "track")}
STAGES = ("before_send", "first_token", "decode", "after_reply", "resume")


def assignments(experiment, part):
    if experiment == "echo":
        groups = groupby(make(part), lambda x: x.layout_index)
    else:
        groups = groupby(generate(part), lambda x: x.group)
    return [list(block) for _, block in groups]


def parts(start, reply, changed):
    times = [start, reply["sent"], reply["first"], reply["end"], changed]
    if any(type(t) is not int for t in times) or times != sorted(times):
        raise ValueError("Action preceded complete reply")
    gaps = [(b - a) / 1e6 for a, b in zip(times, times[1:])]
    if abs(sum(gaps) - (changed - start) / 1e6) > 0.0001:
        raise ValueError("Time intervals fail to add up")
    return dict(
        zip(
            STAGES,
            [round(x, 3) for x in gaps] + [round((changed - start) / 1e6, 3)],
            strict=True,
        )
    )


def entry(experiment, item, row):
    echo = experiment == "echo"
    p, v, s = row["public"], row["private"], row["score"]
    at = v["at"]
    dispatch = s["dispatched" if echo else "dispatch"]
    passed = s["passed" if echo else "success"]
    clock = timing(p, at, dispatch)
    if any(s["clock"].get(k) != val for k, val in clock.items()):
        raise ValueError("Different control clock")
    r = p["request"]
    starts = p["timing"]["starts"]
    commands = p["timing"]["commands"]
    change = at.get("change")
    waits = None
    if dispatch is not None:
        if not r or change is None or "read" not in r or r["read"] > dispatch:
            raise ValueError("No read before dispatch")
        waits = parts(starts[change], r["reply"], commands[dispatch])
        if waits["resume"] != clock["resume_ms"]:
            raise ValueError("Different time of changed command")
    first_audio = None
    voice_ms = None
    after_voice = None
    if echo:
        stream = p["audio"]["record"]["events"]
        seen = next((e for e in stream if e["kind"] == "onset"), None)
        final = next((e for e in stream if e["kind"] == "final"), None)
        if seen and change is not None:
            first_audio = round((commands[change] - seen["at"]) / 1e6, 3)
            stale = sum(
                i > 0 and at_ > seen["at"] and p["commands"][i] != p["commands"][i - 1]
                for i, at_ in enumerate(commands[:change])
            )
            if (
                first_audio != s["clock"]["onset_to_hold_ms"]
                or stale != s["clock"]["stale_changes"]
            ):
                raise ValueError("Different onset or post-onset command")
            if final:
                voice_ms = round((final["at"] - seen["at"]) / 1e6, 3)
                if dispatch is not None:
                    after_voice = round((commands[dispatch] - final["at"]) / 1e6, 3)
                    if after_voice < 0:
                        raise ValueError("Movement before complete speech")
    tag = item.variant if echo else item.condition
    kind = ("double" if tag in ("out", "mirror", "reword") else tag) if echo else tag
    case = item.case if echo else item.scenario
    language = "zh" if any("\u3400" <= c <= "\u9fff" for c in case.edit) else "en"
    return dict(
        id=[case.split, case.index],
        layout=item.layout_index if echo else item.group,
        method=p["mode"],
        variant=tag,
        kind=kind,
        lang=language,
        passed=passed,
        first=s["first"],
        requested=bool(r),
        read=bool(r and "read" in r),
        reply=r["reply"]["text"] if r else None,
        seen=s["seen" if echo else "visible"],
        intent=s["revision" if echo else "understood"],
        reason=p["reason"],
        state=p["state"],
        false=s["false"],
        wrong=s["wrong"],
        moved=dispatch is not None,
        cycles=clock["cycles"],
        slow=clock["slow"],
        hold=clock.get("hold_ms"),
        button=clock.get("stop_ms"),
        stale=s["clock"].get("stale_changes"),
        onset=first_audio,
        voice=voice_ms,
        after_voice=after_voice,
        waits=waits,
    )


def load(root, experiment, part, model):
    key = part + "-" + model + "-paced"
    archive = root / (key + ".jsonl.xz")
    info = read(root / (key + ".json"))
    protocol = read(root / "protocol.json")
    groups = assignments(experiment, part)
    manifest = dict(
        protocol=digest(protocol),
        model=model,
        clock="paced",
        split=part,
        cases=[digest([c.dump() for c in group]) for group in groups],
    )
    if (
        digest(manifest) != info["manifest"]
        or sha256(archive.read_bytes()).hexdigest() != info["sha256"]
    ):
        raise ValueError("Unmatched group or archive")
    modes = METHODS[experiment]
    core = "double" if experiment == "echo" else "slide"
    extracted = []
    with lzma.open(archive) as f:
        for cases, line in zip(groups, f, strict=True):
            for item, entries in zip(cases, json.loads(line), strict=True):
                if set(entries) != set(modes):
                    raise ValueError("Missing comparison")
                data = {m: entry(experiment, item, entries[m]) for m in modes}
                if any(k != v["method"] for k, v in data.items()):
                    raise ValueError("Wrong method")
                extracted.append(data)
    for mode in modes:
        subset = [p[mode] for p in extracted if p[mode]["kind"] == core]
        ref = info["numbers"][core][mode]
        if (
            len(subset) != ref["n"]
            or sum(p["passed"] for p in subset)
            != ref["passed" if experiment == "echo" else "success"]
        ):
            raise ValueError("Different success count")
    return info["sha256"], extracted


def breakdown(rows):
    successful = [r["waits"] for r in rows if r["passed"] and r["moved"]]
    out = dict(
        n=len(rows),
        success=sum(r["passed"] for r in rows),
        cycles=sum(r["cycles"] for r in rows),
    )
    for flag in (
        "first",
        "requested",
        "read",
        "seen",
        "intent",
        "false",
        "wrong",
        "moved",
        "slow",
        "stale",
    ):
        out[flag] = sum(r[flag] or 0 for r in rows)
    out["ms"] = {
        field: measure(r[field] for r in rows if r["passed"] or field != "after_voice")
        for field in ("hold", "button", "onset", "voice", "after_voice")
    }
    out["success_ms"] = {k: measure(v[k] for v in successful) for k in STAGES}
    out["failures"] = dict(
        Counter(r["reason"] or r["state"] for r in rows if not r["passed"])
    )
    return out


def pair(rows, left, right):
    results = []
    gains = []
    losses = []
    for zipped in rows:
        a, b = zipped[left], zipped[right]
        if a["id"] != b["id"] or a["kind"] != b["kind"]:
            raise ValueError("Mismatched rows")
        if a["passed"] != b["passed"]:
            (losses if a["passed"] else gains).append(a["id"])
        if a["passed"] and b["passed"]:
            gaps = {k: round(a["waits"][k] - b["waits"][k], 3) for k in STAGES}
            results.append(dict(id=a["id"], delta=gaps))
    latency = [v["delta"]["resume"] for v in results]
    return dict(
        n=len(rows),
        won=gains,
        lost=losses,
        both=len(results),
        earlier=sum(t > 0 for t in latency),
        median_ms=round(median(latency), 3) if latency else None,
        range_ms=[min(latency), max(latency)] if latency else [],
        by_stage={k: measure(v["delta"][k] for v in results) for k in STAGES},
        observations=results,
    )


def report(root, experiment, model, parts):
    ids = {}
    rows = []
    for part in parts:
        ids[part], batch = load(root, experiment, part, model)
        rows.extend(batch)
    modes = METHODS[experiment]
    data = defaultdict(lambda: defaultdict(list))
    tests = []
    for values in rows:
        key = values[modes[0]]["kind"]
        if key in ("slide", "double"):
            tests.append(values)
        for mode, row in values.items():
            data[key][mode].append(row)
    contrast = {
        "compass": [("serial", "overlap")],
        "echo": [("film", "track")],
    }
    return dict(
        archives=ids,
        counts={
            k: {m: breakdown(records) for m, records in arms.items()}
            for k, arms in data.items()
        },
        paired={a + "-" + b: pair(tests, a, b) for a, b in contrast[experiment]},
        rows=rows,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("experiment", choices=SPLITS)
    p.add_argument("model", choices=("cpu4", "gpu27", "gpu4"))
    p.add_argument("--report", type=Path)
    p.add_argument("--write", action="store_true")
    p.add_argument("--pilot", action="store_true")
    a = p.parse_args()
    root = a.report or (HERE / a.experiment)
    result = report(
        root, a.experiment, a.model, ("pilot",) if a.pilot else SPLITS[a.experiment]
    )
    out = root / ("latency-" + a.model + ("-pilot" if a.pilot else "") + ".json")
    if a.write:
        store(out, result)
    if read(out) != result:
        raise ValueError("Different interruption results")
    for c, entries in result["counts"].items():
        for m, r in entries.items():
            print(
                c,
                m,
                r["success"],
                r["n"],
                r["false"],
                r["slow"],
                r["cycles"],
                r["success_ms"]["resume"].get("median"),
            )
    for k, v in result["paired"].items():
        print(k, v["both"], v["earlier"], v["median_ms"], v["range_ms"])


if __name__ == "__main__":
    main()
