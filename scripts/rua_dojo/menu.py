"""Name selectable UI controls by measured colours, disambiguated by tag."""

from collections import Counter

from .arm import Blocked
from .readout import swatch

SYSTEM = (
    "Choose an action on the objects in the photograph according to the user's instruction. "
    "Use only the listed buttons. The labels beside the close-ups are visual references. "
    "Return H followed by one object to lift it and keep holding it. "
    "For a stack in a specific order, return T followed by every required object "
    "in order from bottom to top. Leave the first one on the table. "
    "For an unordered stack use U and select every required object. "
    "Do not repeat a button. Answer X for an unsupported instruction, uncertainty, "
    "or a missing object. Give only the command."
)


def buttons(items):
    names = {k: swatch(p.hue).replace(" ", "-") for k, p in items.items()}
    counts = Counter(names.values())
    return {
        name if counts[name] == 1 else f"{name}-{k}": k for k, name in names.items()
    }


def configure(params, items, words):
    names = buttons(items)
    if not names:
        raise Blocked("No visible controls")
    params["messages"][0]["content"] = SYSTEM
    text = "Buttons from camera measurements: " + ", ".join(
        f"{k} ({v})" for k, v in names.items()
    )
    params["messages"][1]["content"][-1]["text"] = text + "\nInstruction: " + words
    params["grammar"] = (
        'root ::= "X" | "H" button | [TU] button button button? button?\nbutton ::= '
        + " | ".join(f'" {k}"' for k in names)
        + "\n"
    )
    return params


def resolve(raw, items):
    parts = raw.split(" ")
    if raw == "X":
        return raw
    if parts[0] not in {"T", "U", "H"} or len(parts) < 2:
        raise Blocked("Unknown control")
    keys = buttons(items)
    try:
        return parts[0] + "".join(keys[k] for k in parts[1:])
    except KeyError as exc:
        raise Blocked("Unknown object button") from exc
