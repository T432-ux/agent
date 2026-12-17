"""Freeze camera observations before comparing a model's choice under three servos."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "rua_affordance"))
import suite  # noqa:E402
from catalog import Scene, observe  # noqa:E402
from sensing import Frame  # noqa:E402
from servo import Refusal  # noqa:E402
from rua_palette.controls import packet, interpret, affordances  # noqa:E402
from rua_runs import store  # noqa:E402
from rua_settle.turn import WAIT, MODES, rotate  # noqa:E402
from simulator import task_input  # noqa:E402
from laboratory import Bench  # noqa:E402
import numpy as np  # noqa:E402

HOLD = 16
PANELS = {"pilot": (0,), "test": range(1, 50)}


def sources():
    paths = [*HERE.glob("*.py"), HERE.parent / "rua_palette/controls.py"]
    return suite.sources() | {
        str(p.relative_to(suite.ROOT)): sha256(p.read_bytes()).hexdigest()
        for p in sorted(paths)
    }


def plan(split):
    versions = suite.settings("27b", "metric")
    return dict(
        split=split,
        when=datetime.now(timezone.utc).isoformat(),
        tasks=[
            task_input("libero_90", i, s)[0] for s in PANELS[split] for i in (20, 39)
        ],
        sources=sources(),
        modes=list(MODES),
        hold=HOLD,
        after=20,
        versions=versions["versions"],
        libero=versions["libero"],
        models={m: suite.checkpoint.spec(m) for m in suite.checkpoint.PROFILES},
        protocol="Two known rotational tasks. Use the first measured action menu proposal with a single exposure. Declines and non-rotational programs fail. Freeze exactly sixteen observation holds before rebinding. Same command and initial physics for all servos. One shared rollout per identical input and command, no pooled model count. Record all final native results, last ten and twenty stability after release, displaced non-targets and shutoff transitions. No changes based on reward. Timing of the visual decision is offline. Never merge with the mixed suite.",
    )


def read(p):
    return json.loads(p.read_bytes())


def unpack(scene):
    return Scene(
        scene["table"],
        scene["step"],
        {k: SimpleNamespace(**v) for k, v in scene["items"].items()},
    )


def stamp(m, t):
    return suite.study.digest([m["sources"], m["hold"], t])


def capture(path, m, t):
    path.mkdir()
    with suite.trial(path, t) as sim:
        scenes = []
        for reason in ("initial", "preflight"):
            if scenes:
                for _ in range(HOLD):
                    sim.advance(WAIT, "infer")
            f = sim.photo(reason)
            try:
                scenes.append(observe(f, sim.state()).dump())
            except Refusal:
                scenes.append(None)
        store(path / "measure.json", dict(stamp=stamp(m, t), scenes=scenes))


def decide(path, m, t, model, reply=None):
    from decide import complete

    data = read(path / "measure.json")
    assert data["stamp"] == stamp(m, t)
    result = dict(stamp=data["stamp"], model=model, request=None, command="X")
    if data["scenes"][0] is None:
        return result
    scene = unpack(data["scenes"][0])
    with np.load(path / "frame-00.npz", allow_pickle=False) as args:
        f = Frame(**{k: v if k != "step" else int(v) for k, v in args.items()})
    assert f.fingerprint == read(path / "trace.json")["frames"][0]["fingerprint"]
    profile = suite.checkpoint.profile(model)
    params, meta = packet(f, scene, t["language"], profile, "actions")
    q = complete(params, profile) if reply is None else reply
    raw = json.dumps(params, ensure_ascii=False, separators=(",", ":")).encode()
    assert q["request_sha256"] == sha256(raw).hexdigest()
    buttons = q["text"]
    code = interpret(buttons, affordances(scene.items, scene.table))
    return dict(result, request={**meta, **q}, command=code)


def redo(path, m, t, command, mode):
    """Recreate the simulator for each alternative, including every wait."""
    from libero.libero.envs.env_wrapper import ControlEnv

    spec = read(path / "measure.json")
    assert spec["stamp"] == stamp(m, t)
    desc, bddl, initial = task_input(t["suite"], t["index"], t["state"])
    assert desc == t
    np.random.seed(0)
    env = ControlEnv(
        bddl_file_name=bddl,
        use_camera_obs=False,
        has_renderer=False,
        has_offscreen_renderer=False,
        control_freq=20,
        horizon=420,
        ignore_done=True,
    )
    try:
        env.seed(0)
        env.reset()
        arm = Bench(env, env.set_init_state(initial), None, t)
        for _ in range(HOLD):
            arm.advance(WAIT, "infer")
        assert arm.trace == read(path / "trace.json")["controls"]
        if all(spec["scenes"]):
            initial, checked = map(unpack, spec["scenes"])
            p = rotate(mode, initial, checked, command, arm.state, arm.advance)
        else:
            p = dict(status="Refusal", reason="Missing camera geometry", marks=[])
        return dict(
            command=command,
            mode=mode,
            public=p,
            controls=arm.trace,
            native=arm.privileged,
        )
    finally:
        env.close()


def run(a, m):
    if m["sources"] != sources() or m["split"] != a.split:
        raise ValueError("Unregistered sources or split")
    if a.stage == "ask":
        if (
            a.model is None
            or not a.server
            or suite.checkpoint.verify(a.model, a.server) != m["models"][a.model]
        ):
            raise ValueError("Expected the registered model")
    if not 0 <= a.shard[0] < a.shard[1]:
        raise ValueError("Invalid shard")
    for i, t in enumerate(m["tasks"]):
        if i % a.shard[1] != a.shard[0]:
            continue
        if sources() != m["sources"]:
            raise ValueError("Source files changed")
        path = a.root / f"{i:03d}"
        if a.stage == "capture":
            if not path.exists():
                capture(path, m, t)
            if read(path / "measure.json")["stamp"] != stamp(m, t):
                raise ValueError("Changed sensor source")
        elif a.stage == "ask":
            dest = path / (a.model + ".json")
            if not dest.exists():
                store(dest, decide(path, m, t, a.model))
            elif not a.resume:
                raise FileExistsError(dest)
            elif read(dest)["stamp"] != stamp(m, t):
                raise ValueError("Changed question")
        elif a.stage == "run":
            pool = sorted({read(path / (k + ".json"))["command"] for k in m["models"]})
            for j, cmd in enumerate(pool):
                for mode in MODES:
                    f = path / f"motion-{j:02d}-{mode}.json"
                    if not f.exists():
                        store(f, redo(path, m, t, cmd, mode))
                    elif read(f)["command"] != cmd:
                        raise ValueError("Changed command")
        print(a.stage, i, t["index"], t["state"], flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--stage", choices=("register", "capture", "ask", "run"), required=True
    )
    ap.add_argument("--model", choices=suite.checkpoint.PROFILES)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--split", choices=PANELS, required=True)
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--shard", type=int, nargs=2, default=(0, 1))
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    suite.cv2.setNumThreads(1)
    lock = a.root / "protocol.json"
    if a.stage == "register":
        a.root.mkdir()
        store(lock, plan(a.split))
    else:
        run(a, read(lock))


if __name__ == "__main__":
    main()
