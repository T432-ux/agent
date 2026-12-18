"""Isolate the stated position from local word-boundary errors. No motion interface."""

import re
from unicodedata import normalize

from rua_phrasing.consent import compare
from rua_sighting.readback import agree, operation

ORDINAL = re.compile(r"\b(the|this|that)\s+second\s+(one|piece|cube|block)\b")
LIMIT = re.compile(
    r"\b(?:wait|delay|pause|timed?|until|during|if|unless|without\s+moving|"
    r"before|after\s+(?:a|one|two|\d+)|seconds?|minutes?|hours?|"
    r"person|human|recipient|somebody|someone|pass|deliver|give|hand|"
    r"drop|throw|open|close|then\s+do|standby)\b"
    r"|(?:[0-9一二三四五六七八九十两]+)(?:秒|分钟)|递给|交给|交到|扔|抛"
)
# A negative clause is still a prohibition when it follows an additive adverb.
ALSO = re.compile(
    r"(^|[。,，、;；!?！？]\s*)也(?=(?:不要|禁止|别|不得|不许|不准|不能)"
    r"(?:再)?(?:按|碰|触碰|点击)(?:按键|按钮|开关|键)(?:了)?(?:$|[。,.，、;；!?！？]))"
)
EXCLUDE = re.compile(
    r"\b(?:do not|don't|never)\s+move\s+the\s+other\s+(?:piece|block|cube|one)"
    r"\s+or\s+(?:press|tap|touch|push)\s+the\s+button\b"
)


def in_motion(words, model):
    body = operation(words, model)
    before = "A gripper is holding a cube above its own mat."
    after = (
        "A gripper is carrying a cube in the air between its original mat and "
        "the previously empty mat, not directly above either one."
    )
    message = body["messages"][0]
    if message["role"] != "system" or message["content"].count(before) != 1:
        raise ValueError("Unexpected original motion question")
    message["content"] = message["content"].replace(before, after)
    return body


def revised_veto(receipt, words):
    # Never touch the user message supplied to the model or either model output.
    # Only re-evaluate an existing refusal, keeping both original semantic checks.
    prior = agree(receipt, words)
    if prior is not None:
        return prior
    other = compare(receipt, words)
    if other is not None:
        return other
    text = normalize("NFKC", words).casefold().strip().replace("’", "'")
    ordinal = ORDINAL.sub(r"\1 other \2", text)
    reduced = ALSO.sub(r"\1", ordinal)
    if reduced == text or LIMIT.search(reduced):
        return None
    decision = agree(receipt, reduced)
    if not decision or decision["scope"] not in ("return", "single"):
        return None
    # Neither case below can introduce permission to press a button.
    if reduced != ordinal or EXCLUDE.search(reduced):
        if decision["press"]:
            return None
    return decision
