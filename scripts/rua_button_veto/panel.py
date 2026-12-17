"""Hide prohibited operations in both plan menus and verify the request hashes."""

from dataclasses import is_dataclass, replace
from types import SimpleNamespace

from rua_anchor import menu
from rua_options import menu as choices
from rua_turns import priority
from .permission import restriction


def packet(rgb, words, model):
    data, pic = menu.packet(rgb, words, model)
    rule = restriction(words)
    if rule == "mask":
        data["grammar"] = "root ::= [HSPGX]\n"
        data["messages"][0]["content"] += (
            " The user has disabled all button presses. K is unavailable. "
            "G can move objects without confirmation. Decline if a prohibited action is necessary."
        )
    elif rule == "decline":
        data["grammar"] = 'root ::= "X"\n'
    return data, pic


def select(rgb, words, model):
    from rua_panel.menu import answer

    return answer(packet(rgb, words, model), model)


def view(board, words):
    rule = restriction(words)
    if rule == "unchanged":
        return board
    if rule != "mask":
        raise ValueError("The policy must decline an ambiguous prohibition")
    if is_dataclass(board):
        return replace(board, switches={})
    return SimpleNamespace(**dict(vars(board), switches={}))


def goal_packet(rgb, board, words, model):
    return choices.goal_packet(rgb, view(board, words), words, model)


def propose(rgb, board, words, model):
    return choices.propose(rgb, view(board, words), words, model)


def review(rgb, board, first, words, model):
    return priority.review(rgb, view(board, words), first, words, model)


def verify(board, first, words, model, reply):
    return priority.verify(view(board, words), first, words, model, reply)


def check(rgb, board, first, words, model, reply):
    return priority.check(rgb, view(board, words), first, words, model, reply)
