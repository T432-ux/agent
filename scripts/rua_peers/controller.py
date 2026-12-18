"""A visual proposal correction before language selection. No change to motion."""

from rua_forms.controller import Controller as Forms
from .proposals import recover


class Controller(Forms):
    def program(self, rgb, items):
        if self.choice == "S":
            for item, proof in recover(rgb, items):
                key = chr(65 + len(items))
                items[key] = item
                self.mark("recovered_outline", tag=key, observed=item.dump(), **proof)
        return super().program(rgb, items)
