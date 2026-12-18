"""Select a complete tool independently from later geometric feasibility tests."""

from rua_button_veto.panel import packet as original
from rua_panel.menu import answer


def packet(rgb, words, model):
    body, picture = original(rgb, words, model)
    body["messages"][0]["content"] += (
        " Decide whether a capability covers the full requested outcome. Hands can move "
        "aside to inspect more closely before any contact. A distance specified for "
        "lifting and holding a single item is part of H. For G the spare mat is a valid "
        "temporary site. Per-placement confirmation includes temporary moves. "
        "If the operation itself is unsupported, contradictory or unclear, answer X. "
        "Do not omit a prohibition or an additional operation to make a menu fit."
    )
    return body, picture


def choose(rgb, words, model):
    return answer(packet(rgb, words, model), model)
