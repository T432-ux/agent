"""Avoid starting additional calls on a proposal already revoked by the client."""

from rua_dojo.arm import Blocked
from rua_reentry.controller import Controller as Parent


class Controller(Parent):
    def __init__(self, *args, revoked=None, **kwargs):
        super().__init__(*args, **kwargs)
        if revoked is None:
            revoked = (self.folder.parent / "review.revoked").exists
        review = self.authorize

        def current_only(*params):
            if revoked():
                self.mark("review_revoked")
                raise Blocked("Obsolete proposal")
            return review(*params)

        # No revoked result, including a retreat proposal from the parent,
        # can pass the independent client-side gate at the action boundary.
        self.authorize = current_only
