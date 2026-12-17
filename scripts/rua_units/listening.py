"""Mandarin number and unit evidence, independent of scene, colour and task."""

from unittest.mock import patch
import re

DIGITS = "零一二三四五六七八九"
UNITS = ("厘米", "毫米", "公分", "千米", "分米", "角度", "距离", "方向", "多少", "长度")
NUMERALS = "零〇一二三四五六七八九十百千万亿两幺"
QUANTITY = re.compile(r"([0-9" + NUMERALS + r"]+)(厘米|毫米|公分)")
UNCLEAR = re.compile(
    r"取消|停止|停下|别动|暂停|不动|不要|不放|不用|先停|别放|或|大约|左右|不到|超过|负|点|半|至|[～~+\-]|[0-9][.][0-9]"
)


def number(n):
    if not 0 <= n <= 999:
        raise ValueError("Expected a nonnegative quantity below a thousand")
    if n < 10:
        return DIGITS[n]
    if n < 100:
        return (
            (DIGITS[n // 10] if n >= 20 else "")
            + "十"
            + (DIGITS[n % 10] if n % 10 else "")
        )
    tail = n % 100
    sub = (
        ""
        if not tail
        else ("零" if tail < 10 else "一" if tail < 20 else "") + number(tail)
    )
    return DIGITS[n // 100] + "百" + sub


NUMBERS = {number(n): n for n in range(1, 1000)}
VOCABULARY = UNITS + tuple(number(n) for n in range(1, 100))


def decoder(directory, variant):
    import domain

    if variant == "plain":
        return domain.recognizer(directory, "lexicon")
    if variant not in ("metric", "check"):
        raise ValueError("Unknown decoder")
    # Only recognizer construction reads this list. The identical words
    # have equal weight for every number, voice, geometry and instruction.
    with patch.object(domain, "VOCABULARY", domain.VOCABULARY + VOCABULARY):
        return domain.recognizer(directory, "lexicon")


def magnitude(text):
    """Return an integral distance in cm, only when explicit and unique."""
    s = re.sub(r"\s", "", text)
    hits = QUANTITY.findall(s)
    if len(hits) != 1 or UNCLEAR.search(s):
        return None
    digits, unit = hits[0]
    # Reject ranges, a second quantity with an omitted unit and decimals.
    rest = QUANTITY.sub("", s)
    rest = re.sub(
        "第[一二三四五六七八九十0-9]+次|最后一次|头一次|上一次|那一次", "", rest
    )
    if re.search(r"[0-9" + NUMERALS + r"]|厘米|毫米|公分|分米|千米", rest):
        return None
    if re.fullmatch(r"[1-9][0-9]{0,2}", digits):
        value = int(digits)
    else:
        value = NUMBERS.get(digits.replace("两", "二"))
    if not value:
        return None
    if unit == "毫米":
        if value % 10:
            return None
        value //= 10
    return value if 8 <= value <= 30 else None


def permits(transcript, answer):
    match = re.fullmatch(r"(first|last) ([89]|[12][0-9]|30)", answer)
    return bool(match and magnitude(transcript) == int(match[2]))
