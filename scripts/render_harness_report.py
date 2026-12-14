"""Create a portable offline G1 report from aggregate metrics, without embedding raw transcripts."""
import argparse
import json
from pathlib import Path


def render(decisions, *, roles=None, perception=None, tools=None):
    if decisions.get("schema_version") != "g1-run-evaluation-v1" or not decisions.get("groups"):
        raise ValueError("Expected a nonempty agent-evaluate-runs summary")
    for data, scope in ((roles, "simulation_only"), (perception, "synthetic_rgbd_only"),
                        (tools, "synthetic_dispatch_only")):
        if data is not None and data.get("scope") != scope:
            raise ValueError(f"Unexpected benchmark scope, expected {scope}")
    evidence = {"decisions": decisions, "roles": roles, "perception": perception, "tools": tools}
    payload = json.dumps(evidence, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    template = Path(__file__).with_name("harness_report.html").read_text(encoding="utf8")
    return template.replace("__G1_DATA__", payload.replace("<", r"\u003c"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--decisions", type=Path, required=True)
    parser.add_argument("--roles", type=Path)
    parser.add_argument("--perception", type=Path)
    parser.add_argument("--tools", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    inputs = {name: path for name, path in vars(args).items() if name != "output" and path is not None}
    if args.output.suffix.lower() != ".html" or args.output.resolve() in {
        Path(__file__).with_name("harness_report.html").resolve(), *(path.resolve() for path in inputs.values())
    }:
        parser.error("Choose a separate HTML output file")
    document = render(**{name: json.loads(path.read_text(encoding="utf8")) for name, path in inputs.items()})
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(document, encoding="utf8")
    print(args.output.resolve())


if __name__ == "__main__":
    main()
