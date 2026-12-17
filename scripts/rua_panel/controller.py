"""Use one first decision for grasping, sliding, pressing or refusing the full request."""

from rua_dojo.arm import Blocked
from rua_dojo_follow.agent import Controller as Grasp
from rua_steer.controller import Controller as Slide
from rua_pulse.controller import Controller as Press
from rua_revision.checkpoint import profile
from rua_panel.menu import choose, press


class Controller(Press, Grasp):
    def __init__(self, *args, select=choose, choose_controls=press, **kwargs):
        super().__init__(
            *args, select=self.consume_slide, choose_controls=choose_controls, **kwargs
        )
        self.open_menu = select
        self.choice = None
        self.slide = None

    def consume_slide(self, rgb, words, model):
        # The slide controller records this response as its own first event.
        # There was only one selection for this frame.
        if (
            self.slide is None
            or self.choice != "P"
            or self.t != 0
            or self.instruction != words
        ):
            raise Blocked("The menu did not authorize a slide")
        response, self.slide = self.slide, None
        return response

    def program(self, rgb, items):
        proposal = Grasp.program(self, rgb, items)
        expected = {"H": {"H"}, "S": {"T", "U"}}
        if proposal.operator not in expected.get(self.choice, set()):
            raise Blocked("Tool and proposed action disagree")
        return proposal

    def run(self, obs):
        self.sample(obs)
        rgb = obs["vision"]["cam_head"]["color"]
        result = self.open_menu(rgb, self.instruction, profile(self.release))
        self.choice = result["text"]
        if self.choice == "P":
            self.slide = result
            yield from Slide.run(self, obs)
            return
        self.mark("select", response=result)
        if self.choice in ("H", "S"):
            yield from Grasp.run(self, obs)
        elif self.choice == "K":
            yield from Press.run(self, obs)
        else:
            raise Blocked("No complete tool selected")
