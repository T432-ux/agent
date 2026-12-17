"""Read the requested endpoint without visual context. Never select an object or move."""

INSTRUCTION = (
    "Read the user's FINAL destination, not the origin or a visual landmark. "
    "Choose one required endpoint class. Keep the latest correction. "
    "B = transfer one or two objects into a shared open receptacle, tray, basket, box or bin, no particular section. "
    "R = place on a round dish, saucer or plate. "
    "P = place in a particular compartment, slot, pocket, divider or section. "
    "S = place on a surface, appliance, shelf or fixture, or relative to another object. "
    "X = stop, no transfer, multiple stages, mixed goals, missing or unclear destination. "
    "Only the letter. A location used to identify what to pick does not specify where to put it."
)
LETTERS = "BRPSX"


def packet(words, alias):
    if not isinstance(words, str) or not words.strip():
        raise ValueError("Need an instruction")
    return dict(
        model=alias,
        messages=[
            dict(role="system", content=INSTRUCTION),
            dict(role="user", content=words),
        ],
        grammar="root ::= [BRPSX]\n",
        temperature=0,
        seed=42,
        max_tokens=4,
        stream=True,
        stream_options={"include_usage": True},
    )


def mismatch(route, proposed):
    """Audit narrow pickers only. A program needs its own separate evidence."""
    if (
        proposed not in tuple(LETTERS)
        or not route
        or any(x not in "BRAX" for x in route)
    ):
        raise ValueError("Unknown endpoint")
    return route[-1] in ("B", "R") and route[-1] != proposed


def policy(original, choice, retry=None):
    """Restrict continued execution to disputed, incompatible picker claims.

    This post-hoc diagnostic reuses the exact recorded path of a continuation.
    Only public completion signals, selected tool, reviewer votes and text are
    relevant for the decision to use a branch. Never upgrade a missing claim.
    """
    if not original["confirmed"] or not mismatch(original["route"], choice):
        return "keep"
    if retry is not None:
        return "revisit"
    return "withdraw"
