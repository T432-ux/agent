"""Make a synchronized, annotated comparison from actual RoboDojo camera recordings."""

import argparse
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import subprocess

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import verify_rua_dojo as audit

if not __debug__:
    raise RuntimeError("Assertions are required")

TAGS = ("base27-one-c18", "feedback27-one-c18-v2")
INDEX = 7
SIZE = (1360, 826)
FPS = 25
STILLS = {132: 40, 142: 40, 171: 28, 287: 46}
BG = "#0D1523"
FG = "#F0F5FB"
DIM = "#ABBED3"
GOLD = "#FFC66A"
MINT = "#60E3C2"
ROSE = "#FF958B"


def read(local, bench, tag):
    d = local / tag
    protocol = audit.read(local / f"{tag}-protocol.json")["protocol"]
    adapter = protocol.get("adapter", "AgentRUA")
    assert protocol["seed"] == 1 and protocol["profile"] == "27b"
    assert protocol["task"] == "stack_blocks_by_language"
    run = (d / "run_id").read_text().strip()
    assert Path(run).name == run and run not in ("", ".", "..")
    raw = (
        bench
        / "eval_result/RoboDojo"
        / protocol["task"]
        / adapter
        / "arx_x5/1_27b"
        / run
    )
    results = audit.check_result(audit.read(raw / "_result.json"))
    assert [r["layout_id"] for r in results[: INDEX + 1]] == list(range(INDEX + 1))
    assert all(r["success"] for r in results[:INDEX])
    outcome = results[INDEX]
    status = "success" if outcome["success"] else "fail"
    video = raw / f"episode_{INDEX:07}_cam_head_{status}.mp4"
    rec = d / f"{INDEX:03}"
    rows = audit.capture(rec / "policy.jsonl")
    audit.check_episode(rows)
    events = [e for row in rows for e in row["events"]]
    program = next(e for e in events if e["event"] == "program")
    assert program["order"] == ["B", "C", "A"]
    vid = cv2.VideoCapture(str(video))
    frames = []
    try:
        assert vid.isOpened() and vid.get(cv2.CAP_PROP_FPS) == FPS
        while True:
            ok, arr = vid.read()
            if not ok:
                break
            assert arr.shape == (480, 640, 3)
            frames.append(Image.fromarray(cv2.cvtColor(arr, cv2.COLOR_BGR2RGB)))
    finally:
        vid.release()
    assert len(frames) == sum(t["action"] is not None for t in rows) + 1
    # The stream is encoded, so compare whole-frame distances, not pixel equality.
    errors = {k: [] for k in range(-2, 3)}
    for f in sorted(rec.glob("rgb-*.npz")):
        i = int(f.stem.split("-")[1])
        with np.load(f, allow_pickle=False) as a:
            im = a["cam_head"]
            assert sha256(im.tobytes()).hexdigest() == rows[i]["images"]["cam_head"]
            for k in errors:
                if 0 <= i + k < len(frames):
                    errors[k].append(cv2.absdiff(np.asarray(frames[i + k]), im).mean())
    means = {k: round(float(np.mean(v)), 4) for k, v in errors.items()}
    assert min(means, key=means.get) == 0 and means[0] < 5
    evidence = []
    for e in events:
        kind = e["event"]
        if kind in ("uncertain", "recheck", "placement"):
            evidence.append(
                dict(
                    tick=e["tick"],
                    kind=kind,
                    height_mm=round(1000 * e["measurement"]["height"], 3),
                )
            )
        elif kind in ("seek", "reason", "handoff", "program"):
            evidence.append(e)
    info = dict(
        tag=tag,
        layout=protocol["layouts"][INDEX],
        instruction=rows[0]["instruction"],
        native=outcome["success"],
        score=outcome["score"],
        camera_frames=len(frames),
        trace_steps=len(rows),
        events=evidence,
        frame_error=means,
        source_video_sha256=sha256(video.read_bytes()).hexdigest(),
        trace_sha256=audit.digest(rows),
    )
    return frames, info


def checks(a, b):
    assert a["layout"] == b["layout"] and a["instruction"] == b["instruction"]
    assert "yellow, green, and red" in a["instruction"]
    assert not a["native"] and b["native"]
    assert (a["camera_frames"], b["camera_frames"]) == (172, 288)
    assert a["events"][-1]["reason"] == "Vertical motion timeout on deposit"
    for side, wanted in (
        (a, [(132, "recheck", 13.0)]),
        (
            b,
            [
                (132, "uncertain", 13.0),
                (142, "recheck", 36.4),
                (235, "uncertain", 13.0),
                (240, "recheck", 33.6),
            ],
        ),
    ):
        assert [
            (e["tick"], e["kind"], round(e["height_mm"], 1))
            for e in side["events"]
            if e.get("kind") in ("uncertain", "recheck")
        ] == wanted
        assert any(
            e.get("event") == "handoff" and e["tick"] == 89 for e in side["events"]
        )


@lru_cache(maxsize=24)
def font(size, bold):
    weight = "Bold" if bold else "Regular"
    return ImageFont.truetype(
        f"/usr/share/fonts/opentype/noto/NotoSansCJK-{weight}.ttc", size, index=2
    )


def state(i, n):
    if i < 44:
        return "夹取绿色积木", "两边选择了相同的叠放顺序"
    if i < 89:
        return "送往中间位置", "先把绿块放到另一只手能到达的位置"
    if i < 132:
        return "另一只手接力", "两边都要把绿色积木放上黄色底块"
    if n == 0:
        if i < 171:
            return "估高 13.0 mm，直接放置", "手臂挡住了部分底块，测得的高度偏低"
        return "放置超时，未完成", "第 171 步停止，后续保留最后一帧"
    if i < 142:
        return "暂不采用 13.0 mm", "移开遮挡的手臂，重新观察底块"
    if i < 193:
        return "复测 36.4 mm", "按新测得的高度放置绿色积木"
    if i < 235:
        return "检查绿块，夹取红块", "绿色积木已在底块上，继续放第三层"
    if i < 240:
        return "再次出现遮挡", "移臂复测绿色支撑面"
    if i < 287:
        return "复测 33.6 mm", "将红块放到绿块上，松开并复位"
    return "三层顺序正确，原生通过", "完成叠放，两只手臂均已复位"


def render(sides, i):
    canvas = Image.new("RGB", SIZE, BG)
    draw = ImageDraw.Draw(canvas)

    def say(x, y, s, size=20, colour=FG, bold=False, right=False):
        draw.text(
            (x, y),
            s,
            fill=colour,
            font=font(size, bold),
            anchor="rm" if right else "lm",
        )

    say(
        28, 30, "AGENT-RUA    /    RoboDojo    ·    双臂仿真    ·    27B", 18, DIM, True
    )
    say(1332, 30, "种子 1    /    布局 007    ·    按仿真步对齐", 18, DIM, right=True)
    say(28, 78, "从下往上叠放黄、绿、红三块积木，再让手臂复位", 30, FG, True)
    say(
        1332,
        78,
        f"第 {i:03d} 步" + ("    ·    定格" if i in STILLS else ""),
        21,
        GOLD if i in STILLS else DIM,
        True,
        True,
    )
    for n, (frames, info) in enumerate(sides):
        x = 28 + 664 * n
        top = 156
        accent = MINT if n else GOLD
        im = frames[min(i, len(frames) - 1)]
        say(x, 127, "移臂复测后再放置" if n else "原控制器", 23, accent, True)
        say(
            x + 640,
            127,
            "原生成功"
            if n and i >= 287
            else ("已停止" if not n and i >= 171 else "执行中"),
            18,
            (ROSE if not n and i >= 171 else MINT if n and i >= 287 else DIM),
            right=True,
        )
        canvas.paste(im, (x, top))
        # A fixed crop is a detail view for the reader, never another model input.
        box = (231, 157, 325, 239)
        zoom = im.crop(box).resize((160, 140), Image.Resampling.LANCZOS)
        canvas.paste(zoom, (x, 655))
        draw.rectangle(
            (x + box[0], top + box[1], x + box[2], top + box[3]),
            outline=accent,
            width=2,
        )
        title, detail = state(i, n)
        say(x + 185, 675, "支撑面局部放大", 16, DIM)
        say(x + 185, 718, title, 24, ROSE if not n and i >= 171 else accent, True)
        say(x + 185, 763, detail, 18, FG)
    draw.rectangle((28, 813, 1332, 817), fill="#233244")
    draw.rectangle((28, 813, 28 + round(1304 * i / 287), 817), fill=MINT)
    return canvas


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for key in ("local-root", "bench", "out"):
        ap.add_argument("--" + key, type=Path, required=True)
    a = ap.parse_args()
    cv2.setNumThreads(1)
    sides = [read(a.local_root, a.bench, t) for t in TAGS]
    checks(*[x[1] for x in sides])
    a.out.mkdir(exist_ok=False)
    path = a.out / "occlusion.mp4"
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
        for i in range(len(sides[1][0])):
            raw = render(sides, i).tobytes()
            for _ in range(1 + STILLS.get(i, 0)):
                enc.stdin.write(raw)
        enc.stdin.close()
        if enc.wait():
            raise RuntimeError("Video encoding failed")
    data = dict(
        sides=[x[1] for x in sides],
        fps=FPS,
        holds=STILLS,
        frames=len(sides[1][0]) + sum(STILLS.values()),
        sha256=sha256(path.read_bytes()).hexdigest(),
    )
    (a.out / "occlusion.json").write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    )


if __name__ == "__main__":
    main()
