"""Score physical motion using hidden poses and the original spoken intent."""

from math import dist
import re
import numpy as np

from rua_relative.episode import verify_reply, WAIT
from rua_relative.judge import evaluate
from rua_relative.plan import parse
from rua_relative.form import compact
from rua_compass.judge import timing
from .sound import validate


def observed(poses, i, t):
    if t + 9 >= len(poses):
        return None
    moved = poses[t + 9, i, :2] - poses[t, i, :2]
    x, y = moved
    if max(abs(x), abs(y)) < 0.017 or min(abs(x), abs(y)) > 0.25 * max(abs(x), abs(y)):
        return None
    if abs(x) > abs(y):
        return "R" if x > 0 else "L"
    return "U" if y > 0 else "D"


def check_delivery(pub, at):
    receipt = pub["audio"]["delivery"]
    events = pub["events"]
    times = pub["timing"]
    change = at.get("change")
    act = pub["commands"]
    if change is None:
        if pub["update"] or pub["request"]:
            raise ValueError("No in-flight command")
        return None
    if not receipt or receipt[0]["kind"] != "onset" or receipt[0]["tick"] != change:
        raise ValueError("Interruption was not caused by audio")
    if times:
        for message in receipt:
            tick = message["tick"]
            if (
                not times["starts"][tick]
                <= message["received"]
                <= times["commands"][tick]
            ):
                raise ValueError("Message and action clocks disagree")
    u = pub["update"]
    if (
        change < 1
        or u["tick"] != change
        or not any(
            e["event"] == "hold" and e["tick"] == change and e["holding"]
            for e in events
        )
    ):
        raise ValueError("Did not hold the current grasp")
    if [e["text"].strip() for e in receipt if e["kind"] == "final"] != u["words"]:
        raise ValueError("Wrong transcript")
    samples = u["samples"]
    if [s["tick"] for s in samples] != list(range(change, change + len(samples))):
        raise ValueError("Discontinuous camera stream")
    request = pub["request"]
    if request:
        tick = request["tick"]
        if tick != u["sent"] or not any(
            m["kind"] == "final" and m["tick"] <= tick - 4 for m in receipt
        ):
            raise ValueError("Used a partial instruction")
        if not re.fullmatch("[a-f0-9]{64}", request["request"]):
            raise ValueError("Missing submission")
        reply = verify_reply(request["reply"], request["request"])
        if reply["output_tokens"] > 10 or u["read"] != request.get("read"):
            raise ValueError("Invalid reply or completion time")
        if u["read"] is not None and (
            u["read"] < tick or not times and u["read"] != tick + WAIT
        ):
            raise ValueError("Used a response before it arrived")
        if pub["mode"] == "track":
            if request["picture"] or u["indices"] is not None:
                raise ValueError("The language request must omit the images")
        else:
            seq = u["indices"]
            if (
                not request["picture"]
                or len(seq) != 5
                or (seq[0] != 0 or seq[-1] > tick - change)
            ):
                raise ValueError("Incorrect frame count or using future data")
            if pub["mode"] == "ends" and seq[1:4] != [None] * 3:
                raise ValueError("Intervening images in the endpoint condition")
            if pub["mode"] == "film" and not all(a < b for a, b in zip(seq, seq[1:])):
                raise ValueError("Incorrect exposure order")
    elif u["sent"] is not None or u["read"] is not None:
        raise ValueError("Phantom decision")
    commit = u["applied"]
    changed = next(
        (i for i in range(change, len(act)) if act[i] != act[change - 1]), None
    )
    if commit is not None and (
        not request or commit != u["read"] or not u["code"] or u["code"] == "X"
    ):
        raise ValueError("Invalid resume")
    if changed is not None and (commit is None or changed < commit):
        raise ValueError("Old command during the interruption")
    return changed


def score(scene, pub, priv, clips, decoder=None):
    case = scene.case
    at = priv["at"]
    schedule = pub["audio"]["schedule"]
    overlap = validate(pub["audio"], clips, pub["timing"] is not None, decoder)
    n = len(pub["commands"])
    contacts = priv["contact"]
    if "input" in schedule:
        if schedule["reply"] + 4 != schedule["input"]:
            raise ValueError("Wrong speech offset")
        planned = [schedule["input"] + k for k, _ in scene.motion]
        if contacts != [t for t in planned if t < n]:
            raise ValueError("Wrong physical intervention time")
    elif contacts:
        raise ValueError("Unexpected motion")
    if at.get("touch") != (contacts[0] if contacts else None):
        raise ValueError("Wrong timestamp of external contact")
    changed = check_delivery(pub, at)
    initial = pub["proposal"]
    verify_reply(initial, initial["request_sha256"])
    try:
        motion = compact(initial["text"], "form", pub["measurements"])
    except ValueError:
        motion = ""
    if motion != pub["program"]:
        raise ValueError("Different initial motion")
    turns = [dict(tick=0, reply=dict(text=motion))]
    u = pub["update"]
    if u:
        accepted = u["read"] or n - 1
        turns.append(
            dict(tick=u["tick"], accepted=accepted, reply=dict(text=u["code"]))
        )
        if u["code"] and u["code"] != "X":
            parse(u["code"], pub["measurements"])
    base = evaluate(case, dict(pub, style="panel", turns=turns), priv)
    poses = np.asarray(priv["poses"])
    a = case.first[0]
    directions = [observed(poses, a, t) for t in contacts]
    path_ok = len(contacts) == len(scene.motion) and None not in directions
    moving = scene.which != "pause"
    target = None
    net = None
    if path_ok:
        net = round(
            1000 * dist(poses[contacts[-1] + 9, a, :2], poses[contacts[0], a, :2]), 3
        )
        target = directions[0 if scene.which == "first" else -1]
    relevant = (
        not moving
        or path_ok
        and target == case.changed[2]
        and changed is not None
        and changed >= contacts[-1] + 9
    )
    success = bool(base["passed"] and relevant)
    visible = [s["direction"] for s in u["slides"]] if u else []
    audio = pub["audio"]["record"]["events"]
    asr = next((e for e in audio if e["kind"] == "onset"), None)
    clock = timing(pub, at, changed)
    if clock and asr and "change" in at:
        start = at["change"]
        sent = pub["timing"]["commands"]
        clock["onset_to_hold_ms"] = round((sent[start] - asr["at"]) / 1e6, 3)
        clock["stale_changes"] = sum(
            i > 0 and t > asr["at"] and pub["commands"][i] != pub["commands"][i - 1]
            for i, t in enumerate(sent[:start])
        )
    return dict(
        passed=success,
        moving=moving,
        first_plan=base["plan"],
        first=base["first"] is not None,
        held=base["stopped"],
        entered=u is not None,
        requested=pub["request"] is not None,
        revision=base["revision"],
        wrong=base["wrong"],
        claimed=base["claimed"],
        false=bool(base["claimed"] and not success),
        seen=bool(path_ok and directions == visible),
        path=directions,
        net_mm=net,
        observed=visible,
        target=target,
        error=base["terminal"] if moving else None,
        change=at.get("change"),
        dispatched=changed,
        packets_together=overlap,
        clock=clock,
    )
