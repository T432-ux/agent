"""Guard unsupported physical requirements without authoring any action."""

import re
from unicodedata import normalize

from rua_terms import planner as terms
from rua_contract.planner import confirmed_prefix


def unsupported(words):
    """Conservative, non-exhaustive vetoes for motions the rearrangement tool lacks."""
    text = normalize("NFKC", words).casefold()
    return any(
        re.search(rule, text)
        for rule in (
            r"\b(?:unscrew|rotate|turn|roll|flip|twist|stack|pile|atop|slide|push\s+the\s+(?:cube|block)|cut|slice|water|photograph|record|open\s+the|close\s+the)\b",
            r"\b(?:photos?|pictures?|drawer|doors?|dial|knobs?|lamps?|plants?|cameras?|phones?|clockwise|degrees?|seconds?|minutes?)\b",
            r"\b(?:twice|thrice|continuously|depressed|no lifting|never lift|without (?:ever )?(?:lifting|picking)|(?:may|must) (?:ever |not )?be lifted)\b",
            r"翻[转面个]|旋转|转动|拧|抽屉|开门|关门|关掉|灯|照相|拍照|录像|手机|切开|推开|滑动|切割|浇水|充电|堆叠|按住|长按|不得抬|不要拿起|不许拿起|(?:[0-9一二三四五六七八九十两]+)(?:秒|分钟)",
        )
    )


def decide(rgb, board, words, model, log=None, *, revoked=lambda: False):
    if unsupported(words):
        return None, {}
    plan, replies = terms.decide(rgb, board, words, model, log, revoked=revoked)
    if plan is not None or revoked():
        return plan, replies
    # An explicit end instruction, two stated placements, matching named
    # endpoints and the same first mover are more specific than a generic
    # answer about an empty site. Never extend a partial path by this rule.
    if re.search(
        r"\b(?:end|stop|finish) (?:there|after (?:these )?two (?:moves|steps))\b|到此为止|只做这两步|两次就停",
        normalize("NFKC", words).casefold(),
    ):
        proposal = confirmed_prefix(board, words, replies)
        if proposal and terms.previous.units(words) in (1, 2):
            return proposal, replies
    return None, replies
