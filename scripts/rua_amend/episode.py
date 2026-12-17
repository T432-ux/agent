"""Paired amendments with the exact same initial call, images and holds."""

from copy import deepcopy

from observe import measure
from rua_relative.driver import Driver
from rua_relative.episode import (
    WAIT,
    LIMIT,
    TAIL,
    Interventions,
    observe,
    verify_reply,
    consume,
    image_hash,
    consult,
)
from rua_relative.judge import evaluate, decoded
from rua_relative.pairs import identifier
from rua_relative.rig import Apparatus
from .tool import request, apply, require_change


def as_execution(pub):
    # The evaluator accepts plans in a compact form. Keep the raw language
    # replies unmodified in the record and supply a separate action projection.
    view = deepcopy(pub)
    text = decoded(dict(pub, turns=pub["turns"][:1]))[0]
    view["style"] = "panel"
    view["turns"][0]["reply"]["text"] = text or ""
    for turn in view["turns"][1:]:
        turn["reply"]["text"] = turn["execution"]
    return view


def compare_prefix(old, reply, hidden):
    a = old["public"]
    b = old["private"]
    if (
        reply["turns"][0] != a["turns"][0]
        or reply["frame"] != a["frame"]
        or b["at"] != hidden["at"]
    ):
        raise ValueError("Unmatched starting condition")
    t = b["at"]["change"]
    k = t + WAIT
    if not (
        a["commands"][:k] == reply["commands"][:k]
        and a["actual"][: k + 1] == reply["actual"][: k + 1]
        and b["poses"][: k + 1] == hidden["poses"][: k + 1]
        and reply["turns"][1]["accepted"] == k
        and a["turns"][1]["accepted"] == k
    ):
        raise ValueError("Different motion during the shared prefix")


def run(case, old, ask, *, record=None):
    source = old["public"]
    if (
        not case.edit
        or source["mode"] != "live"
        or source["style"] != "form"
        or "timing" in source
    ):
        raise ValueError("Expected a matched accelerated control")
    if "change" not in old["private"]["at"]:
        if len(source["turns"]) != 1:
            raise ValueError("Unexpected amendment")
        return None
    alias = source["alias"]
    turns = [source["turns"][0]]
    changes = Interventions(case)
    inputs = []
    control = []
    truth = []
    images = []
    with Apparatus(case.layout) as w:
        frame = measure(0, 0, w.view())
        arm = Driver(frame, "live")
        _, ref = consult(frame, case.text, alias, "form", "", "", 0)
        first = verify_reply(turns[0]["reply"], ref["request"])
        consume(arm, first, "form", 0, 0)
        for tick in range(LIMIT):
            change = changes.deliver(tick, arm, w)
            if change:
                arm.interrupt(tick)
                params = request(change, alias)
                key = identifier(params)
                second = verify_reply(ask(params), key)
                turns.append(
                    dict(
                        tick=tick,
                        epoch=arm.epoch,
                        placed=arm.progress,
                        request=key,
                        update=change,
                        reply=second,
                    )
                )
            if len(turns) == 2 and tick == turns[1]["tick"] + WAIT:
                action = apply(arm, tick, turns[1]["epoch"], turns[1]["reply"]["text"])
                turns[1].update(accepted=tick, execution=action)
            seen, rgb, wrist = observe(arm, w, tick, True)
            if seen or wrist:
                images.append(
                    [
                        tick,
                        seen.fingerprint if seen else None,
                        image_hash(wrist) if wrist else None,
                    ]
                )
            enc = w.read()
            action = arm.advance(tick, enc, seen, rgb, wrist)
            if tick == LIMIT - 1 and not arm.done:
                arm.stop("Control horizon exceeded")
            if record:
                record(w, arm, tick, changes.at)
            inputs.append(enc.tolist())
            control.append(action.tolist())
            truth.append(w.truth().tolist())
            w.advance(action)
            if arm.done:
                break
        for _ in range(TAIL):
            inputs.append(w.read().tolist())
            truth.append(w.truth().tolist())
            w.advance(arm.command)
    pub = dict(
        mode="live",
        style="form",
        alias=alias,
        turns=turns,
        frame=frame.fingerprint,
        measurements={k: list(p.xy) for k, p in arm.original.items()},
        commands=control,
        actual=inputs,
        events=arm.events,
        views=images,
        state=arm.state,
        reason=arm.reason,
    )
    priv = dict(at=changes.at, poses=truth)
    compare_prefix(old, pub, priv)
    return dict(public=pub, private=priv, score=evaluate(case, as_execution(pub), priv))


def audited(case, old, row):
    at = old["private"]["at"]
    if "change" not in at:
        if row is not None:
            raise ValueError("Amendment without a prompt")
        return old["score"], old["score"], None
    pub, priv = row["public"], row["private"]
    compare_prefix(old, pub, priv)
    turn = pub["turns"][1]
    if turn["update"] != case.edit or turn["tick"] != at["change"]:
        raise ValueError("Wrong timing")
    r = verify_reply(turn["reply"], identifier(request(case.edit, pub["alias"])))
    if r["request_sha256"] != turn["request"]:
        raise ValueError("Wrong inference")
    word = turn["execution"]
    if word:
        from rua_relative.plan import parse
        from .tool import amend

        ids = pub["measurements"]
        current = parse(old["score"]["emitted"][0], ids)
        if amend(current, turn["placed"], True, r["text"]) != word:
            raise ValueError("Different expansion")
        require_change(current, turn["placed"], word, ids)
    if evaluate(case, as_execution(pub), priv) != row["score"]:
        raise ValueError("Different physical grade")
    return old["score"], row["score"], r
