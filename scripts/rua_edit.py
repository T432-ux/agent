"""Validate a deliberately narrow bilingual edit without choosing a visual label."""

import re

from gpt_g1.agent_policy import _appearances

EN = re.compile(
    r"(?:change|switch|replace)\s+(?:the\s+)?(?:second|remaining|next)\s+"
    r"(?:piece|object|block|item)\s+(?:to|with|for)\s+(?:the\s+)?([a-z]+)"
    r"(?:\s+(?:piece|object|block|item))?\s*[.,;!]\s*"
    r"(?:keep|preserve|retain)\s+(?:everything else|the rest)"
    r"(?:\s+(?:unchanged|the same|as is))?\s*[.!]?"
)
ZH = re.compile(
    r"(?:第二件|第二个|下一件|剩下那件)(?:物体|物品|积木)?(?:换成|改为|改成)"
    r"([\u4e00-\u9fff]{1,3}?)(?:物体|物品|积木)?[，。,.；]"
    r"(?:其余|其他|其它)(?:要求|条件)?(?:保持|不变|照旧|保持不变)[。！.!]?"
)


def replacement(text):
    """Recognize only a single affirmative source substitution plus retention."""
    s = text.casefold().strip()
    m = EN.fullmatch(s) or ZH.fullmatch(re.sub(r"\s+", "", s))
    if not m:
        return None
    names = list(_appearances(m[1]))
    if len(names) != 1 or names[0][1] == "container":
        return None
    if not m[1].isascii() and not re.fullmatch(r"[^色]{1}色?", m[1]):
        return None
    return names[0][0]


def compatible(required, observation):
    return bool(
        required
        and observation["role"] == "graspable"
        and observation["color_hint"] == required
    )
