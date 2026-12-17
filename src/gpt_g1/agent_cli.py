"""Persistent JSONL service with mock, native observation and native control."""
from __future__ import annotations

from datetime import datetime
import json
from contextlib import ExitStack
from pathlib import Path
import sys
import threading
import time
import uuid

from .agent_backend import FAULTS, MockBackend
from .agent_contracts import AgentError, METRIC_MOCK_VIEWS, MOCK_VIEWS, SURFACE_ORDERS, TERMINAL, fields
from .agent_memory import MemoryStore, timing_summary, write_json
from .agent_policy import demo_intent, resolve_intent
from .agent_runtime import AgentRuntime
from .agent_tool import AgentTools


def add_commands(commands):
    for name, description in (("agent-demo", "Run a complete offline mock skill and save evidence"),
                              ("agent-serve", "Run the persistent JSONL tool service")):
        command = commands.add_parser(name, help=description)
        command.add_argument("--data-dir", type=Path)
        command.add_argument("--mock-scene", type=Path, help="Synthetic g1-mock-scene-v1 JSON (mock only)")
        command.add_argument("--fault", choices=FAULTS, default="none")
        command.add_argument("--action-delay", type=float, default=0, metavar="SECONDS",
                             help="Artificial mock wall delay per action; never a robot speed setting")
        if name == "agent-demo":
            command.add_argument("--intent", type=Path, help="Pick/place JSON; omitted roles require exactly one candidate")
        else:
            command.add_argument("--backend", choices=("mock", "g1-readonly", "g1-control", "gento-readonly", "gento-control"), default="mock",
                                 help="g1-control enables native commands; startup does not move or reset the robot")
            command.add_argument("--no-cameras", action="store_true")
            command.add_argument("--mock-vision", choices=MOCK_VIEWS,
                                 help="Render a registered, colored mock scene in a synthetic overhead view")
            command.add_argument("--mock-source-order", choices=SURFACE_ORDERS)
            command.add_argument("--mock-target-order", choices=SURFACE_ORDERS)
            command.add_argument("--rgbd", action="store_true", help="Subscribe to the three depth topics as well as RGB; no device configuration changes")
            command.add_argument('--depth-cameras', nargs='+', choices=('head', 'hand_left', 'hand_right'),
                                 help='Select depth subscriptions with --rgbd; all RGB streams remain available')
            command.add_argument("--geometry", type=Path, help="Optional geometry for automated pick/place; not required for direct actions")
            command.add_argument("--perception", type=Path, help="Calibrated RGB-D detector and optional contact profile")
    memory = commands.add_parser("agent-memory-import", help="Extract a candidate from an annotated offline episode")
    memory.add_argument("--episode", type=Path, required=True)
    memory.add_argument("--memory-dir", type=Path, required=True)
    evaluate = commands.add_parser("agent-evaluate", help="Evaluate terminal episodes within matching validation scopes")
    evaluate.add_argument("--episodes", nargs="+", type=Path, required=True)
    evaluate.add_argument("--output", type=Path, required=True)
    reports = commands.add_parser("agent-evaluate-runs", help="Compare RPent G1 decision and execution metrics offline")
    reports.add_argument("--reports", type=Path, nargs="+", required=True)
    reports.add_argument("--goal-file", type=Path, help="Offline task annotations keyed by scenario_key")
    reports.add_argument("--output", type=Path, required=True)


def _unwrap(result):
    if not result["ok"]:
        raise AgentError(result["error"]["code"], result["error"]["message"])
    return result["result"]


def run_demo(runtime: AgentRuntime, intent: dict | None = None) -> dict:
    tools = AgentTools(runtime)
    observation = _unwrap(tools.dispatch("observe_scene", {}))
    started = time.monotonic()
    request = resolve_intent(intent if intent is not None else demo_intent(), observation)
    plan = _unwrap(tools.dispatch("prepare_skill", request))
    planning_wall_s = time.monotonic() - started
    task = _unwrap(tools.dispatch("start_skill", {"plan_id": plan["plan_id"], "request_id": "demo_" + uuid.uuid4().hex}))
    execution_id = task["execution_id"]
    cursor = 0
    # Local condition subscription, without model invocations or image polling.
    while True:
        events = runtime.wait_for_events(execution_id, cursor, timeout_s=1)
        if events:
            cursor = events[-1]["seq"]
            if any(e["kind"] in TERMINAL for e in events):
                break
    episode = runtime.export_episode(execution_id)
    output = runtime.data_dir / execution_id
    write_json(output / "plan.json", plan)
    write_json(output / "episode.json", episode)
    metrics = dict(timing_summary(episode["events"]), planning_wall_s=planning_wall_s)
    write_json(output / "timing.json", metrics)
    candidate = tools.memory.import_file(output / "episode.json")
    task = runtime.get_task_status(execution_id)
    report = {"schema_version": "g1-demo-report-v1", "validation_scope": "simulation_only",
              "hardware_execution_ready": False, "robot_connections": 0, "hardware_commands": 0,
              "policy": "deterministic_fixture_intent", "model_requests": 0,
              "execution_id": execution_id, "status": task["status"], "object_id": request["object_id"],
              "target_id": request["target_id"], "relation": request.get("relation", "inside"),
              "task_verified": task["task_verified"], "error": task["error"],
              "synthetic_action_count": task["command_count"],
              "completed_stages": [e["data"]["stage"] for e in episode["events"] if e["kind"] == "stage_completed"],
              "timing": metrics, "memory_id": candidate["memory_id"], "artifacts": str(output)}
    write_json(output / "report.json", report)
    return report


def serve(runtime: AgentRuntime) -> int:
    """One process owns the worker; unsolicited events keep the UI up to date.

    Input: {"id":"r1","tool":"observe_scene","arguments":{}}
    Output: {"type":"response","id":"r1","ok":true,"result":...}
    Events: {"type":"event","event":...}. EOF closes the owned runtime.
    """
    tools = AgentTools(runtime)
    write_lock = threading.Lock()
    stop_events = threading.Event()

    def send(message):
        with write_lock:
            print(json.dumps(message, ensure_ascii=False, allow_nan=False), flush=True)

    def stream_events():
        cursor = 0
        try:
            while not stop_events.is_set():
                for event in runtime.wait_for_events(after_seq=cursor, timeout_s=.1):
                    cursor = event["seq"]
                    send({"type": "event", "event": event})
        except BrokenPipeError:
            stop_events.set()
        except AgentError as exc:
            send({"type": "runtime_error", "error": exc.payload()})
            stop_events.set()

    send({"type": "ready", "session_id": runtime.session_id, "validation_scope": runtime.backend.execution_scope,
          "can_command": runtime.backend.can_command if runtime._native else True,
          "hardware_execution_ready": False, "data_dir": str(runtime.data_dir), "tools": tools.schemas})
    thread = threading.Thread(target=stream_events, name="g1-event-stream", daemon=True)
    thread.start()
    try:
        for line in sys.stdin:
            request_id = None
            try:
                message = json.loads(line)
                fields(message, {"id", "tool", "arguments"})
                request_id = message["id"]
                if type(request_id) not in (str, int):
                    request_id = None
                    raise AgentError("invalid_request", "RPC id must be a string or integer")
                result = tools.dispatch(message["tool"], message["arguments"])
            except (json.JSONDecodeError, UnicodeError):
                result = {"ok": False, "error": {"code": "invalid_json", "message": "Expected one JSON request per line"}}
            except AgentError as exc:
                result = {"ok": False, "error": exc.payload()}
            send({"type": "response", "id": request_id, **result})
    finally:
        stop_events.set()
        thread.join(timeout=1)
    return 0


def run(args, root: Path) -> int:
    try:
        if args.command == "agent-evaluate-runs":
            from .agent_evaluation import evaluate_runs
            report = evaluate_runs(args.reports, goal_file=args.goal_file)
            write_json(args.output, report)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0
        if args.command == "agent-evaluate":
            from .agent_memory import evaluate_episodes
            report = evaluate_episodes([json.loads(p.read_text()) for p in args.episodes])
            write_json(args.output, report)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0
        if args.command == "agent-memory-import":
            candidate = MemoryStore(args.memory_dir).import_file(args.episode)
            print(json.dumps(candidate, ensure_ascii=False, indent=2))
            return 0
        directory = args.data_dir or root / "runs" / ("agent_mock_" + datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6])
        with ExitStack() as stack:
            native_mode = getattr(args, "backend", "mock")
            vision = getattr(args, "mock_vision", None)
            if native_mode != "mock" and (args.fault != "none" or args.action_delay != 0):
                raise AgentError("invalid_backend", "Fault injection and action delay require the mock backend")
            if args.fault == "swap_once" and not vision:
                raise AgentError("invalid_mock_fault", "swap_once requires a visual mock scene")
            orders = (getattr(args, "mock_source_order", None), getattr(args, "mock_target_order", None))
            if any(orders) and vision not in METRIC_MOCK_VIEWS:
                raise AgentError("invalid_camera_options", "Spatial tie breakers require a metric mock view")
            if vision and (native_mode != "mock" or args.no_cameras or args.rgbd or args.depth_cameras
                           or args.geometry or args.perception or not args.mock_scene):
                raise AgentError("invalid_camera_options", "Mock vision requires only a mock scene and mock backend")
            scene_path = getattr(args, "mock_scene", None)
            if scene_path is not None and native_mode != "mock":
                raise AgentError("invalid_backend", "--mock-scene cannot be used with native backends")
            scene = json.loads(scene_path.read_text(encoding="utf8")) if scene_path is not None else None
            if scene_path is not None and scene is None:
                raise AgentError("invalid_scene", "Expected a non-null scene")
            if native_mode == "mock":
                from .mock_scenario import SCHEMA, ScenarioBackend
                scenario = isinstance(scene, dict) and scene.get("schema_version") == SCHEMA
                factory = ScenarioBackend if scenario else MockBackend
                backend = factory(fault=args.fault, action_delay_s=args.action_delay, scene=scene, vision=vision,
                                  source_order=orders[0], target_order=orders[1])
                if scenario:
                    stack.callback(backend.save_log, directory / "scene_events.json")
            elif native_mode in {"g1-readonly", "g1-control"}:
                from .g1_backend import G1Backend
                from .g1_feedback import FeedbackCache
                from .g1_kinematics import G1Kinematics
                from .g1_transport import NativeG1Transport
                cache = FeedbackCache()
                stack.callback(cache.close)
                config = json.loads((root / "config/robot.json").read_text())
                if getattr(args, 'depth_cameras', None) and not getattr(args, 'rgbd', False):
                    raise AgentError('invalid_camera_options', '--depth-cameras requires --rgbd')
                if getattr(args, "rgbd", False):
                    if args.no_cameras:
                        raise AgentError("invalid_camera_options", "--rgbd requires cameras")
                    for camera in (getattr(args, 'depth_cameras', None) or ("head", "hand_left", "hand_right")):
                        config["camera_topics"][camera + "_depth"] = "/camera/" + camera + "_depth"
                profile = json.loads(args.perception.read_text()) if args.perception else None
                if profile:
                    if not args.geometry:
                        raise AgentError("geometry_prerequisites", "--perception requires --geometry")
                    config["camera_topics"][profile["depth_camera"]] = profile["depth_topic"]
                transport = NativeG1Transport(config, cache,
                                               directory / "native_logs", commands_enabled=native_mode == "g1-control")
                stack.callback(transport.close)
                transport.open(cameras=not args.no_cameras)
                if native_mode == "g1-control":
                    transport.prepare_commands()
                backend = G1Backend(cache, transport, G1Kinematics(root / "assets/g1/model.urdf"),
                                    scope="hardware_control" if native_mode == "g1-control" else "hardware_observation_only")
                stack.callback(backend.stop_video_recording)
                if args.geometry:
                    from .g1_manipulation import SceneGeometry
                    backend.geometry = SceneGeometry.load(args.geometry, backend.kinematics)
                    backend.identity.update(backend.geometry.identity)
                if profile:
                    from .g1_perception_worker import PerceptionWorker, force_file_source
                    force = force_file_source(profile["force_observation_file"]) if profile.get("force_observation_file") else None
                    backend.perception = PerceptionWorker(backend, profile, force_source=force)
                    stack.callback(backend.perception.close)
                    backend.perception.start()
            skill_engine = None
            if native_mode in {"gento-readonly", "gento-control"}:
                # Gento implementation and resources stay in its sibling bundle.
                sys.path.insert(0, str(root / "gento02"))
                from gento_agent.backend import GentoBackend
                from gento_agent.transport import GentoTransport
                from gento_agent import skill as skill_engine
                if args.geometry or args.perception or getattr(args, 'rgbd', False):
                    raise AgentError('unsupported_gento_option', 'Gento visual manipulation is not calibrated yet')
                transport = GentoTransport(commands_enabled=native_mode == 'gento-control')
                stack.callback(transport.close)
                backend = GentoBackend(transport, cameras=not args.no_cameras)
                backend.observe().require_fresh(time.monotonic())
            runtime = stack.enter_context(AgentRuntime(directory, backend, skill_engine=skill_engine))
            if args.command == "agent-serve":
                return serve(runtime)
            intent = json.loads(args.intent.read_text()) if args.intent else None
            report = run_demo(runtime, intent)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0 if report["status"] == "completed" else 2
    except AgentError as exc:
        print(json.dumps({"ok": False, "error": exc.payload()}, ensure_ascii=False), file=sys.stderr)
        return 2
    except (OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "error": {"code": "input_or_storage_error", "message": str(exc)}}, ensure_ascii=False), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
