"""Narrow veto for explicit, unqualified button prohibitions in English and Chinese.

Never grants a new tool or chooses an object, path, or confirmation schedule.
Outside these surface forms, the ordinary planner still has to interpret the text.
"""

import re
import unicodedata

TARGET = r"(?:(?:the|a|any|either|this|that|another|both|all)\s+)?(?:buttons?|switch(?:es)?|keys?|anything)"
VERB = r"(?:press|push|hit|tap|touch|click|activate|use)"
GLOBAL = re.compile(
    rf"(?:(?:please\s+)?(?:do\s+not|don't|never|must\s+not)\s+{VERB}\s+{TARGET}"
    rf"|no\s+(?:button|key|switch)\s+(?:press(?:es)?|taps?|clicks?|activations?)"
    rf"|(?:without|no)\s+(?:pressing|pushing|touching|tapping|activating)(?:\s+{TARGET})?)"
    r"(?:\s+(?:at all|at any time|throughout|under any circumstances))?"
    r"|(?:请)?(?:全程|始终|整个过程(?:中)?|任何时候|从头到尾)?(?:都)?"
    r"(?:禁止|不要|不得|别|不允许|不准|不能|无需|不必|不)"
    r"(?:再)?(?:按(?:压|下|动)?|点击|碰|触碰|操作|触发)(?:任何|这个|那个|任何一个)?"
    r"(?:按钮|按键|开关|键|键钮)(?:了)?"
)
MENTION = re.compile(
    r"\b(?:press(?:es|ed|ing)?|buttons?|switch(?:es)?|keys?|push\s+it|tap\s+it)\b"
    r"|按钮|按键|开关|按下|按压|按(?:一|两|三|几|[0-9])次"
)
BOUNDARY = re.compile(r"[,.!?;:\n。！？；，、]+")
EXCEPTION = re.compile(
    r"\b(?:unless|except|until|before|after|if)\b|除非|除了|如果|之前|之后"
)
NEGATED = re.compile(
    rf"\b(?:don't|do not|never|must not)\s+{VERB}\b|(?:不要|禁止|不得|别|不准|不允许)按"
)


def restriction(words):
    """Return 'mask', 'decline' for conflicting clauses, or 'unchanged'."""
    if not isinstance(words, str) or not words.strip():
        return "decline"
    text = unicodedata.normalize("NFKC", words).casefold().replace("’", "'")
    parts = [" ".join(v.split()) for v in BOUNDARY.split(text) if v.strip()]
    clauses = []
    negative = False
    for part in parts:
        # A list separator can introduce a standalone imperative.
        part = re.sub(r"^(?:and\s+|并且|并)", "", part).strip()
        if GLOBAL.fullmatch(part):
            negative = True
        elif m := re.search(r"\bwithout\s+", part):
            if GLOBAL.fullmatch(part[m.start() :]):
                negative = True
                clauses.append(part[: m.start()])
            else:
                clauses.append(part)
        else:
            clauses.append(part)
    if negative:
        if any(MENTION.search(c) or EXCEPTION.match(c) for c in clauses):
            return "decline"
        return "mask"
    # A temporary prohibition is not a global ban. Leave it to the ordered plan.
    if NEGATED.search(text) and MENTION.search(text):
        if EXCEPTION.search(text) or re.search(
            r"\b(?:during|while|yet|in between)\b|中途|过程|暂时|先不|一开始", text
        ):
            return "unchanged"
        # Recognized negative, uncertain scope (such as one of multiple buttons).
        return "decline"
    return "unchanged"
