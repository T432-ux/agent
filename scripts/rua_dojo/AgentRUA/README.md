# AgentRUA for RoboDojo

Local, evaluation-only adapter for one `arx_x5` environment using `joint` commands. The two processes run on the same host and use XPolicyLab's WebSocket server on an ephemeral loopback port. The server decodes RGB. The controller receives a sentence, RGB from head and both wrist cameras, each arm's six joint positions and seven-value link pose, and the one-value gripper channel per side. That last channel can describe the previous command. It does not measure contact. One observation permits one 14-value action, grouped into four named arrays. Every episode starts with a reset. No direct robot interface, video upload, external scoring call or training path is included.

## Install and data

Use the pinned [environment and assets](../../../docs/agent-rua/dojo/REPRODUCE.md). The commands below run from the Agent-RUA root after the documented installation. The policy directory in XPolicyLab is a symlink to this directory. `SIM` is the **policy** interpreter with NumPy, SciPy, OpenCV and Pillow. `KIT` is the separate **environment** interpreter with Isaac Sim, Isaac Lab and cuRobo. The project's policy has no training command or converted dataset. Only the official simulator reads layout, embodiment and task files during evaluation. Debug mode uses the official dummy observations.

```bash
export RUA_EVAL_ROOT="$EVAL" EVAL_ENV_TYPE=debug
for j in 0 1; do
  export DEBUG_OBS_ENCODED="$j" RUA_RUN="$K/debug-$j"
  bash scripts/rua_dojo/AgentRUA/eval.sh RoboDojo stack_bowls probe arx_x5 joint 0 0 0 "$SIM" "$KIT"
done
unset DEBUG_OBS_ENCODED
```

The reference Isaac Sim 5.1 launch on the 5090 with driver 595.84 failed in RTX initialization. See the [isolated compatibility procedure](../../../docs/agent-rua/dojo/COMPATIBILITY.md) for the local 6.0.1 results and the earlier crash reporter incident. Pass the isolated launcher as the last argument and add `--compat6` to both protocol calls. Never label the 6.0.1 experiment as a 5.1 run.

## Model and evaluation

The `probe` profile is only for checking the debug transport. The `4b` and `27b` aliases use [local llama.cpp models](../../rua_transfer/serve_models.py) under `.runtime/qwen3vl` and `.runtime/qwen38`. The `fast` profile requires the separately verified [Fast-RUA conversion](../../rua_revision/checkpoint.py) under `.runtime/fast-rua`. The launcher checks the local inference server metadata. No policy weights live inside XPolicyLab. After setting the environment, registering a protocol, enabling the licensed simulator and starting the chosen model as in the linked instructions, run for example

```bash
export RUA_EVAL_ROOT="$EVAL" RUA_SERVER="$K/service/server.json"
export RUA_RUN="$K/pilot" EVAL_ENV_TYPE=sim EVAL_NUM=1 ROBODOJO_MAX_BASH_RETRIES=1
bash scripts/rua_dojo/AgentRUA/eval.sh RoboDojo stack_blocks_by_language 4b arx_x5 joint 0 0 0 "$SIM" "$KIT"
```

Arguments are benchmark, task, profile, embodiment, action type, seed, simulator GPU, policy GPU, policy Python, simulator Python. This launcher accepts device zero for both. The run directory must be new. Its `run_id` selects the official `eval_result/RoboDojo/TASK/AgentRUA/arx_x5/SEED_PROFILE/RUN_ID/_result.json`. The official evaluator supplies all rewards. The local `policy.jsonl` logs and lossless RGB observation snapshots are independent evidence for [replay](../../verify_rua_dojo.py).

## Scope

The model does semantic selection over observed items. The local policy has a finite command vocabulary and a calibrated, geometry-specific controller. It may refuse on poor visibility, uncertain reach or missing feedback. A stopped rollout need not have succeeded. Report the actual task, layouts, official outcomes, and any missing or unaligned attempts. Do not pool debug runs, developer cases, or offline recognition with held-out simulation results.
