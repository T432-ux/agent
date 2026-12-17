"""Time-align a real local simulator recording with controller observations and events."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess

import cv2
import numpy as np
from PIL import Image, ImageDraw

from rua_dojo_video import font, BG, FG, MINT, DIM, ROSE, FPS
import verify_rua_dojo as base

if not __debug__:
    raise RuntimeError("Enable assertions for the recording checks")

SIZE = (1440, 900)
INK = "#172638"
SUB = "#22374D"


def evidence(local, bench, name, index):
    assert re.fullmatch(r"[a-z0-9-]+", name)
    folder = local / name
    p = base.read(local / (name + "-protocol.json"))["protocol"]
    run = (folder / "run_id").read_text().strip()
    assert re.fullmatch(r"[A-Za-z0-9_-]+", run)
    allowed = {
        "push_T": {"AgentSteer", "AgentSight"},
        "press_by_number": {"AgentTap", "AgentPulse"},
        "stack_blocks": {"AgentSurface"},
        "general_pickup": {"AgentSurvey"},
    }
    assert p["adapter"] in allowed[p["task"]] and p["profile"] == "27b"
    assert (
        p["engine"] == "compat-6.0.1" and p["env"] == "arx_x5" and p["seed"] in range(3)
    )
    base.check_placement(p)
    result = (
        bench
        / "eval_result/RoboDojo"
        / p["task"]
        / p["adapter"]
        / "arx_x5"
        / f"{p['seed']}_27b"
        / run
    )
    scored = base.check_result(base.read(result / "_result.json"))
    assert [q["layout_id"] for q in scored] == list(range(len(scored)))
    native = scored[index]
    assert "error" not in native
    raw = folder / f"{index:03}"
    rows = base.capture(raw / "policy.jsonl")
    suffix = "success" if native["success"] else "fail"
    meta = dict(
        name=name,
        adapter=p["adapter"],
        seed=p["seed"],
        layout=index,
        layout_sha=p["layouts"][index],
        profile=p["profile"],
        task=p["task"],
        instruction=rows[0]["instruction"],
        native=native,
        recorded=len(rows),
        steps=sum(r["action"] is not None for r in rows),
        control_sha=sha256((raw / "policy.jsonl").read_bytes()).hexdigest(),
        saved=sum(bool(r["saved"]) for r in rows),
        cameras={},
    )
    movies = {
        k: result / f"episode_{index:07}_{k}_{suffix}.mp4" for k in sorted(base.CAMERAS)
    }
    return raw, rows, movies, meta


def cameras(raw, rows, movies, meta, *, matched=False):
    expected = meta["steps"] + 1
    indices = [int(f.stem.split("-")[1]) for f in sorted(raw.glob("rgb-*.npz"))]
    assert indices == [r["tick"] for r in rows if r["saved"]]
    assert len(indices) >= 4 and len(rows) in (expected - 1, expected)
    sources = {}
    for key, path in movies.items():
        video = cv2.VideoCapture(str(path))
        frames = []
        try:
            assert video.isOpened() and video.get(cv2.CAP_PROP_FPS) == FPS
            while True:
                ok, img = video.read()
                if not ok:
                    break
                assert img.shape == (480, 640, 3)
                frames.append(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
        finally:
            video.release()
        assert len(frames) == expected
        scores = {k: [] for k in range(-2, 3)}
        reference = {k: [] for k in scores}
        for i in indices:
            with np.load(raw / f"rgb-{i:04d}.npz", allow_pickle=False) as archive:
                a = archive[key]
                assert sha256(a.tobytes()).hexdigest() == rows[i]["images"][key]
                centre = float(cv2.absdiff(a, frames[i]).mean())
                for lag, v in scores.items():
                    if 0 <= i + lag < expected:
                        v.append(float(cv2.absdiff(a, frames[i + lag]).mean()))
                        reference[lag].append(centre)
        means = {k: round(float(np.mean(v)), 5) for k, v in scores.items()}
        if matched:
            # Compare each shift with zero on the very same subset of saved
            # frames. Negative offsets have no counterpart for the first frame.
            assert means[0] < 6
            for lag in (-2, -1, 1, 2):
                assert len(reference[lag]) >= 3
                assert np.mean(reference[lag]) < means[lag], (key, lag, means)
        else:
            assert min(means, key=means.get) == 0 and means[0] < 6, (key, means)
        meta["cameras"][key] = dict(
            sha256=sha256(path.read_bytes()).hexdigest(), frames=expected, errors=means
        )
        if matched:
            meta["cameras"][key]["paired"] = {
                lag: dict(zero=reference[lag], shifted=scores[lag]) for lag in scores
            }
        sources[key] = frames
    return sources


class Panel:
    def __init__(
        self, images, meta, t, side, head_crop, title, action, minor, *, focus=False
    ):
        self.pic = Image.new("RGB", SIZE, BG)
        self.draw = ImageDraw.Draw(self.pic)
        self.head_crop = head_crop
        self.text(36, 22, title, 35, bold=True)
        self.text(
            1404,
            35,
            f"RoboDojo   /   {meta['task']}      27B    ·    种子 {meta['seed']}    ·    布局 {meta['layout']:03}",
            21,
            DIM,
            right=True,
        )
        self.text(36, 86, "头部相机    /    工作区放大", 20, MINT, bold=True)
        self.text(
            956,
            86,
            ("左" if side == "left" else "右") + "腕相机    /    同步画面",
            20,
            MINT,
            bold=True,
        )
        for k, box, size, corner in [
            ("cam_head", head_crop, (896, 592), (36, 124)),
            (f"cam_{side}_wrist", (0, 0, 640, 480), (448, 336), (956, 124)),
        ]:
            assert (box[2] - box[0]) * size[1] == (box[3] - box[1]) * size[0]
            patch = (
                Image.fromarray(images[k][t])
                .crop(box)
                .resize(size, Image.Resampling.LANCZOS)
            )
            self.pic.paste(patch, corner)
        self.draw.rounded_rectangle((956, 476, 1404, 716), radius=12, fill=INK)
        self.text(36, 740, action, 30, MINT if focus else FG, bold=True)
        self.text(36, 789, minor, 23, DIM)
        self.text(1404, 748, f"第 {t:03} / {meta['steps']:03} 步", 23, DIM, right=True)
        if t == meta["steps"]:
            result = meta["native"]["success"]
            self.text(
                1404,
                785,
                "原生通过" if result else "原生未通过",
                26,
                MINT if result else ROSE,
                bold=True,
                right=True,
            )
        self.draw.line([(36, 845), (1404, 845)], fill=SUB, width=6)
        self.draw.line(
            [(36, 845), (36 + 1368 * t / meta["steps"], 845)], fill=MINT, width=6
        )
        self.text(
            36,
            859,
            "本机仿真   /   6.0.1 兼容环境      ·      按控制步回放，关键帧暂停，未按墙钟计时",
            18,
            DIM,
        )
        self.text(
            1404, 859, "Agent-RUA     /     " + meta["adapter"], 18, DIM, right=True
        )

    def text(self, x, y, text, size=22, color=FG, *, bold=False, right=False):
        f = font(size, bold)
        if right:
            x -= self.draw.textlength(text, font=f)
        assert x >= 0 and x + self.draw.textlength(text, font=f) <= SIZE[0], text
        self.draw.text((x, y), text, font=f, fill=color)

    def box(self, box, color):
        x, y, w, h = box
        x = (x - self.head_crop[0]) * 2 + 36
        y = (y - self.head_crop[1]) * 2 + 124
        self.draw.rounded_rectangle(
            (x - 6, y - 6, x + 2 * w + 6, y + 2 * h + 6),
            radius=6,
            outline=color,
            width=3,
        )


def encode(directory, label, render, holds, meta):
    directory.mkdir(exist_ok=False)
    path = directory / (label + ".mp4")
    assert all(0 <= t <= meta["steps"] and n > 0 for t, n in holds.items())
    args = [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-n",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{SIZE[0]}x{SIZE[1]}",
        "-r",
        str(FPS),
        "-i",
        "-",
        "-c:v",
        "libx264",
        "-crf",
        "17",
        "-threads",
        "2",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(path),
    ]
    with subprocess.Popen(args, stdin=subprocess.PIPE) as enc:
        for i in range(meta["steps"] + 1):
            pixels = render(i).tobytes()
            for _ in range(holds.get(i, 0) + 1):
                enc.stdin.write(pixels)
        enc.stdin.close()
        if enc.wait():
            raise RuntimeError("Video encoding failed")
    meta.update(
        fps=FPS,
        holds=holds,
        frames=meta["steps"] + 1 + sum(holds.values()),
        sha256=sha256(path.read_bytes()).hexdigest(),
    )
    (directory / (label + ".json")).write_text(
        json.dumps(meta, indent=2, ensure_ascii=False) + "\n"
    )
    print(label, meta["native"], meta["frames"], meta["sha256"])


def arguments():
    ap = argparse.ArgumentParser(description=__doc__)
    for key in ("local-root", "bench", "out"):
        ap.add_argument("--" + key, type=Path, required=True)
    cv2.setNumThreads(1)
    return ap.parse_args()
