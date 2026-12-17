"""Classify the complete requested operation before closer visual checks.

The label grants access to a tool, never permission to move. The next stage
still needs a current scene and must validate references and geometry.
"""

from rua_transfer.serve_models import endpoint

INTENT = (
    "Classify the final request by the physical operation it asks for. "
    "Return one letter. A separate step will check identities, counts, reach and visibility. "
    "H pick up a single object and hold it in the air. "
    "S put two to four objects one above the other into one stack, in any requested order. "
    "P push and align one object with a flat matching outline on the table. "
    "K press buttons, including repetitions, reading displayed counts and confirming them. "
    "Returning one or both arms to the starting position is included after S, P or K. "
    "X cancel, stop, ambiguous operation, a moving target, or any request requiring another action, "
    "including two different operations. Follow the last correction and cover its whole goal."
)


def text_packet(words, model):
    return dict(
        model=endpoint(model)[0],
        messages=[
            dict(role="system", content=INTENT),
            dict(role="user", content=[dict(type="text", text=words)]),
        ],
        temperature=0,
        seed=42,
        max_tokens=4,
        grammar="root ::= [HSPKX]\n",
        stream=True,
        stream_options=dict(include_usage=True),
    ), None


def packet(rgb, words, model, mode):
    if mode == "text":
        return text_packet(words, model)
    if mode not in ("panel", "intent"):
        raise ValueError("Unknown routing mode")
    from rua_panel.menu import packet as current

    body, picture = current(rgb, words, model)
    if mode == "intent":
        body["messages"][0]["content"] = INTENT
    return body, picture


def classify(rgb, words, model, *, mode):
    from rua_panel.menu import answer

    return answer(packet(rgb, words, model, mode), model)
