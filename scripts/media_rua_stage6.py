"""Audit native videos and saved RGB, and optionally export just these two artifacts."""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import subprocess
from zipfile import ZIP_STORED, ZIP_DEFLATED, ZipFile

from report_rua_stage6 import REPORT, labels, ledger, purpose
from rua_six_audit.grade import split
from verify_rua_dojo import CAMERAS
from verify_rua_stage6 import load


def local(root, data):
    if "interruption" in data:
        return root / "restart"
    if "resumed" in data:
        return root / ("resumed-" + data["label"])
    return root


def metadata(path):
    process = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_name,width,height,nb_frames,r_frame_rate",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    (stream,) = json.loads(process.stdout)["streams"]
    assert stream["width"] == 640 and stream["height"] == 480
    assert stream["codec_name"] == "h264" and stream["r_frame_rate"] == "25/1"
    assert int(stream["nb_frames"]) >= 1
    command = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-xerror",
        "-threads",
        "1",
        "-i",
        str(path),
        "-map",
        "0:v:0",
        "-f",
        "null",
        "-",
    ]
    subprocess.run(command, check=True)
    return int(stream["nb_frames"])


def videos(root, bench, data, results):
    p = data["study"]["protocol"]
    label = data["label"]
    run = (local(root, data) / label / "run_id").read_text().strip()
    assert re.fullmatch("[a-zA-Z0-9_-]+", run)
    folder = (
        bench
        / "eval_result/RoboDojo"
        / p["task"]
        / p["adapter"]
        / "arx_x5"
        / f"{p['seed']}_27b"
        / run
    )
    assert json.loads((folder / "_result.json").read_text()) == data["native"]
    original = data.get("resumed", {}).get("videos", {}) or data.get(
        "interruption", {}
    ).get("receipt", {}).get("prefix_videos", {})
    found = set()
    for r in results:
        layout = r["layout"]
        outcome = "success" if r["native"] else "fail"
        for camera in sorted(CAMERAS):
            name = f"episode_{layout:07d}_{camera}_{outcome}.mp4"
            path = folder / name
            count = metadata(path)
            fingerprint = sha256(path.read_bytes()).hexdigest()
            if name in original:
                assert original[name] == fingerprint
            found.add(name)
            yield (
                path,
                dict(
                    group=label,
                    layout=layout,
                    camera=camera,
                    task=p["task"],
                    seed=p["seed"],
                    kind=purpose(p, layout, r["key"]),
                    strict=int(r["passed"]),
                    native=outcome,
                    frames=count,
                    bytes=path.stat().st_size,
                    path=f"{label}/{name}",
                    sha256=fingerprint,
                ),
            )
    assert found == {x.name for x in folder.glob("*.mp4")}
    assert set(original) <= found


def segments(root, data, results):
    label = data["label"]
    policy = local(root, data) / label
    base = Path("restart") / label if "interruption" in data else Path(label)
    for r, (_, start, parts, _) in zip(results, split(data), strict=True):
        for k, rows in enumerate(parts):
            directory = f"{start + k:03d}"
            yield policy / directory, base / directory, rows, r["layout"], False
    if "interruption" in data:
        prior = data["interruption"]
        info = prior["receipt"]
        for j, rows in enumerate(prior["policy"]):
            directory = Path(label) / f"{info['segments'] + j:03d}"
            yield root / directory, directory, rows, info["interrupted_layout"], True


def cameras(root, data, results, archive):
    import numpy as np

    for local_dir, portable, rows, i, partial in segments(root, data, results):
        names = set()
        summary = sha256()
        total = 0
        for row in rows:
            if not row["saved"]:
                continue
            name = f"rgb-{row['tick']:04d}.npz"
            path = local_dir / name
            names.add(name)
            total += path.stat().st_size
            with np.load(path, allow_pickle=False) as stored:
                assert set(stored.files) == CAMERAS
                for key in sorted(CAMERAS):
                    frame = stored[key]
                    assert frame.shape == (480, 640, 3) and frame.dtype == np.uint8
                    value = sha256(frame.tobytes()).hexdigest()
                    assert value == row["images"][key]
                    summary.update(f"{name} {key} {value}\n".encode())
            if archive is not None:
                method = ZIP_DEFLATED if path.stat().st_size > 2764800 else ZIP_STORED
                archive.write(
                    path,
                    str(portable / name),
                    compress_type=method,
                    compresslevel=1 if method == ZIP_DEFLATED else None,
                )
        assert names == {f.name for f in local_dir.glob("rgb-*.npz")}
        yield dict(
            group=data["label"],
            layout=i,
            partial=int(partial),
            segment=str(portable),
            observations=len(names),
            images=len(names) * len(CAMERAS),
            bytes=total,
            sha256=summary.hexdigest(),
        )


def process(label, root, bench, dest):
    from contextlib import ExitStack

    data, results = load(label)
    with ExitStack() as scope:
        archives = {}
        for kind in ("videos", "cameras"):
            output = dest / f"{label}-{kind}.zip"
            archives[kind] = scope.enter_context(ZipFile(output, "x"))
        movie_rows = []
        for source, row in videos(root, bench, data, results):
            movie_rows.append(row)
            archives["videos"].write(source, row["path"])
        image_rows = list(cameras(root, data, results, archives["cameras"]))
    for kind in archives:
        with ZipFile(dest / f"{label}-{kind}.zip") as saved:
            assert saved.testzip() is None
    (dest / (label + ".json")).write_text(
        json.dumps(dict(video=movie_rows, camera=image_rows), indent=2) + "\n"
    )
    print(
        label,
        len(movie_rows),
        "videos",
        sum(x["images"] for x in image_rows),
        "images",
        flush=True,
    )


def collect(dest, write):
    videos, images = [], []
    for label in labels():
        info = json.loads((dest / (label + ".json")).read_text())
        with ZipFile(dest / f"{label}-videos.zip") as movies:
            assert movies.namelist() == [item["path"] for item in info["video"]]
            for row in info["video"]:
                assert sha256(movies.read(row["path"])).hexdigest() == row["sha256"]
        videos += info["video"]
        images += info["camera"]
    ledger("video-index.csv", videos, write)
    ledger("camera-index.csv", images, write)
    print(len(videos), "videos", sum(x["images"] for x in images), "images")


def indexed(path, keys):
    with path.open(encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    lookup = {tuple(r[k] for k in keys): r for r in rows}
    if not rows or len(lookup) != len(rows):
        raise ValueError("Missing or duplicate index entries: " + path.name)
    return lookup


def indices(dest=None):
    """Bind both inventories to the exact episodes, including unfinished segments."""
    movies = indexed(REPORT / "video-index.csv", ("group", "layout", "camera"))
    pictures = indexed(REPORT / "camera-index.csv", ("group", "segment"))
    n_videos, n_pictures = len(movies), 0
    for label in labels():
        data, scores = load(label)
        p = data["study"]["protocol"]
        for score, (_, _, _, client) in zip(scores, split(data), strict=True):
            layout = score["layout"]
            lengths = set()
            native = "success" if score["native"] else "fail"
            for cam in CAMERAS:
                item = movies.pop((label, str(layout), cam))
                assert (
                    item["path"] == f"{label}/episode_{layout:07d}_{cam}_{native}.mp4"
                )
                assert item["task"] == p["task"] and int(item["seed"]) == p["seed"]
                assert (
                    item["native"] == native and int(item["strict"]) == score["passed"]
                )
                assert item["kind"] == purpose(p, layout, score["key"])
                assert int(item["bytes"]) > 0 and re.fullmatch(
                    "[a-f0-9]{64}", item["sha256"]
                )
                lengths.add(int(item["frames"]))
            # Some simulator terminations include one extra end frame.
            (length,) = lengths
            assert length in (len(client) - 1, len(client))
        sizes = {}
        names = set()
        for _, directory, rows, i, partial in segments(Path("."), data, scores):
            item = pictures.pop((label, str(directory)))
            assert int(item["partial"]) == partial and int(item["layout"]) == i
            count = 0
            summary = sha256()
            for row in rows:
                if not row["saved"]:
                    continue
                filename = f"rgb-{row['tick']:04d}.npz"
                path = str(directory / filename)
                assert path not in names
                names.add(path)
                assert set(row["images"]) == CAMERAS
                for key in sorted(CAMERAS):
                    value = row["images"][key]
                    summary.update(f"{filename} {key} {value}\n".encode())
                count += 1
            assert summary.hexdigest() == item["sha256"]
            assert int(item["observations"]) == count
            assert int(item["images"]) == count * len(CAMERAS)
            sizes[str(directory)] = int(item["bytes"])
            n_pictures += int(item["images"])
        if dest is not None:
            with ZipFile(dest / f"{label}-cameras.zip") as archive:
                members = archive.infolist()
                assert len(members) == len(names) and set(archive.namelist()) == names
                for member in members:
                    sizes[str(Path(member.filename).parent)] -= member.file_size
                assert not any(sizes.values())
                assert archive.testzip() is None
    assert not movies and not pictures
    print(n_videos, "videos and", n_pictures, "camera images matched to traces")


def examples(dest=None):
    with (REPORT / "video-index.csv").open() as stream:
        lookup = {
            (r["group"], int(r["layout"]), r["camera"]): r
            for r in csv.DictReader(stream)
        }
    root = REPORT / "media"
    root.mkdir(exist_ok=True)
    with (REPORT / "examples.csv").open() as stream:
        chosen = list(csv.DictReader(stream))
    seen = set()
    for r in chosen:
        group = r["group"]
        item = lookup[group, int(r["layout"]), r["camera"]]
        assert re.fullmatch(r"[a-z0-9-]+\.mp4", r["file"])
        target = root / r["file"]
        assert target not in seen
        seen.add(target)
        if dest and not target.exists():
            with (
                ZipFile(dest / f"{group}-videos.zip") as z,
                z.open(item["path"]) as a,
                target.open("xb") as b,
            ):
                shutil.copyfileobj(a, b)
        assert sha256(target.read_bytes()).hexdigest() == item["sha256"]
    assert set(root.glob("*.mp4")) == seen
    print(len(seen), "example videos verified")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertion checks are required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", type=Path)
    parser.add_argument("--bench", type=Path)
    parser.add_argument("--export", type=Path)
    parser.add_argument("--groups", nargs="+")
    parser.add_argument("--collect", action="store_true")
    parser.add_argument("--examples", action="store_true")
    parser.add_argument("--indices", action="store_true")
    parser.add_argument("--write", action="store_true")
    a = parser.parse_args()
    if a.indices:
        indices(a.export)
    elif a.examples:
        examples(a.export if a.write else None)
    elif not a.export:
        parser.error("A local export directory is required")
    elif a.collect:
        collect(a.export, a.write)
    else:
        if not a.local or not a.bench:
            parser.error("Provide original camera and simulator directories")
        a.export.mkdir(exist_ok=True)
        for name in a.groups or labels():
            if name not in labels():
                raise SystemExit("No verified group with this name")
            process(name, a.local, a.bench, a.export)
