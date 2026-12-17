"""Render two live simulator cameras on the exact controls of a saved continuation."""

import argparse
from collections import Counter
import json
import lzma
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from rua_runs import store
import verify_rua_revisit as audit
from verify_rua_transfer import digest, fingerprint, read

if not __debug__:
    raise RuntimeError("Assertions required")

SIZE = 448
HEADER = 90
FOOTER = 68
WIDTH, HEIGHT = 2 * SIZE, HEADER + SIZE + FOOTER
FONT = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"


def example(group, index, source, inspection, report, raw):
    policy = group.split("-", 1)[1]
    with lzma.open(inspection / audit.eyes.ARCHIVE, "rt", encoding="utf8") as f:
        _, review, replies = next(
            item for item in map(json.loads, f) if item[0] == group
        )
    if raw:
        d = raw / group
        meta = read(d / "manifest.json")
        folder = d / f"{meta['indices'].index(index):03}"
        data = [read(folder / f"{k}.json") for k in ("public", "trace", "judge")]
    else:
        with lzma.open(report / audit.base.ARCHIVE, "rt", encoding="utf8") as f:
            _, meta, _, records = next(q for q in map(json.loads, f) if q[0] == group)
        data = records[meta["indices"].index(index)]
    assert meta["responses"] == digest([review, replies])
    name, actor, records, rows = next(audit.eyes.get_actor(source, {policy}))
    assert name == policy and digest(actor) == meta["actor"]
    flags = audit.flags(rows, review, replies)
    assert list(flags) == meta["indices"]
    original = records[index]
    assert (
        data[1]["controls"][: len(original[1]["controls"])] == original[1]["controls"]
    )
    assert (
        data[2]["native_trace"][: len(original[2]["native_trace"])]
        == original[2]["native_trace"]
    )
    assert data[2]["identity"] == original[2]["identity"] == actor["tasks"][index]
    return data, flags[index], len(original[1]["controls"])


def draw_bands(words, total, prior, votes):
    from PIL import Image, ImageDraw, ImageFont

    dark = "#101e2e"
    ink = "#eff8ff"
    dim = "#a8bfd7"
    title, regular, micro = [ImageFont.truetype(FONT, n, index=2) for n in (24, 19, 16)]
    top = Image.new("RGB", (WIDTH, HEADER), dark)
    pen = ImageDraw.Draw(top)
    pen.text((20, 9), words, font=title, fill=ink)
    if pen.textlength(words, font=title) > WIDTH - 40:
        raise ValueError("Instruction too long for display")
    for x, label in ((20, "正面相机"), (SIZE + 20, "右侧相机")):
        pen.text((x, 55), label, font=micro, fill=dim)
    pen.text(
        (WIDTH - 20, 55),
        "LIBERO  /  27B    ·    双视角仿真回放",
        font=micro,
        anchor="rt",
        fill=dim,
    )

    def lower(step, phase, success):
        if step <= prior:
            label = "第一次执行"
            hue = "#aacbf8"
        elif phase == "review":
            label = "复核第一次放置    " + "  /  ".join(votes)
            hue = "#fdd59b"
        elif phase == "infer":
            label = "重看现场，选择下一步"
            hue = "#fdd59b"
        elif phase == "confirm":
            label = "检查最终位置"
            hue = "#80e2ca"
        else:
            label = "再次执行"
            hue = "#80e2ca"
        bottom = Image.new("RGB", (WIDTH, FOOTER), dark)
        g = ImageDraw.Draw(bottom)
        g.text((20, 11), label, fill=hue, font=regular)
        g.text(
            (WIDTH - 20, 14),
            f"第 {step} / {total} 步    ·    当前原生判分  "
            + ("通过" if success else "未通过"),
            font=regular,
            fill=ink,
            anchor="rt",
        )
        y = FOOTER - 15
        g.rectangle((20, y, WIDTH - 20, y + 3), fill="#324b65")

        def x(s):
            return 20 + round((WIDTH - 40) * (s - 10) / (total - 10))

        g.rectangle((20, y, x(step), y + 3), fill=hue)
        g.rectangle((x(prior) - 1, y - 3, x(prior) + 1, y + 6), fill="#ffffff")
        return bottom.tobytes()

    return top.tobytes(), lower


def record(data, pair, prior, destination):
    import numpy as np
    from rua_unified import evaluate as grid
    from rig import render
    from sensing import support

    grid.cv2.setNumThreads(1)
    public, trace, judge = data
    identity = judge["identity"]
    rows, states = trace["controls"], judge["native_trace"]
    votes = [r["decision"] for r in pair]
    title, footer = draw_bands(identity["language"], len(rows), prior, votes)
    stamps = {}
    with TemporaryDirectory() as temp, grid.trial(Path(temp), identity) as arm:
        plane = support(arm.capture("survey").points())
        with subprocess.Popen(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-nostdin",
                "-n",
                "-f",
                "rawvideo",
                "-pixel_format",
                "rgb24",
                "-video_size",
                f"{WIDTH}x{HEIGHT}",
                "-framerate",
                "20",
                "-i",
                "-",
                "-an",
                "-c:v",
                "libx264",
                "-threads",
                "2",
                "-crf",
                "19",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(destination),
            ],
            stdin=subprocess.PIPE,
        ) as proc:
            for step in range(10, len(rows) + 1):
                row = rows[step - 1]
                if step > 10:
                    arm.advance(row["action"], row["phase"])
                assert arm.trace[-1] == row and arm.privileged[-1] == states[step]
                front = arm.capture("survey")
                side = render(arm._env.sim, "right", step, plane, size=SIZE)
                if step in (10, prior, prior + public["delay"], len(rows)):
                    stamps[step] = [front.fingerprint, side.fingerprint]
                proc.stdin.write(title)
                proc.stdin.write(np.hstack([front.rgb, side.rgb]).tobytes())
                proc.stdin.write(footer(step, row["phase"], states[step]["native"]))
            proc.stdin.close()
            if proc.wait():
                raise RuntimeError("Encoding failed")
        assert arm.trace == rows and arm.privileged == states
    return dict(
        original_steps=prior,
        total_steps=len(rows),
        starts_at=10,
        cameras=stamps,
        votes=votes,
        source=digest(data),
        phases=Counter(r["phase"] for r in rows),
        fps=20,
        frames=len(rows) - 9,
        video_sha256=fingerprint(destination),
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=audit.REPORT)
    ap.add_argument("--source", type=Path, default=audit.base.REPORT)
    ap.add_argument("--inspection", type=Path, default=audit.eyes.REPORT)
    ap.add_argument("--batch", choices=["27b-27b-mixed-00"], default="27b-27b-mixed-00")
    ap.add_argument("--index", type=int, default=44)
    ap.add_argument("--raw", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    case = example(a.batch, a.index, a.source, a.inspection, a.report, a.raw)
    if a.check:
        folder = a.out or a.report / "example"
        info = read(folder / "frames.json")
        data, pair, prior = case
        controls = data[1]["controls"]
        assert info["batch"] == a.batch and info["index"] == a.index
        assert info["source"] == digest(data) and info["original_steps"] == prior
        assert info["votes"] == [r["decision"] for r in pair]
        assert info["phases"] == Counter(r["phase"] for r in controls)
        assert info["starts_at"] == 10 and info["total_steps"] == len(controls)
        assert info["fps"] == 20 and info["frames"] == len(controls) - 9
        assert set(map(int, info["cameras"])) == {
            10,
            prior,
            len(controls),
            prior + data[0]["delay"],
        }
        assert info["video_sha256"] == fingerprint(folder / "recovery.mp4")
        print("Verified recovery trajectory, episode, metadata and encoded video.")
        raise SystemExit(0)
    if not a.out:
        ap.error("Provide a new output directory")
    a.out.mkdir(parents=True)
    info = record(*case, a.out / "recovery.mp4")
    store(a.out / "frames.json", dict(batch=a.batch, index=a.index, **info))
    print(info["frames"], info["video_sha256"])
