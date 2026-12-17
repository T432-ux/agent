"""Protect unchanged parts of a request even when all frame-local keys are rebound."""

from appearance import CheckedController, describe_pair
from rua_revision.roles import compare


def conflict(query, pair):
    if not pair or pair == "XX":
        return None
    # A transfer that has already been grasped only proposes a new receiver.
    proposed = pair[1:] if query.holding else pair
    if not all(key in query.current.regions for key in proposed):
        return None
    selected = describe_pair(query.current, proposed)
    return compare(query.instruction, selected)


class RevisionController(CheckedController):
    evaluate = staticmethod(conflict)

    def send(self):
        super().send()
        if self.events[-1]["kind"] == "submit":
            # Store all measured centers, with no identity field and no goal.
            self.events[-1]["regions"] = {
                key: region.record()
                for key, region in self.query.current.regions.items()
            }

    @staticmethod
    def correction(reason):
        c = reason["conflict"]
        role = "tray" if c["role"] == "container" else "piece"
        observed = c["measured"] or "uncertain"
        return (
            f"Rejected. You chose a {role} whose measured color was {observed}. "
            f"The active request still specifies a {c['expected']} {role}. "
            "Read the current labels again. Abstain if that target is missing."
        )
