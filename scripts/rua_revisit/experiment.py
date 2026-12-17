"""Resume the same physical rollout once when visual review disputes a completion."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_unified import evaluate as grid  # noqa: E402
from rua_inspector.experiment import design  # noqa: E402
from rua_revisit.correction import correct, contradict  # noqa: E402

CHECKS = ("still", "views")


def plan(model, group):
    files = list(HERE.glob("*.py")) + [HERE.parent / "rua_palette/controls.py"]
    return dict(
        review=design(model, group),
        checks=list(CHECKS),
        threshold="At least one N and neither Y",
        conditions="All prior verified local completions. Re-execute the entire recorded action prefix only for disagreements. No retries of inspection, no new reset for the correction. One measured action program. Require local evidence and final Y. Keep native, collateral, stable, false claims, gains and losses across the entire original denominator.",
        sources=grid.inputs()
        | {
            str(p.relative_to(grid.ROOT)): sha256(p.read_bytes()).hexdigest()
            for p in files
        },
        horizon=grid.HORIZON,
    )


def choose(tasks, public, cases, records, disagrees=contradict):
    """Build the cohort using only public statuses, images and answers."""
    votes = {}
    for c, r in zip(cases, records, strict=True):
        i = c["i"]
        if c["style"] in CHECKS:
            group = votes.setdefault(i, {})
            if c["style"] in group:
                raise ValueError("Repeated view")
            group[c["style"]] = r
    chosen = []
    for i, p in enumerate(public):
        if p["turns"][-1]["outcome"]["status"] != "verified":
            continue
        pair = [votes[i][s] for s in CHECKS]
        if disagrees(*(u["decision"] for u in pair)):
            chosen.append(dict(index=i, task=tasks[i], reviews=pair))
    return chosen


def manifest(condition, actor, public, review, answers):
    if (
        review["version"] != condition["review"]
        or grid.study.digest(actor) != review["actor"]
    ):
        raise ValueError("Review differs from registered inputs")
    cohort = choose(actor["tasks"], public, review["cases"], answers)
    return dict(
        version=condition,
        actor=review["actor"],
        responses=grid.study.digest([review, answers]),
        indices=[r["index"] for r in cohort],
        tasks=[r["task"] for r in cohort],
    ), cohort


def run(a):
    if not all((a.policy, a.reviews, a.model, a.server, a.protocol)):
        raise ValueError("Supply policy actions, visual review and registration")
    version = grid.checkpoint.spec(a.model)
    if grid.checkpoint.verify(a.model, a.server) != version:
        raise ValueError("Wrong deployment")
    reg = grid.read(a.protocol)["groups"]
    for group in a.batches:
        key = a.model + "-" + group
        root, inspected = a.policy / group, a.reviews / key
        contract = plan(a.model, group)
        if reg[key] != contract:
            raise ValueError("Changed protocol")
        actor = grid.read(root / "manifest.json")
        review = grid.read(inspected / "manifest.json")
        pub = [
            grid.read(root / f"{i:03}" / "public.json")
            for i in range(len(actor["tasks"]))
        ]
        answers = [
            grid.read(inspected / f"{i:03}" / "record.json")
            for i in range(len(review["cases"]))
        ]
        m, cohort = manifest(contract, actor, pub, review, answers)
        folder = a.out / key
        start = grid.rua_runs.begin(folder, m, a.resume and folder.exists())
        print(key, "selected", m["indices"], flush=True)
        for j, case in enumerate(cohort[start:], start):
            if plan(a.model, group) != contract:
                raise ValueError("Source drift")
            old = root / f"{case['index']:03}"
            cs = grid.read(old / "trace.json")["controls"]
            t = case["task"]
            dest = folder / f"{j:03}"
            dest.mkdir()
            with grid.trial(dest, t) as arm:
                for c in cs[grid.SETTLE :]:
                    arm.advance(c["action"], c["phase"])
                if arm.trace != cs:
                    raise ValueError("Different starting history")
                p = correct(
                    t["language"],
                    case["reviews"],
                    contract["review"]["profile"],
                    arm.state,
                    arm.photo,
                    arm.advance,
                )
                grid.rua_runs.store(dest / "public.json", p)
            if (
                arm.privileged[: len(cs) + 1]
                != grid.read(old / "judge.json")["native_trace"]
            ):
                raise ValueError("Mismatched motion prefix")
            action = p["action"] or {}
            print(
                key,
                j,
                case["index"],
                p["status"],
                action.get("program"),
                action.get("reason"),
                len(arm.trace),
                arm.privileged[-1]["native"],
                flush=True,
            )
        if plan(a.model, group) != contract:
            raise ValueError("Source drift")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--policy", type=Path)
    ap.add_argument("--reviews", type=Path)
    ap.add_argument("--batches", nargs="+", required=True)
    ap.add_argument("--model", choices=grid.checkpoint.PROFILES)
    ap.add_argument("--register", nargs="+", choices=grid.checkpoint.PROFILES)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--protocol", type=Path)
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    grid.cv2.setNumThreads(1)
    if not a.register:
        return run(a)
    data = {m + "-" + g: plan(m, g) for m in a.register for g in a.batches}
    grid.rua_runs.store(
        a.out, dict(when=datetime.now(timezone.utc).isoformat(), groups=data)
    )
    print(len(data), grid.study.digest(data))


if __name__ == "__main__":
    main()
