"""A correction can use an earlier full view only with fresh corroboration."""

from rua_dojo.arm import Blocked
from rua_duplex.plan import Commit as Original, match
from rua_fragment.evidence import reconcile


class Commit(Original):
    def program(self, rgb, items):
        try:
            return super().program(rgb, items)
        except Blocked:
            verified = reconcile(self.result, {k: p.dump() for k, p in items.items()})
            if verified is None:
                raise
        reply = self.result
        evidence = reply["measurements"] | verified
        p = match(reply | dict(measurements=evidence), self.instruction, items)
        self.mark("fragment", keys=list(verified))
        self.mark("rebound", photo=reply["photo"], operation=p.operator, refs=p.refs)
        return p
