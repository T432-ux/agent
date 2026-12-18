"""One visual menu for all local simulator trials, including operator requests."""

import cv2
import numpy as np

from rua_dojo.arm import Blocked
from rua_facets import regions
from rua_forms import shape
from rua_forms.controller import Controller as Forms
from rua_grounding import boxes
from rua_revision.checkpoint import profile
from rua_surface.controller import frame
from rua_survey import selection, views
from rua_terms import selector

from . import intent
from .assembly import Assembly
from .feedback import Feedback


def isolated(rgb, box):
    # Crop to measured foreground, not to blindly filled model coordinates.
    x, y, w, h = box
    valid, response = selection.support(rgb)
    v, u = np.indices(valid.shape)
    mask = (
        (valid > 0)
        & (abs(u - x) < w / 2 + 2)
        & (abs(v - y) < h / 2 + 2)
        & (response > 1)
    )
    if mask.sum() < max(130, w * h * 0.11):
        raise Blocked("Insufficient foreground evidence")
    part = shape.region(mask, cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)[:, :, 0])
    if (
        abs(part.target[0]) > 0.46
        or abs(part.target[1]) > 0.26
        or part.box[2] < w * 0.52
        or part.box[3] < h * 0.50
    ):
        raise Blocked("Measured foreground differs from single target")
    return part


class Controller(Feedback, Assembly, Forms):
    def __init__(
        self,
        *args,
        select=selector.choose,
        read_request=intent.decide,
        ground=regions.propose,
        single=boxes.propose,
        **kwargs,
    ):
        super().__init__(*args, select=select, read_request=read_request, **kwargs)
        self.ground = ground
        self.single = single

    def locate(self, obs, arms):
        try:
            return super().locate(obs, arms)
        except Blocked as exc:
            if str(exc) not in ("Model abstained", "No isolated image regions"):
                raise
        rgb = frame(obs)
        model = profile(self.release)
        reply = self.single(rgb, self.instruction, model, "H")
        self.mark("single", response=reply)
        (box,) = boxes.read(reply["text"], "H")
        candidate = isolated(rgb, box)
        self.mark("segmented", surface=candidate.dump())
        confirm = self.identify(rgb, {"A": candidate}, self.instruction, model)
        self.mark("decision", response=confirm)
        if confirm["text"] != "A":
            raise Blocked("No corroborated single target")
        view = views.plan(arms, candidate.target)
        self.mark("baseline", tag="A", **view.dump())
        self.body = shape.silhouette(candidate)
        if self.body is not None:
            self.mark("profile", body=vars(self.body))
        return candidate, view
