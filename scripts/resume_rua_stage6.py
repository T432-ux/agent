"""Restore the native evaluator cursor after an interrupted operator trial.

Only the unfinished layout and subsequent ones are started. Journal indices are local to each
policy server. Preserve the original prefix and unfinished attempt separately.
"""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from rua_dojo.protocol import ROOT, read
from rua_dojo.records import slots
from verify_rua_dojo import check_result


def lines(f):
    return [json.loads(s) for s in f.read_text().splitlines()]


def restore(first, bench, target, label, arguments):
    assert target.name == label
    rapid = label == "rapid-frames-27b"
    module, adapter, task, seed, finished, total, missing = {
        "rapid-frames-27b": ("rapid", "AgentRapid", "swap_blocks", 1, 5, 6, 0),
        "sense-words-27b": ("sense", "AgentSense", "swap_blocks", 0, 1, 11, 0),
        "margins-patterns-27b": (
            "margins",
            "AgentMargins",
            "stack_blocks_random",
            2,
            2,
            7,
            1,
        ),
    }[label]
    assert read(first / (label + "-protocol.json")) == read(
        target.parent / (label + "-protocol.json")
    )
    folder = first / label
    run = (folder / "run_id").read_text().strip()
    assert re.fullmatch(r"[a-zA-Z0-9_-]+", run)
    parent = bench / f"eval_result/RoboDojo/{task}/{adapter}/arx_x5/{seed}_27b"
    manifest = parent / ("_resume_" + run + ".json")
    before = read(manifest)
    result = read(parent / run / "_result.json")
    assert before["run_id"] == run and before["details"] == result["details"]
    approved = [r["layout_id"] for r in check_result(result)]
    assert approved == before["completed_layout_ids"] == list(range(finished))
    assert not before["unstable_layout_ids"] and not before["abandoned_layout_ids"]
    prior = sorted((folder / "evaluation").glob("episode-*.jsonl"))
    assert len(prior) == finished + 1 and "end" not in lines(prior[-1])[-1]
    assert all("end" in lines(f)[-1] for f in prior[:-1])
    files = slots(folder)
    sizes = [len(lines(f)) for f in files]
    completed = sum(len(lines(f)) - 1 for f in prior[:-1])
    split = next(j for j in range(len(files)) if sum(sizes[:j]) == completed)
    assert sum(sizes[split:]) == len(lines(prior[-1])) + missing
    # No operator reordering, layout filtering or controller code changes.
    # The client determines the next prompt from the prior journal count.
    stage = target.parent / ("prefix" if rapid else "prefix-" + label)
    stage.mkdir()
    for f in prior[:-1]:
        shutil.copyfile(f, stage / f.name)
    shutil.copyfile(manifest, stage / "resume-cursor.json")
    shutil.copyfile(parent / run / "_result.json", stage / "native-prefix.json")
    old_videos = {
        x.name: sha256(x.read_bytes()).hexdigest() for x in (parent / run).glob("*.mp4")
    }
    assert len(old_videos) == 3 * len(approved)
    # Launch the registered adapter unchanged after creating its journal prefix.
    launcher = ROOT / f"scripts/rua_{module}/{adapter}/eval.sh"
    code = launcher.read_text()
    marker = 'mkdir "$RUA_RUN"'
    assert code.count(marker) == 1
    setup = (
        marker
        + """
mkdir "$RUA_RUN/evaluation"
cp "$RESTORE_PREFIX"/episode-*.jsonl "$RUA_RUN/evaluation/"
unset RESTORE_PREFIX"""
    )
    assert not target.exists()
    env = dict(os.environ, ROBODOJO_RUN_ID=run, RESTORE_PREFIX=str(stage))
    subprocess.run(
        ["bash", "-c", code.replace(marker, setup), str(launcher), *arguments],
        check=True,
        env=env,
        cwd=ROOT,
    )
    assert not manifest.exists()
    assert (target / "run_id").read_text().strip() == run
    after = check_result(read(parent / run / "_result.json"))
    assert [r["layout_id"] for r in after] == list(range(total))
    assert after[:finished] == check_result(result)
    assert all(
        sha256((parent / run / name).read_bytes()).hexdigest() == digest
        for name, digest in old_videos.items()
    )
    for f in prior[:-1]:
        assert f.read_bytes() == (target / "evaluation" / f.name).read_bytes()
    assert (
        len(slots(target)) == (2 if rapid else total - finished)
        and "end" in lines(target / "evaluation" / prior[-1].name)[-1]
    )
    for j, source in reversed(list(enumerate(slots(target)))):
        source.parent.rename(target / f"{split + j:03d}")
    for f in files[:split]:
        (target / f.parent.name).symlink_to(f.parent, target_is_directory=True)
    receipt = dict(
        completed_prefix=approved,
        segments=split,
        interrupted_layout=finished,
        uncompleted_steps=sizes[split:],
        prefix_videos=old_videos,
        cursor_sha256=sha256((stage / "resume-cursor.json").read_bytes()).hexdigest(),
        abandoned_sha256=sha256(prior[-1].read_bytes()).hexdigest(),
    )
    if missing:
        receipt["unconfirmed_dispatches"] = missing
    (target / "recovery.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    if not __debug__ or os.environ.get("EVAL_ENV_TYPE") != "sim":
        raise SystemExit("Verified local simulation only")
    restore(
        Path(sys.argv[1]).resolve(),
        Path(os.environ["RUA_EVAL_ROOT"]),
        Path(os.environ["RUA_RUN"]),
        sys.argv[2],
        sys.argv[3:],
    )
