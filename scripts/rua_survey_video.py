"""Show the wrist-camera baseline and the early native stop of the shovel pickup."""

from rua_contact_video import Panel, arguments, cameras, encode, evidence
from rua_dojo_video import MINT, DIM, FG, GOLD
from verify_rua_survey import check_trace


def main():
    a = arguments()
    raw, rows, movies, m = evidence(a.local_root, a.bench, "survey-hold-27b", 1)
    assert (m["task"], m["adapter"], m["seed"], m["layout"]) == (
        "general_pickup",
        "AgentSurvey",
        0,
        1,
    )
    assert m["native"]["success"] and m["steps"] == 80
    result = check_trace(rows)
    assert result["detail"]["proposal"] == "J" and result["selection"] == "H"
    notes = [e for row in rows for e in row["events"]]

    def one(kind):
        (event,) = [e for e in notes if e["event"] == kind]
        return event

    start = one("regions")
    stereo = one("stereo")
    grasp = one("pinch")
    assert start["tick"] == 28 and len(start["surfaces"]) == 11
    assert [
        e["tick"]
        for e in notes
        if e["event"] == "arrive" and e["phase"] in ("scan_left", "scan_right")
    ] == [44, 50]
    assert stereo["tick"] == grasp["tick"] == 50
    assert (
        one("baseline")["tag"] == "J"
        and one("baseline")["side"] == grasp["side"] == "right"
    )
    assert (
        grasp["candidates"] == 4
        and not result["claim"]
        and result["detail"]["lifts"] == 0
    )
    assert rows[-1]["phase"] == "lift" and round(result["elapsed_ms"] / 1000, 1) == 19.2
    m.update(result=result, regions=start, stereo=stereo, pinch=grasp)
    views = cameras(raw, rows, movies, m, matched=True)
    holds = {0: 39, 28: 58, 44: 37, 50: 53, 59: 26, 69: 24, 74: 17, 80: 65}
    chapters = [
        (
            0,
            "从桌面上找到指定物体",
            "要求把浅紫色塑料铲举高 10 厘米。模型先选择抓起并保持，双臂让出视野。",
        ),
        (
            28,
            "11 个候选区域，模型选择 J",
            "先从头部图像选物，右臂随后移动到两个不同位置观察。",
        ),
        (44, "记录第一幅近景和对应的关节角", "右腕相机将横向移动，换个位置再看一次。"),
        (
            50,
            "由两张腕部图像估计深度",
            "从 4 个可行候选中选择夹点。表中宽度仅指局部夹持位置。",
        ),
        (59, "保持选定的抓取方向，缓慢下降", "夹爪在近距离图像中会挡住物体的一部分。"),
        (69, "夹爪闭合", "观察指尖与铲子的相对位置。闭合本身不能证明已经抓牢。"),
        (74, "开始抬升", "本局在抬升途中收到环境结束信号。"),
        (
            80,
            "目标举升达到原生要求",
            "环境结束时尚未做额外的稳定保持检查。策略记录经过约 19.2 秒。",
        ),
    ]

    def render(t):
        _, title, minor = next(q for q in chapters[::-1] if t >= q[0])
        panel = Panel(
            views,
            m,
            t,
            "right",
            (95, 62, 543, 358),
            "通用拾取    /    双视点测量",
            title,
            minor,
            focus=t in holds,
        )
        if t == 28:
            box = start["surfaces"]["J"]["box"]
            panel.box(box, GOLD)
            panel.text(
                36 + 2 * (box[0] - 95),
                124 + 2 * (box[1] - 62) - 46,
                "J",
                27,
                GOLD,
                bold=True,
            )
        panel.text(980, 493, "选择与测量", 20, DIM)
        for i, (tick, name, val) in enumerate(
            [
                (28, "模型选择", "J  /  11 个候选"),
                (44, "右腕观测", "两幅" if t >= 50 else "一幅"),
                (50, "实测视点间距", f"{stereo['gap_mm']:.1f} mm"),
                (50, "局部夹持宽度", f"{grasp['piece']['width'] * 1000:.1f} mm"),
            ]
        ):
            color = MINT if t == tick else FG if t >= tick else DIM
            panel.text(980, 534 + 42 * i, name, 21, color)
            panel.text(
                1380, 534 + 42 * i, val if t >= tick else "—", 21, color, right=True
            )
        return panel.pic

    encode(a.out, "shovel", render, holds, m)


if __name__ == "__main__":
    main()
