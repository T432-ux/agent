"""Ask for a second, independent description of the requested arrangement."""

import re

from rua_layout.schedule import route, valid

PROMPT = (
    "Describe what the table must look like AFTER the user's request. Answer once for each PAD, "
    "in numerical order. Use '-' for a pad that ends empty. Keep an unchanged block on its pad. "
    "Exchange means the two blocks end on each other's original pads. A vacant pad may be used temporarily. "
    "Then specify the requested confirmation: NONE, EACH followed by the button letter after every placement, "
    "or FINAL followed by the button letter only once at the end. Never add unrequested presses. "
    "If a sequence of particular transfers is required, list each as block then destination digit, "
    "including intermediate transfers, otherwise write FREE. If cancelled, ambiguous or unsupported, "
    "output STOP. Do not infer a request from the available buttons."
)


def request(board, words, alias):
    state = board.state
    n = len(board.pads)
    if not valid(state, n) or any(not re.fullmatch("[J-Z]", k) for k in board.switches):
        raise ValueError("Unsupported board")
    letters = "ABCDE"[: len(state)]
    pads = "".join(str(i + 1) for i in range(n))
    start = ", ".join(
        f"{i + 1}={letters[state.index(i)] if i in state else '-'}" for i in range(n)
    )
    keys = ", ".join(board.switches) or "none"
    buttons = (
        '("EACH " | "FINAL ") [' + "".join(board.switches) + "]"
        if board.switches
        else ""
    )
    grammar = (
        'root ::= "STOP" | ('
        + " ".join(f'"{i}=" slot' + (' ", "' if i != pads[-1] else "") for i in pads)
        + ' "\\nButton: " choice "\\nOrder: " ("FREE" | (move'
        + ' (" " move)?' * 7
        + ")))\n"
        + f"slot ::= [{letters}] | "
        + '"-"\n'
        + 'choice ::= "NONE"'
        + (f" | ({buttons})" if buttons else "")
        + "\n"
        + f"move ::= [{letters}] [{pads}]\n"
    )
    return dict(
        model=alias,
        messages=[
            dict(role="system", content=PROMPT),
            dict(
                role="user",
                content=f"Current occupants: {start}\nButtons present: {keys}\nUser: {words}\nFinal occupants:",
            ),
        ],
        temperature=0,
        seed=42,
        max_tokens=80,
        grammar=grammar,
        stream=True,
        stream_options=dict(include_usage=True),
    )


def compare(board, goal, text):
    if not isinstance(text, str) or text == "STOP":
        return "No arrangement"
    state = board.state
    n = len(board.pads)
    if not valid(state, n):
        return "Invalid initial occupancy"
    lines = text.split("\n")
    if len(lines) != 3:
        return "Incomplete readback"
    cells = lines[0].split(", ")
    if len(cells) != n or not all(
        re.fullmatch(f"{i}=[A-E-]", c) for i, c in enumerate(cells, 1)
    ):
        return "Invalid pad list"
    occupants = "".join(c[-1] for c in cells)
    letters = "ABCDE"[: len(state)]
    if sorted(occupants) != sorted(letters + "-" * (n - len(letters))):
        return "Missing or duplicate object"
    targets = tuple(occupants.index(k) for k in letters)
    if targets != goal.positions or targets == state:
        return "Different destinations"
    path = route(state, targets, board.centres())
    if not path:
        return "No transfer"
    expected = ["Button: NONE"]
    if goal.signal != "-":
        if goal.signal not in board.switches:
            return "Missing confirmation control"
        expected = [f"Button: EACH {goal.signal}"]
        if len(path) == 1:
            expected.append(f"Button: FINAL {goal.signal}")
    if lines[1] not in expected:
        return "Different confirmation"
    sequence = " ".join(f"{letters[m.item]}{m.destination + 1}" for m in path)
    if lines[2] not in ("Order: FREE", f"Order: {sequence}"):
        return "Different ordering"
    return None


def review(board, goal, words, model):
    from rua_stream.decide import complete
    from rua_transfer.serve_models import endpoint

    result = complete(request(board, words, endpoint(model)[0]), model)
    reason = compare(board, goal, result["text"])
    return dict(
        result, readback=result["text"], text="N" if reason else "Y", rejected=reason
    )
