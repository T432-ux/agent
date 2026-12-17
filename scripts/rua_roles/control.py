"""Offer a second opinion without exporting any scene id or private score."""

from unittest.mock import patch

from controller import HOLD
from rua_band.census import inputs
from rua_band.controller_impl import play, TICKS
from rua_cue.panel import subject
from rua_desk import point
from servo import Refusal
from .bindings import ARMS, prompt, revise, decision


def operate(arm, words, profile, alias, state, photo, advance, ask):
    if arm not in ARMS:
        raise ValueError("Unknown condition")
    original = point.choose

    def choose(frame, read, request, name, blocked, tick):
        hand = read().copy()
        scene, turn = original(frame, read, request, name, blocked, tick)
        code = turn["code"]
        transfer = subject(code) if turn["tool"] == "A" else None
        if not transfer:
            return scene, turn
        check = dict(
            initial=code,
            exposure=frame.fingerprint,
            panel=None,
            selected=None,
            reason=None,
            evidence=None,
            binding=None,
            revised=None,
        )
        turn["roles"] = check
        try:
            body, info = prompt(frame, hand, scene, request, alias)
        except ValueError as ex:
            check["reason"] = str(ex)
        else:
            check["panel"] = info
            answer = point.complete(body, name)
            for _ in range(TICKS):
                tick(HOLD, "select")
            check["selected"] = answer["text"]
            fresh, bundle, _ = inputs(photo, read)
            check["evidence"] = fresh
            try:
                new, mapping = revise(
                    code, check["selected"], scene, bundle[1] if bundle else None
                )
            except Refusal as ex:
                check["reason"] = str(ex)
            else:
                check["revised"] = new
                check["binding"] = mapping
        actual = decision(arm, code, check["revised"])
        check["chosen"] = actual
        if not actual:
            turn["tool"] = "X"
            turn["code"] = None
            if not check["reason"]:
                check["reason"] = "Original transfer disagrees with the second reading"
        else:
            turn["code"] = actual
        return scene, turn

    with patch.object(point, "choose", choose):
        return play("extra", words, profile, alias, state, photo, advance, ask)
