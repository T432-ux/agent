"""Run a frozen RPent + LIBERO transfer experiment in local simulation."""

import argparse
import base64
from hashlib import sha256
import json
import os
from pathlib import Path
import select
import subprocess
from time import monotonic

from gpt_g1.agent_contracts import AgentError
from inventory import describe
from sensing import deposition_evidence, measure
from servo import MotionStop, Refusal, Servo, plan
from serve_models import PROFILES, verify
from simulator import MAX_STEPS, SETTLE, SIZE, BudgetStop, save, simulate, task_input

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RPENT = ROOT / "integrations/RPent"


def inputs(split):
    if split == "development":
        return [("libero_90", i, 0) for i in (46, 47, 51, 52)]
    if split == "objects":
        return [("libero_object", i, 0) for i in range(10)]
    if split == "layouts":
        return [("libero_object", i, state) for state in (1, 2, 3) for i in range(10)]
    if split == "paired":
        return [("libero_object", i, state) for state in (4, 5, 6) for i in range(10)]
    raise ValueError(split)


def sources():
    paths = list(HERE.glob("*.py"))
    paths += [ROOT / "scripts/rua_stage3/serve.py"]
    for directory in (
        "src/gpt_g1",
        "integrations/RPent/robots/g1",
        "integrations/RPent/rpent",
    ):
        paths.extend((ROOT / directory).rglob("*.py"))
    return {
        str(p.relative_to(ROOT)): sha256(p.read_bytes()).hexdigest()
        for p in sorted(paths)
    }


def revision():
    import libero.libero

    src = Path(libero.libero.__file__).resolve().parents[2]

    def git(*args):
        return subprocess.check_output(["git", "-C", src, *args], text=True).strip()

    commit = git("rev-parse", "HEAD")
    if commit != "8f1084e3132a39270c3a13ebe37270a43ece2a01" or git(
        "status", "--porcelain", "--untracked-files=no"
    ):
        raise ValueError("Use an unmodified LIBERO checkout at the recorded revision")
    return commit


class LiveView:
    """Keep public references separate from the independent evaluator."""

    def __init__(self, episode, profile):
        self.profile = profile
        self.photo = episode.photo
        self.state = episode.state
        self.advance = episode.advance
        self.view = None
        self.number = 0
        self.stopped = False
        self.released = False
        self.zoomed = None
        self.log = []

    def fresh(self, reason, frame=None):
        self.number += 1
        self.view = measure(
            frame if frame is not None else self.photo(reason), self.number
        )
        return self.view

    def call(self, name, args):
        started = monotonic()
        entry = dict(tool=name, args=args, command_count=0, marks=[])
        answer = {}
        frame = None
        detail = None
        if name == "look":
            new = self.photo("look")
            if self.view and self.view.frame.fingerprint == new.fingerprint:
                if self.zoomed == new.fingerprint:
                    answer = {
                        "unchanged": True,
                        "message": "No more detail. Use the current refs or finish stuck.",
                    }
                else:
                    detail = self.photo("detail")
                    self.zoomed = new.fingerprint
                    frame = self.view
                    entry["detail_sha256"] = detail.fingerprint
                    answer = {
                        "detail": "Same frame, magnified regions. Refs unchanged."
                    }
            else:
                frame = self.fresh("look", new)
        elif name in ("act", "place_object"):
            before = self.view
            refs = [args["source_ref"]]
            if "target_ref" in args:
                refs.append(args["target_ref"])
            refs.extend(m["target_ref"] for m in args.get("path", []) if "align" in m)
            if self.released:
                answer = {
                    "error": "This single-grasp episode is over. Assess the final view and finish.",
                    "code": "released",
                }
            elif self.stopped:
                answer = {
                    "error": "Motion stopped. Report the observed outcome.",
                    "code": "halted",
                }
            elif not before or any(r not in before.patches for r in refs):
                answer = {
                    "error": "Use only the most recent references.",
                    "code": "stale_ref",
                }
            else:
                checked = self.photo("recheck")
                if checked.fingerprint != before.frame.fingerprint:
                    frame = self.fresh("refresh", checked)
                    answer = {
                        "error": "View changed before execution. No movement.",
                        "code": "stale_scene",
                    }
                elif checked.step + 80 > MAX_STEPS:
                    answer = {
                        "error": "Insufficient remaining control budget.",
                        "code": "budget",
                    }
                else:
                    try:
                        route = plan(before, args)
                    except (AgentError, Refusal) as e:
                        answer = {"error": str(e), "code": "rejected"}
                    else:
                        servo = Servo(self.state, self.advance, self.photo)
                        try:
                            servo.run(route)
                            self.released = True
                            answer = {
                                "execution": "jaw released and retracted",
                                "motion_budget_remaining": 0,
                            }
                        except (MotionStop, BudgetStop) as exc:
                            self.stopped = True
                            answer = {"error": str(exc), "code": "tracking_stopped"}
                        frame = self.fresh("after")
                        entry.update(
                            marks=servo.marks,
                            command_count=frame.frame.step - checked.step,
                        )
                        if self.released:
                            entry["wrist_sha256"] = servo.wrist.fingerprint
                            if args.get("relation") == "inside":
                                entry["empty_sha256"] = servo.empty.fingerprint
                                answer["depth_check"] = deposition_evidence(
                                    before,
                                    frame,
                                    route.source,
                                    route.destination,
                                    servo.empty,
                                    servo.wrist,
                                )
                            answer["release_view"] = (
                                "Final fixed camera at left, wrist view over the release area at right."
                            )
                            answer["source_ref_used"] = args["source_ref"]
                        answer["last_jaw_opening_mm"] = round(
                            float(self.state()[7]) * 1000, 1
                        )
        else:
            raise ValueError("Unknown tool")
        blob = {}
        if frame is not None:
            answer.update(frame.describe())
            if not self.log and frame.patches:
                detail_frame = self.photo("detail")
                inventory = describe(
                    frame.detail(detail_frame), list(frame.patches), self.profile
                )
                entry["inventory"] = inventory
                entry["inventory_frame"] = detail_frame.fingerprint
                answer["appearance_hints"] = inventory["labels"]
            if detail:
                image = frame.detail(detail)
            elif entry.get("wrist_sha256"):
                image = frame.release_image(servo.wrist)
            else:
                image = frame.labelled()
            entry.update(
                frame_sha256=frame.frame.fingerprint,
                image_sha256=sha256(image).hexdigest(),
            )
            blob["image"] = base64.b64encode(image).decode("ascii")
        entry.update(data=answer, elapsed_ms=round(1000 * (monotonic() - started), 3))
        self.log.append(entry)
        return dict(data=answer, **blob)


def interact(folder, instruction, episode, python, profile):
    # No task index, native result, environment variables for API providers,
    # object IDs, bounding boxes from segmentation, or goal file enter the planner.
    env = dict(
        PATH=os.environ["PATH"],
        HOME=os.environ["HOME"],
        PYTHONNOUSERSITE="1",
        OPENAI_API_KEY="local-only",
        NO_PROXY="127.0.0.1,localhost",
        PYTHONPATH=os.pathsep.join(map(str, (ROOT / "src", RPENT))),
        OPENBLAS_NUM_THREADS="1",
        OMP_NUM_THREADS="1",
        PYDANTIC_AI_NO_BANNER="1",
    )
    view = LiveView(episode, profile)
    command = [python, "-B", "-u", HERE / "planner.py", folder / "planner", profile]
    with (
        (folder / "planner.log").open("xb") as errors,
        subprocess.Popen(
            command,
            env=env,
            cwd=RPENT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=errors,
            text=True,
            encoding="utf-8",
        ) as child,
    ):
        packet = {"instruction": instruction}
        start = monotonic()
        try:
            for _ in range(40):
                print(
                    json.dumps(packet, ensure_ascii=False), file=child.stdin, flush=True
                )
                if not select.select([child.stdout], [], [], 80)[0]:
                    raise TimeoutError("No planner response")
                line = child.stdout.readline()
                if not line:
                    raise RuntimeError(
                        f"Planner exited before finish. See {folder / 'planner.log'}"
                    )
                msg = json.loads(line)
                if "result" in msg:
                    result = msg["result"]
                    if child.wait(timeout=12):
                        raise RuntimeError("Planner did not exit cleanly")
                    save(folder / "model.json", result)
                    return result
                packet = view.call(msg["tool"], msg["args"])
            raise RuntimeError("Exceeded planner link budget")
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
            save(
                folder / "public.json",
                dict(
                    instruction=instruction,
                    calls=view.log,
                    elapsed_ms=round(1000 * (monotonic() - start), 3),
                ),
            )


def main():
    import importlib.metadata

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model", choices=PROFILES, default="4b")
    parser.add_argument(
        "--split",
        choices=("development", "objects", "layouts", "paired"),
        required=True,
    )
    parser.add_argument("--server", type=Path, required=True)
    parser.add_argument("--planner", type=Path, default=ROOT / ".venv-rpent/bin/python")
    parser.add_argument("--freeze-from", type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    if args.split != "development" and not args.freeze_from:
        parser.error("Use --freeze-from to require an unchanged development snapshot")
    snap = dict(
        sources=sources(),
        server=verify(args.model, args.server),
        libero=revision(),
        versions={
            p: importlib.metadata.version(p)
            for p in (
                "torch",
                "numpy",
                "scipy",
                "mujoco",
                "robosuite",
                "opencv-python",
                "Pillow",
            )
        },
        config=dict(
            max_steps=MAX_STEPS,
            settle=SETTLE,
            size=SIZE,
            turns=9,
            output_tokens=400,
            images=2,
            timeout_s=60,
            maximum_transfers=1,
            inventory_turns=1,
        ),
    )
    if args.freeze_from:
        previous = json.loads((args.freeze_from / "manifest.json").read_bytes())
        if previous["snapshot"] != snap or previous["split"] != "development":
            raise ValueError("Runtime differs from frozen development configuration")
        if not all(
            (args.freeze_from / f"{i:03}" / "judge.json").exists()
            for i in range(len(previous["tasks"]))
        ):
            raise ValueError("Incomplete development run")
    tasks = [task_input(*row)[0] for row in inputs(args.split)]
    out.mkdir(parents=True)
    save(out / "manifest.json", dict(snapshot=snap, split=args.split, tasks=tasks))
    for i, identity in enumerate(tasks):
        if sources() != snap["sources"]:
            raise RuntimeError("Sources changed during experiment")
        folder = out / f"{i:03}"
        folder.mkdir()
        with simulate(folder, identity) as episode:
            result = interact(
                folder,
                identity["language"],
                episode,
                args.planner.absolute(),
                args.model,
            )
        judge = json.loads((folder / "judge.json").read_bytes())
        print(
            i,
            identity["index"],
            "final",
            judge["native_trace"][-1]["native"],
            "steps",
            len(episode.trace),
            "claim",
            (result.get("finish") or {}).get("status"),
            "error",
            str(result["error"])[:100],
            flush=True,
        )
    if sources() != snap["sources"]:
        raise RuntimeError("Sources changed during experiment")


if __name__ == "__main__":
    main()
