"""Record two language calls with the measured in-transit context."""

from rua_facts.planner import answer
from rua_revised.readback import observe
from rua_sighting.readback import agree, operation, state


def underway(words, model):
    body = state(words, model)
    original = "The first of two items is currently lifted, directly above its starting mat. No transfers yet."
    updated = "The first of two items is held in the air on the way to the initially empty mat. Nothing has been placed yet."
    system = body["messages"][0]
    if system["role"] != "system" or not system["content"].startswith(original):
        raise ValueError("Unexpected destination question")
    system["content"] = updated + system["content"][len(original) :]
    return body


def decide(closed, current, words, model, *, log=None):
    receipt = dict(visual=observe(closed, current))
    previous = 0
    for key, query in (("operation", operation), ("final", underway)):
        entry = answer(query(words, model), model, None if log is None else log[key])
        if entry["sent"] < previous:
            raise ValueError("Unordered goal and end-state replies")
        receipt[key] = entry
        previous = entry["end"]
    if log is not None and receipt != log:
        raise ValueError("Wrong camera or language evidence for transfer")
    return agree(receipt, words), receipt
