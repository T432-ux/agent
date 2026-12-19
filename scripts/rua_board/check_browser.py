"""Optional end-to-end checks. A fresh loopback server, MuJoCo, local browser, no model."""

from __future__ import annotations

import argparse
import threading
import time
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from serve import Board, Handler


@contextmanager
def test_server():
    board = Board()
    if not board.practice:
        raise RuntimeError(board.notice)
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.board = board
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/"
        finally:
            server.shutdown()
            thread.join()
            board.close()


def run(p, base, out, all_pairs=False):
    failures = []
    p.set_default_timeout(20000)
    p.on("pageerror", lambda error: failures.append(str(error)))
    p.on(
        "response",
        lambda r: (
            failures.append((r.status, r.url))
            if r.status >= 400 and not r.url.endswith("/invoke")
            else None
        ),
    )
    p.on(
        "request",
        lambda req: (
            failures.append(req.url)
            if req.url.startswith("http") and not req.url.startswith(base)
            else None
        ),
    )
    p.on(
        "console",
        lambda m: (
            failures.append(m.text[:250])
            if "Content Security Policy" in m.text
            else None
        ),
    )

    def shot(name):
        if out:
            out.mkdir(parents=True, exist_ok=True)
            p.wait_for_timeout(350)
            p.screenshot(path=out / (name + ".png"))

    def fits():
        assert p.evaluate("document.documentElement.scrollWidth<=innerWidth+1"), p.url

    def until(expression):
        # Keep production CSP active. Playwright's wait_for_function builds
        # a dynamic eval which is intentionally forbidden on this page.
        end = time.monotonic() + 15
        while not p.evaluate(expression):
            assert time.monotonic() < end, expression
            p.wait_for_timeout(80)

    def size(w, h):
        p.set_viewport_size({"width": w, "height": h})
        p.wait_for_timeout(180)
        fits()

    def code(pane, s):
        edit = pane.locator(".editor textarea")
        edit.fill(s)
        expect(pane.locator(".run")).to_be_enabled(timeout=24000)
        edit.press("Control+Enter")

    loc = p.locator
    p.goto(base)
    p.wait_for_selector("#choices .choice")
    expect(loc("#categories button")).to_have_count(5)
    until(
        "Array.from(document.querySelectorAll('.highlight video')).every(v=>v.readyState>=2)"
    )
    fits()
    expect(loc("#sheet-text .brief")).to_contain_text("15 分")
    shot("lobby")
    for g, n in zip(
        ["Memory", "Precision", "Long-Horizon", "Open", "Generalization"],
        [6, 8, 8, 8, 12],
        strict=True,
    ):
        p.click(f'[data-group="{g}"]')
        expect(loc("#choices .choice")).to_have_count(n)
        for choice in loc("#choices .choice").all():
            choice.click()
            expect(loc(".brief")).to_contain_text("100 分")
            expect(loc(".brief [lang=en]")).to_contain_text("Scoring")
    p.click('[data-job="stack_blocks"]')
    p.click("#rnd")
    p.click(".brief summary")
    expect(loc(".brief [lang=en]")).to_be_visible()
    p.click("#guide")
    p.click("#connect")
    expect(loc("dialog")).to_contain_text("SkyRUA")
    p.keyboard.press("Escape")
    p.click("#prompt")
    expect(loc("dialog")).to_contain_text("to_world")
    p.keyboard.press("Escape")
    p.click("#lang")
    expect(loc("h1")).to_contain_text("Task lobby")
    size(390, 844)
    p.click("#lang")
    shot("mobile")
    size(1440, 900)
    p.click("#local")
    expect(loc("#choices .choice")).to_have_count(6)
    p.click('[data-job="orange_purple"]')
    p.click("#begin")
    pane = loc(".workstation").first
    edit = pane.locator(".editor textarea")
    expect(pane.locator(".run")).to_be_enabled(timeout=30000)
    until(
        "Array.from(document.querySelectorAll('.camera img')).every(i=>i.naturalWidth===480)"
    )
    shot("practice")
    size(1280, 720)
    shot("compact")
    assert pane.locator(".run").bounding_box()["y"] < 680
    size(390, 844)
    shot("mobile-table")
    size(1440, 900)
    pane.locator(".mini").first.click()
    expect(pane.locator(".main-cam .cam-tag")).to_have_text("front")
    p.click('[data-cam="overhead"]')
    p.click('.snippets button:text-is("to_world")')
    p.click(".zoom")
    until("document.querySelector('#enlarge').naturalWidth > 0")
    box = loc("#enlarge").bounding_box()
    p.click("#enlarge", position={"x": 0.25 * box["width"], "y": 0.75 * box["height"]})
    assert any(
        f"({u}, {v})" in edit.input_value() for u in (119, 120) for v in (269, 270)
    ), edit.input_value()
    p.click(".clear")
    p.click(".main-cam img")
    assert "'overhead'" in edit.input_value()
    code(
        pane,
        "robot.look('all', grid=True, marks=[(140,120)])\n"
        "p = robot.to_world('overhead',(140,120))\nprint(robot.to_pixel(p.xyz, 'overhead'))",
    )
    expect(loc(".output").first).to_contain_text("(140, 120)")
    expect(loc(".cell-photos button")).to_have_count(3)
    loc(".cell-photos button").first.click()
    expect(loc(".result-image")).to_be_visible()
    p.keyboard.press("Escape")
    code(pane, "print(p.xyz)\nim=robot.image()\nprint(im.shape)\nprint(robot.task)")
    expect(loc(".output").first).to_contain_text("(360, 480, 3)")
    loc("[data-edit]").first.click()
    assert "print(p.xyz)" in edit.input_value()
    code(pane, "print(robot.goto((500, 0, 0), grip='open', dry_run=True))")
    expect(loc(".error-text").first).to_contain_text("工作空间")
    expect(loc(".meter")).to_contain_text("0 / 520")
    code(pane, "print(6*7)")
    expect(loc(".output").first).to_have_text("42")
    p.click('[data-mode="agent"]')
    expect(loc(".model-note")).to_contain_text("未加载")
    p.click('[data-mode="manual"]')
    p.click(".fine")
    p.click('[data-key="x+"]')
    expect(loc(".position")).not_to_have_text("0 / -212 / 155")
    expect(loc(".phase")).to_have_text("就绪")
    p.click('[data-mode="python"]')
    code(pane, "robot.home()\nrobot.look('wrist')\nprint(robot.regions().keys())")
    expect(loc(".output").first).to_contain_text("dict_keys")
    shot("console")
    code(pane, "print(robot.place('orange', 'purple'))")
    expect(loc(".verdict")).to_contain_text("100 / 100", timeout=24000)
    shot("verdict")
    p.click("#stay")
    with p.expect_download() as download:
        p.click(".export")
    import json

    trace = json.loads(download.value.path().read_bytes())
    assert len(trace["motion"]) == trace["verdict"]["steps"]
    assert {"sent", "measured", "proposed"} <= trace["motion"][0].keys()
    p.click(".finish")
    p.click("#next")
    expect(loc(".session-title small")).to_contain_text("L1")
    p.click("#toggle-dual")
    p.select_option("#pick-task", "green_yellow")
    p.click("#new-table")
    expect(loc(".workstation")).to_have_count(2)
    left, right = loc(".workstation").all()
    for pane in (left, right):
        expect(pane.locator(".run")).to_be_enabled(timeout=24000)
    size(1280, 720)
    shot("two-compact")
    for side in (left, right):
        box = side.locator(".run").bounding_box()
        assert box["y"] + box["height"] <= 720, box
    size(1536, 960)
    code(left, "x=13\nprint(x)")
    code(right, "x=25\nprint(x)")
    expect(left.locator(".output").first).to_have_text("13")
    expect(right.locator(".output").first).to_have_text("25")
    shot("two")
    code(left, "while True:\n    pass")
    code(right, "robot.wait(42)\nprint(x+2)")
    expect(left.locator(".phase")).to_have_text("运行中")
    left.locator(".editor textarea").focus()
    p.keyboard.press("Escape")
    expect(left.locator(".phase")).to_have_text("已停止")
    expect(right.locator(".output").first).to_have_text("27", timeout=15000)
    for pane in (left, right):
        code(pane, "robot.wait(220)")
    expect(right.locator(".phase")).to_have_text("等待")
    p.click("#stop-all")
    for pane in (left, right):
        expect(pane.locator(".phase")).to_have_text("已停止")
    print(
        "PASS · lobby, camera, projection, browser Python, manual, physics, verdict, dual isolation and stop",
        flush=True,
    )
    p.click('a[href="#replay"]')
    p.wait_for_selector("#phases [data-step='73']")
    p.click("#play")
    until("Number(document.querySelector('#scrub').value)>4")
    p.click("#play")
    p.click("#phases [data-step='73']")
    expect(loc("#now-phase")).to_have_text("保持")
    until(
        "Array.from(document.querySelectorAll('.film-grid video')).every(v=>!v.seeking && Math.abs(v.currentTime*25-73)<1)"
    )
    size(1440, 900)
    shot("replay")
    p.click('[data-view="1"]')
    expect(loc(".feature .cam-tag")).to_have_text("left_wrist")
    p.click("#later")
    expect(loc("#frame")).to_contain_text("74 /")
    p.click('[data-plot="actions"]')
    expect(loc(".joint-table tbody tr")).to_have_count(6)
    p.click("#jump-update")
    expect(loc("#frame")).to_contain_text("72 /")
    expect(loc("#admission")).to_contain_text("提议未提交")
    p.click("#choose")
    p.fill('[data-filter="q"]', "clarified-held-27b.24")
    expect(loc(".archive-item")).to_have_count(1)
    p.click(".archive-item")
    expect(loc(".reason")).to_contain_text("Unstable")
    p.wait_for_selector("#phases button")
    size(390, 844)
    shot("mobile-replay")
    p.click("#pair-browse")
    expect(loc(".pair-dots a")).to_have_count(20)
    expect(loc(".pair-dots .gain")).to_have_count(8)
    expect(loc(".pair-agree")).to_have_text("两版回答逐字相同")
    expect(loc("#pair-step")).to_have_text("Δ 0")
    expect(loc(".pair-pos").first).to_have_text("72 / 77")
    expect(loc(".pair-pos").last).to_have_text("72 / 150")
    size(390, 844)
    shot("mobile-pairs")
    size(1440, 900)
    clips = "Array.from(document.querySelectorAll('.pair-picture video'))"
    until(
        clips
        + ".every(v=>!v.seeking && v.readyState>=2 && Math.abs(v.currentTime*25-72)<1)"
    )
    p.click("#pair-play")
    until("Number(document.querySelector('#pair-scrub').value)>14")
    p.click("#pair-play")
    expect(loc(".pair-live span").first).to_contain_text("结束")
    p.click("#pair-end")
    until(
        clips + ".every((v,i)=>!v.seeking && Math.abs(v.currentTime*25-[77,150][i])<1)"
    )
    expect(loc(".pair-pos").last).to_have_text("150 / 150")
    shot("pairs")
    p.click("#pair-zero")
    p.click("#pair-prev")
    expect(loc("#pair-step")).to_have_text("Δ -1")
    expect(loc(".pair-live span").first).to_contain_text("提议未提交")
    p.click("#pair-next")
    if loc('[data-pair-cam="left_wrist"]').count():
        p.click('[data-pair-cam="left_wrist"]')
        until(
            clips
            + ".every(v=>v.hidden || (v.src.endsWith('/left_wrist.mp4') && !v.seeking && Math.abs(v.currentTime*25-72)<1))"
        )
    with p.expect_download() as paired:
        p.click("#pair-json")
    assert (
        json.loads(paired.value.path().read_bytes())["pair"]["revised_choice"]
        == "return"
    )
    p.select_option("#match-pair", "2")
    expect(loc(".pair-agree")).to_have_text("缺少完整回答")
    expect(loc("#pair-step")).to_have_text("Δ 0")
    p.click('.pair-dots a[href="#replay/pair/6"]')
    expect(loc("#pair-explain")).to_contain_text("倾斜")
    p.click("#lang")
    expect(loc("#pair-explain")).to_contain_text("tilt")
    size(1280, 720)
    p.click("#lang")
    if all_pairs:
        # Check the displayed acquisition indices against the actual decoders.
        # On ended clips the browser may report duration (one past the last index).
        def aligned():
            until(
                clips
                + """.every(v => {
              const [frame,last]=v.parentNode.querySelector('.pair-pos').textContent.split(' / ').map(Number);
              return !v.seeking && !v.hidden && !v.error && v.readyState >= 2 &&
                Math.abs(v.duration*25-1-last)<0.0001 &&
                Math.min(last, Math.floor(v.currentTime*25+0.0001))===frame;
            })"""
            )

        for layout in range(20):
            p.select_option("#match-pair", str(layout))
            p.wait_for_selector(
                f'.pair-dots a[aria-current="true"][href="#replay/pair/{layout}"]'
            )
            expect(loc("#pair-step")).to_have_text("Δ 0")
            expect(loc("[data-pair-cam]")).to_have_count(3)
            aligned()
            p.click("#pair-prev")
            expect(loc(".pair-live span")).to_have_text(["提议未提交", "提议未提交"])
            aligned()
            for camera in ("left_wrist", "right_wrist"):
                p.click(f'[data-pair-cam="{camera}"]')
                aligned()
            p.click("#pair-end")
            aligned()
            expect(loc(".pair-live span")).to_have_text(["结束 · 停在末帧"] * 2)
            fits()
            if layout == 6:
                shot("pairs-compact")
        print("PASS · 20 pairs, 120 clips, relative frame stepping and final states")
    size(390, 844)
    p.click('a[href="#scores"]')
    expect(loc(".metrics")).to_contain_text("85.87")
    expect(loc("#task-rows tr")).to_have_count(42)
    size(390, 844)
    shot("mobile-scores")
    size(1440, 900)
    shot("comparison")
    p.click(".probe-link")
    expect(loc("#down-plot b")).to_have_text("16.58 mm")
    expect(loc("#probe-summary")).to_contain_text("200 ms")
    until("document.getElementById('probe-now').naturalWidth===3360")
    shot("probe")
    p.click("#step-next")
    expect(loc("#probe-time")).to_have_text("150 ms")
    p.click('[data-case="dim"]')
    expect(loc("#probe-summary")).to_contain_text("没有触发")
    p.select_option("#piece", "green")
    p.select_option("#yaw", "1")
    p.click('[data-case="mixed"]')
    expect(loc("#probe-now")).to_have_attribute("src", "/probe/green-1-mixed.jpg")
    size(390, 844)
    shot("mobile-probe")
    p.click('.probe-wrap a[href="#scores"]')
    size(1440, 900)
    p.click("#diagnosis")
    expect(loc(".reason-list details")).to_have_count(5)
    expect(loc("dialog")).to_contain_text("232 ms")
    loc(".reason-list summary").first.click()
    expect(loc(".reason-list details").first.locator("a")).to_have_count(8)
    shot("diagnosis")
    p.keyboard.press("Escape")
    p.click("#local-scores")
    with p.expect_download() as d:
        p.click('a[download="robodojo-sim-agent.csv"]')
    path = d.value.path()
    assert len(path.read_text(encoding="utf-8-sig").splitlines()) == 1701
    loc("#run-csv").set_input_files(
        {"name": "empty.csv", "mimeType": "text/csv", "buffer": path.read_bytes()}
    )
    expect(loc("#calculation")).to_contain_text("0 / 1700")
    p.keyboard.press("Escape")
    p.click('[data-model="1"]')
    expect(loc(".metrics")).to_contain_text("83.69%")
    p.click('[data-model="2"]')
    expect(loc(".metrics")).to_contain_text("HexaShell*")
    p.select_option("#dimension", "Precision")
    expect(loc("#task-rows tr")).to_have_count(8)
    p.click('[data-pin="stack_blocks_random"]')
    p.click('[href="#replay/restored-clutter-27b.7"]')
    expect(loc(".reason")).to_contain_text("abstained")
    assert not failures, failures
    print(
        "PASS · camera sync, matched playback, interventions, filters, three references, mobile layouts and deep links"
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--channel", help="E.g. msedge or chrome. Browser must support H.264."
    )
    cli.add_argument("--screens", type=Path)
    cli.add_argument(
        "--all-pairs",
        action="store_true",
        help="Also check all 120 matched videos (requires both full groups)",
    )
    args = cli.parse_args()
    with test_server() as url, sync_playwright() as tools:
        browser = tools.chromium.launch(channel=args.channel, headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        try:
            run(page, url, args.screens, args.all_pairs)
        except Exception:
            if args.screens:
                args.screens.mkdir(exist_ok=True, parents=True)
                page.screenshot(path=args.screens / "failure.png", full_page=True)
            raise
        finally:
            browser.close()
