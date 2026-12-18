"""Continue from a closed simulator episode. Keep every completed result and video."""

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


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def restore(parent, label, arguments):
    target = Path(os.environ["RUA_RUN"])
    bench = Path(os.environ["RUA_EVAL_ROOT"])
    source = parent / label
    protocol = read(parent / (label + "-protocol.json"))
    assert protocol == read(target.parent / (label + "-protocol.json"))
    p = protocol["protocol"]
    assert p["adapter"] == "AgentSense" and "intervention" not in p
    assert source.name == target.name == label and not target.exists()
    run = (source / "run_id").read_text().strip()
    assert re.fullmatch(r"[a-zA-Z0-9_-]+", run)
    base = (
        bench
        / "eval_result/RoboDojo"
        / p["task"]
        / p["adapter"]
        / "arx_x5"
        / f"{p['seed']}_27b"
    )
    folder = base / run
    cursor = base / ("_resume_" + run + ".json")
    before = read(cursor)
    original = read(folder / "_result.json")
    completed = check_result(original)
    n = len(completed)
    assert n > 0 and n < len(p["layouts"]) and len(slots(source)) == n
    assert before["run_id"] == run and before["details"] == original["details"]
    assert (
        [q["layout_id"] for q in completed]
        == before["completed_layout_ids"]
        == list(range(n))
    )
    assert not before["unstable_layout_ids"] and not before["abandoned_layout_ids"]
    journal = sorted((source / "evaluation").glob("episode-*.jsonl"))
    assert len(journal) == n
    for j, (f, g) in enumerate(zip(journal, slots(source), strict=True)):
        lines = f.read_text().splitlines()
        assert f.name == f"episode-{j:03d}.jsonl" and json.loads(lines[-1]) == {
            "end": True
        }
        assert len(lines) == 1 + len(g.read_text().splitlines())
    old = {f.name: digest(f) for f in sorted(folder.glob("*.mp4"))}
    assert len(old) == n * 3
    stage = target.parent / "prefix"
    stage.mkdir()
    shutil.copyfile(cursor, stage / "cursor.json")
    shutil.copyfile(folder / "_result.json", stage / "original.json")
    receipt = dict(
        cursor=before,
        native=original,
        videos=old,
        memory=read(parent / (label + "-placement.json")),
        samples=[
            list(map(int, line.split(",")))
            for line in (parent / (label + "-smi.csv")).read_text().splitlines()
            if line
        ],
    )
    (stage / "evidence.json").write_text(json.dumps(receipt, indent=2) + "\n")
    # All new native trials use the unmodified deployment and original task words.
    launcher = ROOT / "scripts/rua_sense/AgentSense/eval.sh"
    subprocess.run(
        ["bash", str(launcher), *arguments],
        env=dict(os.environ, ROBODOJO_RUN_ID=run),
        check=True,
        cwd=ROOT,
    )
    assert not cursor.exists() and (target / "run_id").read_text().strip() == run
    after = check_result(read(folder / "_result.json"))
    assert after[:n] == completed and len(slots(target)) == len(after) - n
    assert all(digest(folder / name) == value for name, value in old.items())
    for j, f in reversed(list(enumerate(slots(target)))):
        f.parent.rename(target / f"{n + j:03d}")
        root = target / "evaluation"
        (root / f"episode-{j:03d}.jsonl").rename(root / f"episode-{n + j:03d}.jsonl")
    for f, g in zip(journal, slots(source), strict=True):
        shutil.copyfile(f, target / "evaluation" / f.name)
        (target / g.parent.name).symlink_to(g.parent, target_is_directory=True)
    shutil.copyfile(stage / "evidence.json", target / "resumed.json")


if __name__ == "__main__":
    if not __debug__ or os.environ.get("EVAL_ENV_TYPE") != "sim":
        raise SystemExit("Local simulation only")
    restore(Path(sys.argv[1]).resolve(), sys.argv[2], sys.argv[3:])
