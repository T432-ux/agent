"""Show all three pushes of the first development scene with native scoring."""

from math import degrees, hypot

from rua_contact_video import (
    arguments,
    cameras,
    evidence,
    encode,
    Panel,
)
from rua_dojo_video import GOLD, MINT, FG, DIM
from verify_rua_glide import check_trace


def main():
    a = arguments()
    raw, rows, movies, m = evidence(a.local_root, a.bench, "steer-first-27b", 0)
    assert (
        m["task"] == "push_T"
        and m["adapter"] == "AgentSteer"
        and m["seed"] == 0
        and m["native"]["success"]
    )
    result = check_trace(rows, steer=True)
    assert result["selection"] == "P" and result["status"] == "environment_end"
    events = [e for r in rows for e in r["events"]]
    readings = [e for e in events if e["event"] == "measure"]
    moves = [e for e in events if e["event"] == "propose"]
    assert [e["side"] for e in moves] == ["left", "left", "right"]
    assert [e["tick"] for e in readings] == [30, 144, 313, 392]
    distances = [1000 * hypot(*e["gap"]) for e in readings]
    turns = [abs(degrees(e["turn"])) for e in readings]
    assert distances[1] > distances[0] > distances[2] > 7 > distances[3]
    assert turns[0] > turns[1] > 7 > turns[3] > turns[2]
    assert m["steps"] == 416
    m.update(
        estimates=readings,
        commands=[
            {k: r[k] for k in ("side", "tick", "ticks", "residual", "path")}
            for r in moves
        ],
        model_ms=result["model_ms"],
    )
    images = cameras(raw, rows, movies, m)
    holds = {30: 28, 144: 48, 313: 43, 392: 35, m["steps"]: 52}
    names = ["初始画面", "第一推后", "第二推后", "第三推后"]
    narration = [
        (
            "27B 选择推移工具，双臂移开",
            "任务要求把红色 T 块推到灰色标记上，位置、方向和双臂复位都要合格。",
        ),
        (
            "第一推   /   左手沿外侧转弯",
            "观察到中心相距 336 毫米，还需要转动约 120°。先调方向，再重看。",
        ),
        (
            "第一推后   /   方向改善，距离反而增大",
            "中心相距 369 毫米。重新估计接触点，左手开始第二推。",
        ),
        (
            "第三推   /   换右手做短距离调整",
            "朝向已经对上，中心仍差 7.7 毫米。位置要求在 7 毫米以内。",
        ),
        (
            "两臂返回起点",
            "末次画面估计中心偏差 2.9 毫米、方向偏差 0.6°。最终以仿真环境的原生判分为准。",
        ),
    ]

    def render(t):
        n = sum(e["tick"] <= t for e in readings)
        side = moves[max(0, min(n - 1, 2))]["side"]
        panel = Panel(
            images,
            m,
            t,
            side,
            (0, 96, 448, 392),
            "双指转弯推移   /   撤臂后重新测量",
            *narration[n],
            focus=t in holds,
        )
        if t in holds and t != m["steps"]:
            e = readings[n - 1]
            panel.box(e["mark"], GOLD)
            panel.box(e["body"], MINT)
        for x, name, far in [
            (980, "头部观测", False),
            (1254, "中心差", True),
            (1380, "朝向差", True),
        ]:
            panel.text(x, 493, name, 20, DIM, right=far)
        for j, label in enumerate(names):
            y = 537 + 42 * j
            col = MINT if n == j + 1 else FG if j < n else DIM
            panel.text(980, y, label, 21, col)
            panel.text(
                1254, y, f"{distances[j]:.1f} mm" if j < n else "—", 21, col, right=True
            )
            panel.text(
                1380, y, f"{turns[j]:.1f}°" if j < n else "—", 21, col, right=True
            )
        return panel.pic

    encode(a.out, "turn", render, holds, m)


if __name__ == "__main__":
    main()
