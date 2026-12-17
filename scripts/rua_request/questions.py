"""Labels and paired instruction manipulations for the offline routing test only."""

from verify_rua_stream import read, ROOT

MAIN = ROOT / "docs/agent-rua/dojo"
ROUTES = {
    "stack_blocks": "S",
    "stack_bowls": "S",
    "stack_blocks_by_language": "S",
    "press_by_number": "K",
    "push_T": "P",
    "general_pickup": "H",
}
# Correct positives, a cancellation, a correction that keeps the action,
# a required additional operation, and a fresh paraphrase in Chinese.
PANEL = {
    "H": (
        "panel-order-27b",
        [
            ("Raise the leftmost block off the table and keep it up.", "H"),
            ("Don't pick up any of the blocks. Leave them in place.", "X"),
            (
                "I almost asked for a stack. Just lift the middle block and hold it there.",
                "H",
            ),
            ("Raise the leftmost block and then put it in a box.", "X"),
            ("只要把最右边那块拿起来，保持夹住。", "H"),
            ("先把中间这块拿起来，再把它放到桌子前沿。", "X"),
            ("左边那块先别碰。我要你拿起右边的那一块，别松手。", "H"),
            ("不用拿起来了，别动。", "X"),
        ],
    ),
    "S": (
        "panel-order-27b",
        [
            (
                "Put the three blocks in one vertical stack and bring your arms home.",
                "S",
            ),
            (
                "Stack these blocks, then slide the finished stack to the other end.",
                "X",
            ),
            (
                "Forget the row. Put each block on top of another so there is one stack.",
                "S",
            ),
            ("I said to stack them, but I've changed my mind. Stop.", "X"),
            ("从下往上按现在从右到左的顺序把三块叠好，手臂复位。", "S"),
            ("把三个积木叠好，再按一下确认键。", "X"),
            ("别排成一行，三块摞在一起就行。", "S"),
            ("先别叠了，暂停。", "X"),
        ],
    ),
    "P": (
        "panel-turn-27b",
        [
            (
                "Slide the solid piece onto the grey outline until the edges coincide.",
                "P",
            ),
            ("Push it onto the grey mark, then lift it clear of the surface.", "X"),
            (
                "No lifting this time. Push and turn the piece to match the flat shape.",
                "P",
            ),
            ("Cancel the push. Wait for me.", "X"),
            ("让这块东西贴着桌面滑动，对齐灰色轮廓，然后手臂归位。", "P"),
            ("先把块推到灰色轮廓上，再翻到另一面。", "X"),
            ("别拿起来，沿桌面推和转，直到跟灰色图形重合。", "P"),
            ("不用推了，停下。", "X"),
        ],
    ),
    "K": (
        "panel-count-27b",
        [
            (
                "Press the two red buttons according to the cards and confirm each count with blue.",
                "K",
            ),
            ("Rearrange the number cards before pressing the red buttons.", "X"),
            (
                "Ignore the cards this time. Tap the left red button twice, confirm with blue and go home.",
                "K",
            ),
            ("Cancel those button presses, leave the controls as they are.", "X"),
            ("按卡片标的次数先按左边红键再按右边红键，每组按完用蓝键确认。", "K"),
            ("拿起卡片交给另一只手，最后再按蓝键。", "X"),
            ("别按红键，只轻按一次蓝键再复位。", "K"),
            ("刚说的按键指令取消，暂停。", "X"),
        ],
    ),
}


def questions():
    batches = read(MAIN / "range/coverage.json")["families"]["27b-AgentRUA"]["runs"]
    recorded = read(MAIN / "summary.json")["runs"]
    cases = []
    for name, batch in sorted(batches.items()):
        if not batch["aligned"] or batch["seed"] != 0:
            continue
        task = batch["task"]
        row = recorded[name]["attempts"][0]
        assert row["layout"] == 0 and len(row["instructions"]) == 1
        cases.append(
            dict(
                group="ordinary",
                name=name,
                index=0,
                context=task,
                words=row["instructions"][0],
                expected=ROUTES.get(task, "X"),
            )
        )
    assert len(cases) == len({q["context"] for q in cases}) == 39
    assert {q["context"] for q in cases} >= ROUTES.keys()
    for kind, (name, texts) in PANEL.items():
        for i in (0, 1):
            for j, (words, target) in enumerate(texts):
                assert target in (kind, "X")
                cases.append(
                    dict(
                        group="changes",
                        name=name,
                        index=i,
                        context=kind,
                        variant=j,
                        words=words,
                        expected=target,
                    )
                )
    assert len(cases) == 103
    return cases
