"""Process-local Omniverse URL alias, established before the first USD stage."""

import os
from pathlib import Path

import omni.client
import omni.ext


class LocalMaterials(omni.ext.IExt):
    def on_startup(self, ext_id):
        self.prefix = os.environ["RUA_MATERIAL_PREFIX"]
        folder = Path(os.environ["RUA_MATERIAL_MIRROR"]).resolve()
        omni.client.set_alias(self.prefix, str(folder) + "/")
        for p in folder.rglob("*.mdl"):
            target = omni.client.normalize_url(
                self.prefix + p.relative_to(folder).as_posix()
            )
            if target != str(p):
                raise ValueError("Material alias not active")
        print("[Agent-RUA] Local camera stand materials active", flush=True)

    def on_shutdown(self):
        omni.client.set_alias(self.prefix, None)
