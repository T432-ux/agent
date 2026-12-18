"""Keep permissions separate from choosing a route; no identifiers or answer keys."""

from hashlib import sha256
from pathlib import Path
import re
from unicodedata import normalize

from rua_button_veto.permission import restriction
from rua_facts import planner as facts

# The standalone counterfactual probe pins this file, including its exact dependency.
PARENT = "6d0a7e45b3e85727039d4449ffe312aba4a0bf5b3544e0b8198629cecc692aae"
if sha256(Path(facts.__file__).read_bytes()).hexdigest() != PARENT:
    raise RuntimeError("Unregistered constraint compiler")


def veto(words):
    """These narrow lexical witnesses can only block; they never create an action."""
    if restriction(words) == "decline":
        return True
    text = " ".join(normalize("NFKC", words).casefold().replace("’", "'").split())
    return any(
        re.search(pattern, text)
        for pattern in (
            r"\b(?:abort|cancel|halt|emergency stop)\b|取消|停手|紧急停止",
            r"\b(?:keep|leave)\s+(?:both|all|every|everything|neither)\b[^.?!,;]{0,40}\b(?:untouched|unchanged|unmoved|stationary|still|in place|alone|where they are)\b",
            r"\b(?:do not|don't|never)\s+(?:touch|move)\s+(?:either|any|both|anything)\b",
            r"(?:两[个块件]|所有|全部|任何)[^。！？,，；]{0,14}(?:都|均)?(?:不能动|不许动|不要动|保持原位|不得移|不许移|保持不动)",
            r"\b(?:rotate|turn|twist|spin|unscrew)\s+(?:the |a |this |that )?(?:button|switch|key)\b",
            r"(?:旋转|转动|拧)[^。！？，,]{0,8}(?:按钮|开关|按键)",
        )
    )


def goal_packet(board, words, model):
    keys = list(facts.cards(board))
    system = (
        "Translate the physical request into an exact goal and press count. Use original object "
        "positions. 'Other' excludes the object just named. If one stays still, move only the "
        "remaining one. Exchanging objects leaves the spare free. Use a sequence only for a "
        "partial rearrangement. Select a measured goal: " + " / ".join(keys) + ". "
        "Press each means AFTER EACH MOVE, even temporary transfers. Press once means a single "
        "confirmation at the end. Press never if a press is prohibited or not requested. "
        "Reject unsupported or cancelled operations. Only transfers and taps are available."
    )
    grammar = (
        '"Goal: " '
        + facts.enum(keys + ["reject"])
        + ' ". Press: " ("each" | "once" | "never")'
    )
    return facts.packet(model, system, words, grammar)


def checks(board, words, model):
    request = facts.protected(board, words, model)
    request["messages"][0]["content"] += (
        " A starting order does not freeze any object. In an exchange, both move, "
        "so Keep must be none regardless of which moves first."
    )
    return request


def decide(rgb, board, words, model, log=None, *, revoked=lambda: False):
    if veto(words) or not facts.cards(board):
        return None, {}
    replies = {}
    for key, fn in (
        ("goal", goal_packet),
        ("scope", checks),
        ("order", facts.precedence),
    ):
        if revoked():
            return None, replies
        if key == "order":
            label = replies["goal"]["text"][6:].split(". Press: ")[0]
            if len(facts.cards(board).get(label, [])) < 2:
                break
        r = facts.answer(
            fn(board, words, model), model, None if log is None else log[key]
        )
        if any(q["end"] > r["sent"] for q in replies.values()):
            raise ValueError("Out of order")
        replies[key] = r
    program = facts.compile_readings(
        board,
        words,
        replies["goal"]["text"],
        replies["scope"]["text"],
        replies.get("order", {}).get("text", "First: free"),
    )
    return program, replies
