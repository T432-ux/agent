"""Interpret the replacement in two ways, without granting unsupported motions."""

from hashlib import sha256
import re
from rua_button_veto.permission import restriction
from rua_facts import planner as language
from rua_panel.menu import packet
from rua_sense.intent import unsupported
from rua_turns.review import fingerprint


def request(head, contact, current, words, model):
    """One current overview and two wrist instants bracket the lift."""
    out, overview = packet(head, words, model)
    sequence = []
    hashes = [overview]
    for image in (contact, current):
        other, digest = packet(image, words, model)
        hashes.append(digest)
        sequence.append(other["messages"][1]["content"][0])
    out["messages"][1]["content"][1:1] = sequence
    out["messages"][0]["content"] = (
        "You are handling an operator correction during a transfer. The photos are the "
        "current overview, the wrist when the jaws closed and the same wrist after lifting. "
        "One block is currently held over its own starting pad. The first transfer of a "
        "previous exchange would put it on a spare mat. Nothing has been placed or pressed. "
        "Only the new instruction is binding. Interpret all of it. Choose just one outcome: "
        "hold = stay still in the air without releasing. return = put the held object back "
        "on its starting pad and stop. single = place only the held object on the previously "
        "empty mat and stop. exchange = finish swapping both blocks via the spare mat. "
        "Press once means after ALL requested transfers. No button request means never. "
        "If the held object is missing, the destination is ambiguous or any other action "
        "is requested, reply reject. Do not choose a default."
    )
    out["grammar"] = (
        'root ::= "reject" | ("hold" | "return" | "single" | "exchange") " / " ("never" | "once")\n'
    )
    out["max_tokens"] = 12
    return out, sha256(" ".join(hashes).encode()).hexdigest()


def independent(words, model):
    return language.packet(
        model,
        "The first block of a planned exchange has just been lifted and is still above "
        "its original pad. Now read ONLY the operator's new words. Report the exact final "
        "state required of both blocks. Choose suspended for continuing to hold; "
        "unchanged for restoring both initial sites; spare for putting just the held "
        "block on the initially empty mat; reversed for a finished swap. "
        "Count the total required button taps. Unspecified means zero. Respond invalid "
        "for unclear, contradictory or unsupported instructions. No other operations are available.",
        words,
        '("invalid" | (("suspended" | "unchanged" | "spare" | "reversed") " / " ("zero" | "one")))',
    )


def reconcile(first, second, words):
    allowed = {
        "hold": "suspended",
        "return": "unchanged",
        "single": "spare",
        "exchange": "reversed",
    }
    policy = restriction(words)
    if policy == "decline":
        # A concessive conjunction can introduce a new, standalone prohibition.
        # Normalize it only to DENY all contact, never to allow an extra tap.
        normalized = re.sub(
            r"(?i)(?<=,)\s*(?:but|however)\s+(?=do not|don't|never)", " ", words
        )
        if restriction(normalized) == "mask":
            policy = "mask"
    if unsupported(words) or policy == "decline":
        return None
    for scope, end in allowed.items():
        for contact, count in (("never", "zero"), ("once", "one")):
            if first == scope + " / " + contact and second == end + " / " + count:
                press = contact == "once"
                if press and (scope in ("hold", "return") or policy != "unchanged"):
                    return None
                return dict(scope=scope, press=press)
    return None


def decide(head, contact, current, words, model, *, log=None):
    body, digest = request(head, contact, current, words, model)
    a = language.answer(body, model, None if log is None else log["visual"])
    assert a["request_sha256"] == fingerprint(body)
    b = language.answer(
        independent(words, model), model, None if log is None else log["final"]
    )
    if b["sent"] < a["end"]:
        raise ValueError("Independent read preceded first answer")
    proof = dict(visual=a, final=b, images=digest)
    if log is not None and proof != log:
        raise ValueError("Mismatched revision evidence")
    return reconcile(a["text"], b["text"], words), proof
