"""Ask about retained material, terminal occupancy and contact separately."""

from hashlib import sha256
import re
from unicodedata import normalize

from rua_facts import planner as language
from rua_midcourse.readback import reconcile
from rua_panel.menu import packet

ACTIONS = {
    "stay suspended": "hold",
    "back to origin": "return",
    "to the vacant mat": "single",
    "swap the two": "exchange",
}
FINAL = {
    "held in air": "suspended",
    "both on original mats": "unchanged",
    "held one on spare": "spare",
    "each on the other's mat": "reversed",
}


def visual(before, head, contact, current, words, model):
    out, overview = packet(before, words, model)
    images = [overview]
    sequence = []
    for image in (head, contact, current):
        other, digest = packet(image, words, model)
        sequence.append(other["messages"][1]["content"][0])
        images.append(digest)
    out["messages"][1]["content"][1:1] = sequence
    out["messages"][0]["content"] = (
        "Inspect this short sequence. Two head views show the initial table and the current table. "
        "Two WRIST close-ups show the jaws at closing time and now, respectively. "
        "The head camera can be occluded. Look between the black jaws in the last photo. "
        "Is the same solid cube still held? Answer yes or no. "
        "Now translate the operator's NEW command into a goal. "
        "The original mat is directly underneath the gripper. The spare is the mat that "
        "was empty in the first photo. If only the held cube is moving to the spare, the other stays still. "
        "Swapping both is possible via the spare. A request to keep holding is a goal in itself. "
        "Report a single final tap only if explicitly requested, otherwise never. "
        "Only these outcomes are available. For any extra or contradictory request use unsupported."
    )
    out["grammar"] = (
        'root ::= "Holding: " ("yes" | "no") ". Goal: " '
        + language.enum([*ACTIONS, "unsupported"])
        + ' ". Button: " ("never" | "once")\n'
    )
    out["max_tokens"] = 32
    return out, sha256(" ".join(images).encode()).hexdigest()


def final(words, model):
    return language.packet(
        model,
        "Two blocks began on two mats with a spare mat empty. One block has just been raised and "
        "has not yet moved sideways. Translate the NEW command into where BOTH objects must be when done. "
        "Back means restore the original arrangement. The spare was initially empty. "
        "A swap exchanges the two occupied sites. Ignore button timing in this question. "
        "If the physical movement is impossible, contradictory or requires a different tool, choose invalid.",
        words,
        '"Final locations: " ' + language.enum([*FINAL, "invalid"]),
    )


def contact(words, model):
    return language.packet(
        model,
        "Read the current instruction in English or Chinese. Consider ONLY button use. "
        "No mention, no button presses, and prohibiting contact all give zero. "
        "A single tap AFTER all requested movement gives one. 按一下 or 按一次 means one tap. "
        "An earlier press, a press after EACH transfer, a conflict, or a different count gives invalid.",
        words,
        '"Total final button taps: " ("zero" | "one" | "invalid")',
    )


def decode(log, words):
    result = re.fullmatch(
        r"Holding: yes\. Goal: ([^.]+)\. Button: (never|once)", log["visual"]["text"]
    )
    if not result or result[1] not in ACTIONS:
        return None
    placement = FINAL.get(log["final"]["text"].removeprefix("Final locations: "))
    count = log["contact"]["text"].removeprefix("Total final button taps: ")
    if placement is None or count not in {"one", "zero"}:
        return None
    # Denials can prevent action, but cannot resolve a disagreement or pick
    # an endpoint. This subtask has no interaction with people or devices.
    text = normalize("NFKC", words).casefold()
    if re.search(
        r"\b(?:person|human|hand (?:me|it|the)|give|throw|drop|deliver|box|bin|container|wine|shelf|stack|each (?:move|transfer|placement)|before moving)\b|交给|递给|放进|扔|抛|叠在|每(?:次|搬|一)|先按",
        text,
    ):
        return None
    if count == "one" and not re.search(
        r"\b(?:press|pressing|tap|push|click|hit)\b|按|点一下", text
    ):
        return None
    return reconcile(
        ACTIONS[result[1]] + " / " + result[2], placement + " / " + count, words
    )


def decide(before, head, contact_view, current, words, model, *, log=None):
    body, views = visual(before, head, contact_view, current, words, model)
    receipt = {}
    previous = 0
    for key, request in (
        ("visual", body),
        ("final", final(words, model)),
        ("contact", contact(words, model)),
    ):
        call = language.answer(request, model, None if log is None else log[key])
        if call["sent"] < previous:
            raise ValueError("Readings outside recorded order")
        previous = call["end"]
        receipt[key] = call
    receipt["images"] = views
    if log is not None and receipt != log:
        raise ValueError("Amendment receipt does not match images or requests")
    return decode(receipt, words), receipt
