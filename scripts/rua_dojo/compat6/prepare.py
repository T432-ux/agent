"""Make isolated 6.0.1 adapters for the legacy 0.54.3 Lab checkout.

Only accepts the project's runtime dir. Does not touch a system installation,
the benchmark, the original Lab, task files, or physics parameters.
"""

import hashlib
import os
from pathlib import Path
from shutil import copytree, ignore_patterns

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
COMPAT = ROOT / ".runtime/robodojo-sim/compat"
PHYSX = "bd4a23138dff6d2ae9e2c703c616641e89ed7fa83c096aa49b8c6550c85dc88e"
EXPOSE = b"\nfrom .bindings._physx import acquire_physx_interface\n"
CONVERSIONS = {
    "sim/utils/prims.py": [
        (
            "prim.HasAPI(PhysxSchema.PhysxDeformableBodyAPI)",
            '"OmniPhysicsDeformableBodyAPI" in prim.GetAppliedSchemas()',
        ),
        (
            "prim.IsA(PhysxSchema.PhysxParticleSystem)",
            'prim.GetTypeName() == "PhysxParticleSystem"',
        ),
    ]
}


def transform(original, edits):
    for old, new in edits:
        if original.count(old) != 1:
            raise ValueError(f"Unexpected source, expected one {old!r}")
        original = original.replace(old, new)
    return original


def prepare():
    dest = Path(os.environ["RUA_COMPAT_ROOT"]).resolve()
    bench = Path(os.environ["RUA_EVAL_ROOT"]).resolve()
    if dest != COMPAT or bench != COMPAT.parent / "RoboDojo":
        raise ValueError("Expected local evaluation directories")
    kit = dest / "isaac"
    if not (kit / "VERSION").read_text().startswith("6.0.1-"):
        raise ValueError("Invalid standalone release")
    cache = kit / "extscache"
    (physx,) = cache.glob("omni.physx-*/omni/physx/__init__.py")
    (tensor,) = cache.glob("omni.physics.tensors-*/omni/physics/tensors")
    for path in (physx, tensor, dest / "legacy"):
        if not path.resolve().is_relative_to(dest):
            raise ValueError(path)
    data = physx.read_bytes()
    if hashlib.sha256(data.removesuffix(EXPOSE)).hexdigest() != PHYSX:
        raise ValueError("Unexpected PhysX bindings")
    if not data.endswith(EXPOSE):
        with physx.open("ab") as f:
            f.write(EXPOSE)
    impl = tensor / "impl/__init__.py"
    if not impl.is_symlink():
        impl.parent.mkdir()
        impl.symlink_to(HERE / "tensor_import.py")
    if impl.resolve() != HERE / "tensor_import.py":
        raise ValueError(impl)
    lab = bench / "third_party/IsaacLab"
    dst = dest / "legacy"
    package = "source/isaaclab"
    for directory in ("apps", package):
        if not (dst / directory).exists():
            copytree(
                lab / directory,
                dst / directory,
                ignore=ignore_patterns("__pycache__", "*.pyc"),
            )
    for name, edits in CONVERSIONS.items():
        path = Path(package) / "isaaclab" / name
        old = (lab / path).read_text()
        adapted = transform(old, edits)
        file = dst / path
        if not file.resolve().is_relative_to(dst) or file.samefile(lab / path):
            raise ValueError(file)
        if file.read_text() != adapted:
            if file.read_text() != old:
                raise ValueError("Existing adapter differs")
            file.write_text(adapted)
        print(path, hashlib.sha256(file.read_bytes()).hexdigest())


if __name__ == "__main__":
    prepare()
