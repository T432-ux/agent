"""Show the observed handoff, renewed sightline and final three-block assembly."""

from rua_contact_video import Panel, arguments, cameras, encode, evidence
from rua_dojo_video import MINT, DIM, FG, GOLD
from verify_rua_surface import check_trace


def main():
    a = arguments()
    raw, rows, movies, m = evidence(a.local_root, a.bench, "surface-free-27b", 3)
    assert (m["task"], m["adapter"], m["seed"], m["layout"]) == (
        "stack_blocks",
        "AgentSurface",
        0,
        3,
    )
    assert m["native"]["success"] and m["steps"] == 320
    result = check_trace(rows)
    assert result["detail"]["proposal"] == "UABC" and result["selection"] == "S"
    notes = [e for row in rows for e in row["events"]]

    def events(kind):
        return [e for e in notes if e["event"] == kind]

    places = events("placement")
    start = events("initial")[0]
    stack = events("assembled")[0]
    assert start["tick"] == 28 and events("program")[0]["order"] == ["C", "A", "B"]
    assert [r["side"] for r in events("bind")] == ["left", "right", "right"]
    assert [r["tick"] for r in events("lift")] == [65, 157, 258]
    assert [r["tick"] for r in places] == [117, 219, 297]
    assert events("handoff")[0]["tick"] == 117 and events("seek")[0]["tick"] == 157
    assert [r["tick"] for r in events("recheck")] == [165, 258] and stack["tick"] == 297
    assert (
        round(stack["height"] * 1000, 1) == 84.9
        and round(stack["offset"] * 1000, 1) == 5.7
    )
    m.update(
        result=result, placements=places, handoff=events("handoff"), assembled=stack
    )
    cameras_by_name = cameras(raw, rows, movies, m)
    holds = {
        0: 35,
        28: 57,
        65: 20,
        117: 45,
        157: 24,
        165: 26,
        219: 31,
        258: 20,
        297: 38,
        320: 59,
    }
    sections = [
        (
            0,
            "先选操作，再移开双臂",
            "要求把三块纹理不同的积木叠起来。模型选了叠放，先让出视野。",
        ),
        (
            28,
            "三件都要用，次序不限",
            "模型选出 A、B、C。按可达性安排，C 在底层，依次放上 A 和 B。",
        ),
        (
            65,
            "左臂抬起 A，先放到中间",
            "右臂要从这里接手。腕部画面与夹爪状态用于检查这次抬升。",
        ),
        (
            117,
            "放下并移开左臂，重新测量 A",
            "右臂使用刚测得的位置接手，接下来把 A 移到 C 上。",
        ),
        (157, "抬起后暂停横移，先找清楚放置面", "右臂改变姿势，头部相机再次测量 C。"),
        (165, "复测通过，右臂把 A 放到 C 上", "释放后撤开手臂，从新画面估计叠放位置。"),
        (219, "已放好 A，还差 B", "右臂去抓取剩下的一块。放置参考改为 A 的顶面。"),
        (258, "把 B 放到 A 上", "再次核对手中物体和放置面，释放后观察结果。"),
        (
            297,
            "三块已叠好，双臂返回起点",
            "估计高度 84.9 毫米，顶层与底层的水平中心差为 5.7 毫米。",
        ),
        (
            320,
            "环境判定整个任务通过",
            "本局共 320 步，记录到的策略时间为 47.4 秒。此处按步骤播放。",
        ),
    ]

    def render(t):
        _, title, minor = next(item for item in sections[::-1] if t >= item[0])
        side = "left" if t < 117 else "right"
        panel = Panel(
            cameras_by_name,
            m,
            t,
            side,
            (152, 90, 600, 386),
            "按纹理叠放    /    双臂接力",
            title,
            minor,
            focus=t in holds,
        )
        if t == 28:
            for key, v in start["surfaces"].items():
                panel.box(v["box"], GOLD)
                x, y, w, h = v["box"]
                panel.text(
                    (x - 152) * 2 + 36 + w - 9,
                    (y - 90) * 2 + 79,
                    key,
                    27,
                    GOLD,
                    bold=True,
                )
        elif t in (117, 219, 297):
            panel.box(
                next(k for k in places if k["tick"] == t)["measurement"]["box"], MINT
            )
        panel.text(980, 493, "控制器的测量记录", 20, DIM)
        for j, (tick, name, val) in enumerate(
            [
                (28, "观察到的物体", "A   B   C"),
                (117, "交接时的位置差", f"{places[0]['error'] * 1e3:.1f} mm"),
                (219, "第二层中心差", f"{places[1]['error'] * 1e3:.1f} mm"),
                (297, "第三层中心差", f"{places[2]['error'] * 1e3:.1f} mm"),
            ]
        ):
            color = (
                MINT
                if tick <= t and (j == 3 or [117, 219, 297][j] > t)
                else FG
                if tick <= t
                else DIM
            )
            panel.text(980, 534 + 42 * j, name, 21, color)
            panel.text(
                1380, 534 + 42 * j, val if t >= tick else "—", 22, color, right=True
            )
        return panel.pic

    encode(a.out, "transfer", render, holds, m)


if __name__ == "__main__":
    main()
