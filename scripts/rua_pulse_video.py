"""Show the first complete repeated-button trial with recorded sensor evidence."""

from rua_contact_video import arguments, cameras, evidence, encode, Panel
from rua_dojo_video import GOLD, MINT, FG, DIM, BG
from verify_rua_tap import check_trace


def main():
    a = arguments()
    raw, rows, movies, m = evidence(a.local_root, a.bench, "pulse-start-27b", 0)
    assert m["task"] == "press_by_number" and m["adapter"] == "AgentPulse"
    assert m["seed"] == 0 and m["native"]["success"] and m["native"]["score"] == 1
    result = check_trace(rows, pulse=True)
    assert (
        result["program"] == "A1 C1 B9 C1"
        and result["scope"] == "Y"
        and result["status"] == "environment_end"
    )
    assert result["loaded"] == result["seen_releases"] == result["released"] == 12
    events = [e for r in rows for e in r["events"]]
    groups = [e for e in events if e["event"] == "bind"]
    low = [e for e in events if e["event"] == "bottom"]
    high = [e for e in events if e["event"] == "released"]
    assert [e["side"] for e in groups] == ["left", "right", "left", "right"]
    assert [e["key"] for e in high] == list("AC" + "B" * 9 + "C")
    assert m["steps"] == 368
    m.update(result=result, bindings=groups, lowest=low, release=high)
    images = cameras(raw, rows, movies, m)
    holds = {
        0: 38,
        low[0]["tick"]: 19,
        high[0]["tick"]: 25,
        groups[2]["tick"]: 29,
        high[-2]["tick"]: 26,
        high[-1]["tick"]: 32,
        m["steps"]: 47,
    }
    names = ["左红", "蓝确认", "中红", "蓝确认"]
    counts = [1, 1, 9, 1]
    cues = [
        (
            "读卡与选键   /   先处理左边的 1",
            "27B 看图给出四组动作。先按左红 1 次，再按蓝键确认。上边缘变化只作局部证据。",
        ),
        (
            "第一次确认   /   换右手按蓝键",
            "核对一次下压和抬手，再让出视野。后续动作仍要看各个按键的即时反馈。",
        ),
        (
            "连续点按   /   中间红键 9 次",
            "每次先减速下压，再抬手检查边缘。只有观察到阻力和释放迹象，才允许开始下一次。",
        ),
        (
            "第二次确认   /   再按一次蓝键",
            "前 11 次都已观察到抬手。最后一次确认也要单独检查。",
        ),
        (
            "按键序列已执行   /   双臂回位",
            "原生得分在回合结束时读取。12 次局部检查均有反馈，动作顺序与右侧计划一致。",
        ),
    ]

    def render(t):
        current = max(i for i, e in enumerate(groups) if e["tick"] <= t)
        completed = sum(e["tick"] <= t for e in high)
        now = sum(e["tick"] <= t for e in low)
        side = groups[current]["side"]
        cue = 4 if completed == 12 else current
        title, detail = cues[cue]
        if t == 0:
            detail = f"模型给出 A1 C1 B9 C1。提案和指令复核共 {result['model_ms'] / 1000:.2f} 秒，回放直接从执行开始。"
        if now > completed:
            z = 1000 * low[now - 1]["path"][-1][1]
            title = f"第 {now} 次下压   /   指尖距桌面约 {z:.1f} 毫米"
            detail = (
                "根据连续两步的运动和指令差判断受阻，停止加压。抬手后还要核对可见边缘。"
            )
        elif t in (high[0]["tick"], high[-2]["tick"], high[-1]["tick"]):
            bottom = low[completed - 1]["rim"]
            h = high[completed - 1]["rim"]
            title = f"第 {completed} 次释放   /   再次看见上边缘"
            detail = f"边缘上移 {bottom['edges'][2] - h['edges'][2]} 像素，可见像素数从 {bottom['pixels']} 增至 {h['pixels']}。按键是否触发由环境判定。"
        p = Panel(
            images,
            m,
            t,
            side,
            (96, 96, 544, 392),
            "读卡按键   /   每次按下都要确认释放",
            title,
            detail,
            focus=t in holds,
        )
        for label, cap in events[0]["items"].items():
            x = 36 + 2 * (cap["centre"][0] - 96)
            y = 124 + 2 * (cap["box"][1] + cap["box"][3] - 96) + 36
            col = GOLD if groups[current]["key"] == label and completed < 12 else FG
            p.draw.rounded_rectangle(
                (x - 19, y - 19, x + 19, y + 19),
                radius=6,
                fill=BG,
                outline=col,
                width=2,
            )
            p.text(x - 8, y - 17, label, 22, col, bold=True)
        p.text(980, 493, "模型给出的按键顺序", 20, DIM)
        p.text(
            1380, 493, f"已释放   {completed:02} / 12", 20, MINT, bold=True, right=True
        )
        before = 0
        for i, (label, n, g) in enumerate(zip(names, counts, groups, strict=True)):
            y = 537 + 42 * i
            k = min(n, max(0, completed - before))
            col = MINT if k == n else GOLD if i == current else DIM
            p.text(980, y, f"{g['key']}{n}    {label}", 21, col, bold=i == current)
            for j in range(n):
                x = 1136 + 20 * j
                p.draw.rounded_rectangle(
                    (x, y + 10, x + 13, y + 23),
                    radius=3,
                    fill=MINT if j < k else GOLD if before + j < now else "#395068",
                )
            p.text(1380, y, f"{k} / {n}", 21, col, right=True)
            before += n
        return p.pic

    encode(a.out, "count", render, holds, m)


if __name__ == "__main__":
    main()
