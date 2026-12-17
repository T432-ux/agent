"""Pass only robot measurements, the live RGB cameras and the current utterance."""

from XPolicyLab.utils.action_chunks import validate_action_chunk

CAMERAS = ("cam_head", "cam_left_wrist", "cam_right_wrist")
CHANNELS = tuple(
    side + "_" + name
    for side in ("left", "right")
    for name in ("arm_joint_state", "ee_pose", "ee_joint_state")
)


def public(obs):
    return dict(
        instruction=obs.get("instruction") or obs["instructions"],
        state={k: obs["state"][k] for k in CHANNELS},
        vision={k: {"color": obs["vision"][k]["color"]} for k in CAMERAS},
    )


def eval_one_episode(TASK_ENV, model_client):
    model_client.call("reset")
    while not TASK_ENV.is_episode_end():
        status = model_client.call("update_obs", public(TASK_ENV.get_obs()))
        if status:
            # The simulator, including its terminal reward check, owns the result.
            print("[AgentRUA] stopped", status, flush=True)
            return
        actions = model_client.call("get_action")
        validate_action_chunk(actions, TASK_ENV)
        if len(actions) != 1:
            raise ValueError("Need one fresh observation per command")
        TASK_ENV.take_action(actions[0])
