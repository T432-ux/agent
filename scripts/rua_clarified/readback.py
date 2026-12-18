"""Veto impossible path constraints when every legal landing requires planar travel."""

import re
from unicodedata import normalize

from rua_facts.planner import answer
from rua_location.reading import in_motion, revised_veto
from rua_revised.readback import observe
from rua_transit.readback import underway

# During first carry the gripper is partway between the only two permitted
# landing sites. Neither is directly underneath it. These tests can only veto.
NO_TRAVEL = re.compile(
    r"\b(?:no|stop|avoid|without|never|not|don't|cannot|can't|mustn't|forbid)\b"
    r"[^,.!?;]{0,40}\b(?:horizontal(?:ly)?|lateral(?:ly)?|sideways|across|"
    r"sliding|side.to.side|forward|planar|x[ -]?y)\b"
    r"|\b(?:vertical(?:ly)?\s+only|only\s+(?:move\s+)?vertical(?:ly)?|"
    r"(?:no|without)\s+(?:(?:more|any|further)\s+)*(?:translation|drift|travel))\b"
    r"|(?:别|不要|不许|不再|不可|不能|不准|禁止|不得|结束|停止|无需|不允许|不做)"
    r"[^，。！？、,.!?;]{0,12}(?:水平|横向|横移|左右移|侧移|平移|前进)"
    r"|(?:仅|只)(?:许|能|可|准|允许)?(?:垂直|竖直|上下)"
)
LOCAL_RELEASE = re.compile(
    r"\b(?:lower|release|open|let go|put|place|set|drop|descend)\b"
    r"[^.!?;]{0,62}\b(?:right here|here|where it is|current (?:spot|location|position)|"
    r"straight down|directly (?:down|below|underneath)|immediately below)\b"
    r"|(?:原地|此处|这里|正下方|垂直向下|直接向下|直接往下|当前(?:位置|地点))"
    r"[^。！？!?;]{0,16}(?:松|放|降|落|张开)"
    r"|(?:松开|放到|放在|放下|落在|落到|降到)[^。！？!?;]{0,12}(?:正下方|此处|这里|当前(?:位置|地点))"
)


def requires_fixed_xy(words):
    text = normalize("NFKC", words).casefold().strip().replace("’", "'")
    return bool(NO_TRAVEL.search(text) or LOCAL_RELEASE.search(text))


def permission(receipt, words):
    proposal = revised_veto(receipt, words)
    if proposal is None:
        return None
    if requires_fixed_xy(words):
        # A request that combines suspension with a release is unsupported too.
        if proposal["scope"] != "hold" or re.search(
            r"\b(?:lower|release|open|put|drop|set down|let go|descend)\b|松开|放下|降落|张开",
            words,
            flags=re.IGNORECASE,
        ):
            return None
    return proposal


def decide(closed, current, words, model, *, log=None):
    receipt = dict(visual=observe(closed, current))
    previous = 0
    for key, query in (("operation", in_motion), ("final", underway)):
        entry = answer(query(words, model), model, None if log is None else log[key])
        if entry["sent"] < previous:
            raise ValueError("Out-of-order answers")
        receipt[key] = entry
        previous = entry["end"]
    receipt["no_planar_travel"] = requires_fixed_xy(words)
    if log is not None and receipt != log:
        raise ValueError("Wrong amendment evidence")
    return permission(receipt, words), receipt
