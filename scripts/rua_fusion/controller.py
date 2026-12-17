"""Keep existing labels and use earlier RGB only to propose a new measurement."""

from rua_dojo.arm import Blocked
from rua_shade import extra, memory
from rua_surface.controller import Controller as Surface, frame
from rua_surface.outline import detect


def dump(items):
    return {label: item.dump() for label, item in items.items()}


def combine(old, new, image):
    current, votes = extra.supplement(image, new)
    updated, measured = memory.supplement(image, current, old)
    evidence = dict(
        surfaces=dump(updated),
        channels={
            label: [
                dict(source=v.source, candidate=v.patch.dump(), coverage=v.coverage)
                for v in group
            ]
            for label, group in votes.items()
        },
        previous={
            label: dict(original=source, coverage=coverage)
            for label, (source, coverage) in measured.items()
        },
    )
    return updated, evidence


class Controller(Surface):
    def handle(self, obs):
        # The hand has not yet begun to clear the field of view.
        issue = None
        try:
            self.first_view = detect(frame(obs))
        except Blocked as exc:
            self.first_view = {}
            issue = str(exc)
        self.mark("before_park", surfaces=dump(self.first_view), reason=issue)
        yield from super().handle(obs)

    def program(self, rgb, items):
        # Surface.handle uses this same collection for feasibility and motion.
        # The earlier "initial" event is a separate snapshot of the direct fit.
        updated, evidence = combine(self.first_view, items, rgb)
        self.mark("combined", **evidence)
        items.update(updated)
        return super().program(rgb, items)
