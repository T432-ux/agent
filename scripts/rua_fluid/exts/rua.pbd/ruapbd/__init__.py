"""Only active inside a separately registered Kit startup."""

import omni.ext
from omni.physx.scripts import particleUtils
from .guard import adapt


class EmptyDefaults(omni.ext.IExt):
    def on_startup(self, ext_id):
        self.original = particleUtils.add_pbd_particle_material
        self.active = adapt(self.original)
        particleUtils.add_pbd_particle_material = self.active
        print("[Agent-RUA] PBD empty argument adapter active", flush=True)

    def on_shutdown(self):
        if particleUtils.add_pbd_particle_material is self.active:
            particleUtils.add_pbd_particle_material = self.original
