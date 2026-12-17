# AgentDialog

This local, evaluation-only XPolicyLab adapter wraps the same dual-arm policy as [AgentFeedback](../../rua_dojo_follow/AgentFeedback). It supports `arx_x5`, `joint`, one environment and a fresh observation per command. The client can present a paraphrase, a correction, or a stop instead of the ordinary instruction. Only the current utterance, three public RGB streams and measured arm states cross the policy interface. The policy receives no task names, target poses, layouts or reward.

## Installation and model

Use the existing [policy interpreter, dependencies, pinned assets and Kit licensing procedure](../../../docs/agent-rua/dojo/REPRODUCE.md). The launcher uses the verified 4B, 27B or [Fast-RUA](../../../docs/agent-rua/revision/CHECKPOINT.md) loopback service. A GGUF and its matching projection file belong to that service. There is no new checkpoint directory, training, dataset conversion or robot transport in this adapter. Keep `AgentRUA` and `AgentFeedback` installed in the same checkout.

```bash
ln -s "$PWD/scripts/rua_dialog/AgentDialog" "$EVAL/XPolicyLab/policy/AgentDialog"
export RUA_EVAL_ROOT="$EVAL" EVAL_ENV_TYPE=debug
for j in 0 1; do
  export RUA_RUN="$K/debug-dialog-a-$j" DEBUG_OBS_ENCODED="$j"
  bash scripts/rua_dialog/AgentDialog/eval.sh RoboDojo stack_bowls probe arx_x5 joint 0 0 0 "$SIM" "$KIT"
done
unset DEBUG_OBS_ENCODED
```

Both probes completed 40 dummy action steps locally. These check the observation transport and action schema. The dialogue treatment is disabled for dummy data.

## Evaluation

From the project root use a new `RUA_RUN` for every trial and follow the [separate simulation protocol](../../../docs/agent-rua/dojo/dialog/PLAN.md). The CLI positional arguments are benchmark, task, model, robot, action, seed, simulation device, policy device, policy interpreter and simulator interpreter. Use the isolated local compatibility runtime. A non-debug run requires the verified service description and the operator's license approval.

```bash
export EVAL_ENV_TYPE=sim RUA_DIALOGUE=correct RUA_REACTION=refresh
export RUA_RUN="$K/new-dialog-run" RUA_SERVER="$service/server.json"
export EVAL_NUM=5 ROBODOJO_MAX_BASH_RETRIES=1
bash scripts/rua_dialog/AgentDialog/eval.sh RoboDojo stack_blocks_by_language 27b arx_x5 joint 0 0 0 "$SIM" "$S6PY"
```

The original scoring process evaluates the physical outcome. Treat the interventions as a separate local study. `user.jsonl` belongs to the fixture. Per-episode `supervisor.jsonl` and policy segments provide independent evidence of decisions, gripper state, resets, movements and refusals. The experiment cannot establish wall-clock duplex video inference or hardware response times. A command change is handled at observation boundaries. Refresh is limited to the initial open approach. An ambiguous change may stop the episode.
