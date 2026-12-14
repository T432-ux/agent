"""Inspect loopback Chat request menus without storing raw requests or user images."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
RPENT = ROOT / "integrations/RPent"
sys.path.insert(0, str(RPENT))
from tests.e2e_tests.offline_planner_server import OFFLINE_MODEL_NAME, OfflinePlannerServer, ScriptedToolCall


class InspectRequests(OfflinePlannerServer):
    def __init__(self, script):
        super().__init__(script)
        self.offers = []

    def _handle_request(self, handler):
        stream = handler.rfile
        body = stream.read(int(handler.headers["Content-Length"]))
        request = json.loads(body)
        tools = sorted(item["function"]["name"] for item in request["tools"])
        latest = request["messages"][-1]
        parts = latest["content"]
        kinds = [p["type"] for p in parts] if isinstance(parts, list) else ["text"]
        caption = (parts[-1]["text"] if isinstance(parts, list) and kinds[-1] == "text"
                   and parts[-1]["text"].startswith(("Tabletop observation.", "桌面观测。")) else None)
        self.offers.append({"tools": tools, "last_content": kinds, "caption": caption})
        handler.rfile = io.BytesIO(body)
        try:
            super()._handle_request(handler)
        finally:
            handler.rfile = stream


def check(root, mode, executor):
    script = [ScriptedToolCall("finish", {"status": "stuck", "summary": "Transport check"})]
    flags = []
    if mode != "default":
        scene = json.loads((ROOT / "docs/examples/visual_tabletop.json").read_text(encoding="utf8"))
        if mode in ("ambiguous", "initial_zh"):
            scene["entities"][2]["rgb"] = scene["entities"][0]["rgb"]
        path = root / (mode + ".json")
        path.write_text(json.dumps(scene), encoding="utf8")
        instruction = "把红色物块放进绿色盒子。" if mode == "initial_zh" else "Observe the red piece."
        flags = ["--g1-mock-scene", str(path), "--g1-mock-vision", "described",
                 "--g1-instruction", instruction, "--g1-image-budget", "1"]
        if mode in ("initial", "initial_zh"):
            flags.append("--g1-mock-initial-view")
        else:
            script.insert(0, ScriptedToolCall("look", {}))
    output = root / mode
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(("OPENAI_", "ANTHROPIC_", "AZURE_OPENAI_"))
           and key.lower() not in ("http_proxy", "https_proxy", "all_proxy")}
    env.update(OPENAI_API_KEY="local-only", NO_PROXY="localhost,127.0.0.1",
               no_proxy="localhost,127.0.0.1", PYTHONDONTWRITEBYTECODE="1")
    with InspectRequests(tuple(script)) as server:
        subprocess.run([sys.executable, "-B", "-m", "rpent.cli.main", "--robot", "g1", "--planner", "api",
                        "--model", "openai-chat:" + OFFLINE_MODEL_NAME, "--base-url", server.base_url,
                        "--g1-backend", "mock", "--g1-python", str(executor), "--max-turns", "3",
                        "--planner-timeout-s", "30", "--output-dir", str(output), *flags],
                       cwd=RPENT, env=env, timeout=80, check=True, stdout=sys.stderr)
        server.assert_complete()
    report = json.loads((output / "g1_metrics.json").read_text(encoding="utf8"))
    assert report["validation_scope"] == "simulation_only" and not report["executions"]
    assert report["finish_status"] == "stuck" and not report["planner_error"]
    assert [row["offered_tools"] for row in report["api_cycles"]] == [o["tools"] for o in server.offers]
    if mode == "default":
        assert "read_image" in server.offers[0]["tools"] and "place_object" not in server.offers[0]["tools"]
    else:
        assert all(row["tools"] == ["finish", "look", "place_object"] for row in server.offers)
        last = server.offers[-1]
        assert "image_url" in last["last_content"]
        assert report["api_cycles"][-1]["tool_images_in_context"] == 1
        if mode == "ambiguous":
            assert last["last_content"][-2:] == ["image_url", "text"]
            assert "Which red piece" in last["caption"]
        elif mode == "initial_zh":
            assert "Which red piece" in last["caption"] and "finish" in last["caption"]
        else:
            assert last["caption"] is None
        if mode in ("initial", "initial_zh"):
            assert len(server.offers) == 1 and report["tools"]["look"]["count"] == 1
            assert report["api_cycles"][0]["tools"] == ["finish"]
            initial = json.loads((output / "transcript_g1_task.json").read_text(encoding="utf8"))["messages"][0]
            assert initial["initial_observation"]["name"] == "look"
            assert initial["content"].strip() == instruction
    return server.offers


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        results = {mode: check(Path(tmp), mode, Path(sys.argv[1]).absolute())
                   for mode in ("default", "visual", "ambiguous", "initial", "initial_zh")}
    print(json.dumps(results, indent=2))
