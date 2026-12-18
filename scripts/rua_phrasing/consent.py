"""A narrow, diagnostic interpretation of a button as the object of 'give'."""

import re
from unicodedata import normalize
from rua_sighting.readback import agree

# Only a positive, final, counted tap on the button. Do not drop the preceding
# clause or change either original model call. This study grants no action.
FINAL_TAP = re.compile(
    r"(?P<link>(?:,\s*|\s+)(?:and|then|and then)\s+)"
    r"give\s+the\s+button\s+(?:exactly\s+)?(?:one|a\s+single)\s+tap"
    r"(?P<end>\s+(?:at\s+the\s+(?:very\s+)?end|after\s+(?:the\s+)?"
    r"(?:(?:whole|entire)\s+)?(?:exchange|swap|transfer|move)(?:\s+is\s+complete)?))"
    r"[.!]?\s*$"
)
OTHER = re.compile(
    r"\b(?:give|hand|pass|bring|offer|take|deliver|feed|send|throw|drop|tap|"
    r"push|touch|press|hit|click|button|switch|release|someone|them\s+to|"
    r"no|not|never|before|without|except|unless|if|avoid|don't|mustn't|then|and)\b"
    r"|[,:.!?;\n]"
)


def compare(receipt, words):
    original = agree(receipt, words)
    if original is not None:
        return original
    text = normalize("NFKC", words).casefold().strip().replace("’", "'")
    match = FINAL_TAP.search(text)
    if not match:
        return None
    prefix = text[: match.start()].strip()
    if not prefix or OTHER.search(prefix) or not prefix.isascii():
        return None
    equivalent = prefix + match["link"] + "tap the button once" + match["end"]
    decision = agree(receipt, equivalent)
    if decision and decision["press"] and decision["scope"] in ("single", "exchange"):
        return decision
    return None
