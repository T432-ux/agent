"""A non-executing search for possible object locations, followed by physical checks."""

from rua_grounding import boxes
from rua_panel.menu import answer


def packet(rgb, words, model):
    out, sha = boxes.packet(rgb, words, model, "S")
    out["messages"][0]["content"] = (
        "Detect the small, movable, similarly sized stacking cubes scattered across the tabletop. "
        "Find individual toy blocks resting on the surface. The large decorative boxes and "
        "flat tabletop markings are distractors. This is candidate search only. Other sensors "
        "will check the geometry. Return possible object bounding boxes from left to right as "
        "a JSON list [[xmin,ymin,xmax,ymax],...], using 0 to 1000 normalized image coordinates. "
        "Use X if there are no plausible targets."
    )
    out["grammar"] = boxes.GRAMMAR.replace('"[]"', '"X"')
    return out, sha


def propose(rgb, words, model):
    return answer(packet(rgb, words, model), model)
