"""Replay two decisions at a common physics clock. The observer never feeds the actor."""

import argparse
from functools import lru_cache
from hashlib import sha256
import json
import lzma
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from rua_runs import store
from verify_rua_transfer import digest, fingerprint, read

HERE = Path(__file__).resolve().parents[1] / "docs/agent-rua/unified/desk/incline"
ARMS = ("near", "slope")
SIZE = 616
W, H = SIZE * 2 + 48, 832
BEG = 10
CAPTION = {
    "settle": "初态",
    "select": "模型选择",
    "approach": "接近",
    "descend": "对准",
    "close": "闭合夹爪",
    "lift": "提起",
    "carry": "移至目标",
    "rotate": "转动瓶身",
    "lower": "落下",
    "open": "松开",
    "withdraw": "撤回",
    "restore": "恢复姿态",
    "clear": "归位",
    "check": "复核落点",
}
FG = "#f1f6fb"
DIM = "#b5c5d7"
BAD = "#ffbf8e"
OK = "#7ae2bd"


def load(key, index):
    report = read(HERE / (key + ".json"))
    path = HERE / (key + ".jsonl.xz")
    if fingerprint(path) != report["archive"] or report["manifest"][
        "protocol"
    ] != digest(read(HERE / "protocol.json")):
        raise ValueError("Archive or protocol changed")
    with lzma.open(path) as stream:
        row = next(json.loads(q) for i, q in enumerate(stream) if i == index)
    identity = report["manifest"]["inputs"][index]
    scores = report["rows"][index]
    if (
        identity["language"] != "put the wine bottle on the rack"
        or not scores["near"]["false_confirmation"]
        or not scores["slope"]["strict"]
    ):
        raise ValueError("Expected a known rack contrast for these captions")
    for a, b in zip(ARMS, ("place E A", "place E J"), strict=True):
        if (
            scores[a]["responses"] != [b]
            or row[a]["public"]["requests"][0]["reply"]["text"] != b
        ):
            raise ValueError("Unexpected action or labeling")
    return identity, {k: row[k] for k in ARMS}


def record(identity, trial, folder):
    import mujoco
    import numpy as np
    import run_rua_incline as run

    run.grid.cv2.setNumThreads(1)
    rows, judge = trial["controls"], trial["judge"]
    n = len(rows) - BEG + 1
    images = np.memmap(
        folder / "rgb", mode="w+", dtype=np.uint8, shape=(n, SIZE, SIZE, 3)
    )
    with run.grid.trial(folder, identity) as e:
        e.capture("survey")
        sim = e._env.sim
        cam = sim._render_context_offscreen.cam
        cam.type = mujoco.mjtCamera.mjCAMERA_FREE
        cam.fixedcamid = -1
        cam.lookat[:] = [-0.20, -0.050, 1.12]
        cam.distance = 0.96
        cam.elevation = -28
        cam.azimuth = 284
        for i in range(BEG, len(rows) + 1):
            item = rows[i - 1]
            if i > BEG:
                e.advance(item["action"], item["phase"])
            if e.trace[-1] != item or e.privileged[-1] != judge[i]:
                raise ValueError("Physical replay diverged")
            images[i - BEG] = sim.render(width=SIZE, height=SIZE, camera_name=None)[
                ::-1
            ]
        if e.trace != rows or e.privileged != judge:
            raise ValueError("Physical trace changed")
    return images


@lru_cache(None)
def font(n, bold):
    from PIL import ImageFont

    suffix = "Medium" if bold else "Regular"
    return ImageFont.truetype(
        "/usr/share/fonts/opentype/noto/NotoSansCJK-" + suffix + ".ttc", n, index=2
    )


def canvas(frames, trial, step, total, key):
    from PIL import Image, ImageDraw

    board = Image.new("RGB", (W, H), "#0e1927")
    pen = ImageDraw.Draw(board)

    def mark(x, y, s, n=22, fill=FG, right=False, bold=False):
        face = font(n, bold)
        pen.text((x, y), s, font=face, fill=fill, anchor="rm" if right else "lm")
        return pen.textlength(s, font=face)

    mark(23, 35, "把酒瓶放到酒架上", 32, bold=True)
    model = {"cpu4": "Qwen3-VL-4B", "gpu27": "Qwen3.8-27B", "cpu27": "Qwen3.8-27B"}[
        key.split("-")[0]
    ]
    mark(
        W - 23,
        36,
        "LIBERO-Goal     /     " + model + "     /     20 Hz 仿真回放",
        20,
        DIM,
        True,
    )
    for j, arm in enumerate(ARMS):
        x = 16 + (SIZE + 16) * j
        color = OK if j else BAD
        title = ("仅调整高处落点", "增加斜面选项")[j]
        mark(x + 5, 89, title, 24, FG, False, True)
        r = trial[arm]
        end = len(r["controls"])
        t = min(end, step)
        text = r["public"]["requests"][0]["reply"]["text"]
        if t >= 15:
            mark(
                x + SIZE - 6,
                90,
                text + "   ·   " + ("柜顶", "斜架")[j],
                22,
                color,
                True,
                True,
            )
        else:
            mark(x + SIZE - 6, 90, "等待选择", 22, DIM, True)
        board.paste(Image.fromarray(frames[arm][t - BEG]), (x, 119))
        current = CAPTION[r["controls"][t - 1]["phase"]]
        if t >= end:
            current = "动作结束" if step == end else "末帧停留"
        mark(x + 4, H - 64, current, 22, FG, False, True)
        passed = r["judge"][t]["native"]
        if t == end:
            message = "确认放置，任务通过" if passed else "确认放置，任务未通过"
        else:
            message = "当前达标" if passed else "当前未达标"
        mark(
            x + SIZE - 5,
            H - 64,
            message,
            22,
            OK if passed else (BAD if t == end else DIM),
            True,
        )
        mark(x + 4, H - 25, f"第 {t} / {end} 步", 17, DIM)
        pen.rounded_rectangle(
            (x + 155, H - 27, x + SIZE - 6, H - 22), 3, fill="#35465c"
        )
        span = SIZE - 161
        stop = round(span * (t - BEG) / (total - BEG))
        if stop:
            pen.rounded_rectangle(
                (x + 155, H - 27, x + 155 + stop, H - 22), 3, fill=color
            )
    return board


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--key", default="cpu4-pilot")
    ap.add_argument("--index", type=int, default=1)
    ap.add_argument("--out", type=Path, default=HERE / "example")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    identity, rows = load(a.key, a.index)
    lengths = {k: len(r["controls"]) for k, r in rows.items()}
    total = max(lengths.values())
    file = a.out / "rack.mp4"
    stamps = a.out / "frames.json"
    expected = dict(
        key=a.key,
        index=a.index,
        identity=identity,
        source=digest(rows),
        steps=lengths,
        starts_at=BEG,
        frames=total - BEG + 1,
        fps=20,
        size=[W, H],
        renderer=fingerprint(Path(__file__)),
    )
    if a.check:
        meta = read(stamps)
        if (
            not all(meta[k] == v for k, v in expected.items())
            or fingerprint(file) != meta["video_sha256"]
        ):
            raise ValueError("Changed trace, file or manifest")
        probe = subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-count_frames",
                "-show_entries",
                "stream=nb_read_frames,avg_frame_rate,width,height",
                "-of",
                "json",
                str(file),
            ]
        )
        info = json.loads(probe)["streams"][0]
        if [
            int(info["nb_read_frames"]),
            info["avg_frame_rate"],
            info["width"],
            info["height"],
        ] != [total - BEG + 1, "20/1", W, H]:
            raise ValueError("Unexpected video duration or dimensions")
        print(info)
        return
    a.out.mkdir(exist_ok=False, parents=True)
    with TemporaryDirectory() as directory:
        frames = {}
        for k, row in rows.items():
            path = Path(directory) / k
            path.mkdir()
            frames[k] = record(identity, row, path)
        if not (frames["slope"][0] == frames["near"][0]).all():
            raise ValueError("Mismatched observer views")
        marks = {}
        cmd = [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-n",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{W}x{H}",
            "-r",
            "20",
            "-i",
            "-",
            "-an",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-crf",
            "18",
            "-threads",
            "2",
            "-movflags",
            "+faststart",
            str(file),
        ]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE) as stream:
            for tick in range(BEG, total + 1):
                pixels = canvas(frames, rows, tick, total, a.key).tobytes()
                stream.stdin.write(pixels)
                if tick in [BEG, 15, *lengths.values()] or tick % 50 == 0:
                    marks[str(tick)] = sha256(pixels).hexdigest()
            stream.stdin.close()
            if stream.wait():
                raise RuntimeError("Encoding failed")
        store(stamps, dict(expected, pixels=marks, video_sha256=fingerprint(file)))


if __name__ == "__main__":
    main()
