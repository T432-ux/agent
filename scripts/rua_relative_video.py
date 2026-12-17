"""Render two measured trajectories at their original simulation ticks."""

import argparse
from functools import lru_cache
from hashlib import sha256
import json
import lzma
from pathlib import Path
import subprocess
import sys

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

SCRIPTS = Path(__file__).resolve().parent
sys.path[:0] = [str(SCRIPTS / p) for p in ("rua_stream", "rua_transfer", "../src")]
from rua_relative.protocol import HERE, read, MODES, check, manifest, digest  # noqa: E402
from rua_relative.rig import Apparatus  # noqa: E402
from rua_relative.cases import generate, shift  # noqa: E402
from rua_relative.pairs import validate  # noqa: E402
from rua_runs import store  # noqa: E402

W, H = 1440, 900
BG = "#0D1721"
PAPER = "#F6F8FA"
MUTED = "#ABC1D1"
GOLD = "#FFC370"
MINT = "#5DE1C3"
GHOST = "#243645"
TARGET = "#04775E"
POINT = "#7B28B7"


@lru_cache(maxsize=None)
def font(size, bold):
    name = "Bold" if bold else "Regular"
    return ImageFont.truetype(
        f"/usr/share/fonts/opentype/noto/NotoSansCJK-{name}.ttc", size, index=2
    )


def write(draw, x, y, s, size, color=PAPER, bold=False, anchor="lm"):
    draw.text((x, y), s, fill=color, font=font(size, bold), anchor=anchor)


def render(case, row):
    private = row["private"]
    public = row["public"]
    at = private["at"]
    cmd = public["commands"]
    with Apparatus(case.layout) as w:
        _, _, k, pose = w.view()

        def pt(xy):
            v = pose[:3, :3].T @ (np.r_[xy, 0.025] - pose[:3, 3])
            return tuple(int(round(p * 1.375)) for p in (k @ v)[:2] / v[2])

        goal = None
        for t, (true, readout) in enumerate(
            zip(private["poses"], public["actual"], strict=True)
        ):
            if t == at["touch"]:
                w.touch(case.first[0], case.force)
            if not (
                np.array_equal(w.truth(), true) and np.array_equal(w.read(), readout)
            ):
                raise ValueError(f"Physics mismatch at tick {t}")
            top = Image.fromarray(w.view(depth=False)).resize(
                (660, 495), Image.Resampling.LANCZOS
            )
            eye = Image.fromarray(w.view("front", depth=False)).resize(
                (172, 129), Image.Resampling.LANCZOS
            )
            d = ImageDraw.Draw(top)
            d.rounded_rectangle((10, 351, 186, 484), 5, fill="#24313D")
            top.paste(eye, (12, 353))
            for e in public["events"]:
                if e["tick"] == t and e["event"] in ("begin", "redirect"):
                    goal = e["target"]
            if t > 110:
                _, a, z, n = case.answer(t >= at["change"])[1]
                ref = true[a][:2]
                dest = shift(ref, z, n)
                x, y = pt(dest)
                _, y0 = pt(ref)
                for yi in range(y + 25, y0 - 19, 10):
                    d.line((x, yi, x, yi + 5), fill=TARGET, width=2)
                for r, width, color in [(23, 6, "white"), (22, 4, TARGET)]:
                    d.ellipse((x - r, y - r, x + r, y + r), outline=color, width=width)
                if goal is not None and t >= 112:
                    x1, y1 = pt(goal)
                    for color, width in [("white", 7), (POINT, 4)]:
                        d.line((x1 - 10, y1, x1 + 10, y1), fill=color, width=width)
                        d.line((x1, y1 - 10, x1, y1 + 10), fill=color, width=width)
            yield top
            if t + 1 < len(private["poses"]):
                w.advance(cmd[min(t, len(cmd) - 1)])


def caption(t):
    if t < 43:
        return "①  抓起红块，准备向右移动 15 厘米。"
    if t < 110:
        return "①  放下红块，移开夹爪，确认它的位置。"
    if t < 178:
        return "②  抓起黄块，目标是红块正上方 17 厘米。"
    if t < 180:
        return "外部推杆碰到红块，参照物开始移动。"
    if t < 186:
        return "用户改口「改成正上方 12 厘米。」两组都暂停运动。"
    if t < 215:
        return "两组都改成 12 厘米。右侧还复测了红块横向的新位置。"
    if t < 254:
        return "放下黄块，移开夹爪后重新检查对齐关系。"
    return "红块向右滑动了 39 毫米。两组按相同的 10 毫米误差上限验收。"


def composite(t, views, pair, n):
    board = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(board)
    write(d, 48, 35, "AGENT–RUA    /    04     ·     参照物变化", 18, MINT, True)
    write(
        d,
        1392,
        35,
        "4B    /    开发场景 004    /    MuJoCo 仿真",
        18,
        MUTED,
        False,
        "rm",
    )
    write(d, 48, 87, "搬运中，参照物移动了，用户也改了要求", 35, PAPER, True)
    write(d, 1392, 91, f"{t / 20:05.2f} s   ·   模拟时间", 20, PAPER, False, "rm")
    for j, key in enumerate(MODES):
        x = 48 + j * 684
        shade = (GOLD, MINT)[j]
        write(
            d, x, 155, ("按最初计划推算位置", "搬运中持续复测位置")[j], 25, shade, True
        )
        if t >= 254:
            mm = pair[key]["score"]["terminal"]
            title = ("未通过" if j == 0 else "通过") + f"    {mm:.1f} mm"
        elif t >= 186:
            title = ("仅改距离", "改距离和横向落点")[j]
        elif t >= 180:
            title = "冻结原动作"
        else:
            title = "相同初始指令"
        write(d, x + 660, 157, title, 20, PAPER, False, "rm")
        board.paste(views[j], (x, 186))
    d.rounded_rectangle((48, 698, 1392, 765), 12, fill=GHOST)
    write(d, 71, 731, caption(t), 25, PAPER, True)
    d.ellipse((57, 791, 77, 811), outline=MINT, width=3)
    write(d, 89, 800, "判分目标", 18, MUTED)
    d.line((221, 801, 241, 801), fill="#E8B7FF", width=4)
    d.line((231, 791, 231, 811), fill="#E8B7FF", width=4)
    write(d, 251, 800, "控制器计划落点", 18, MUTED)
    write(
        d, 1392, 800, "圆环和十字为事后标注，关键时刻放慢播放。", 18, MUTED, False, "rm"
    )

    def pos(tick):
        return round(48 + 1344 * tick / (n - 1))

    d.rounded_rectangle((48, 833, 1392, 839), 3, fill=GHOST)
    d.rounded_rectangle((48, 833, pos(t), 839), 3, fill=MINT)
    for tick, title in (
        (0, "起步"),
        (102, "首次确认"),
        (180, "改口"),
        (223, "第二次释放"),
        (n - 1, "终态"),
    ):
        x = pos(tick)
        d.ellipse((x - 6, 830, x + 6, 842), fill=MINT if tick <= t else MUTED)
        write(
            d,
            x,
            864,
            title,
            16,
            MUTED,
            False,
            "lm" if not tick else "rm" if tick == n - 1 else "mm",
        )
    return board


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    cv2.setNumThreads(1)
    spec = read(HERE / "protocol.json")
    check(spec)
    footage = HERE / "pilot-4b.jsonl.xz"
    scores = read(HERE / "pilot-4b.json")
    if (
        scores["manifest"] != digest(manifest(spec, "4b", "pilot"))
        or sha256(footage.read_bytes()).hexdigest() != scores["sha256"]
    ):
        raise ValueError("Unknown pilot archive")
    case = generate("pilot")[4]
    with lzma.open(footage, "rb") as f:
        pair = list(map(json.loads, f))[case.index]
    audit = validate(case, pair)
    if not all(audit[k] for k in ("inputs", "prefix", "signals")):
        raise ValueError("Unmatched interaction")
    rows = [pair[m] for m in MODES]
    if rows[0]["private"]["at"] != {"change": 180, "touch": 178} or [
        round(r["score"]["terminal"], 1) for r in rows
    ] != [38.3, 1.0]:
        raise ValueError("Annotations apply only to the recorded example")
    a.out.mkdir(parents=True)
    emit = [render(case, r) for r in rows]
    n = max(len(r["private"]["poses"]) for r in rows)
    stills = [None, None]
    counts = []
    path = a.out / "alignment.mp4"
    args = [
        "ffmpeg",
        "-loglevel",
        "error",
        "-n",
        "-f",
        "rawvideo",
        "-s",
        f"{W}x{H}",
        "-pix_fmt",
        "rgb24",
        "-framerate",
        "20",
        "-i",
        "-",
        "-an",
        "-c:v",
        "libx264",
        "-threads",
        "3",
        "-preset",
        "fast",
        "-crf",
        "17",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(path),
    ]
    with subprocess.Popen(args, stdin=subprocess.PIPE) as pipe:
        for t in range(n):
            for j, g in enumerate(emit):
                stills[j] = next(g, stills[j])
            scene = composite(t, stills, pair, n)
            count = {0: 19, 178: 20, 181: 24, 186: 16, n - 1: 57}.get(
                t, 3 if 174 <= t < 210 else 1
            )
            counts.append(count)
            raw = scene.tobytes()
            for _ in range(count):
                pipe.stdin.write(raw)
            if t == n - 1:
                scene.save(a.out / "final.png")
            if t % 50 == 0:
                print(t, flush=True)
        pipe.stdin.close()
        if pipe.wait():
            raise RuntimeError("Encoding failed")
    store(
        a.out / "alignment.json",
        dict(
            episode=digest(pair),
            video=sha256(path.read_bytes()).hexdigest(),
            count=sum(counts),
            fps=20,
            ticks=n,
            repeats=counts,
            case=case.dump(),
            metrics={k: pair[k]["score"] for k in MODES},
        ),
    )


if __name__ == "__main__":
    main()
