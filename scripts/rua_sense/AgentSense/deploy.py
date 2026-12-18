"""Only the local simulator client sees the experiment type and scores."""

import os


def eval_one_episode(TASK_ENV, model_client):
    if os.environ.get("RUA_SUITE") == "fresh":
        from XPolicyLab.policy.AgentGuarded.deploy import eval_one_episode as evaluate
    elif os.environ.get("RUA_SUITE") == "sense":
        from XPolicyLab.policy.AgentForms.deploy import eval_one_episode as evaluate
    else:
        raise ValueError("Unknown local study")
    return evaluate(TASK_ENV, model_client)
