"""Run the RPent API planner over a JSON-lines link to an isolated simulator."""

import base64
import json
from pathlib import Path
import sys
import threading
from typing import Literal

from serve_models import endpoint
from gpt_g1.agent_policy import placement_without_path
from robots.g1.toolkit import G1Toolkit
from rpent.dashboard.events import NullDashboardEventSink
from rpent.planner.base import build_api_model
from rpent.planner.api_loop import ApiAgentLoop
from rpent.session import EnvState
from rpent.tools import Toolkit, ToolResult, tool
from rpent.utils.logging import init_output_dir

SYSTEM = (
    "You operate a simulated tabletop robot. A calibrated camera has marked the visible surfaces. "
    "Make one tool call per turn. The appearance hints are uncertain image readings made without your task. "
    "Compare the complete names and pictures, never substitute a different named product. "
    "Use the full current refs. If uncertain call look once for magnified detail before deciding. Never guess a missing item. "
    "There is one grasp per episode. For placement use place_object. It grasps, transports, opens the jaw and withdraws. "
    "For an explicit relative path use act with all requested segments. "
    "Check the returned view and execution feedback. A closed jaw or a release alone cannot prove success. "
    "Call finish with status success only if the requested result is supported, otherwise stuck. "
    "If a motion fails, do not repeat it blindly."
)
CAPTION = "Use the yellow labels above each outlined region. Check the source and destination visually."
WIRE = sys.stdout


def send(value):
    print(json.dumps(value, allow_nan=False, ensure_ascii=False), file=WIRE, flush=True)


def receive():
    line = sys.stdin.readline()
    if not line:
        raise EOFError("Simulator connection closed")
    return json.loads(line)


class PublicTools(Toolkit):
    """Reuse the G1 tool schemas, scheduler and image handling without a G1 executor."""

    allow_image_lookup = False
    initial_observation_tool = "look"
    tool_image_budget = 2

    def __init__(self, instruction, **kwargs):
        self.placement_only = placement_without_path(instruction)
        self.completed = False
        self.halted = False
        self.detail_available = True
        self.checked = None
        super().__init__(**kwargs)

    def _register_common_tools(self):
        self.lock = threading.Lock()
        self.add_tool(G1Toolkit.look.with_handler(lambda: self.request("look", {})))
        self.add_tool(
            G1Toolkit.place_object.with_handler(
                lambda **kw: self.request("place_object", kw)
            )
        )
        if not self.placement_only:
            self.add_tool(G1Toolkit.act.with_handler(self.act))
        self.add_tool(self.finish)

    def act(self, *, source_ref, path):
        return self.request(
            "act", {"source_ref": source_ref, "path": [m.model_dump() for m in path]}
        )

    def request(self, name, args):
        with self.lock:
            send({"tool": name, "args": args})
            response = receive()
            if response["data"].get("detail"):
                self.detail_available = False
            if name in ("act", "place_object"):
                self.detail_available = False
                if "depth_check" in response["data"]:
                    self.checked = response["data"]["depth_check"]["supported"]
                self.completed |= "execution" in response["data"]
                self.halted |= response["data"].get("code") == "tracking_stopped"
        image = response.get("image")
        return ToolResult(
            data=response["data"],
            images=[base64.b64decode(image, validate=True)] if image else [],
            image_caption=(
                "Examine the release area shown by the wrist camera on the right. Finish now."
                if "release_view" in response["data"]
                else (
                    "Each crop shows one measured region under its label. Use the matching full refs. "
                    "Check the whole product name and picture. Call a tool, no prose."
                )
                if response["data"].get("detail")
                else CAPTION
                if image
                else None
            ),
        )

    @tool(readonly=True)
    def finish(self, status: Literal["success", "stuck"], summary: str) -> ToolResult:
        """Report a visual judgement with supporting evidence. No access to benchmark scores."""
        if self.detail_available and status == "stuck":
            self.detail_available = False
            return ToolResult(
                data={
                    "error": "Before concluding an item is absent, call look for magnified detail. Stay stuck if inconclusive."
                }
            )
        if status == "success" and self.checked is False:
            return ToolResult(
                data={
                    "error": "Observed depth did not confirm both removal and arrival. Report stuck."
                }
            )
        if status == "success" and (self.halted or not self.completed):
            return ToolResult(
                data={
                    "error": "No verified release. Report stuck if unable to proceed."
                }
            )
        return ToolResult(data={"_finish": True, "status": status, "summary": summary})

    def get_env_state(self, *, command, result, elapsed_s):
        with self.state.record_step(
            state=result,
            terminated=False,
            command=command,
            result=result,
            elapsed_s=elapsed_s,
        ):
            self.state.save("observation.json", result)
        return ToolResult(data=result)


def main():
    # Reserve stdout exclusively for the link. Debug and library output stay in the local log.
    sys.stdout = sys.stderr
    output = Path(sys.argv[1])
    init_output_dir(output)
    events = NullDashboardEventSink()
    alias, url = endpoint(sys.argv[2])
    model = build_api_model(f"openai-chat:{alias}", url)
    planner = ApiAgentLoop(
        model=model, dashboard_events=events, max_tokens=400, timeout_s=60
    )
    instruction = receive()["instruction"]
    toolkit = PublicTools(
        instruction, dashboard_events=events, state=EnvState(output), memory=None
    )
    system = SYSTEM
    if toolkit.placement_only:
        system = system.replace(
            "For an explicit relative path use act with all requested segments. ", ""
        )
    result = planner.solve(
        system_prompt=system, user_message=instruction, toolkit=toolkit, max_turns=8
    )
    send(
        {
            "result": dict(
                finish=result.finish_result,
                messages=result.messages,
                stats=result.stats,
                error=result.error,
            )
        }
    )


if __name__ == "__main__":
    main()
