"""Simulation-only order controls. The user may name either end of a list.

No direction is inferred here. The model selects the reference end and
the objects. The executor always receives a bottom-to-top sequence.
"""

from rua_dojo.arm import Blocked
from rua_dojo.intent import packet as photo_request, Program
from rua_dojo.menu import buttons
from rua_dojo_follow.controls import mentioned

STYLES = ("bottom", "both", "list")
GUIDE = (
    "Read the request and choose one control. The letters on the image mark physical objects. "
    "Name objects only with the available button names. Give just the command.\n"
    "bottom <names>: the listed stack order is from bottom to top.\n"
)
REVERSE = "top <names>: the listed stack order is from top to bottom.\n"
SHORTCUT = (
    "The button list stands for all objects in exact spoken order. "
    "You can also press bottom list or top list to use it.\n"
)
COMMON = (
    "any <names>: stack these objects in any order, only when the order is unspecified.\n"
    "hold <name>: lift and keep holding that single object.\n"
    "stop: cancellation, missing objects, ambiguity or unsupported request.\n"
    "A stacking command builds a tower and returns home. Use each named object only once."
)


def palette(items, words, style):
    if style not in STYLES:
        raise ValueError("Unknown palette")
    controls = buttons(items)
    if not controls:
        raise Blocked("No visible controls")
    series = mentioned(items, words) if style == "list" else ()
    return controls, series


def packet(frame, items, words, profile, style):
    controls, series = palette(items, words, style)
    body, photo = photo_request(frame, items, words, profile)
    grammar = 'root ::= "stop" | "hold" key | "any" group | "bottom" selection'
    guide = GUIDE
    if style != "bottom":
        guide += REVERSE
        grammar += ' | "top" selection'
    grammar += "\nselection ::= group"
    legend = "Object buttons: " + ", ".join(
        f"{name} ({key})" for name, key in controls.items()
    )
    if series:
        guide += SHORTCUT
        label = {key: k for k, key in controls.items()}
        legend += "\nlist = " + ", ".join(label[k] for k in series)
        grammar += ' | " list"'
    grammar += (
        "\ngroup ::= key key key? key?\nkey ::= "
        + " | ".join(f'" {k}"' for k in controls)
        + "\n"
    )
    body["messages"][0]["content"] = guide + COMMON
    body["messages"][1]["content"][-1]["text"] = legend + "\nInstruction: " + words
    body["grammar"] = grammar
    body["max_tokens"] = 22
    return body, photo


def decode(text, items, words, style):
    controls, series = palette(items, words, style)
    if not isinstance(text, str):
        raise Blocked("Unknown command")
    if text == "stop":
        raise Blocked("Model abstained")
    op, *names = text.split(" ")
    if op not in ("bottom", "top", "hold", "any") or (
        op == "top" and style == "bottom"
    ):
        raise Blocked("Unavailable operation")
    if names == ["list"] and series and op in ("top", "bottom"):
        refs = series
    else:
        try:
            refs = tuple(controls[n] for n in names)
        except KeyError as e:
            raise Blocked("No corresponding button") from e
    if len(refs) != len(set(refs)) or (
        len(refs) != 1 if op == "hold" else not 2 <= len(refs) <= 4
    ):
        raise Blocked("Invalid selection")
    if op == "top":
        refs = tuple(reversed(refs))
    return Program(
        {"top": "T", "bottom": "T", "any": "U", "hold": "H"}[op], tuple(refs)
    )
