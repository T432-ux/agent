"""Freeze policy, observation-only recovery, evaluator, requests and layout prefix."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_turns.protocol import build as parent, sources as original  # noqa: E402
from rua_pending.protocol import design as interruption  # noqa: E402
from rua_uncover.protocol import register, source_tree  # noqa: E402
from rua_stage6.score import SUITES  # noqa: E402


def sources():
    files = original() | source_tree(HERE)
    for name in (
        "rua_facts",
        "rua_pact",
        "rua_inhand",
        "rua_button_veto",
        "rua_reentry",
        "rua_requests/AgentRequests",
        "rua_upright/AgentUpright",
        "rua_pending/AgentPending",
        "rua_recall/AgentRecall",
        "rua_stage6",
    ):
        files.update(source_tree(HERE.parent / name))
    return files


def build(a):
    conditions = {(1, 10, 10): "known", (0, 11, 1): "fresh", (1, 6, 6): "interrupt"}
    suite = conditions.get((a.seed, a.count, a.earlier))
    if suite is None or a.task != "swap_blocks" or a.model != "27b":
        raise ValueError("Unregistered local group")
    for name, module in (
        ("Guarded", "guarded"),
        ("Requests", "requests"),
        ("Upright", "upright"),
        ("Pending", "pending"),
        ("Recall", "recall"),
    ):
        policy = "Agent" + name
        if (a.bench / "XPolicyLab/policy" / policy).resolve() != HERE.parent / (
            "rua_" + module
        ) / policy:
            raise ValueError("Incorrect local deployment")
    plan = parent(a)
    plan["sources"].update(sources())
    plan.update(
        schema="rua-guarded-1",
        adapter="AgentGuarded",
        suite=suite,
        scoring=[list(k) for k in SUITES[suite]],
        intervention=(
            dict(interruption(), policy="AgentGuarded")
            if suite == "interrupt"
            else dict(
                policy="AgentGuarded", source="AgentGuarded/stimuli.py", group=suite
            )
        ),
        menu="H,S,P,K,G,X from the original image and text. G binds measured goals, independent protected objects, contact schedule and precedence. Lexical vetoes may only decline.",
        control_change="Measure grip before initial lift, before carrying and before descent. Upon a warning before lift, reopen only at the source, verify starting occupancy and retry at most once with a feasible other arm. Unverified airborne grip stops. Preserve release and contact verification.",
        analysis="Score every original request using independent ordered transfers, initial protected objects, confirmed switch travel and completion. Explicit cancellation and rejection are separate. Keep the native task score independent, and report new cases apart from seen layouts. This is local simulation only.",
    )
    return plan


if __name__ == "__main__":
    register(build)
