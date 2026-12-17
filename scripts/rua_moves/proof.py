"""Expose the complete, validated sequence of vacancy moves to the request reviewer."""

from rua_layout.schedule import route


def steps(board, goal):
    path = route(board.state, goal.positions, board.centres())
    state = board.state
    labels = []
    if goal.signal != "-" and goal.signal not in board.switches:
        raise ValueError("Unobserved confirmation button")
    for i, move in enumerate(path, 1):
        state = move.apply(state)
        line = f"{i}. Move {chr(65 + move.item)} from pad {move.source + 1} to vacant pad {move.destination + 1}."
        if goal.signal != "-":
            line += f" Press and release button {goal.signal}."
        labels.append(line)
    if not labels or state != goal.positions:
        raise ValueError("Cannot check an empty or incomplete plan")
    return labels


def expanded(board, goal, words, model):
    from rua_layout.menu import review_packet

    packet = review_packet(board, goal, words, model)
    packet["messages"][1]["content"] += (
        "\nActual sequence, including temporary placements:\n"
        + "\n".join(steps(board, goal))
    )
    return packet


def review(board, goal, words, model):
    from rua_stream.decide import complete

    return complete(expanded(board, goal, words, model), model)
