# AgentRegrasp

This is a local simulation study of one missed pinch. It uses the existing AgentFeedback policy and the RGB and joint observations exposed by AgentRUA. There is no hardware transport, training or dataset export. It needs the AgentRUA and AgentFeedback adapters in the same checkout.

Use the [RoboDojo setup](../../../docs/agent-rua/dojo/REPRODUCE.md), [local renderer](../../../docs/agent-rua/dojo/MATERIALS.md) and [actuator study](../../../docs/agent-rua/dojo/regrasp/PLAN.md). In an isolated XPolicyLab checkout create a symbolic link from `policy/AgentRegrasp` to this directory. The policy interpreter needs the same NumPy, SciPy, OpenCV, Pillow, local server and transport packages as the original adapter. Set `RUA_RUN` to a new directory, `RUA_SERVER` to the verified service record and `EVAL_NUM` to the registered sample size. For local evaluation use `EVAL_ENV_TYPE=sim` and both of the following switches.

| Variable | Allowed values |
|---|---|
| `RUA_PINCH`, simulator client only | `normal` or `delay`. Suppress up to eleven initial closure commands in the second condition. Only the active hand's opening channel can change. The variable is removed before starting the policy process. |
| `RUA_RECOVERY`, model process | `watch` to record the extra observations or `retry` to reconsider a single missed grasp. |

For example, after registering the condition with [protocol.py](../protocol.py), run the adapter from the Agent-RUA checkout.

```bash
RUA_PINCH=delay RUA_RECOVERY=retry EVAL_ENV_TYPE=sim \
  bash scripts/rua_regrasp/AgentRegrasp/eval.sh RoboDojo stack_blocks_by_language \
  27b arx_x5 joint 0 0 0 "$SIM" "$S6PY"
```

Store the registered file as `protocol.json` inside the run directory for verification. Audit requested and applied actions with [verify_rua_regrasp.py](../../verify_rua_regrasp.py). Each episode has a numbered policy directory and an accompanying `applied/NNN.jsonl` under the run directory. The official judge stays in the simulator. Intervention results are separate from the unmodified benchmark. The debug transport uses `EVAL_ENV_TYPE=debug`, the profile `probe` and the official dummy client.
