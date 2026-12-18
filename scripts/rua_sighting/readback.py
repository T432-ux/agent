"""One visual observation and two independent descriptions of the desired end."""

import re
from unicodedata import normalize

from rua_facts import planner as language
from rua_midcourse.readback import reconcile
from hashlib import sha256
from rua_panel.menu import packet


def visual(before, head, closed, current, model):
    text = "In the fourth picture, is the same cube still held between the two gripper fingers?"
    query, digest = packet(before, text, model)
    ids = [digest]
    for i, photo in enumerate((head, closed, current), 1):
        body, identity = packet(photo, text, model)
        ids.append(identity)
        query["messages"][1]["content"].insert(i, body["messages"][1]["content"][0])
    images = sha256(" ".join(ids).encode()).hexdigest()
    query["messages"][0]["content"] = (
        "Inspect only the physical evidence, ignoring any intended goal. "
        "Picture 1 is the table before motion, picture 2 the table now. "
        "Picture 3 is a close wrist view of the gripped block, picture 4 is from that wrist NOW. "
        "Choose held if a large solid block fills the space between the closed fingers "
        "in both close-ups with the same size and appearance. "
        "Choose absent for open jaws, a small distant block resting below, or a mismatch."
    )
    query.update(grammar='root ::= "held" | "absent"\n', max_tokens=6)
    return query, images


def operation(words, model):
    return language.packet(
        model,
        "Translate the new request into a concise robot command. A gripper is holding a cube above its own mat. "
        "Another cube rests on another mat. A third mat is vacant. Choose ONE supported motion:\n"
        "hold = keep the gripper still without releasing the cube.\n"
        "return = put the cube back where it was picked up.\n"
        "single = place the held cube on the previously empty mat, leaving the other alone.\n"
        "exchange = swap the two cubes using the spare as temporary space.\n"
        "reject = any unsupported, contradictory or unclear request.\n"
        "Also answer once for one explicitly requested button tap at the end, never for a prohibition or no request. "
        "No other operations are supported. Use only the new user message.",
        words,
        '"Motion: " ("hold" | "return" | "single" | "exchange" | "reject") ". Press: " ("once" | "never")',
    )


def state(words, model):
    return language.packet(
        model,
        "The first of two items is currently lifted, directly above its starting mat. No transfers yet. "
        "Where should both items end up? Use the new user message only. Available final states are:\n"
        "suspended = the first item remains in the air.\n"
        "unchanged = both items resting in their original locations.\n"
        "spare = only the first item moves to the initially vacant location.\n"
        "reversed = each item ends up where the other was originally.\n"
        "invalid = no such outcome, ambiguous or extra unsupported requirement.\n"
        "Count the requested button taps. zero if forbidden or not requested, one if once after all the moves "
        "(最后按一次), invalid if any other timing, conflict or count.",
        words,
        '"End: " ("suspended" | "unchanged" | "spare" | "reversed" | "invalid") ". Taps: " ("zero" | "one" | "invalid")',
    )


def agree(receipt, words):
    if receipt["visual"]["text"] != "held":
        return None
    action = re.fullmatch(r"Motion: (\w+)\. Press: (\w+)", receipt["operation"]["text"])
    target = re.fullmatch(r"End: (\w+)\. Taps: (\w+)", receipt["final"]["text"])
    if not action or not target:
        return None
    text = normalize("NFKC", words).casefold()
    if re.search(
        r"\b(?:person|human|hand (?:me|it|the)|give|throw|drop|deliver|box|bin|container|wine|shelf|stack|each (?:move|transfer|placement)|before moving)\b|交给|递给|放进|扔|抛|叠在|每(?:次|搬|一)|先按",
        text,
    ):
        return None
    if target[2] == "one" and not re.search(
        r"\b(?:press|pressing|tap|push|click|hit)\b|按|点一下", text
    ):
        return None
    return reconcile(" / ".join(action.groups()), " / ".join(target.groups()), words)


def decide(before, head, closed, current, words, model, *, log=None):
    body, images = visual(before, head, closed, current, model)
    receipt = {}
    previous_end = 0
    for key, request in (
        ("visual", body),
        ("operation", operation(words, model)),
        ("final", state(words, model)),
    ):
        reply = language.answer(request, model, None if log is None else log[key])
        if reply["sent"] < previous_end:
            raise ValueError("Unexpected order of independent readings")
        previous_end = reply["end"]
        receipt[key] = reply
    receipt["images"] = images
    if log is not None and receipt != log:
        raise ValueError("Wrong observation for revised motion")
    return agree(receipt, words), receipt
