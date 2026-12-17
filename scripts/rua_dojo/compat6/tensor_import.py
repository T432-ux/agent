"""Map the historical Tensor API import to its 6.0.1 location.

Only installed as omni/physics/tensors/impl/__init__.py inside a private
copy of Isaac Sim 6. No data conversion, monkey patch or PhysX substitution.
"""

import sys

from omni.physics.tensors import api as _current

# The pinned Lab imports these two old names for type annotations even
# for purely rigid scenes. The adapter does not implement soft-body calls.
SoftBodyView = _current.DeformableBodyView
SoftBodyMaterialView = _current.DeformableMaterialView


def __getattr__(name):
    return getattr(_current, name)


api = sys.modules[__name__]
sys.modules[__name__ + ".api"] = api
