"""Local registration for single-environment RoboDojo evaluation.

This runs outside the policy. No scene file, privileged observation or
native reward is passed through the model transport.
"""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE.parent))
from rua_revision import checkpoint  # noqa: E402
from rua_dojo.fetch_assets import PREFIX, REV, valid  # noqa: E402

PINS = {
    ".": "1c1755931445fa74c4ccf3a6dcd240fc9bf2f85e",
    "XPolicyLab": "e17e8b0934d193374a1aa16d90c9f0c64ca46d2e",
    "third_party/IsaacLab": "afca7b09d60d8beb9c1cb28b43066499940b969b",
    "third_party/curobo": "d17b54ce32cba095c0b000c4c58777075d11de0e",
}


def read(path):
    return json.loads(path.read_bytes())


def digest(obj):
    return sha256(
        json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def files(adapter="AgentRUA"):
    if adapter not in ("AgentRUA", "AgentFeedback"):
        raise ValueError("Unknown RoboDojo adapter")
    sources = [
        HERE / (p + ".py")
        for p in (
            "agent",
            "arm",
            "intent",
            "vision",
            "trajectory",
            "relay",
            "readout",
            "menu",
            "visibility",
            "consistency",
        )
    ]
    sources += [
        HERE.parent / f
        for f in (
            "rua_stream/decide.py",
            "rua_revision/checkpoint.py",
            "rua_transfer/serve_models.py",
            "rua_stage3/serve.py",
        )
    ]
    sources += [HERE / "sim6.sh", *sorted((HERE / "compat6").rglob("*.py"))]
    sources += sorted((HERE / "AgentRUA").glob("*.py"))
    sources += [HERE / "AgentRUA" / f for f in ("deploy.yml", "eval.sh")]
    if adapter == "AgentFeedback":
        folder = HERE.parent / "rua_dojo_follow"
        sources += sorted(folder.rglob("*.py"))
        sources += [folder / adapter / f for f in ("deploy.yml", "eval.sh")]
    return {
        str(p.relative_to(ROOT)): sha256(p.read_bytes()).hexdigest() for p in sources
    }


def check_repos(bench):
    for name, revision in PINS.items():
        path = bench / name
        cli = ["git", "-C", str(path)]
        rev = subprocess.check_output([*cli, "rev-parse", "HEAD"], text=True).strip()
        if rev != revision:
            raise ValueError("Changed benchmark revision " + name)
        subprocess.run(
            [*cli, "diff", "--quiet", "--ignore-submodules=all", "HEAD", "--"],
            check=True,
        )
    if (bench / "XPolicyLab/policy/AgentRUA").resolve() != HERE / "AgentRUA":
        raise ValueError("Incorrect adapter target")


def packages(python):
    out = subprocess.check_output(
        [
            str(python),
            "-I",
            "-B",
            "-c",
            "from importlib.metadata import distributions;import json,sys;"
            "print(json.dumps(dict(python=sys.version.split()[0],dists={d.name:d.version for d in distributions()})))",
        ],
        text=True,
    )
    return json.loads(out)


def layouts(bench, lock, task, seed, count):
    if (
        lock["release"] != REV
        or not re.fullmatch(r"\w+", task)
        or seed not in (0, 1, 2)
        or count < 1
    ):
        raise ValueError("Invalid asset release, task, seed or number")
    base = PREFIX + f"{seed}/"
    # The benchmark assigns sequential IDs to sorted file names. Reject holes
    # in the intended prefix, so an absent layout cannot silently shift all IDs.
    ordered = sorted(
        (int(p.stem.rsplit("_", 1)[1]), p)
        for p in (bench / base).iterdir()
        if re.fullmatch(re.escape(task) + r"_\d+\.json", p.name)
    )
    if [k for k, _ in ordered[:count]] != list(range(count)):
        raise ValueError("Missing or repeated layout")
    items = []
    for i, p in ordered[:count]:
        name = f"{base}{task}_{i}.json"
        info = lock["files"].get(name)
        if not info or not valid(p, info):
            raise ValueError(f"Missing registration for {name}")
        items.append(info[1])
    if len(set(items)) != count:
        raise ValueError("Repeated scene file")
    return items


def standalone(python, bench):
    """Prove the distinct runtime selection. Do not relabel 6.x as 5.1."""
    cache = python.resolve() == HERE.parent / "rua_kit_cache/launch.sh"
    if not cache and python.resolve() != HERE / "sim6.sh":
        raise ValueError("Use the standalone compatibility launcher")
    probe = """
from importlib.metadata import distributions
import json, sys, os
import isaaclab
from pathlib import Path
root = Path(os.environ['RUA_COMPAT_ROOT'])
expected = root / 'legacy/source/isaaclab'
assert Path(isaaclab.__file__).resolve().is_relative_to(expected)
assert Path(sys.executable).resolve().is_relative_to(root / 'isaac')
dists = {}
for d in distributions():
    if d.name:
        dists.setdefault(d.name, d.version)
print(json.dumps(dict(python=sys.version.split()[0], dists=dists, lab=isaaclab.__version__)))
"""
    meta = json.loads(subprocess.check_output([str(python), "-B", "-c", probe]))
    folder = python.absolute().parent.parent
    # The actual launcher must be the one whose runtime was just probed.
    import os

    if folder.resolve() != Path(os.environ["RUA_COMPAT_ROOT"]).resolve() or (
        Path(os.environ["RUA_EVAL_ROOT"]).resolve() != bench
    ):
        raise ValueError("Unexpected isolated root")
    if cache:
        from rua_kit_cache.materials import spec

        if not all(
            (folder / d).resolve() == HERE / "sim6.sh"
            for d in ("bin/python", "bin/python3", "offline-bin/python3")
        ):
            raise ValueError("Unexpected base interpreter for local materials")
        meta["local_materials"] = spec(folder / "materials")
        meta["unified_memory"] = os.environ.get("GGML_CUDA_ENABLE_UNIFIED_MEMORY", "0")
        if meta["unified_memory"] not in ("0", "1"):
            raise ValueError("Incorrect allocation option")
    version = (folder / "isaac/VERSION").read_text().strip()
    if not version.startswith("6.0.1-") or meta["lab"] != "0.54.3":
        raise ValueError("Unexpected runtime or lab release")
    names = (
        "VERSION",
        "apps/isaacsim.exp.base.python.kit",
        "apps/isaacsim.exp.base.kit",
        "python.sh",
        "setup_python_env.sh",
    )
    shared = folder / "isaac"
    for path in (
        "omni.physx-*/omni/physx/__init__.py",
        "omni.physics.tensors-*/omni/physics/tensors/impl/__init__.py",
    ):
        (shim,) = (shared / "extscache").glob(path)
        names += (str(shim.relative_to(shared)),)
    return meta | dict(
        legacy_hash=digest(
            {
                str(f.relative_to(folder / "legacy")): sha256(
                    f.read_bytes()
                ).hexdigest()
                for f in (folder / "legacy/source/isaaclab").rglob("*.py")
            }
        ),
        external_build=version,
        experience="isaacsim.exp.base.python.kit",
        standalone_files={
            k: sha256((folder / "isaac" / k).read_bytes()).hexdigest() for k in names
        },
    )


def declaration(args):
    bench = args.bench.resolve()
    check_repos(bench)
    feedback = getattr(args, "feedback", False)
    if feedback:
        expected = HERE.parent / "rua_dojo_follow/AgentFeedback"
        if (bench / "XPolicyLab/policy/AgentFeedback").resolve() != expected:
            raise ValueError("Incorrect feedback adapter")
    assets = read(args.assets)
    ids = layouts(bench, assets, args.task, args.seed, args.count)
    if args.earlier < 0 or args.earlier > len(ids):
        raise ValueError("Invalid number of development layouts")
    task = bench / "task/RoboDojo/tasks" / (args.task + ".py")
    sim = (
        standalone(args.sim_python, bench)
        if args.compat6
        else packages(args.sim_python)
    )
    if not args.compat6 and sim["dists"].get("isaacsim", "").split(".")[:3] != [
        "5",
        "1",
        "0",
    ]:
        raise ValueError("Requires the independent Isaac Sim 5.1 environment")
    import os
    from rua_kit_cache.placement import configured

    split = configured(os.environ)
    if split and (
        args.model not in ("27b", "fast")
        or "local_materials" not in sim
        or sim["unified_memory"] != "0"
    ):
        raise ValueError("Split inference requires the local 27B setup")
    return dict(
        schema="rua-robodojo-1",
        **({"tensor_placement": split} if split else {}),
        engine="compat-6.0.1" if args.compat6 else "reference-5.1",
        repos=PINS,
        assets=REV,
        dependencies=digest(assets),
        task=args.task,
        task_hash=sha256(task.read_bytes()).hexdigest(),
        env="arx_x5",
        control="joint",
        seed=args.seed,
        layouts=ids,
        development_ids=list(range(args.earlier)),
        profile=args.model,
        endpoint=checkpoint.spec(args.model),
        software=dict(simulator=sim, policy=packages(args.policy_python)),
        sources=files("AgentFeedback" if feedback else "AgentRUA"),
        **({"adapter": "AgentFeedback"} if feedback else {}),
        outcome="Use official final success, native progress score separately. Keep failures, premature stops and rejected calls. Break down any repeated development states. Never promote a policy's own finish to native success. Report missing or substituted IDs and restart attempts separately.",
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bench", type=Path, required=True)
    ap.add_argument("--assets", type=Path, required=True)
    ap.add_argument("--task", required=True)
    ap.add_argument("--model", choices=checkpoint.PROFILES, required=True)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--count", type=int, required=True)
    ap.add_argument("--earlier", type=int, required=True)
    ap.add_argument("--policy-python", type=Path, required=True)
    ap.add_argument("--sim-python", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--verify", action="store_true")
    ap.add_argument(
        "--feedback",
        action="store_true",
        help="Use the separately versioned reobservation policy",
    )
    ap.add_argument(
        "--compat6", action="store_true", help="Report separately from reference 5.1"
    )
    a = ap.parse_args()
    plan = declaration(a)
    if a.verify:
        if read(a.out)["protocol"] != plan:
            raise ValueError("Changed controller, dependencies or benchmark")
    else:
        with a.out.open("x") as f:
            json.dump(
                dict(when=datetime.now(timezone.utc).isoformat(), protocol=plan),
                f,
                indent=2,
            )
            f.write("\n")
    print(a.task, a.count, digest(plan))


if __name__ == "__main__":
    main()
